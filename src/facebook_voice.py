"""Spoken narration for the Reels: a catchy opening line, the game's name, store, price, short
description, last day and a closing call to action.

Speech is made on the runner by Piper (offline neural text-to-speech, piper-tts on PyPI) with CC0
voices, so there is no paid service, no account and no copyright question:
- Turkish: tr_TR-fettah-medium (dataset NabuCasa voice-datasets, CC0)
- English: en_US-joe-medium (CC0)

English words in the Turkish narration (game titles, "Steam", "Unreal Engine") are respelled with
Turkish letters first (src/tr_pronounce.py), so the Turkish voice says them the English way.

The workflow downloads the pinned voice files (sha256 checked, cached) and points PIPER_VOICE_TR /
PIPER_VOICE_EN at the .onnx files. Without them, or if Piper fails, the Reel keeps its short sound.
"""
from __future__ import annotations

import io
import os
import re
import sys
import wave
import zlib
from datetime import datetime
from zoneinfo import ZoneInfo

from .tr_pronounce import turkish_speakable

TR_TZ = ZoneInfo("Europe/Istanbul")
TR_MONTHS = ["Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran", "Temmuz", "Ağustos", "Eylül",
             "Ekim", "Kasım", "Aralık"]
EN_MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September",
             "October", "November", "December"]
TR_STORE = {"steam": "Steam'de", "epic games": "Epic Games'te", "gog": "GOG'da"}
# characters of store text read aloud, longest first: a shorter one is used when the voice would run
# past MAX_SECONDS (Reels allow 90 seconds; the picture adds about 2)
DESCRIPTION_LIMITS = (700, 450, 250, 0)
MAX_SECONDS = 86.0

# Opening and closing lines. One of each is picked from the game's title, so the same game always
# gets the same lines on both Pages while consecutive games sound different.
TR_OPEN = {
    "keep": ["Dikkat dikkat! {title} şu an bedava!",
             "Bunu kaçırma! {title} {where} tamamen ücretsiz!",
             "Bedava oyun alarmı! {title} bugün sıfır lira!",
             "Cüzdanını kapat! {title} {where} bedava!",
             "Müjde! {title} {where} ücretsiz dağıtılıyor!"],
    "f2p": ["Yeni bedava oyun! {title} {where} ücretsiz!",
            "Bedava oyun alarmı! {title} {where} sıfır lira!",
            "Tek kuruş yok! {title} {where} ücretsiz oynanıyor!"],
    "weekend": ["{title} bu {span} bedava!",
                "Dikkat! {title} bu {span} {where} ücretsiz oynanıyor!",
                "Bedava oyun alarmı! {title} bu {span} bedava!"],
}
TR_CLOSE = {
    "keep": ["Süre dolmadan kap, oyun sonsuza kadar senin olsun! Link ilk yorumda. "
             "Daha fazla bedava oyun için sayfamızı takip et!",
             "Sakın kaçırmayın! Link ilk yorumda. Bedava oyunları ilk duyan olmak için sayfamızı takip edin!",
             "Hemen al, kütüphanende kalsın! Link ilk yorumda. Arkadaşını etiketle, o da kaçırmasın!"],
    "f2p": ["Hemen indir, ücretsiz oyna! Link ilk yorumda. Daha fazla bedava oyun için sayfamızı takip et!",
            "Link ilk yorumda. Arkadaşını etiketle, birlikte oynayın! Bedava oyunlar için takipte kal!"],
    "weekend": ["Süre bitmeden oyna! Link ilk yorumda. Daha fazla bedava oyun için sayfamızı takip et!",
                "Sakın kaçırmayın! Link ilk yorumda. Arkadaşını etiketle, birlikte oynayın!"],
}
EN_OPEN = {
    "keep": ["Stop scrolling! {title} is free right now!",
             "Free game alert! {title} is free on {store} today!",
             "Heads up, gamers! {title} costs nothing right now!",
             "Grab it before it's gone! {title} is free on {store}!"],
    "f2p": ["New free game! {title} is free to play on {store}!",
            "Free game alert! {title} costs nothing on {store}!"],
    "weekend": ["{title} is free this {span}!",
                "Heads up, gamers! You can play {title} for free this {span}!"],
}
EN_CLOSE = {
    "keep": ["Claim it before time runs out, and it's yours forever! The link is in the first comment. "
             "Follow Free Game Alarm so you never miss a free game!",
             "Don't miss it! The link is in the first comment. Follow Free Game Alarm for more free games!",
             "Grab it now and keep it forever! Link in the first comment. Tag a friend who needs this!"],
    "f2p": ["Download it and play for free! The link is in the first comment. Follow Free Game Alarm for more!",
            "Link in the first comment. Tag a friend and play together!"],
    "weekend": ["Play it before time runs out! The link is in the first comment. Follow Free Game Alarm for more!",
                "Don't miss it! Link in the first comment. Tag a friend and play together!"],
}


