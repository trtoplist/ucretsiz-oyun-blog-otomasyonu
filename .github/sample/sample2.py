import os, sys, time
from datetime import datetime, timezone
sys.path.insert(0, ".")
from src.facebook_reel import reel_video
from src.facebook_voice import spoken_text, narration_text
from src import free_weekend
from src.telegram_share import live_posts, parse_post, end_time
from src.pipeline import blogger_service

def make(name, info, end, lang, start=None):
    t = time.time()
    print(f"=== {name} [{lang}] YAZILI: {narration_text(info, end, lang, start)}")
    print(f"=== {name} [{lang}] OKUNAN: {spoken_text(info, end, lang, start)}")
    made = reel_video(info, end, lang, start)
    if made:
        open(f"ornek-{name}-{lang}.mp4", "wb").write(made[0])
        print(f"=== {name} [{lang}] video {len(made[0])//1024} KB, {time.time()-t:.0f} sn sürdü")

problems = []
games = free_weekend.find_free_weekends(problems, 100)
print("Hafta sonu oyunları:", [g["title"] for g in games], problems)
ark = next((g for g in games if g["appid"] == "2399830"), games[0] if games else None)
if ark:
    info = free_weekend.reel_info(ark)
    make("haftasonu", info, ark["end"], "en", ark.get("start"))
    print("REEL AÇIKLAMA:\n" + free_weekend.reel_description(ark))
    trinfo = dict(info, desc_tr="Ark, Unreal Engine 5 ile sıfırdan yeniden yapıldı. Dinozorları evcilleştir, üsler kur ve arkadaşlarınla hayatta kalmaya çalış.")
    make("haftasonu", trinfo, ark["end"], "tr", ark.get("start"))
    alt = os.environ.get("PIPER_VOICE_TR_ALT")
    if alt:
        os.environ["PIPER_VOICE_TR"] = alt
        make("haftasonu-fahrettin", trinfo, ark["end"], "tr", ark.get("start"))
        os.environ["PIPER_VOICE_TR"] = os.environ["PIPER_VOICE_TR_MAIN"]

posts = live_posts(blogger_service(), os.environ["BLOGGER_BLOG_ID"])
for n, post in enumerate(posts[:2], 1):
    info = parse_post(post)
    for lang in ("tr", "en"):
        make(f"yazi{n}", info, end_time(info), lang)
