from __future__ import annotations

import html
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import requests
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from .common import (  # noqa: F401  (re-exported for backwards compatibility)
    EXCLUDED_RE, USER_AGENT, Offer, clean_html, clean_store_description, get_json,
    get_text, is_https_url, looks_turkish, parse_date,
)
from .sources import SOURCES, store_hosts, supported_stores
from .sources.epic import EPIC_IMAGE_HOSTS, source_epic  # noqa: F401
from .sources.steam import STEAM_IMAGE_HOSTS, SteamResultParser, source_steam, source_steam_fallback  # noqa: F401

ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = ROOT / "config.json"
SEEN_PATH = ROOT / "data" / "seen.json"
# The bot's own post body per Blogger post id. Blogger's editor sometimes publishes a draft with an
# empty body or without the hidden fgd-meta block (2026-12-11: QUTAS67, Charmosaic); the sharing job
# puts this copy back before it shares the post.
ORIGINALS_PATH = ROOT / "data" / "originals.json"
ORIGINALS_KEEP_DAYS = 45
BLOGGER_SCOPE = "https://www.googleapis.com/auth/blogger"
TRANSLATION_URL = "https://api.mymemory.translated.net/get"
TRANSLATION_DAILY_LIMIT = 5000  # anonymous free allowance, tracked in data/seen.json
# With a contact e-mail (secret MYMEMORY_EMAIL, never in the repo) MyMemory allows 50,000 characters a day.
# Without it the quota is counted per IP, and GitHub's shared runners often find it used up already.
TRANSLATION_DAILY_LIMIT_WITH_EMAIL = 50000


def translation_daily_limit() -> int:
    return TRANSLATION_DAILY_LIMIT_WITH_EMAIL if os.environ.get("MYMEMORY_EMAIL", "").strip() else TRANSLATION_DAILY_LIMIT


def translation_params(text: str, langpair: str) -> dict[str, str]:
    params = {"q": text, "langpair": langpair, "mt": "1"}
    email = os.environ.get("MYMEMORY_EMAIL", "").strip()
    if email:
        params["de"] = email
    return params
DEFAULT_SOURCES = ["epic", "steam"]
# After this many verified-bad translations an offer is skipped for good so it cannot block the queue.
MAX_TRANSLATION_FAILURES = 3
TRANSIENT_TRANSLATION_STATUSES = {
    "Ücretsiz çeviri günlük sınırına ulaşıldı",
    "Ücretsiz çeviri servisine erişilemedi",
}


def fetch_offers(config: dict[str, Any], seen: dict[str, Any]) -> tuple[list[Offer], list[str]]:
    """Run every enabled store source. One failing source never stops the others."""
    problems: list[str] = []
    offers: list[Offer] = []
    keys = [str(key) for key in config.get("enabled_sources", DEFAULT_SOURCES)]
    for key in keys:
        if key not in SOURCES:
            problems.append(f"Bilinmeyen kaynak anahtarı (config.json): {key}")
    for source in sorted((SOURCES[key] for key in dict.fromkeys(keys) if key in SOURCES), key=lambda s: s.order):
        try:
            offers.extend(source.fetch(seen, problems, config))
        except Exception as exc:  # noqa: BLE001 - isolate source bugs; details stay out of public logs
            problems.append(f"{source.store} ({source.key}): beklenmeyen hata {type(exc).__name__}")
    unsupported = sorted(set(config.get("requested_stores", [])) - supported_stores())
    if unsupported:
        problems.append("Resmî, doğrulanmış otomatik kaynağı henüz eklenmeyen mağazalar: " + ", ".join(unsupported))
    # Time-limited offers first, soonest end first; offers with an unknown end after dated ones.
    far_future = datetime.max.replace(tzinfo=timezone.utc)
    offers.sort(key=lambda offer: (not offer.timed, offer.end_at or far_future))
    return offers, problems


def fallback_enabled(config: dict[str, Any]) -> bool:
    return bool(config.get("steam_fallback_enabled")) and "steam" in config.get("enabled_sources", DEFAULT_SOURCES)


def fallback_offers(seen: dict[str, Any], problems: list[str], config: dict[str, Any]) -> list[Offer]:
    try:
        return source_steam_fallback(seen, problems, config)
    except Exception as exc:  # noqa: BLE001 - the fallback must never break a scan
        problems.append(f"Steam yedek: beklenmeyen hata {type(exc).__name__}")
        return []


