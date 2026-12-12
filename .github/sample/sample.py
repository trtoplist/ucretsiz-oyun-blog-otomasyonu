import json, sys, urllib.request
from datetime import datetime, timezone
sys.path.insert(0, ".")
from src.facebook_reel import render_reel
from src.facebook_voice import narration_text, synthesize
from src.common import clean_store_description
from src.store_badge import download_image
APP = "2399830"
def details(lang):
    url = f"https://store.steampowered.com/api/appdetails?appids={APP}&cc=tr&l={lang}"
    return json.load(urllib.request.urlopen(url))[APP]["data"]
tr, en = details("turkish"), details("english")
start = datetime.fromtimestamp(1796925600, timezone.utc)
end = datetime.fromtimestamp(1797530400, timezone.utc)
cover = download_image(en["header_image"])
for lang, d in (("tr", tr), ("en", en)):
    info = {"title": "ARK: Survival Ascended", "store": "Steam", "timed": "1", "kind": "free_weekend", "discount": "75",
            "desc_tr": clean_store_description(tr.get("short_description")),
            "desc_en": clean_store_description(en.get("short_description"))}
    text = narration_text(info, end, lang, start)
    print(f"METİN {lang}:", text)
    voice = synthesize(text, lang)
    print(f"SES {lang}:", voice and len(voice))
    open(f"facebook-reels-seslendirme-ornek-{lang}.mp4", "wb").write(render_reel(cover, info, end, lang, voice))
