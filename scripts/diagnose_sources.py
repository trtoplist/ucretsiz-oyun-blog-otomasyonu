"""Read-only diagnosis: what each store returns right now and why each candidate is dropped.

Writes nothing (no Blogger, no seen.json). Run: python -m scripts.diagnose_sources
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from src import common
from src.sources import gog, steam
from src.sources.epic import EPIC_URL

ROOT_SEEN = json.load(open("data/seen.json", encoding="utf-8")).get("seen", {})
now = datetime.now(timezone.utc)
print("Zaman (UTC):", now.isoformat())

print("\n=== EPIC ===")
payload = common.get_json(EPIC_URL, params={"locale": "tr-TR", "country": "TR", "allowCountries": "TR"})
for item in payload["data"]["Catalog"]["searchStore"]["elements"]:
    price = ((item.get("price") or {}).get("totalPrice") or {})
    promos = (item.get("promotions") or {})
    cur = [(p.get("startDate"), p.get("endDate"), (p.get("discountSetting") or {}).get("discountPercentage"))
           for g in promos.get("promotionalOffers") or [] for p in g.get("promotionalOffers") or []]
    up = [(p.get("startDate"), p.get("endDate"), (p.get("discountSetting") or {}).get("discountPercentage"))
          for g in promos.get("upcomingPromotionalOffers") or [] for p in g.get("promotionalOffers") or []]
    seen_hit = [k for k in ROOT_SEEN if k.startswith(f"epic:{item.get('id')}")]
    print(f"- {item.get('title')!r} type={item.get('offerType')} discountPrice={price.get('discountPrice')} "
          f"orig={price.get('originalPrice')} active={cur} upcoming={up} seen={bool(seen_hit)}")

print("\n=== STEAM ===")
page = common.get_text(steam.STEAM_SEARCH_URL, params={"category1": "998", "sort_by": "Released_DESC", "cc": "tr", "l": "turkish"})
parser = steam.SteamResultParser()
parser.feed(page)
print("Arama sayfası boyutu:", len(page), "bulunan app id:", len(parser.ids))
if not parser.ids:
    print("SAYFA BAŞI:", page[:1500])
cutoff = now.date() - timedelta(days=120)
for app_id in parser.ids[:60]:
    oid = f"steam:{app_id}"
    if oid in ROOT_SEEN:
        print(f"- {app_id}: daha önce işlendi ({ROOT_SEEN[oid].get('title')})")
        continue
    data = steam.steam_app_details(app_id)
    if not data:
        print(f"- {app_id}: appdetails boş")
        continue
    rel = (data.get("release_date") or {}).get("date")
    day = steam.steam_release_day(rel)
    genres = steam.steam_genres(data)
    print(f"- {app_id} {data.get('name')!r} type={data.get('type')} free={data.get('is_free')} çıkış={rel!r}->{day} "
          f"yorum={steam.steam_review_count(data)} türler={genres} junk={bool(steam.STEAM_JUNK_RE.search(data.get('name') or ''))} "
          f"excluded={bool(common.EXCLUDED_RE.search(data.get('name') or ''))}")
    if day and day < cutoff:
        print("  (120 günden eski; tarama burada durur)")
        break

print("\n=== GOG ===")
problems: list[str] = []
for g in gog.homepage_giveaways(problems):
    print("- ana sayfa hediyesi:", json.dumps(g, ensure_ascii=False)[:400])
print("GOG sorunları:", problems)
for line in gog.diagnose():
    print("GOG tanılama:", line)
