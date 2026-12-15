"""Shared data model and helpers used by the pipeline and every store source."""
from __future__ import annotations

import html
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse

import requests

USER_AGENT = "Mozilla/5.0 (compatible; TurkishFreeGameBlogger/2.0)"
EXCLUDED_RE = re.compile(
    r"\b(dlc|add[- ]on|expansion|soundtrack|skin pack|starter pack|bundle|demo|beta|"
    r"trial|loot|key giveaway|giveaway|raffle|sweepstakes|contest|çekiliş|anahtar)\b",
    re.IGNORECASE,
)
TURKISH_HINTS = (
    " oyun ", " ve ", " için ", " bir ", " ile ", " ücretsiz ", " oyuncu ",
    " dünyasında ", " hikâye ", " hikaye ", " macera ", " hayatta ", " savaş ",
    " keşfet ", " strateji ", " aksiyon ", " bulmaca ", " yarış ", " takım ",
)


@dataclass
class Offer:
    id: str
    title: str
    description: str
    store: str
    url: str
    thumbnail: str
    genres: list[str]
    requirements: str
    offer_type: str
    end_at: datetime | None
    source_note: str
    translation_status: str = ""
    language_support: str = "Mağaza kaynağında doğrulanmadı."
    # True for time-limited offers whose end date the store data does not provide
    # (GOG giveaways). Offers with end_at are always timed.
    is_timed: bool = False
    # Set when the game is claimed somewhere other than its product page (GOG's homepage
    # giveaway banner: the product page keeps showing the normal price).
    claim_url: str = ""
    # English store text for the English half of the post and for Telegram (filled by the pipeline).
    description_en: str = ""
    # Normal store price before the giveaway, as the store formats it (e.g. "₺299,00"); "" if unknown.
    original_price: str = ""
    # "free_weekend": a paid game anyone can PLAY for free for a few days (Steam Free Weekend); it does
    # not stay in the library. The post and every share say so and give the end time.
    kind: str = ""
    starts_at: datetime | None = None
    sale_price: str = ""   # discounted price to keep the game during a free weekend, "" if not on sale
    discount: int = 0
    # Steam game drafted only because a scan found nothing else: "yeni çıkan" or "popüler" ("" otherwise).
    fallback: str = ""

    @property
    def free_weekend(self) -> bool:
        return self.kind == "free_weekend"

    @property
    def timed(self) -> bool:
        return self.end_at is not None or self.is_timed


def get_json(url: str, *, params: dict[str, Any] | None = None) -> Any:
    response = requests.get(url, params=params, timeout=35, headers={"User-Agent": USER_AGENT})
    response.raise_for_status()
    return response.json()


def get_text(url: str, *, params: dict[str, Any] | None = None) -> str:
    response = requests.get(url, params=params, timeout=35, headers={"User-Agent": USER_AGENT})
    response.raise_for_status()
    return response.text


def parse_date(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except ValueError:
        return None


def is_https_url(value: str, allowed_hosts: set[str] | frozenset[str]) -> bool:
    try:
        parsed = urlparse(value)
    except (TypeError, ValueError):
        return False
    host = (parsed.hostname or "").lower().strip(".")
    return (
        parsed.scheme == "https"
        and bool(host)
        and parsed.username is None
        and any(host == domain or host.endswith("." + domain) for domain in allowed_hosts)
    )


def looks_turkish(text: str) -> bool:
    value = f" {text.lower()} "
    return sum(token in value for token in TURKISH_HINTS) >= 2 or sum(ch in text for ch in "çğıöşüÇĞİÖŞÜ") >= 3


def clean_html(value: Any) -> str:
    text = re.sub(r"<br\s*/?>", "\n", str(value or ""), flags=re.I)
    text = re.sub(r"</(?:p|li|div|h[1-6])\s*>", "\n", text, flags=re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def clean_store_description(value: Any) -> str:
    """Use one short store paragraph, never merge multiple copyrighted paragraphs."""
    raw = str(value or "")
    paragraphs = re.findall(r"<p\b[^>]*>(.*?)</p\s*>", raw, flags=re.I | re.S)
    candidate = paragraphs[0] if paragraphs else raw
    return clean_html(candidate)
