import os, re, requests
from src.pipeline import blogger_service
from src.telegram_share import live_posts, parse_post, PostParser
from src.common import USER_AGENT
posts = live_posts(blogger_service(), os.environ["BLOGGER_BLOG_ID"])
for p in posts[:8]:
    info = parse_post(p)
    pp = PostParser(); pp.feed(str(p.get("content") or ""))
    print("==", p.get("title"), "| meta var:", bool(pp.meta), "| image:", info["image"][:160])
    if "QUTAS" in str(p.get("title")) or "Okey" in str(p.get("title")):
        c = str(p.get("content") or "")
        print("   ilk 600:", re.sub(r"\s+", " ", c[:600]))
        print("   img src'ler:", re.findall(r'<img[^>]+src="([^"]+)"', c)[:4])
        if info["image"]:
            try:
                r = requests.get(info["image"], timeout=30, headers={"User-Agent": USER_AGENT})
                print("   indirme:", r.status_code, r.headers.get("content-type"), len(r.content))
            except Exception as e:
                print("   indirme hatası:", type(e).__name__, e)