def genre_label(offer: Offer) -> str:
    translations = {"action": "Aksiyon", "adventure": "Macera", "rpg": "Rol Yapma", "role-playing": "Rol Yapma",
                    "strategy": "Strateji", "simulation": "Simülasyon", "indie": "Bağımsız", "casual": "Gündelik",
                    "racing": "Yarış", "sports": "Spor", "massively multiplayer": "MMO", "devasa çok oyunculu": "MMO"}
    priority = {"aksiyon": 0, "action": 0, "nişancı": 1, "shooter": 1, "fps": 1,
                "rol yapma": 2, "rpg": 2, "strateji": 3, "strategy": 3,
                "yarış": 4, "racing": 4, "simülasyon": 5, "simulation": 5,
                "bulmaca": 6, "puzzle": 6, "macera": 7, "adventure": 7,
                "korku": 8, "horror": 8, "hayatta kalma": 9, "survival": 9}
    for value in sorted(offer.genres, key=lambda g: priority.get(g.lower(), 20)):
        if value.lower() in {"oynaması ücretsiz", "free to play"}:
            continue
        return translations.get(value.lower(), value[:40])
    guesses = [(r"\b(fps|shooter|nişancı|first.person)\b", "Nişancı"),
               (r"\b(rpg|rol yapma)\b", "Rol Yapma"), (r"\b(strateji|strategy)\b", "Strateji"),
               (r"\b(yarış|racing)\b", "Yarış"), (r"\b(simülasyon|simulation)\b", "Simülasyon"),
               (r"\b(bulmaca|puzzle)\b", "Bulmaca"), (r"\b(macera|adventure)\b", "Macera"),
               (r"\b(korku|horror)\b", "Korku"), (r"\b(hayatta kalma|survival)\b", "Hayatta Kalma"),
               (r"\b(aksiyon|action)\b", "Aksiyon")]
    text = f"{offer.title} {offer.description}".lower()
    return next((label for pattern, label in guesses if re.search(pattern, text)), "")


def translation_input(text: str, max_bytes: int = 500) -> str:
    """MyMemory accepts one paragraph up to 500 UTF-8 bytes per request."""
    value = re.sub(r"\s+", " ", text).strip()
    encoded = value.encode("utf-8")
    if len(encoded) <= max_bytes:
        return value
    shortened = encoded[:max_bytes].decode("utf-8", errors="ignore")
    cut = shortened.rfind(" ")
    if cut > 0:
        shortened = shortened[:cut]
    sentence_cut = max(shortened.rfind(". "), shortened.rfind("! "), shortened.rfind("? "))
    if sentence_cut > 120:
        shortened = shortened[:sentence_cut + 1]
    return shortened.strip()


def translate_description(text: str, used_today: int) -> tuple[str | None, int, str]:
    """Keep native Turkish; otherwise translate one short public store paragraph."""
    original = translation_input(text)
    if not original:
        return None, 0, "Açıklama boş"
    if looks_turkish(original):
        return original, 0, "Mağazanın Türkçe açıklaması"
    charge = len(original)
    if used_today + charge > translation_daily_limit():
        return None, 0, "Ücretsiz çeviri günlük sınırına ulaşıldı"
    try:
        response = requests.get(
            TRANSLATION_URL,
            params=translation_params(original, "autodetect|tr"),
            timeout=30,
            headers={"User-Agent": USER_AGENT},
        )
        if response.status_code == 429:
            # MyMemory's daily quota is used up (shared runner IP or our own use); retried on a later run.
            return None, 0, "Ücretsiz çeviri günlük sınırına ulaşıldı"
        response.raise_for_status()
        payload = response.json()
        translated = html.unescape(str((payload.get("responseData") or {}).get("translatedText") or "")).strip()
        if int(payload.get("responseStatus", 0)) != 200 or len(translated) < 20 or not looks_turkish(translated):
            return None, charge, "Çeviri Türkçe olarak doğrulanamadı"
        return translated, charge, "MyMemory ile otomatik Türkçe çeviri"
    except (requests.RequestException, ValueError, TypeError):
        return None, charge, "Ücretsiz çeviri servisine erişilemedi"


def looks_english(text: str) -> bool:
    value = f" {text.lower()} "
    hints = (" the ", " and ", " of ", " to ", " a ", " in ", " your ", " with ", " is ", " you ")
    return sum(token in value for token in hints) >= 2 and not looks_turkish(text)


