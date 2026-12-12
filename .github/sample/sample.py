import json, sys, urllib.request
from datetime import datetime, timezone
sys.path.insert(0, ".")
from src.facebook_reel import render_reel
from src.facebook_voice import narration_text, synthesize
from src.common import clean_store_description
from src.store_badge import download_image
d = json.load(urllib.request.urlopen("https://store.steampowered.com/api/appdetails?appids=2853730&cc=tr&l=turkish"))["2853730"]["data"]
info = {"title": "Skull and Bones Deluxe Edition", "store": "Epic Games", "timed": "1",
        "desc_tr": clean_store_description(d.get("short_description")), "price": ""}
end = datetime(2026, 12, 17, 16, 0, tzinfo=timezone.utc)
text = narration_text(info, end, "tr")
print("METİN:", text)
voice = synthesize(text, "tr")
print("SES:", voice and len(voice))
cover = download_image(d["header_image"])
open("facebook-reels-seslendirme-ornek.mp4", "wb").write(render_reel(cover, info, end, "tr", voice))
