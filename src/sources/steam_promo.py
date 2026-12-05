"""Steam "Free to Keep": paid games temporarily discounted 100% (claim and keep).

The Steam appdetails API gives the price but no promotion end date, so these offers
are marked time-limited with an unknown end; the post tells readers to check the store.
Search filters narrow the candidates; every candidate is re-verified with appdetails
(final price 0, discount 100%, original price > 0) so a wrong filter cannot cause a false post.
"""
from __future__ import annotations

from typing import Any

import requests

from .. import common
from ..common import Offer, clean_html, clean_store_description
from .registry import Source, register
from .steam import (
    STEAM_IMAGE_HOSTS, STEAM_SEARCH_URL, STEAM_URL_HOSTS, SteamResultParser,
    steam_app_details, steam_genres, steam_image, steam_language_support,
)

MAX_CANDIDATES = 40


def source_steam_promo(seen: dict[str, Any], problems: list[str]) -> list[Offer]:
    try:
        page = common.get_text(STEAM_SEARCH_URL, params={
            "specials": "1", "maxprice": "free", "category1": "998",
            "sort_by": "Released_DESC", "cc": "tr", "l": "turkish",
        })
    except requests.RequestException as exc:
        problems.append(f"Steam ücretsiz kampanyalar: {type(exc).__name__}")
        return []
    parser = SteamResultParser()
    parser.feed(page)
    found: list[Offer] = []
    for app_id in parser.ids[:MAX_CANDIDATES]:
        oid = f"steam-promo:{app_id}"
        if oid in seen or f"steam:{app_id}" in seen:
            continue
        try:
            data = steam_app_details(app_id)
        except (requests.RequestException, ValueError) as exc:
            problems.append(f"Steam app {app_id}: {type(exc).__name__}")
            continue
        if not data or data.get("type") != "game" or data.get("is_free") is True:
            continue  # permanent free-to-play games are handled by the "steam" source
        price = data.get("price_overview") or {}
        if price.get("final") != 0 or price.get("discount_percent") != 100 or not price.get("initial"):
            continue
        title = str(data.get("name") or "").strip()
        description = clean_store_description(data.get("short_description"))
        if not title or not description or common.EXCLUDED_RE.search(title):
            continue
        genres = steam_genres(data)
        requirements_obj = data.get("pc_requirements") or {}
        found.append(Offer(
            oid, title, description, "Steam", f"https://store.steampowered.com/app/{app_id}/",
            steam_image(data), genres[:3], clean_html(requirements_obj.get("minimum") or ""),
            "Süreli ücretsiz kampanya (Steam'de ücretsiz edin)", None,
            "Steam Türkiye resmî mağaza kataloğu · %100 indirim",
            language_support=steam_language_support(data), is_timed=True,
        ))
    return found


def fetch(seen: dict[str, Any], problems: list[str], config: dict[str, Any]) -> list[Offer]:
    return source_steam_promo(seen, problems)


register(Source("steam_promo", "Steam", STEAM_URL_HOSTS, STEAM_IMAGE_HOSTS, fetch, order=30))