def english_description(text: str, used_today: int) -> tuple[str, int]:
    """English text for the English half of the post and for Telegram.

    Store text that is already English is used as is. Turkish store text (Epic/Steam serve
    tr-TR) is translated with MyMemory. Returns "" when no trustworthy English text is available:
    the post then shows the English facts without a description, never Turkish text as English.
    """
    original = translation_input(text)
    if not original:
        return "", 0
    if not looks_turkish(original):
        return original, 0
    charge = len(original)
    if used_today + charge > translation_daily_limit():
        return "", 0
    try:
        response = requests.get(
            TRANSLATION_URL,
            params=translation_params(original, "tr|en"),
            timeout=30,
            headers={"User-Agent": USER_AGENT},
        )
        response.raise_for_status()
        payload = response.json()
        translated = html.unescape(str((payload.get("responseData") or {}).get("translatedText") or "")).strip()
        if int(payload.get("responseStatus", 0)) != 200 or len(translated) < 20 or not looks_english(translated):
            return "", charge
        return translated, charge
    except (requests.RequestException, ValueError, TypeError):
        return "", charge


def english_end_text(offer: Offer) -> str:
    if offer.end_at:
        return "Free until " + offer.end_at.astimezone(timezone.utc).strftime("%d %b %Y, %H:%M UTC")
    if offer.is_timed:
        return "Limited time: the store does not publish the end date, so claim it soon."
    return "Free to play: no end date."


def meta_block(offer: Offer) -> str:
    """Hidden data the Telegram sharer reads back from the published post (src/telegram_share.py)."""
    attrs = {
        "data-title": offer.title,
        "data-store": offer.store,
        "data-price": offer.original_price,
        "data-end": offer.end_at.astimezone(timezone.utc).isoformat() if offer.end_at else "",
        "data-timed": "1" if offer.timed else "0",
        "data-image": offer.thumbnail,
        "data-desc-en": offer.description_en[:600],
    }
    if offer.free_weekend:
        attrs.update({
            "data-kind": "free_weekend",
            "data-start": offer.starts_at.astimezone(timezone.utc).isoformat() if offer.starts_at else "",
            "data-sale-price": offer.sale_price,
            "data-discount": str(offer.discount or ""),
        })
    rendered = " ".join(f'{key}="{html.escape(value, quote=True)}"' for key, value in attrs.items())
    return f'<div class="fgd-meta" hidden style="display:none" {rendered}></div>'


def build_english_free_weekend(offer: Offer) -> list[str]:
    url, store, title = (html.escape(offer.url, quote=True), html.escape(offer.store), html.escape(offer.title))
    until = offer.end_at.astimezone(timezone.utc).strftime("%d %b %Y, %H:%M UTC") if offer.end_at else ""
    parts = [
        '<div id="en" lang="en">',
        f"<p><strong>Free weekend:</strong> {title} is free to <strong>play</strong> on {store} until {until}.</p>",
        "<p><strong>⚠️ Temporary, not a giveaway:</strong> you can play the full game for free until then, "
        "but it does <strong>not</strong> stay in your library afterwards.</p>",
    ]
    facts = [f"<strong>Store:</strong> {store}", "<strong>Platform:</strong> PC"]
    if offer.sale_price and offer.discount:
        facts.append(f"<strong>Want to keep it?</strong> On sale: <s>{html.escape(offer.original_price)}</s> → "
                     f"{html.escape(offer.sale_price)} (-{offer.discount}%)")
    elif offer.original_price:
        facts.append(f"<strong>Price to keep it:</strong> {html.escape(offer.original_price)}")
    parts.append(f"<p>{' · '.join(facts)}</p>")
    if offer.description_en:
        parts.extend(["<h2>About the game</h2>", f"<p>{html.escape(offer.description_en)}</p>"])
    parts.extend([
        "<h2>How to play for free</h2>",
        f'<ol><li><a href="{url}" rel="nofollow noopener" target="_blank">Open the official {store} page for {title}</a> and sign in.</li>'
        "<li>Click <strong>Play Game</strong> and install it.</li>"
        f"<li>Play until {until}. After that the game is locked again; your progress usually carries over if you buy it.</li></ol>",
        "</div>",
    ])
    return parts


