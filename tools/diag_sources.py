import os
from src import pipeline
svc = pipeline.blogger_service(); blog = os.environ["BLOGGER_BLOG_ID"]
live = svc.posts().list(blogId=blog, status="LIVE", maxResults=8, fetchBodies=True).execute().get("items") or []
for p in live:
    if any(k in p["title"] for k in ("QUTAS67", "Charmosaic", "Pekka")):
        print("=====", p["title"]); print(p["content"])
