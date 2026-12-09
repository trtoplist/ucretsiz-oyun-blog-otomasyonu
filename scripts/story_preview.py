"""TEMPORARY: render story previews for the newest public blog posts (no secrets)."""
import io, json, sys
from pathlib import Path
import requests
from PIL import Image
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.telegram_share import parse_post, end_time
from src.facebook_story import render_story

feed = requests.get("https://freesteamkeyalma.blogspot.com/feeds/posts/default?alt=json&max-results=40", timeout=30).json()
out = Path("story-out"); out.mkdir(exist_ok=True)
seen_stores = {}
for e in feed["feed"]["entry"]:
    post = {"id": e["id"]["$t"], "title": e["title"]["$t"], "content": e["content"]["$t"],
            "url": next(l["href"] for l in e["link"] if l["rel"] == "alternate"),
            "labels": [c["term"] for c in e.get("category", [])], "published": e["published"]["$t"]}
    info = parse_post(post)
    if not info["image"] or seen_stores.get(info["store"], 0) >= 2:
        continue
    seen_stores[info["store"]] = seen_stores.get(info["store"], 0) + 1
    data = requests.get(info["image"], timeout=30).content
    cover = Image.open(io.BytesIO(data))
    name = f"{info['store'] or 'x'}-{seen_stores[info['store']]}".replace(" ", "")
    (out / f"{name}.jpg").write_bytes(render_story(cover, info, end_time(info)))
    print(name, json.dumps({k: info[k] for k in ("title", "store", "price", "end", "timed", "image")}, ensure_ascii=False))