def build_english(offer: Offer) -> list[str]:
    if offer.free_weekend:
        return build_english_free_weekend(offer)
    url, store, title = (html.escape(offer.url, quote=True), html.escape(offer.store), html.escape(offer.title))
    kind = "a limited-time giveaway" if offer.timed else "free to play"
    parts = [
        '<div id="en" lang="en">',
        f"<p><strong>Free game:</strong> {title} is {kind} on {store}.</p>",
    ]
    facts = [f"<strong>Store:</strong> {store}", "<strong>Platform:</strong> PC"]
    if offer.original_price:
        facts.append(f"<strong>Normal price:</strong> <s>{html.escape(offer.original_price)}</s> → FREE")
    parts.append(f"<p>{' · '.join(facts)}</p>")
    if offer.description_en:
        parts.extend(["<h2>About the game</h2>", f"<p>{html.escape(offer.description_en)}</p>"])
    parts.extend([
        "<h2>Availability</h2>",
        f"<p>{html.escape(english_end_text(offer))} Terms can differ by country and account; "
        + ("check the giveaway banner on the official homepage.</p>" if offer.claim_url
           else "check the price on the official store page.</p>"),
        "<h2>How to claim</h2>",
    ])
    if offer.claim_url:
        claim = html.escape(offer.claim_url, quote=True)
        parts.append(
            f'<ol><li><a href="{claim}" rel="nofollow noopener" target="_blank">Open the official {store} homepage</a> and sign in.</li>'
            f"<li>Find the {title} giveaway banner on the homepage and click its button to claim the game for free.</li>"
            f'<li>The game is added to your library. The <a href="{url}" rel="nofollow noopener" target="_blank">product page</a> may still show the normal price: do not buy it there.</li></ol>')
    else:
        parts.append(
            f'<ol><li><a href="{url}" rel="nofollow noopener" target="_blank">Open the official {store} page for {title}</a>.</li>'
            "<li>Sign in and check that the price shows as free.</li>"
            "<li>Add the game to your account before the offer ends.</li></ol>")
    parts.append("</div>")
    return parts


def build_turkish_free_weekend(offer: Offer, end_text: str, facts: list[str]) -> list[str]:
    title, store = html.escape(offer.title), html.escape(offer.store)
    link = f'<a href="{html.escape(offer.url, quote=True)}" rel="nofollow noopener" target="_blank">'
    parts = [
        '<div id="tr" lang="tr">',
        f"<p><strong>Ücretsiz hafta sonu:</strong> {title}, {store} mağazasında {html.escape(end_text)} "
        "tarihine kadar ücretsiz <strong>oynanabiliyor</strong>.</p>",
        "<p><strong>⚠️ Geçici, hediye değil:</strong> bu süre boyunca oyunun tamamını ücretsiz oynayabilirsiniz, "
        "ama süre bitince oyun kütüphanenizde <strong>kalmaz</strong>.</p>",
        f"<p>{' · '.join(facts)}</p>",
        "<h2>Oyun hakkında</h2>",
        f"<p>{html.escape(offer.description)}</p>",
    ]
    if offer.sale_price and offer.discount:
        parts.append(f"<p><strong>Kalıcı almak isterseniz:</strong> şu an indirimde, <s>{html.escape(offer.original_price)}</s> → "
                     f"{html.escape(offer.sale_price)} (%{offer.discount} indirim).</p>")
    elif offer.original_price:
        parts.append(f"<p><strong>Kalıcı almak isterseniz fiyatı:</strong> {html.escape(offer.original_price)}</p>")
    parts.extend([
        "<h2>Ücretsiz oynama süresi</h2>",
        f"<p>Ücretsiz oynama {html.escape(end_text)} tarihinde biter. Koşullar ülkeye ve hesaba göre değişebilir; "
        "resmî mağaza sayfasında kontrol edin.</p>",
        "<h2>Nasıl oynanır?</h2>",
        f"<ol><li>{link}{title} için resmî {store} mağaza sayfasını açın</a> ve oturum açın.</li>"
        "<li><strong>Oyunu Oyna</strong> (Play Game) düğmesine tıklayıp oyunu kurun.</li>"
        f"<li>{html.escape(end_text)} tarihine kadar oynayın. Sonra oyun yeniden kilitlenir; satın alırsanız "
        "ilerlemeniz genelde korunur.</li></ol>",
    ])
    return parts


