"""Steam: permanently free-to-play games from the official Turkey store catalog."""
from __future__ import annotations

import re
import time
from datetime import date, datetime, timedelta, timezone
from html.parser import HTMLParser
from typing import Any
from zoneinfo import ZoneInfo

import requests

from .. import common
from ..common import Offer, clean_html, clean_store_description, is_https_url
from .registry import Source, register

STEAM_SEARCH_URL = "https://store.steampowered.com/search/"
STEAM_DETAILS_URL = "https://store.steampowered.com/api/appdetails"
STEAM_URL_HOSTS = frozenset({"store.steampowered.com"})
STEAM_IMAGE_HOSTS = frozenset({"shared.akamai.steamstatic.com", "cdn.akamai.steamstatic.com", "steamcdn-a.akamaihd.net"})


class SteamResultParser(HTMLParser):
    """Extract app IDs from Steam's official search result rows."""

    def __init__(self) -> None:
        super().__init__()
        self.ids: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag != "a":
            return
        values = dict(attrs)
        if "search_result_row" not in (values.get("class") or ""):
            return
        raw = values.get("data-ds-appid") or ""
        for app_id in raw.split(","):
            # isascii(): str.isdigit() also accepts non-ASCII digits such as "²".
            if app_id.isascii() and app_id.isdigit() and app_id not in self.ids:
                self.ids.append(app_id)


class SteamThrottled(ValueError):
    """appdetails answered with an empty body ("null"): Steam's rate limit, not a missing game."""


def steam_app_details(app_id: str) -> dict[str, Any] | None:
    payload = common.get_json(STEAM_DETAILS_URL, params={"appids": app_id, "cc": "tr", "l": "turkish"})
    if payload is None:
        raise SteamThrottled(app_id)
    result = (payload or {}).get(app_id) or {}
    if not result.get("success") or not isinstance(result.get("data"), dict):
        return None
    return result["data"]


def steam_release_day(value: Any) -> date | None:
    """Steam localizes release dates; accept English and Turkish month names."""
    text = str(value or "").strip().replace(",", "")
    for fmt in ("%d %b %Y", "%b %d %Y", "%d %B %Y", "%B %d %Y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            pass
    months = {
        "oca": "Jan", "şub": "Feb", "sub": "Feb", "mar": "Mar", "nis": "Apr", "may": "May",
        "haz": "Jun", "tem": "Jul", "ağu": "Aug", "agu": "Aug", "eyl": "Sep", "eki": "Oct",
        "kas": "Nov", "ara": "Dec",
    }
    parts = text.split()
    if len(parts) == 3:
        month = months.get(parts[1].lower().rstrip("."))
        if month:
            try:
                return datetime.strptime(f"{parts[0]} {month} {parts[2]}", "%d %b %Y").date()
            except ValueError:
                return None
    return None


def steam_language_support(data: dict[str, Any]) -> str:
    supported_languages = clean_html(data.get("supported_languages") or "")
    if re.search(r"\bTurkish\b", supported_languages, re.IGNORECASE):
        return "Steam mağaza verisinde Türkçe dil desteği listeleniyor. Ayrıntıları ürün sayfasında kontrol edin."
    return "Steam mağaza verisinde Türkçe dil desteği listelenmiyor."


def steam_genres(data: dict[str, Any]) -> list[str]:
    return [str(g.get("description", "")).strip() for g in data.get("genres", []) if g.get("description")]


def steam_image(data: dict[str, Any]) -> str:
    image = str(data.get("header_image") or "")
    return image if is_https_url(image, STEAM_IMAGE_HOSTS) else ""


# Steam's F2P feed is flooded with prologues, desktop pets, idle/clicker toys and colouring
# apps. They are left out by title and genre, and a new game needs some community traction
# (config steam_min_reviews, Steam user reviews) before it is drafted.
STEAM_JUNK_RE = re.compile(
    r"\b(prologue|first steps|first bite|playtest|desktop (?:pet|buddy|friends?)|task ?bar|wallpaper|"
    r"colou?r(?:ing)? by number|coloring|idle)\b|\bidle(?-i:(?=[A-Z]))|duvar kâğıdı",
    re.IGNORECASE,
)
# Recep (2026-12-10): no games whose name is in Chinese, Japanese or Korean script.
NON_LATIN_TITLE_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af\uf900-\ufaff\u3000-\u303f\uff00-\uffef]")
STEAM_EXCLUDED_GENRES = frozenset({"utilities", "yardımcı araçlar", "design & illustration", "tasarım ve illüstrasyon",
                                   "animation & modeling", "education", "eğitim", "software training",
                                   "audio production", "video production", "photo editing", "web publishing",
                                   "game development"})


