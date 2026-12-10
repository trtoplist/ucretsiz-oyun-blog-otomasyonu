"""Epic Games Store: official Turkey free-games promotion service."""
from __future__ import annotations

import re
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


FREE_GAME_TYPES = frozenset({"BASE_GAME", "OTHERS"})
MYSTERY_RE = re.compile(r"\bmystery game\b", re.IGNORECASE)


def page_slug(item: dict[str, Any]) -> str:
    """The store page slug: catalog mapping, then offer mapping, then productSlug (without "/home")."""
    for key in ("catalogNs", "offerMappings"):
        mappings = (item.get(key) or {}).get("mappings", []) if key == "catalogNs" else (item.get(key) or [])
        for m in mappings if isinstance(mappings, list) else []:
            if isinstance(m, dict) and m.get("pageSlug"):
                return str(m["pageSlug"])
    product = str(item.get("productSlug") or "").split("/", 1)[0].strip()
    return product if re.fullmatch(r"[a-z0-9-]+", product) else ""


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
        # The weekly free game is usually BASE_GAME, but Epic sometimes lists it as OTHERS
        # (for example Skull and Bones Deluxe Edition, 2026-12-10). Mystery placeholders are OTHERS too.
        if not isinstance(item, dict) or item.get("offerType") not in FREE_GAME_TYPES:
            continue
        title = str(item.get("title") or "").strip()
        desc = clean_store_description(item.get("description"))
        if not title or common.EXCLUDED_RE.search(title) or MYSTERY_RE.search(title):
            continue
        if len(desc) < 40 or desc.strip().lower() == title.lower():
            # Some giveaways (Skull and Bones, 2026-12-10) carry only the title as description.
            desc = (f"{title}, Epic Games Store'da sınırlı süre için ücretsiz. Kampanya bitmeden hesabına "
                    "eklediğin oyun kütüphanende kalıcı olarak kalır.")
        price = ((item.get("price") or {}).get("totalPrice") or {})
        if price.get("discountPrice") != 0:
            continue
        promos = ((item.get("promotions") or {}).get("promotionalOffers") or [])
        active: list[dict[str, Any]] = []
        for group in promos:
            active.extend(group.get("promotionalOffers") or [])
        for promo in active:
            start, end = parse_date(promo.get("startDate")), parse_date(promo.get("endDate"))
            if not start or not end or not (start <= now < end):
                continue
            # Free = 0 € now with a real original price, or (when Epic lists no price, as for OTHERS)
            # an active promotion that explicitly takes 100% off.
            setting = promo.get("discountSetting") or {}
            if not price.get("originalPrice") and not (
                    setting.get("discountType") == "PERCENTAGE" and setting.get("discountPercentage") == 0):
                continue
            slug = page_slug(item)
            if not slug:
                continue
            url = f"https://store.epicgames.com/tr/p/{quote(slug, safe='-')}"
            image = next((str(img.get("url")) for img in item.get("keyImages", []) if img.get("url")), "")
            if not is_https_url(image, EPIC_IMAGE_HOSTS):
                image = ""
            # Include the promotion window: the same game can be drafted again when Epic makes it free in a later campaign.
            base_id = f"epic:{item.get('id') or item.get('namespace') or slug}"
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
            original_price = str(fmt.get("originalPrice") or "").strip()[:20] if price.get("originalPrice") else ""
            found.append(Offer(oid, title, desc, "Epic Games", url, image, [], req, "Süreli ücretsiz kampanya", end,
                               "Epic Games Store Türkiye resmî kampanya verisi", original_price=original_price))
            break
    return found


def fetch(seen: dict[str, Any], problems: list[str], config: dict[str, Any]) -> list[Offer]:
    return source_epic(seen, problems)


register(Source("epic", "Epic Games", EPIC_URL_HOSTS, EPIC_IMAGE_HOSTS, fetch, order=10))
