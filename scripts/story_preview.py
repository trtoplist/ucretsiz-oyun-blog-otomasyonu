"""TEMPORARY: print parsed info + base64 cover of recent public blog posts (no secrets)."""
import base64, io, json, sys
from pathlib import Path
import requests
from PIL import Image
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.telegram_share import parse_post

feed = requests.get("https://freesteamkeyalma.blogspot.com/feeds/posts/default?alt=json&max-results=60", timeout=30).json()
picked = 0
for e in feed["feed"]["entry"]:
    post = {"id": e["id"]["$t"], "title": e["title"]["$t"], "content": e["content"]["$t"],
            "url": next(l["href"] for l in e["link"] if l["rel"] == "alternate"),
            "labels": [c["term"] for c in e.get("category", [])], "published": e["published"]["$t"]}
    info = parse_post(post)
    keep = {k: info[k] for k in ("title", "store", "price", "end", "timed", "image")}
    print("INFO", json.dumps(keep, ensure_ascii=False))
    if picked < 6 and info["image"] and (info["end"] or info["price"] or info["store"] != "Steam"):
        picked += 1
        img = Image.open(io.BytesIO(requests.get(info["image"], timeout=30).content)).convert("RGB")
        img.thumbnail((1000, 1000))
        buf = io.BytesIO(); img.save(buf, "JPEG", quality=88)
        print("COVER", json.dumps(keep, ensure_ascii=False), base64.b64encode(buf.getvalue()).decode())