STEAM_RESULTS_URL = "https://store.steampowered.com/search/results/"
STEAM_PAGE_SIZE = 100
STEAM_MAX_PAGES = 8         # safety cap; paging stops at the first page that reaches the release-day cutoff
STEAM_DETAILS_DELAY = 1.0   # seconds between appdetails calls
STEAM_MAX_DETAILS = 100     # appdetails calls per run, well under Steam's ~200 per 5 minutes
ROW_SPLIT_RE = re.compile(r'(?=<a\s[^>]*class="search_result_row)')
ROW_APPID_RE = re.compile(r'data-ds-appid="([^"]+)"')
ROW_RELEASED_RE = re.compile(r'class="search_released[^"]*">\s*([^<]*?)\s*<')
ROW_REVIEWS_RE = re.compile(r"of the ([\d,.]+) user reviews", re.IGNORECASE)



def parse_search_rows(results_html: str) -> list[tuple[str, date | None, int]]:
    """(app id, release day, review count) for each row of Steam's search results (English page)."""
    rows: list[tuple[str, date | None, int]] = []
    for chunk in ROW_SPLIT_RE.split(results_html or ""):
        match = ROW_APPID_RE.search(chunk)
        if not match:
            continue
        app_id = match.group(1).split(",")[0]
        if not (app_id.isascii() and app_id.isdigit()):
            continue
        released = ROW_RELEASED_RE.search(chunk)
        reviews = ROW_REVIEWS_RE.search(chunk)
        count = int(re.sub(r"[,.]", "", reviews.group(1))) if reviews else 0
        rows.append((app_id, steam_release_day(released.group(1)) if released else None, count))
    return rows


def free_search_rows(cutoff: date, problems: list[str]) -> list[tuple[str, date | None, int]]:
    """Newest-first free games (maxprice=free) back to the cutoff day.

    The old query (category1=998 only) listed every new game, paid ones included. Steam releases
    100+ games a day, so the first 60 rows covered only a few hours and the rare free-to-play game
    was gone from them by the next run: from 2026-12-05 on no Steam game was found at all.
    """
    rows: list[tuple[str, date | None, int]] = []
    for page in range(STEAM_MAX_PAGES):
        try:
            payload = common.get_json(STEAM_RESULTS_URL, params={
                "category1": "998", "maxprice": "free", "sort_by": "Released_DESC", "cc": "tr",
                "l": "english", "start": page * STEAM_PAGE_SIZE, "count": STEAM_PAGE_SIZE, "infinite": 1})
        except (requests.RequestException, ValueError) as exc:
            problems.append(f"Steam: {type(exc).__name__}")
            break
        batch = parse_search_rows(str((payload or {}).get("results_html") or ""))
        if not batch:
            if page == 0:
                problems.append("Steam: arama sonucu boş geldi; sayfa biçimi değişmiş olabilir")
            break
        rows.extend(batch)
        days = [day for _, day, _ in batch if day]
        if days and min(days) < cutoff:
            break
    return rows


def source_steam(seen: dict[str, Any], problems: list[str], days_new: int = 30,
                 min_reviews: int = 0) -> list[Offer]:
    cutoff = datetime.now(timezone.utc).date() - timedelta(days=days_new)
    candidates: list[str] = []
    for app_id, day, reviews in free_search_rows(cutoff, problems):
        if day and day < cutoff:
            continue
        # The review count on the search row saves an appdetails call for games without traction.
        # Not marked as seen: a game is checked again on later runs and drafted once it has enough.
        if f"steam:{app_id}" in seen or reviews < min_reviews or app_id in candidates:
            continue
        candidates.append(app_id)
    return checked_offers(candidates[:STEAM_MAX_DETAILS], cutoff, problems)


