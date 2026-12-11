"""Tanı: her kaynağın şu an ne gördüğünü ve Steam adaylarının hangi kurala takıldığını yazdırır."""
import json, time
from datetime import datetime, timedelta, timezone
from src.sources import SOURCES
from src.sources import steam as S
from src import common

cfg = json.load(open("config.json"))
seen = json.load(open("data/seen.json"))["seen"]
for key in ("epic", "gog"):
    probs = []
    offers = SOURCES[key].fetch({}, probs, cfg)
    print(f"== {key}: {len(offers)} teklif (seen yokmuş gibi) problems={probs}")
    for o in offers:
        print(f"   {o.id} | {o.title} | görüldü={o.id in seen} | bitiş={o.end_at}")
probs = []
promos = S.source_steam_promos({}, probs)
print(f"== steam promo: {len(promos)} problems={probs}")
for o in promos:
    print(f"   {o.id} | {o.title} | görüldü={o.id in seen}")
days = int(cfg.get("steam_recent_release_days", 30)); minrev = int(cfg.get("steam_min_reviews", 0))
cutoff = datetime.now(timezone.utc).date() - timedelta(days=days)
rows = S.free_search_rows(cutoff, probs)
print(f"== steam F2P arama: {len(rows)} satır, cutoff={cutoff}, min_reviews={minrev}, problems={probs}")
from collections import Counter
c = Counter(); detail_ids = []
for app, day, rev in rows:
    if day and day < cutoff: c["eski"] += 1; continue
    if f"steam:{app}" in seen: c["zaten görüldü"] += 1; continue
    if rev < minrev: c[f"<{minrev} inceleme"] += 1; continue
    detail_ids.append((app, day, rev))
print("   satır elemeleri:", dict(c), "ayrıntıya giden:", len(detail_ids))
# en çok incelemeli 15 görülmemiş oyun (eşik altı dahil)
top = sorted([(rev, app, day) for app, day, rev in rows if (not day or day >= cutoff) and f"steam:{app}" not in seen], reverse=True)[:15]
print("   görülmemiş, en çok incelemeli:", top)
for app, day, rev in detail_ids:
    time.sleep(1)
    d = S.steam_app_details(app) or {}
    title = d.get("name"); genres = S.steam_genres(d)
    why = []
    if d.get("type") != "game": why.append(f"type={d.get('type')}")
    if d.get("is_free") is not True: why.append("is_free değil")
    if not any(g.lower() in {"oynaması ücretsiz", "free to play"} for g in genres): why.append("F2P türü yok")
    if any(g.lower() in S.STEAM_EXCLUDED_GENRES for g in genres): why.append("hariç tür")
    t = str(title or "")
    if common.EXCLUDED_RE.search(t) or S.STEAM_JUNK_RE.search(t): why.append("çöp başlık")
    if S.NON_LATIN_TITLE_RE.search(t): why.append("Latin değil")
    if not common.clean_store_description(d.get("short_description")): why.append("açıklama yok")
    print(f"   {app} {day} rev={rev} {t!r} genres={genres} -> {why or 'GEÇER'}")
