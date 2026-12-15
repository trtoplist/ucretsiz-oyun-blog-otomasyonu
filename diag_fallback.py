import json
from datetime import datetime, timedelta, timezone
from src.sources import steam
seen = json.load(open("data/seen.json"))["seen"]
p = []
cutoff = datetime.now(timezone.utc).date() - timedelta(days=30)
rows = steam.free_search_rows(cutoff, p)
recent = steam.unseen_by_reviews(rows, seen, 10, 25, cutoff)
rv = {a: r for a, _, r in rows}
print("YENI ADAYLAR (10-24 inceleme):", len(recent))
for a in recent[:8]:
    d = steam.steam_app_details(a); o = steam.steam_offer(a, d, cutoff)
    print(" ", a, rv[a], (d or {}).get("name"), "->", "UYGUN" if o else "elendi", [g["description"] for g in (d or {}).get("genres", [])])
pop = steam.popular_free_rows(p)
prv = {a: r for a, _, r in pop}
popular = steam.unseen_by_reviews(pop, seen, 0)
print("POPULER ADAYLAR:", len(popular))
n = 0
for a in popular[:15]:
    d = steam.steam_app_details(a); o = steam.steam_offer(a, d, None)
    print(" ", a, prv[a], (d or {}).get("name"), "->", "UYGUN" if o else "elendi")
    n += bool(o)
    if n >= 5: break
print("notlar:", p)