def build_content(offer: Offer, timezone_name: str) -> tuple[str, list[str], str]:
    tz = ZoneInfo(timezone_name)
    if offer.end_at:
        end_text = offer.end_at.astimezone(tz).strftime("%d.%m.%Y %H:%M (Türkiye saati)")
    elif offer.is_timed:
        end_text = "Bitiş tarihi mağaza verisinde yer almıyor; bu süreli bir kampanyadır, ürün sayfasında kontrol edin."
    else:
        end_text = "Bitiş tarihi yok; mağaza oyunu süresiz ücretsiz listeliyor."
    genre = genre_label(offer)
    labels = [offer.store]
    if genre:
        labels.append(genre)
    if offer.free_weekend:
        labels.extend(["Ücretsiz Hafta Sonu", "Geçici Ücretsiz"])
    else:
        labels.extend(["Ücretsiz Oyun", "Süreli Kampanya" if offer.timed else "Süresiz Ücretsiz"])
    offer_type = offer.offer_type[:1].lower() + offer.offer_type[1:]
    access_summary = f"{offer.title}, {offer.store} mağazasında {offer_type} olarak listeleniyor."
    if offer.end_at:
        access_summary += f" Teklifin bitişi: {end_text}."
    facts = [f"<strong>Mağaza:</strong> {html.escape(offer.store)}"]
    if genre:
        facts.append(f"<strong>Tür:</strong> {html.escape(genre)}")
    facts.append(f"<strong>Türkçe dil desteği:</strong> {html.escape(offer.language_support)}")
    parts = [
        '<p class="fgd-lang"><a href="#en">🇬🇧 English</a> · <a href="#tr">🇹🇷 Türkçe</a></p>',
    ]
    if offer.thumbnail:
        parts.append(f'<p><img src="{html.escape(offer.thumbnail, quote=True)}" alt="{html.escape(offer.title, quote=True)}" loading="lazy"></p>')
    parts.extend(build_english(offer))
    if offer.free_weekend:
        parts.extend(["<hr>"] + build_turkish_free_weekend(offer, end_text, facts))
    else:
        parts.extend([
            "<hr>",
            '<div id="tr" lang="tr">',
            f"<p><strong>Ücretsiz oyun fırsatı:</strong> {html.escape(access_summary)}</p>",
            f"<p>{' · '.join(facts)}</p>",
            "<h2>Oyun hakkında</h2>",
            f"<p>{html.escape(offer.description)}</p>",
        ])
        if offer.original_price:
            parts.append(f"<p><strong>Normal fiyat:</strong> <s>{html.escape(offer.original_price)}</s> → ÜCRETSİZ</p>")
        product_link = f'<a href="{html.escape(offer.url, quote=True)}" rel="nofollow noopener" target="_blank">'
        if offer.claim_url:
            # Homepage giveaway: the product page keeps the normal price, so never tell readers to look for "free" there.
            claim_link = f'<a href="{html.escape(offer.claim_url, quote=True)}" rel="nofollow noopener" target="_blank">'
            verify = "Kampanya koşulları ülkeye ve hesaba göre değişebilir; hediye bandını resmî ana sayfada kontrol edin."
            steps = (f"<ol><li>{claim_link}Resmî {html.escape(offer.store)} ana sayfasını açın</a> ve hesabınızla oturum açın.</li>"
                     f"<li>Ana sayfadaki {html.escape(offer.title)} hediye bandını bulun ve oyunu ücretsiz almak için banttaki düğmeye tıklayın.</li>"
                     f"<li>Oyun kütüphanenize eklenir. Ürün sayfası normal fiyatı göstermeye devam edebilir; oyunu oradan satın almayın. "
                     f"Oyun hakkında ayrıntılar için {product_link}ürün sayfasına</a> bakabilirsiniz.</li></ol>")
        else:
            verify = "Kampanya koşulları ülkeye ve hesaba göre değişebilir; ücretsiz fiyatı resmî mağaza sayfasında doğrulayın."
            steps = (f"<ol><li>{product_link}{html.escape(offer.title)} için resmî {html.escape(offer.store)} mağaza sayfasını açın</a>.</li>"
                     "<li>Oturum açtıktan sonra fiyatın ücretsiz olduğunu ve varsa kampanya bitiş saatini kontrol edin.</li>"
                     "<li>Mağaza ekranındaki koşulları inceleyip oyunu hesabınıza ekleyin.</li></ol>")
        parts.extend([
            "<h2>Ücretsiz erişim ve son tarih</h2>",
            f"<p>{html.escape(end_text)} {verify}</p>",
            "<h2>Nasıl alınır?</h2>",
            steps,
        ])
    if offer.requirements:
        parts.extend(["<h2>Sistem gereksinimleri</h2>", f"<p>{html.escape(offer.requirements[:2500])}</p>"])
    source_label = "Kaynak" if offer.claim_url else "Kaynak ve güncel fiyat"
    parts.append(f'<p>{source_label}: <a href="{html.escape(offer.url, quote=True)}" rel="nofollow noopener">resmî {html.escape(offer.store)} mağaza sayfası</a>. {html.escape(offer.source_note)}.</p>')
    parts.append("</div>")
    parts.append(meta_block(offer))
    return "\n".join(parts), labels, "Taslak; kontrol ve onay bekliyor."


