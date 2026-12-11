"""Gerçek veriyle test: gerçek yayınları bozup (boş / meta silinmiş) onarım akışını yazmadan dener."""
import json, os, tempfile
from pathlib import Path
from unittest import mock
from src import pipeline, telegram_share as T
svc = pipeline.blogger_service(); blog = os.environ["BLOGGER_BLOG_ID"]
live = T.live_posts(svc, blog)
real = [p for p in live if not T.is_damaged(str(p.get("content") or ""))][:4]
print("hasarsız gerçek yayın:", len(real), "| hasarlı:", [p["title"] for p in live if T.is_damaged(str(p.get("content") or ""))])
tmp = Path(tempfile.mkdtemp()) / "originals.json"
now = pipeline.datetime.now(pipeline.timezone.utc)
with mock.patch.object(pipeline, "ORIGINALS_PATH", tmp), mock.patch.object(T, "ORIGINALS_PATH", tmp):
    for p in real:
        pipeline.remember_original(p["id"], p["title"], p["content"], now)
    damaged = []
    for i, p in enumerate(real):
        c = "" if i % 2 == 0 else p["content"].split('<div class="fgd-meta"')[0]
        damaged.append(dict(p, content=c))
    fake = mock.Mock()
    broken = T.restore_damaged_posts(fake, blog, damaged, set())
    print("onarılamayan:", broken, "| Blogger patch çağrısı (sahte):", fake.posts().patch.call_count)
    for p, d in zip(real, damaged):
        a, b = T.parse_post(p), T.parse_post(d)
        print(("AYNI " if a == b else "FARKLI ") + p["title"][:50], "| görsel:", bool(b["image"]), "| EN:", bool(b["desc_en"]))