def steam_offer(app_id: str, data: dict[str, Any] | None, cutoff: date | None) -> Offer | None:
    """Offer for a permanently free-to-play game that passes every quality filter, else None.

    cutoff None: no release-day limit (the popular-game fallback); the other filters stay.
    """
    if not data or data.get("type") != "game" or data.get("is_free") is not True:
        return None
    release = data.get("release_date") or {}
    release_text = str(release.get("date") or "").strip()
    release_day = steam_release_day(release_text)
    if cutoff is not None and (not release_day or release_day < cutoff):
        return None
    if cutoff is None and release.get("coming_soon") is True:
        return None
    genres = steam_genres(data)
    if not any(g.lower() in {"oynaması ücretsiz", "free to play"} for g in genres):
        return None
    if any(g.lower() in STEAM_EXCLUDED_GENRES for g in genres):
        return None
    title = str(data.get("name") or "").strip()
    description = clean_store_description(data.get("short_description"))
    if (not title or not description or common.EXCLUDED_RE.search(title) or STEAM_JUNK_RE.search(title)
            or NON_LATIN_TITLE_RE.search(title)):
        return None
    requirements_obj = data.get("pc_requirements") or {}
    requirements = clean_html(requirements_obj.get("minimum") or "") if isinstance(requirements_obj, dict) else ""
    return Offer(f"steam:{app_id}", title, description, "Steam", f"https://store.steampowered.com/app/{app_id}/",
                 steam_image(data), genres[:3], requirements, "Süresiz ücretsiz (oynaması ücretsiz)", None,
                 f"Steam Türkiye resmî mağaza kataloğu · çıkış: {release_text}",
                 language_support=steam_language_support(data))


def checked_offers(app_ids: list[str], cutoff: date | None, problems: list[str], limit: int = 0) -> list[Offer]:
    """appdetails for each id, in order; the ones that pass steam_offer (stops after `limit` offers)."""
    found: list[Offer] = []
    failures = 0
    for index, app_id in enumerate(app_ids):
        if index:
            time.sleep(STEAM_DETAILS_DELAY)
        try:
            data = steam_app_details(app_id)
            failures = 0
        except (requests.RequestException, ValueError) as exc:
            # Throttled answers used to look like "no such game" and silently emptied the run.
            failures += 1
            if failures >= 3:
                problems.append(f"Steam: ayrıntı servisi yanıt vermiyor/sınırladı ({type(exc).__name__}); "
                                f"{len(app_ids) - index - 1} aday sonraki taramaya kaldı")
                break
            problems.append(f"Steam app {app_id}: {type(exc).__name__}")
            continue
        offer = steam_offer(app_id, data, cutoff)
        if offer:
            found.append(offer)
            if limit and len(found) >= limit:
                break
    return found


# Fallback (Recep, 2026-12-15): a scan that finds no new game at all drafts one Steam game anyway.
# First choice: a free-to-play game from the last steam_recent_release_days days that has not reached
# steam_min_reviews yet (the most-reviewed one, with at least steam_fallback_min_reviews). If there is none:
# the most-reviewed free-to-play game of any age that was never posted. Tag, Latin-title and junk filters stay.
STEAM_FREE_TO_PLAY_TAG = "113"
STEAM_FALLBACK_DETAILS = 15   # appdetails calls per fallback tier
STEAM_POPULAR_PAGES = 3       # 3 x 100 most-reviewed free-to-play games


def popular_free_rows(problems: list[str]) -> list[tuple[str, date | None, int]]:
    """Free-to-play games ordered by number of user reviews, most first."""
    rows: list[tuple[str, date | None, int]] = []
    for page in range(STEAM_POPULAR_PAGES):
        try:
            payload = common.get_json(STEAM_RESULTS_URL, params={
                "category1": "998", "tags": STEAM_FREE_TO_PLAY_TAG, "maxprice": "free", "sort_by": "Reviews_DESC",
                "cc": "tr", "l": "english", "start": page * STEAM_PAGE_SIZE, "count": STEAM_PAGE_SIZE,
                "infinite": 1})
        except (requests.RequestException, ValueError) as exc:
            problems.append(f"Steam yedek: {type(exc).__name__}")
            break
        batch = parse_search_rows(str((payload or {}).get("results_html") or ""))
        if not batch:
            break
        rows.extend(batch)
    return rows


