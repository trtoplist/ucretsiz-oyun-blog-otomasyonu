"""Spoken narration for the Reels: the game's name, store, price, short description and last day.

Speech is made on the runner by Piper (offline neural text-to-speech, piper-tts on PyPI) with openly
licensed voices, so there is no paid service and no copyright question:
- Turkish: tr_TR-fettah-medium (dataset NabuCasa voice-datasets, CC0)
- English: en_US-hfc_male-medium (dataset Hi-Fi Captain, CC BY 4.0)

The workflow downloads the voice files once (cached) and points PIPER_VOICE_TR / PIPER_VOICE_EN at
the .onnx files. Without them, or if Piper fails, the Reel keeps its short music-free sound.
"""
from __future__ import annotations

import io
import os
import re
import sys
import wave
from datetime import datetime
from zoneinfo import ZoneInfo

TR_TZ = ZoneInfo("Europe/Istanbul")
TR_MONTHS = ["Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran", "Temmuz", "Ağustos", "Eylül",
             "Ekim", "Kasım", "Aralık"]
EN_MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September",
             "October", "November", "December"]
TR_STORE = {"steam": "Steam'de", "epic games": "Epic Games'te", "gog": "GOG'da"}
MAX_DESCRIPTION = 320  # characters of store text read aloud; the whole narration stays near 30 seconds


def _sentences(text: str, limit: int) -> str:
    """Whole sentences of the description, up to about limit characters."""
    text = re.sub(r"\s+", " ", text or "").strip()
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


def narration_text(info: dict[str, str], end: datetime | None, lang: str = "tr",
                   start: datetime | None = None) -> str:
    """What the voice says. info["kind"] == "free_weekend" is a play-for-free week (not to keep)."""
    if info.get("kind") == "free_weekend":
        return _weekend_text(info, start, end, lang)
    title = info.get("title", "").strip()
    store = info.get("store", "").strip()
    free_to_play = info.get("timed") == "0"
    if lang == "en":
        parts = [f"Free game alert! {title} is free right now on {store}." if store
                 else f"Free game alert! {title} is free right now."]
        price = _en_price(info.get("price", ""))
        if price and not free_to_play:
            parts.append(f"It normally costs {price}.")
        desc = _sentences(info.get("desc_en", ""), MAX_DESCRIPTION)
        if desc:
            parts.append(desc)
        if end is not None:
            utc = end.astimezone(ZoneInfo("UTC"))
            parts.append(f"The offer ends on {EN_MONTHS[utc.month - 1]} {utc.day}. Claim it once and keep it forever.")
        elif free_to_play:
            parts.append("It is free to play, no time limit.")
        parts.append("Don't miss it! The link is in the first comment. Follow Free Game Alarm for more free games!")
        return " ".join(parts)
    where = TR_STORE.get(store.lower(), f"{store} mağazasında" if store else "")
    parts = [f"Bedava oyun alarmı! {title}, şu an {where} tamamen ücretsiz.".replace("  ", " ")]
    price = _tr_price(info.get("price", ""))
    if price and not free_to_play:
        parts.append(f"Normal fiyatı {price}, bugün sıfır lira.")
    desc = _sentences(info.get("desc_tr", ""), MAX_DESCRIPTION)
    if desc:
        parts.append(desc)
    if end is not None:
        local = end.astimezone(TR_TZ)
        clock = f"{local.hour}" + (f" {local.minute:02d}" if local.minute else "")
        parts.append(f"Son gün {local.day} {TR_MONTHS[local.month - 1]}, saat {clock}. "
                     "Bir kez al, sonsuza kadar senin olsun.")
    elif free_to_play:
        parts.append("Oyun süresiz ücretsiz, istediğin zaman oyna.")
    parts.append("Sakın kaçırmayın! Link ilk yorumda. Bedava oyunlar için sayfamızı takip edin!")
    return " ".join(parts)


def _tr_day(moment: datetime) -> str:
    local = moment.astimezone(TR_TZ)
    return f"{local.day} {TR_MONTHS[local.month - 1]}"


def _en_day(moment: datetime) -> str:
    utc = moment.astimezone(ZoneInfo("UTC"))
    return f"{EN_MONTHS[utc.month - 1]} {utc.day}"


def _weekend_text(info: dict[str, str], start: datetime | None, end: datetime | None, lang: str) -> str:
    title, store = info.get("title", "").strip(), info.get("store", "").strip()
    discount = info.get("discount", "").strip()
    if lang == "en":
        when = f"from {_en_day(start)} to {_en_day(end)}" if start and end else (f"until {_en_day(end)}" if end else "")
        parts = [f"Free game alert! You can play {title} for free on {store} this week, {when}.".replace(" ,", ",")]
        desc = _sentences(info.get("desc_en", ""), MAX_DESCRIPTION)
        if desc:
            parts.append(desc)
        if discount:
            parts.append(f"If you like it, the game is also {discount} percent off right now.")
        parts.append("Don't miss it! The link is in the first comment. Follow Free Game Alarm for more free games!")
        return " ".join(parts)
    where = TR_STORE.get(store.lower(), store)
    when = (f"{_tr_day(start)} ile {_tr_day(end)} arasında" if start and end
            else (f"{_tr_day(end)} tarihine kadar" if end else ""))
    parts = [f"Bedava oyun alarmı! {title} bu hafta {where} {when} ücretsiz oynanabiliyor!".replace("  ", " ")]
    desc = _sentences(info.get("desc_tr", ""), MAX_DESCRIPTION)
    if desc:
        parts.append(desc)
    if discount:
        parts.append(f"Beğenirseniz oyun şu an yüzde {discount} indirimde.")
    parts.append("Sakın kaçırmayın! Link ilk yorumda. Bedava oyunlar için sayfamızı takip edin!")
    return " ".join(parts)


def voice_path(lang: str) -> str:
    path = os.environ.get("PIPER_VOICE_EN" if lang == "en" else "PIPER_VOICE_TR", "").strip()
    return path if path and os.path.isfile(path) else ""


def synthesize(text: str, lang: str = "tr") -> bytes | None:
    """WAV bytes of the narration, or None when no voice is installed or Piper fails."""
    model = voice_path(lang)
    if not model or not text.strip():
        return None
    try:
        from piper import PiperVoice  # type: ignore[import-not-found]
        voice = PiperVoice.load(model)
        out = io.BytesIO()
        with wave.open(out, "wb") as wav:
            voice.synthesize_wav(text, wav)
        return out.getvalue()
    except Exception as exc:  # noqa: BLE001 - narration is optional; the Reel still goes out without it
        print(f"Reels seslendirme üretilemedi: {type(exc).__name__}: {exc}", file=sys.stderr)
        return None


def wav_seconds(data: bytes) -> float:
    with wave.open(io.BytesIO(data), "rb") as wav:
        return wav.getnframes() / float(wav.getframerate())
