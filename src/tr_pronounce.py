"""Turkish voice, English words: respell them so that the Turkish voice says them the English way.

The Turkish Piper voice reads every word with Turkish letter rules, so "Steam'de" came out as
"ste-am-de" and "Survival Ascended" as "sur-vi-val as-cen-ded". Here such words are run through
espeak-ng's English pronunciation (it ships inside piper-tts) and the sounds are written back with
Turkish letters: "Survival" -> "sörvayvıl", "Engine" -> "encin". The Turkish voice then reads the
respelling, which is how a Turkish speaker says the English name.

Which words: store names (fixed list), every word of an English game title (wherever it appears in
the text), a short list of English gaming terms, and any word with letters or letter pairs that do
not occur in Turkish (w, q, x, th, sh, ck, ee, oo, ...). Without piper-tts the text is unchanged
except for the fixed store names and terms.
"""
from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

TURKISH_LETTERS = set("çğıöşüÇĞİÖŞÜ")
ENGLISH_MARKERS = re.compile(r"[wqx]|th|sh|ck|ee|oo|ea|ph|gh|ow|aw|ai|oa|tion", re.IGNORECASE)
WORD_RE = re.compile(r"[A-Za-zÇĞİÖŞÜçğıöşü][A-Za-zÇĞİÖŞÜçğıöşü]*")
ROMAN = {"II": "2", "III": "3", "IV": "4", "V": "5", "VI": "6", "VII": "7", "VIII": "8", "IX": "9", "X": "10"}

# fixed respellings (also used when piper-tts is not installed)
FIXED = {
    "steam": "stim", "epic": "epik", "games": "geyms", "gog": "gog", "game": "geym",
    "unreal": "anriil", "engine": "encin", "online": "onlayn", "offline": "oflayn",
    "multiplayer": "maltipleyır", "singleplayer": "singılpleyır", "co": "ko", "op": "op",
    "roguelike": "rogleyk", "roguelite": "roglayt", "deckbuilder": "dekbildır",
    "sandbox": "sendboks", "survival": "sörvayvıl", "crafting": "kraftıng", "battle": "betıl",
    "royale": "royal", "indie": "indi", "boss": "bos", "dlc": "di el si", "edition": "idişın",
    "deluxe": "dilaks", "remastered": "rimastırd", "definitive": "difinitiv", "free": "fri",
    "play": "pley", "the": "dı", "of": "ov", "and": "end",
}
# English sounds (espeak-ng en-us symbols) -> Turkish letters
IPA_MULTI = [
    ("dʒj", "c"), ("tʃ", "ç"), ("dʒ", "c"), ("eɪ", "ey"), ("aɪ", "ay"), ("aʊ", "av"), ("ɔɪ", "oy"),
    ("oʊ", "o"), ("ɚɹ", "ır"), ("ɜːɹ", "ör"), ("ɑːɹ", "ar"), ("ɔːɹ", "or"), ("ɪɹ", "ir"), ("ɛɹ", "er"),
    ("ʊɹ", "ur"), ("juː", "yu"), ("ŋɡ", "ng"), ("ŋk", "nk"),
]
IPA_SINGLE = {
    "ɑ": "a", "æ": "e", "ɛ": "e", "e": "e", "ɐ": "a", "ʌ": "a", "ə": "ı", "ɚ": "ır", "ɜ": "ö",
    "i": "i", "ɪ": "i", "ᵻ": "i", "u": "u", "ʊ": "u", "ɔ": "o", "ɒ": "o", "o": "o", "a": "a",
    "θ": "t", "ð": "d", "ŋ": "n", "ɹ": "r", "ɾ": "d", "ʃ": "ş", "ʒ": "j", "j": "y", "w": "v",
    "ɡ": "g", "x": "h", "ɫ": "l", "l": "l", "b": "b", "d": "d", "f": "f", "h": "h", "k": "k",
    "m": "m", "n": "n", "p": "p", "r": "r", "s": "s", "t": "t", "v": "v", "z": "z", "c": "k",
    "ç": "h", "ʔ": "", "ː": "", "ˈ": "", "ˌ": "", "ʲ": "", "̩": "", "-": "",
}


def ipa_to_turkish(ipa: str) -> str:
    """espeak-ng English IPA of one word -> the same sounds written with Turkish letters."""
    out = ""
    i = 0
    while i < len(ipa):
        for src, dst in IPA_MULTI:
            if ipa.startswith(src, i):
                out += dst
                i += len(src)
                break
        else:
            out += IPA_SINGLE.get(ipa[i], "")
            i += 1
    out = re.sub(r"(.)\1+", r"\1", out)  # "ll" -> "l"
    return out


@lru_cache(maxsize=1)
def _phonemizer():
    try:
        import piper_tts  # type: ignore[import-not-found]
        from piper_tts.phonemize_espeak import EspeakPhonemizer  # type: ignore[import-not-found]
    except ImportError:
        try:
            import piper as piper_tts  # type: ignore[import-not-found,no-redef]
            from piper.phonemize_espeak import EspeakPhonemizer  # type: ignore[import-not-found,no-redef]
        except ImportError:
            return None
    try:
        return EspeakPhonemizer(Path(piper_tts.__file__).parent / "espeak-ng-data")
    except Exception:  # noqa: BLE001 - respelling is a nicety
        return None


@lru_cache(maxsize=512)
def respell(word: str) -> str:
    """One English word in Turkish letters; the word itself when it cannot be done."""
    low = word.lower()
    if low in FIXED:
        return FIXED[low]
    phonemizer = _phonemizer()
    if phonemizer is None:
        return word
    try:
        # all capitals ("ARK") would be spelled out letter by letter; say it as a word
        sentences = phonemizer.phonemize("en-us", low)
    except Exception:  # noqa: BLE001
        return word
    ipa = "".join("".join(s) for s in sentences).replace(" ", "")
    spelled = ipa_to_turkish(ipa)
    return spelled or word


def is_turkish(word: str) -> bool:
    return any(ch in TURKISH_LETTERS for ch in word)


def looks_english(word: str) -> bool:
    return not is_turkish(word) and (word.lower() in FIXED or bool(ENGLISH_MARKERS.search(word)))


def title_words(title: str) -> set[str]:
    """Words of an English title (a title with Turkish letters is left to the Turkish voice)."""
    words = WORD_RE.findall(title or "")
    if any(is_turkish(w) for w in words):
        return set()
    return {w.lower() for w in words if w.upper() not in ROMAN}


def turkish_speakable(text: str, title: str = "") -> str:
    """The narration with English words respelled for the Turkish voice."""
    english = title_words(title)
    if english:
        # English possessive ("Assassin's") is part of the word, not a Turkish suffix
        text = re.sub(r"(?<=[A-Za-z])['’]s\b", "s", text)
        title = re.sub(r"(?<=[A-Za-z])['’]s\b", "s", title)
        english = title_words(title)

    def fix(match: re.Match[str]) -> str:
        word = match.group(0)
        if word in ROMAN and len(word) > 1:
            return ROMAN[word]
        if word.lower() in english or looks_english(word):
            return respell(word)
        return word

    text = WORD_RE.sub(fix, text)
    # "Stim'de" -> "Stimde": the apostrophe makes the voice pause
    return re.sub(r"(\w)['’](\w)", r"\1\2", text)
