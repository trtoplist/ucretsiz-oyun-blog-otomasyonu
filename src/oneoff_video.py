"""This branch only, not for main: Recep's own game video as a Reel on both Facebook Pages.

oneoff/<date>/{tr,en}.mp4 + .jpg (cover) + .txt (text) + -yorum.txt (link comment); a language without a video is
skipped. Only the folder of today's date (Türkiye) goes out; a dry run checks every folder. A Page that already has a Reel with the same text is skipped. DRY_RUN=1 posts nothing.
"""
import json
import os
import sys
from datetime import datetime, timedelta

from .facebook_share import ROOT, TR_TZ, check_page, error_text, graph_call, post_reel

PAGES = {"tr": ("facebook_page_id", "FACEBOOK_PAGE_TOKEN"), "en": ("facebook_en_page_id", "FACEBOOK_EN_PAGE_TOKEN")}


def main() -> int:
    dry = os.environ.get("DRY_RUN") != "0"
    config = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    # a run that waited in GitHub's queue past midnight still belongs to the evening before
    day = (datetime.now(TR_TZ) - timedelta(hours=4)).date().isoformat()
    folders = sorted(p for p in (ROOT / "oneoff").iterdir() if p.is_dir()) if dry else [ROOT / "oneoff" / day]
    if not folders or not folders[0].is_dir():
        print(f"{day} için video yok", file=sys.stderr)
        return 1
    return 1 if sum([share(folder, config, dry) for folder in folders]) else 0


def share(folder, config, dry) -> int:
    print(f"== {folder.name}")
    failures = 0
    for lang, (key, secret) in PAGES.items():
        if not (folder / f"{lang}.mp4").is_file():
            print(f"{lang}: video yok, atlandı")
            continue
        page, token = str(config[key]), os.environ.get(secret, "").strip()
        ok, name = check_page(token, page)
        if not ok:
            failures += 1
            print(f"{lang}: {name}", file=sys.stderr)
            continue
        text, comment = ((folder / f"{lang}{end}.txt").read_text(encoding="utf-8").strip() for end in ("", "-yorum"))
        made = (folder / f"{lang}.mp4").read_bytes(), (folder / f"{lang}.jpg").read_bytes()
        recent = graph_call("GET", f"{page}/video_reels", token, {"fields": "id,description", "limit": "15"})
        if "data" not in recent:
            failures += 1
            print(f"{name}: son Reels okunamadı: {error_text(recent)}", file=sys.stderr)
            continue
        old = [v["id"] for v in recent["data"] if str(v.get("description", "")).strip()[:60] == text[:60]]
        if old:
            print(f"{name}: zaten paylaşılmış {old[0]}")
            continue
        if dry:
            print(f"{name}: hazır ({len(made[0])} bayt video, {len(text)} karakter, son {len(recent['data'])} Reels okundu); prova")
            continue
        done, video, problem = post_reel(token, page, {}, made=made, description=text, comment=comment)
        if not done:
            failures += 1
            print(f"{name}: {video}", file=sys.stderr)
            continue
        check = graph_call("GET", video, token, {"fields": "permalink_url,published,status,description"})
        print(f"{name}: paylaşıldı {video} https://www.facebook.com/reel/{video} yorum={problem or 'tamam'} "
              f"yayında={check.get('published')} durum={json.dumps(check.get('status'))} "
              f"metin_aynı={str(check.get('description', '')).strip() == text}")
    return failures


if __name__ == "__main__":
    raise SystemExit(main())
