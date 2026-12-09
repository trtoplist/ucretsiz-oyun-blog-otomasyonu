"""One-off: list free Steam games released in the last 10 days but before the last 2 days (TR date)."""
import json, re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from src import common
from src.sources import steam

today = datetime.now(ZoneInfo("Europe/Istanbul")).date()
cutoff, keep_from = today - timedelta(days=10), today - timedelta(days=1)
TITLE_RE = re.compile(r'<span class="title">([^<]*)</span>')
out, kept = {}, []
for page in range(steam.STEAM_MAX_PAGES):
    payload = common.get_json(steam.STEAM_RESULTS_URL, params={
        "category1": "998", "maxprice": "free", "sort_by": "Released_DESC", "cc": "tr", "l": "english",
        "start": page * steam.STEAM_PAGE_SIZE, "count": steam.STEAM_PAGE_SIZE, "infinite": 1})
    html = str((payload or {}).get("results_html") or "")
    chunks = [c for c in steam.ROW_SPLIT_RE.split(html) if steam.ROW_APPID_RE.search(c)]
    if not chunks:
        break
    days = []
    for c in chunks:
        app_id = steam.ROW_APPID_RE.search(c).group(1).split(",")[0]
        r = steam.ROW_RELEASED_RE.search(c)
        day = steam.steam_release_day(r.group(1)) if r else None
        t = TITLE_RE.search(c)
        title = common.html.unescape(t.group(1)).strip() if hasattr(common, "html") and t else (t.group(1).strip() if t else app_id)
        if day:
            days.append(day)
        if day and cutoff <= day < keep_from:
            out[f"steam:{app_id}"] = {"title": title, "released": day.isoformat(),
                                      "url": f"https://store.steampowered.com/app/{app_id}/"}
        elif day and day >= keep_from:
            kept.append(f"{day} {title}")
    if days and min(days) < cutoff:
        break
print("TODAY", today, "MARK", len(out), "KEEP", len(kept))
print("KEEP:", *kept, sep="\n  ")
print("SEEDJSON " + json.dumps(out, ensure_ascii=False))