def unseen_by_reviews(rows: list[tuple[str, date | None, int]], seen: dict[str, Any], min_reviews: int,
                      below: int = 0, cutoff: date | None = None) -> list[str]:
    """Unseen app ids with at least min_reviews (and fewer than `below`, if set), most-reviewed first."""
    picked: dict[str, int] = {}
    for app_id, day, reviews in rows:
        if f"steam:{app_id}" in seen or app_id in picked or reviews < min_reviews:
            continue
        if (below and reviews >= below) or (cutoff and day and day < cutoff):
            continue
        picked[app_id] = reviews
    return sorted(picked, key=lambda app_id: -picked[app_id])


def source_steam_fallback(seen: dict[str, Any], problems: list[str], config: dict[str, Any]) -> list[Offer]:
    """At most one Steam game for a scan that found nothing (see the comment above)."""
    cutoff = datetime.now(timezone.utc).date() - timedelta(days=int(config.get("steam_recent_release_days", 30)))
    # Below the normal threshold only: games above it belong to the normal source.
    recent = unseen_by_reviews(free_search_rows(cutoff, problems), seen,
                               int(config.get("steam_fallback_min_reviews", 10)),
                               int(config.get("steam_min_reviews", 0)), cutoff)
    found = checked_offers(recent[:STEAM_FALLBACK_DETAILS], cutoff, problems, limit=1)
    kind = "yeni çıkan"
    if not found:
        popular = unseen_by_reviews(popular_free_rows(problems), seen, 0)
        found = checked_offers(popular[:STEAM_FALLBACK_DETAILS], None, problems, limit=1)
        kind = "popüler"
    for offer in found:
        offer.fallback = kind
    return found


KEEP_BEFORE_RE = re.compile(r"Free to keep when you get it before (\d{1,2}) ([A-Za-z]{3,9}) @ (\d{1,2}):(\d{2})\s*([ap]m)",
                            re.IGNORECASE)
COUNTDOWN_RE = re.compile(r"InitDailyDealTimer\(\s*\$DiscountCountdown\s*,\s*(\d{9,11})\s*\)")
STEAM_PROMO_MAX = 10


def promo_end(app_id: str) -> datetime | None:
    """End of a Steam discount from the store page's countdown, or None if the page does not show one."""
    try:
        response = requests.get(f"https://store.steampowered.com/app/{app_id}/", params={"cc": "tr", "l": "english"},
                                timeout=35, headers={"User-Agent": common.USER_AGENT},
                                cookies={"birthtime": "0", "mature_content": "1", "wants_mature_content": "1"})
        response.raise_for_status()
    except requests.RequestException:
        return None
    return parse_promo_end(response.text)


def parse_promo_end(page: str, now: datetime | None = None) -> datetime | None:
    """End from the countdown script, or from "Free to keep when you get it before 11 Dec @ 10:00am."
    (Steam writes that time in Pacific time for visitors without an account)."""
    now = now or datetime.now(timezone.utc)
    match = COUNTDOWN_RE.search(page)
    if match:
        end = datetime.fromtimestamp(int(match.group(1)), timezone.utc)
        return end if end > now else None
    match = KEEP_BEFORE_RE.search(page)
    if not match:
        return None
    day, mon, hour, minute, ampm = match.groups()
    try:
        month = datetime.strptime(mon[:3].title(), "%b").month
        hour24 = int(hour) % 12 + (12 if ampm.lower() == "pm" else 0)
        pacific = ZoneInfo("America/Los_Angeles")
        end = datetime(now.year, month, int(day), hour24, int(minute), tzinfo=pacific)
        if end < now - timedelta(days=180):
            end = end.replace(year=now.year + 1)
    except ValueError:
        return None
    end = end.astimezone(timezone.utc)
    return end if end > now else None