def search_description(offer: Offer, timezone_name: str = "Europe/Istanbul") -> str:
    """Create a concise offer-specific snippet to copy into Blogger's Search Description field."""
    description = re.sub(r"\s+", " ", offer.description).strip()
    description = re.split(r"(?<=[.!?])\s+", description, maxsplit=1)[0]
    if offer.free_weekend and offer.end_at:
        end_text = offer.end_at.astimezone(ZoneInfo(timezone_name)).strftime("%d.%m.%Y")
        raw = f"{offer.title}: {offer.store} ücretsiz hafta sonu, {end_text} tarihine kadar ücretsiz oyna (geçici). {description}"
    elif offer.end_at:
        end_text = offer.end_at.astimezone(ZoneInfo(timezone_name)).strftime("%d.%m.%Y")
        raw = f"{offer.title}: {offer.store} üzerinde ücretsiz oyun kampanyası {end_text} tarihine kadar. {description}"
    elif offer.is_timed:
        raw = f"{offer.title}: {offer.store} üzerinde süreli ücretsiz oyun kampanyası. {description}"
    else:
        raw = f"{offer.title}: {offer.store} üzerinde süresiz ücretsiz oyun. {description}"
    value = re.sub(r"\s+", " ", raw).strip()
    return value[:150].rstrip()


def blogger_service() -> Any:
    creds = Credentials(
        token=None,
        refresh_token=os.environ["GOOGLE_REFRESH_TOKEN"],
        token_uri="https://oauth2.googleapis.com/token",
        client_id=os.environ["GOOGLE_CLIENT_ID"],
        client_secret=os.environ.get("GOOGLE_CLIENT_SECRET") or None,
        scopes=[BLOGGER_SCOPE],
    )
    creds.refresh(Request())
    return build("blogger", "v3", credentials=creds, cache_discovery=False)


