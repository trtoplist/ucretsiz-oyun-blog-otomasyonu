"""Tanı: Steam F2P son 30 gün, 25 ve 50 inceleme eşiğinde tüm filtrelerden geçen oyunlar."""
import json, time
from collections import Counter
from datetime import datetime, timedelta, timezone
from src.sources import steam as S
from src import common

seen = json.load(open("data/seen.json"))["seen"]
cutoff = datetime.now(timezone.utc).date() - timedelta(days=30)
probs = []
rows = S.free_search_rows(cutoff, probs)
rows = [r for r in rows if r[1] and r[1] >= cutoff and r[2] >= 25]
print(f"== {len(rows)} satır >=25 inceleme, cutoff={cutoff}, problems={probs}")
passed = []
for app, day, rev in rows:
    time.sleep(1.3)
    try:
        d = S.steam_app_details(app) or {}
    except Exception as e:
        print("  hata", app, type(e).__name__); time.sleep(10); continue
    t = str(d.get("name") or ""); genres = S.steam_genres(d)
    why = []
    if d.get("type") != "game": why.append("tür=game değil")
    if d.get("is_free") is not True: why.append("is_free değil")
    if not any(g.lower() in {"oynaması ücretsiz", "free to play"} for g in genres): why.append("F2P etiketi yok")
    if any(g.lower() in S.STEAM_EXCLUDED_GENRES for g in genres): why.append("hariç tür")
    if common.EXCLUDED_RE.search(t) or S.STEAM_JUNK_RE.search(t): why.append("çöp başlık")
    if S.NON_LATIN_TITLE_RE.search(t): why.append("Latin değil")
    if not common.clean_store_description(d.get("short_description")): why.append("açıklama yok")
    st = seen.get(f"steam:{app}")
    tag = "yeni" if not st else ("atlandı-birikim" if st.get("skipped") else "zaten-taslak")
    print(f"  {day} rev={rev:4d} {tag:15s} {t!r} -> {why or 'GEÇER'}")
    if not why: passed.append((day, rev, tag, t))
for th in (25, 50):
    p = [x for x in passed if x[1] >= th]
    print(f"== eşik {th}: {len(p)} oyun / 30 gün = {len(p)/30:.2f} günde; durum: {Counter(x[2] for x in p)}")
    print("   gün dağılımı:", sorted(Counter(str(x[0]) for x in p).items()))