def source_steam_promos(seen: dict[str, Any], problems: list[str]) -> list[Offer]:
    """Paid games that are 100% off for a limited time (e.g. Call of Juarez: Gunslinger, 2026-12).

    Steam's search with specials=1 and maxprice=free lists exactly these; appdetails must confirm a
    real original price and discount_percent 100, so permanently free games never get in here.
    """
    try:
        payload = common.get_json(STEAM_RESULTS_URL, params={
            "category1": "998", "specials": "1", "maxprice": "free", "cc": "tr", "l": "english",
            "start": 0, "count": 50, "infinite": 1})
    except (requests.RequestException, ValueError) as exc:
        problems.append(f"Steam indirim: {type(exc).__name__}")
        return []
    found: list[Offer] = []
    ids = [a for a, _, _ in parse_search_rows(str((payload or {}).get("results_html") or ""))]
    for index, app_id in enumerate(ids[:STEAM_PROMO_MAX]):
        oid = f"steam:{app_id}:promo"
        if oid in seen:
            continue
        if index:
            time.sleep(STEAM_DETAILS_DELAY)
        try:
            data = steam_app_details(app_id)
        except (requests.RequestException, ValueError) as exc:
            problems.append(f"Steam app {app_id}: {type(exc).__name__}")
            continue
        if not data or data.get("type") != "game":
            continue
        # During such a giveaway appdetails says is_free=true, discount_percent=100 and a non-zero
        # "final" (Call of Juarez: Gunslinger, 2026-12-10: initial 999, final 99, "Ücretsiz").
        price = data.get("price_overview") or {}
        if price.get("discount_percent") != 100 or not price.get("initial"):
            continue
        genres = steam_genres(data)
        title = str(data.get("name") or "").strip()
        description = clean_store_description(data.get("short_description"))
        if not title or not description or common.EXCLUDED_RE.search(title):
            continue
        requirements = clean_html((data.get("pc_requirements") or {}).get("minimum") or "")
        found.append(Offer(oid, title, description, "Steam", f"https://store.steampowered.com/app/{app_id}/",
                           steam_image(data), genres[:3], requirements, "Süreli ücretsiz kampanya", promo_end(app_id),
                           "Steam Türkiye resmî mağaza kataloğu · %100 indirim",
                           language_support=steam_language_support(data), is_timed=True,
                           original_price=str(price.get("initial_formatted") or "").strip()[:20]))
    return found


def source_steam_free_weekends(seen: dict[str, Any], problems: list[str], config: dict[str, Any]) -> list[Offer]:
    """Steam Free Weekends as blog drafts (Recep, 2026-12-12): play free for a few days, not keep.

    Found with src/free_weekend.py (Steam's own free_weekend window); the Turkish text, genres and
    requirements come from appdetails like every Steam draft. A free weekend that was already sent
    to the channels directly (before this change) is not drafted again.
    """
    from .. import free_weekend
    games = free_weekend.find_free_weekends(problems, int(config.get("steam_free_weekend_min_reviews", 100)))
    direct = free_weekend.shared_directly()
    found: list[Offer] = []
    for game in games:
        oid = f"steam:{game['appid']}:fw:{int(game['end'].timestamp())}"
        if oid in seen or game["key"] in direct:
            continue
        time.sleep(STEAM_DETAILS_DELAY)
        try:
            data = steam_app_details(game["appid"])
        except (requests.RequestException, ValueError) as exc:
            problems.append(f"Steam app {game['appid']}: {type(exc).__name__}")
            continue
        if not data or data.get("type") != "game":
            continue
        description = clean_store_description(data.get("short_description")) or game.get("desc", "")
        if not description:
            continue
        price = data.get("price_overview") or {}
        original = str(price.get("initial_formatted") or price.get("final_formatted") or "").strip()[:20]
        discount = int(price.get("discount_percent") or 0)
        sale = str(price.get("final_formatted") or "").strip()[:20] if discount else ""
        found.append(Offer(oid, game["title"], description, "Steam", game["url"],
                           steam_image(data) or game.get("image", ""), steam_genres(data)[:3],
                           clean_html((data.get("pc_requirements") or {}).get("minimum") or ""),
                           "Ücretsiz hafta sonu (geçici; oyun kütüphanede kalmaz)", game["end"],
                           "Steam resmî mağaza verisi · ücretsiz hafta sonu",
                           language_support=steam_language_support(data), is_timed=True,
                           original_price=original, kind="free_weekend", starts_at=game.get("start"),
                           sale_price=sale, discount=discount))
    return found


def fetch(seen: dict[str, Any], problems: list[str], config: dict[str, Any]) -> list[Offer]:
    promos = source_steam_promos(seen, problems)
    if config.get("steam_free_weekend_enabled"):
        promos += source_steam_free_weekends(seen, problems, config)
    # limited-time 100%-off giveaways need no reviews; new free-to-play games do
    return promos + source_steam(seen, problems, int(config.get("steam_recent_release_days", 30)),
                                 int(config.get("steam_min_reviews", 0)))


register(Source("steam", "Steam", STEAM_URL_HOSTS, STEAM_IMAGE_HOSTS, fetch, order=40))