def remember_original(post_id: str, title: str, content: str, now: datetime) -> None:
    """Store the body the bot wrote, so a post damaged in Blogger can be restored (oldest pruned)."""
    if not post_id:
        return
    try:
        originals = json.loads(ORIGINALS_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        originals = {}
    if not isinstance(originals, dict):
        originals = {}
    cutoff = (now - timedelta(days=ORIGINALS_KEEP_DAYS)).isoformat()
    originals = {k: v for k, v in originals.items() if isinstance(v, dict) and str(v.get("created_at", "")) >= cutoff}
    originals[post_id] = {"title": title, "created_at": now.isoformat(), "content": content}
    ORIGINALS_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = ORIGINALS_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(originals, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    os.replace(tmp, ORIGINALS_PATH)


def insert_draft(service: Any, blog_id: str, offer: Offer, content: str, labels: list[str],
                 now: datetime | None = None) -> dict[str, Any]:
    title = f"{offer.title} Free on {offer.store} | Ücretsiz {offer.store} Fırsatı"
    if offer.free_weekend:
        title = f"{offer.title} Free Weekend on {offer.store} | Ücretsiz Hafta Sonu (Geçici)"
    payload = {
        "kind": "blogger#post", "title": title, "content": content, "labels": labels,
    }
    result = service.posts().insert(blogId=blog_id, body=payload, isDraft=True).execute(num_retries=5)
    remember_original(str(result.get("id") or ""), offer.title, content, now or datetime.now(timezone.utc))
    return result


def create_draft(service: Any, blog_id: str, offer: Offer, content: str, labels: list[str],
                 now: datetime | None = None) -> str:
    result = insert_draft(service, blog_id, offer, content, labels, now)
    return str(result.get("url") or result.get("id") or "Taslak oluşturuldu")


def save_state(state: dict[str, Any]) -> None:
    """Write data/seen.json atomically so a crash cannot leave a half-written file."""
    SEEN_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = SEEN_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, SEEN_PATH)


def write_summary(lines: list[str]) -> None:
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as summary:
            summary.write("\n".join(lines) + "\n")


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    dry_run = "--dry-run" in args or os.environ.get("DRY_RUN") == "1"
    config = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    if config.get("draft_only") is not True:
        print("Güvenlik nedeniyle bu uygulama yalnızca Blogger taslağı oluşturabilir.", file=sys.stderr)
        return 2
    if not dry_run:
        # "publishing_enabled" only switches draft creation on; posts are always created as drafts.
        if not config.get("publishing_enabled", False):
            print("Taslak üretimi kapalı. Önce test çalıştırmasını doğrulayıp config ayarını açın.")
            return 0
        blog_id = os.environ.get("BLOGGER_BLOG_ID", "").strip()
        if not blog_id:
            print("BLOGGER_BLOG_ID secret eksik.", file=sys.stderr)
            return 2
    else:
        blog_id = ""
    from .panel_publish import published_from_panel  # here: panel_publish itself imports this module
    state = json.loads(SEEN_PATH.read_text(encoding="utf-8")) if SEEN_PATH.exists() else {"seen": {}}
    seen: dict[str, Any] = state.get("seen", {})
    offers, problems = fetch_offers(config, seen)
    now = datetime.now(timezone.utc)
    cutoff = now + timedelta(hours=int(config.get("campaign_safety_hours", 2)))
    safe: list[Offer] = []
    for offer in offers:
        if offer.end_at and offer.end_at <= cutoff:
            print(f"Atlandı; kampanya bitiyor/bitmiş: {offer.title}")
            continue
        if published_from_panel(offer, now):
            print(f"Atlandı; panelden zaten yayımlandı: {offer.title}")
            if not dry_run:
                seen[offer.id] = {"title": offer.title, "created_at": now.isoformat(), "url": offer.url, "skipped": "panel"}
            continue
        # Never draft an offer without a first-party product URL and store-hosted image.
        url_hosts, image_hosts = store_hosts(offer.store)
        if not is_https_url(offer.url, url_hosts):
            print(f"Atlandı; mağaza bağlantısı doğrulanmadı: {offer.title}")
            continue
        if offer.thumbnail and not is_https_url(offer.thumbnail, image_hosts):
            offer.thumbnail = ""
        safe.append(offer)
    # Only Steam is capped: its F2P feed brings many games a day. Epic/GOG giveaways are few and time-limited.
    steam_max = int(config.get("steam_max_drafts_per_run", 5))
    tz_name = config.get("timezone", "Europe/Istanbul")

    if dry_run:
        print(f"KURU ÇALIŞTIRMA: Blogger'a yazılmaz, çeviri yapılmaz, seen.json değişmez. Bulunan uygun teklif: {len(safe)}")
        lines = ["", "## Ücretsiz oyun kontrolü (kuru çalıştırma)", f"- Bulunan uygun teklif sayısı: {len(safe)}"]
        for offer in safe:
            end = offer.end_at.astimezone(ZoneInfo(tz_name)).strftime("%d.%m.%Y %H:%M") if offer.end_at else "bitiş bilgisi yok"
            print(f"  [{offer.store}] {offer.title} · {offer.offer_type} · {end} · {offer.url}")
            lines.append(f"  - [{offer.store}] {offer.title} · {offer.offer_type} · {end}")
        if fallback_enabled(config):
            # Shown on every dry run (not only on empty ones) so the choice can be checked with real data.
            picks = fallback_offers(seen, problems, config)
            pick = (f"[Steam] {picks[0].title} ({picks[0].fallback}) · {picks[0].url}" if picks
                    else "uygun aday yok")
            print(f"Boş taramada seçilecek yedek oyun: {pick}" + ("" if not safe else " (bu taramada gerekmez)"))
            lines.append(f"- Boş taramada seçilecek yedek oyun: {pick}" + ("" if not safe else " (bu taramada gerekmez)"))
        for problem in problems:
            print(f"Kaynak notu: {problem}")
        if problems:
            lines.append("- Kaynak notları: " + "; ".join(problems))
        for key in dict.fromkeys(str(k) for k in config.get("enabled_sources", DEFAULT_SOURCES)):
            source = SOURCES.get(key)
            if source and source.diagnose:
                try:
                    info = source.diagnose()
                except Exception as exc:  # noqa: BLE001 - diagnostics must never fail the dry run
                    info = [f"{source.store} tanılama: beklenmeyen hata {type(exc).__name__}"]
                for line in info:
                    print(line)
                    lines.append(f"- {line}")
        write_summary(lines)
        return 0

    usage = state.get("translation_usage", {})
    usage_day = now.date().isoformat()
    used_today = int(usage.get(usage_day, 0))
    failures: dict[str, int] = state.setdefault("translation_failures", {})
    translated_safe: list[Offer] = []

    def translated(offer: Offer) -> bool:
        nonlocal used_today
        source_text = offer.description
        text, charged, status = translate_description(source_text, used_today)
        used_today += charged
        if not text:
            print(f"Atlandı ({offer.title}): {status}")
            if status not in TRANSIENT_TRANSLATION_STATUSES:
                failures[offer.id] = failures.get(offer.id, 0) + 1
                if failures[offer.id] >= MAX_TRANSLATION_FAILURES:
                    seen[offer.id] = {"title": offer.title, "created_at": now.isoformat(), "url": offer.url,
                                      "skipped": status}
                    failures.pop(offer.id, None)
                    print(f"Kalıcı olarak atlandı ({offer.title}): {MAX_TRANSLATION_FAILURES} başarısız çeviri")
            return False
        failures.pop(offer.id, None)
        offer.description_en, charged = english_description(source_text, used_today)
        used_today += charged
        offer.description = text
        offer.translation_status = status
        return True

    steam_taken = 0
    for offer in safe:
        # Limit is applied after translation: an untranslatable offer must not occupy the slot of a good one.
        # the per-run cap is for the flood of new free-to-play games, not for limited-time giveaways
        steam_f2p = offer.store == "Steam" and not offer.timed
        if steam_f2p and steam_taken >= steam_max:
            continue  # left unseen: drafted on a later run
        if translated(offer):
            translated_safe.append(offer)
            steam_taken += steam_f2p
    # Recep (2026-12-15): a scan that finds no new game at all still drafts one Steam game. Not when games
    # were found but could not be translated: those come on the next scan.
    if not safe and fallback_enabled(config):
        for offer in fallback_offers(seen, problems, config):
            if translated(offer):
                print(f"Boş tarama yedeği ({offer.fallback}): {offer.title}")
                translated_safe.append(offer)
    safe = translated_safe
    state["translation_usage"] = {usage_day: used_today}
    print(f"Resmî kaynaklardan Türkçe taslağa uygun yeni teklifler: {len(safe)}")
    for problem in problems:
        print(f"Kaynak notu: {problem}")
    created_titles: list[str] = []
    if safe:
        service = blogger_service()
        for offer in safe:
            content, labels, _ = build_content(offer, tz_name)
            try:
                link = create_draft(service, blog_id, offer, content, labels)
                seen[offer.id] = {"title": offer.title, "created_at": now.isoformat(), "url": offer.url}
                created_titles.append(offer.title)
                state["seen"] = seen
                save_state(state)  # persist right away: a later crash must not cause a duplicate draft
                print(f"Taslak oluşturuldu: {offer.title} — {link}")
            except HttpError as exc:
                print(f"Blogger hatası ({offer.title}): HTTP {exc.resp.status}")
    state["seen"] = seen
    save_state(state)
    lines = ["", "## Ücretsiz oyun kontrolü"]
    if created_titles:
        for offer in safe:
            if offer.title in created_titles:
                lines.append(f"- Taslak: {offer.title}")
                lines.append(f"  - Blogger arama açıklaması önerisi: {search_description(offer, tz_name)}")
                if offer.translation_status == "MyMemory ile otomatik Türkçe çeviri":
                    lines.append("  - Editör kontrolü: Açıklama otomatik çevrildi; yayımlamadan önce doğrulayın. Bu not yazı metnine eklenmez.")
                if offer.is_timed and not offer.end_at:
                    lines.append("  - Editör kontrolü: Bu mağaza kampanya bitiş tarihini vermiyor; yayımlamadan önce mağaza sayfasında teklifin hâlâ geçerli olduğunu doğrulayın.")
    else:
        lines.append("- Yeni uygun oyun yok; taslak oluşturulmadı.")
    lines.append("")
    lines.append("- Etkin kaynaklar: " + ", ".join(k for k in config.get("enabled_sources", DEFAULT_SOURCES) if k in SOURCES))
    if problems:
        lines.append("- Kaynak notları: " + "; ".join(problems))
    write_summary(lines)
    print(f"Oluşturulan taslak: {len(created_titles)} (otomatik yayın yok)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
