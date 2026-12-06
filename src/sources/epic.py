"""Epic Games Store: official Turkey free-games promotion service."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote

import requests

from .. import common
from ..common import Offer, clean_html, clean_store_description, is_https_url, parse_date
from .registry import Source, register

EPIC_URL = "https://store-site-backend-static.ak.epicgames.com/freeGamesPromotions"
EPIC_URL_HOSTS = frozenset({"store.epicgames.com"})
EPIC_IMAGE_HOSTS = frozenset({"cdn1.epicgames.com", "cdn2.unrealengine.com", "media-cdn.epicgames.com"})


def source_epic(seen: dict[str, Any], problems: list[str]) -> list[Offer]:
    now = datetime.now(timezone.utc)
    try:
        payload = common.get_json(EPIC_URL, params={"locale": "tr-TR", "country": "TR", "allowCountries": "TR"})
    except (requests.RequestException, ValueError) as exc:
        problems.append(f"Epic Games: {type(exc).__name__}")
        return []
    elements = (((payload or {}).get("data") or {}).get("Catalog") or {}).get("searchStore", {}).get("elements", [])
    found: list[Offer] = []
    for item in elements if isinstance(elements, list) else []:
        if not isinstance(item, dict) or item.get("offerType") != "BASE_GAME":
            continue
        title = str(item.get("title") or "").strip()
        desc = clean_store_description(item.get("description"))
        if not title or not desc or common.EXCLUDED_RE.search(title):
            continue
        price = ((item.get("price") or {}).get("totalPrice") or {})
        # Epic's active free promotions have discountPrice=0; require a real original price.
        if price.get("discountPrice") != 0 or not price.get("originalPrice"):
            continue
        promos = ((item.get("promotions") or {}).get("promotionalOffers") or [])
        active: list[dict[str, Any]] = []
        for group in promos:
            active.extend(group.get("promotionalOffers") or [])
        for promo in active:
            start, end = parse_date(promo.get("startDate")), parse_date(promo.get("endDate"))
            if not start or not end or not (start <= now < end):
                continue
            mapping = next((m for m in (item.get("catalogNs") or {}).get("mappings", []) if m.get("pageSlug")), None)
            if not mapping:
                continue
            url = f"https://store.epicgames.com/tr/p/{quote(mapping['pageSlug'], safe='-')}"
            image = next((str(img.get("url")) for img in item.get("keyImages", []) if img.get("url")), "")
            if not is_https_url(image, EPIC_IMAGE_HOSTS):
                image = ""
            # Include the promotion window: the same game can be drafted again when Epic makes it free in a later campaign.
            base_id = f"epic:{item.get('id') or item.get('namespace') or mapping['pageSlug']}"
            oid = f"{base_id}:{start.isoformat()}:{end.isoformat()}"
            if oid in seen:
                continue
            # Migrate a previously processed legacy game-only ID: skip the currently active campaign once,
            # then future campaigns with different dates get their own ID and can be drafted.
            if base_id in seen:
                seen[oid] = {
                    "title": title, "created_at": now.isoformat(), "url": url,
                    "dedupe_migration": "existing campaign suppressed during campaign-ID migration",
                }
                seen.pop(base_id, None)
                continue
            requirements_obj = item.get("pcRequirements") or {}
            req = clean_html(requirements_obj.get("minimum") or "")
            fmt = price.get("fmtPrice") if isinstance(price.get("fmtPrice"), dict) else {}
            original_price = str(fmt.get("originalPrice") or "").strip()[:20]
            found.append(Offer(oid, title, desc, "Epic Games", url, image, [], req, "Süreli ücretsiz kampanya", end,
                               "Epic Games Store Türkiye resmî kampanya verisi", original_price=original_price))
            break
    return found


def fetch(seen: dict[str, Any], problems: list[str], config: dict[str, Any]) -> list[Offer]:
    return source_epic(seen, problems)


register(Source("epic", "Epic Games", EPIC_URL_HOSTS, EPIC_IMAGE_HOSTS, fetch, order=10))
