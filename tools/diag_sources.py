import os, re
from src.pipeline import blogger_service
from src.telegram_share import PostParser
svc = blogger_service(); blog = os.environ["BLOGGER_BLOG_ID"]
for status in ("DRAFT", "LIVE"):
    r = svc.posts().list(blogId=blog, status=status, maxResults=12, fetchBodies=True, view="ADMIN").execute()
    for p in r.get("items") or []:
        c = str(p.get("content") or ""); pp = PostParser(); pp.feed(c)
        print(status, "|", p.get("title")[:60], "| içerik:", len(c), "| meta:", bool(pp.meta), "| updated:", p.get("updated"), "| published:", p.get("published"))