def _pick(options: list[str], title: str, salt: str) -> str:
    return options[zlib.crc32(f"{salt}:{title.lower()}".encode()) % len(options)]


def _sentences(text: str, limit: int) -> str:
    """Whole sentences of the description, up to about limit characters."""
    text = re.sub(r"\s+", " ", text or "").strip()
    if limit <= 0:
        return ""
    if len(text) <= limit:
        return text
    out = ""
    for sentence in re.split(r"(?<=[.!?])\s+", text):
        if out and len(out) + len(sentence) + 1 > limit:
            break
        out = f"{out} {sentence}".strip()
    return out if out and len(out) <= limit + 40 else text[:limit].rsplit(" ", 1)[0] + "."


def _tr_price(price: str) -> str:
    """'₺299,00' -> '299 lira', '$9.99' -> '9 dolar 99 sent'; '' when it cannot be read naturally."""
    match = re.fullmatch(r"\s*₺\s*([\d.]+),(\d\d)\s*", price or "")
    if match:
        lira = match.group(1).replace(".", "")
        kurus = int(match.group(2))
        return f"{lira} lira" + (f" {kurus} kuruş" if kurus else "")
    match = re.fullmatch(r"\s*\$\s*(\d+)\.(\d\d)\s*", price or "")
    if match:
        cents = int(match.group(2))
        return f"{match.group(1)} dolar" + (f" {cents} sent" if cents else "")
    return ""


def _en_price(price: str) -> str:
    match = re.fullmatch(r"\s*\$\s*(\d+)\.(\d\d)\s*", price or "")
    if match:
        return f"{match.group(1)} dollars" + (f" {int(match.group(2))} cents" if int(match.group(2)) else "")
    match = re.fullmatch(r"\s*₺\s*([\d.]+),\d\d\s*", price or "")
    return f"{match.group(1).replace('.', '')} Turkish lira" if match else ""


def offer_kind(info: dict[str, str]) -> str:
    """keep (free to keep, for a time), f2p (free to play, no end) or weekend (play free for a few days)."""
    if info.get("kind") == "free_weekend":
        return "weekend"
    return "f2p" if info.get("timed") == "0" else "keep"


def _tr_day(moment: datetime) -> str:
    local = moment.astimezone(TR_TZ)
    return f"{local.day} {TR_MONTHS[local.month - 1]}"


def _en_day(moment: datetime) -> str:
    utc = moment.astimezone(ZoneInfo("UTC"))
    return f"{EN_MONTHS[utc.month - 1]} {utc.day}"


def _span(start: datetime | None, end: datetime | None, lang: str) -> str:
    """"hafta sonu" / "weekend" for a window of up to four days, else "hafta" / "week"."""
    short = start is not None and end is not None and (end - start).total_seconds() <= 4 * 86400
    if lang == "en":
        return "weekend" if short else "week"
    return "hafta sonu" if short else "hafta"


