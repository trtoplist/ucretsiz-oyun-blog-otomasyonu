import json, os
from datetime import datetime, timezone
from src import pipeline
from src.telegram_share import is_damaged
svc = pipeline.blogger_service(); blog = os.environ["BLOGGER_BLOG_ID"]
r = svc.posts().list(blogId=blog, status="DRAFT", maxResults=20, fetchBodies=True, view="ADMIN").execute()
out = {}
for p in r.get("items") or []:
    c = str(p.get("content") or "")
    if not is_damaged(c):
        out[p["id"]] = {"title": p["title"].split(" Free on ")[0], "created_at": datetime.now(timezone.utc).isoformat(), "content": c}
print("JSONSTART" + json.dumps(out, ensure_ascii=False) + "JSONEND")