def narration_text(info: dict[str, str], end: datetime | None, lang: str = "tr",
                   start: datetime | None = None, desc_limit: int = DESCRIPTION_LIMITS[0]) -> str:
    """What the voice says (as written; the Turkish voice gets it through turkish_speakable)."""
    kind = offer_kind(info)
    title = info.get("title", "").strip()
    store = info.get("store", "").strip()
    span = _span(start, end, lang)
    if lang == "en":
        parts = [_pick(EN_OPEN[kind], title, "open").format(title=title, store=store or "PC", span=span)]
        price = _en_price(info.get("price", ""))
        if kind == "weekend":
            if start and end:
                parts.append(f"It's free to play from {_en_day(start)} to {_en_day(end)}, "
                             "but it won't stay in your library.")
            elif end:
                parts.append(f"It's free to play until {_en_day(end)}, but it won't stay in your library.")
        elif price and kind == "keep":
            parts.append(f"It normally costs {price}, today it's zero.")
        desc = _sentences(info.get("desc_en", ""), desc_limit)
        if desc:
            parts.append(desc)
        if kind == "weekend":
            if info.get("discount"):
                parts.append(f"Like it? It's also {info['discount']} percent off right now.")
        elif end is not None:
            parts.append(f"The offer ends on {_en_day(end)}.")
        elif kind == "f2p":
            parts.append("It's free to play, no time limit.")
        parts.append(_pick(EN_CLOSE[kind], title, "close"))
        return " ".join(parts)

    where = TR_STORE.get(store.lower(), f"{store} mağazasında" if store else "")
    parts = [re.sub(r"\s+", " ", _pick(TR_OPEN[kind], title, "open").format(title=title, where=where, span=span))]
    price = _tr_price(info.get("price", ""))
    if kind == "weekend":
        if start and end:
            parts.append(f"{_tr_day(start)} ile {_tr_day(end)} arasında ücretsiz oynayabilirsin, "
                         "ama oyun kütüphanende kalmıyor.")
        elif end:
            parts.append(f"{_tr_day(end)} tarihine kadar ücretsiz oynayabilirsin, ama oyun kütüphanende kalmıyor.")
    elif price and kind == "keep":
        parts.append(f"Normal fiyatı {price}, bugün sıfır lira.")
    desc = _sentences(info.get("desc_tr", ""), desc_limit)
    if desc:
        parts.append(desc)
    if kind == "weekend":
        if info.get("discount"):
            parts.append(f"Beğenirsen oyun şu an yüzde {info['discount']} indirimde.")
    elif end is not None:
        local = end.astimezone(TR_TZ)
        clock = f"{local.hour}" + (f" {local.minute:02d}" if local.minute else "")
        parts.append(f"Son gün {local.day} {TR_MONTHS[local.month - 1]}, saat {clock}.")
    elif kind == "f2p":
        parts.append("Oyun süresiz ücretsiz, istediğin zaman oyna.")
    parts.append(_pick(TR_CLOSE[kind], title, "close"))
    return " ".join(parts)


def spoken_text(info: dict[str, str], end: datetime | None, lang: str = "tr",
                start: datetime | None = None, desc_limit: int = DESCRIPTION_LIMITS[0]) -> str:
    """narration_text as the voice should read it."""
    text = narration_text(info, end, lang, start, desc_limit)
    return turkish_speakable(text, info.get("title", "")) if lang != "en" else text


def voice_path(lang: str) -> str:
    path = os.environ.get("PIPER_VOICE_EN" if lang == "en" else "PIPER_VOICE_TR", "").strip()
    return path if path and os.path.isfile(path) else ""


# a little faster than the voices' own pace for a livelier read; short pauses between sentences
STYLE = {"tr": {"length_scale": 0.95, "noise_scale": 0.72, "noise_w_scale": 0.85, "sentence_silence": 0.18},
         "en": {"length_scale": 0.95, "noise_scale": 0.70, "noise_w_scale": 0.85, "sentence_silence": 0.15}}
_VOICES: dict[str, object] = {}


def synthesize(text: str, lang: str = "tr") -> bytes | None:
    """WAV bytes of the narration, or None when no voice is installed or Piper fails."""
    model = voice_path(lang)
    if not model or not text.strip():
        return None
    try:
        try:
            from piper_tts import PiperVoice, SynthesisConfig  # type: ignore[import-not-found]
        except ImportError:
            from piper import PiperVoice, SynthesisConfig  # type: ignore[import-not-found,no-redef]
        voice = _VOICES.get(model) or PiperVoice.load(model)
        _VOICES[model] = voice
        out = io.BytesIO()
        with wave.open(out, "wb") as wav:
            voice.synthesize_wav(text, wav, syn_config=SynthesisConfig(**STYLE["en" if lang == "en" else "tr"]))
        return out.getvalue()
    except Exception as exc:  # noqa: BLE001 - narration is optional; the Reel still goes out without it
        print(f"Reels seslendirme üretilemedi: {type(exc).__name__}: {exc}", file=sys.stderr)
        return None


def narrate(info: dict[str, str], end: datetime | None, lang: str = "tr",
            start: datetime | None = None) -> bytes | None:
    """The narration's WAV, with as much of the description as fits in MAX_SECONDS; None without a voice."""
    if not voice_path(lang):
        return None
    for limit in DESCRIPTION_LIMITS:
        text = spoken_text(info, end, lang, start, limit)
        audio = synthesize(text, lang)
        if audio is None:
            return None
        if wav_seconds(audio) <= MAX_SECONDS or limit == DESCRIPTION_LIMITS[-1]:
            print(f"Reels seslendirme ({lang}, {wav_seconds(audio):.1f} sn): {text}")
            return audio
    return None


def wav_seconds(data: bytes) -> float:
    with wave.open(io.BytesIO(data), "rb") as wav:
        return wav.getnframes() / float(wav.getframerate())
