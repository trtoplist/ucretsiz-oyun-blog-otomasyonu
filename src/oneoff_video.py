"""This branch only, not for main: Recep's own game videos on both Facebook Pages, one per evening.

oneoff/<date>/{tr,en}.mp4 + .jpg (cover) + .txt (text, with its link). Only the folder of today's date
(Türkiye) goes out; a language without a video is skipped, and so is a Page that already has the text.
The videos are square, so they go out as Page videos (/videos), not through the vertical-only Reels API.
DRY_RUN=1 checks every folder and publishes nothing; with oneoff/PROVA present it also uploads the first
video to the Turkish Page as unpublished and deletes that same upload.
"""
import json
import os
import sys
from datetime import datetime, timedelta

import requests

from .facebook_share import GRAPH, ROOT, TR_TZ, auth_params, check_page, error_text, graph_call

PAGES = {"tr": ("facebook_page_id", "FACEBOOK_PAGE_TOKEN"), "en": ("facebook_en_page_id", "FACEBOOK_EN_PAGE_TOKEN")}


def upload(token, page, video, cover, text, published) -> dict:
    """Errors are reported without the request, which holds the token."""
    try:
        return requests.post(f"{GRAPH}/{page}/videos", timeout=300,
                             data={**auth_params(token), "description": text, "published": "true" if published else "false"},
                             files={"source": ("video.mp4", video, "video/mp4"), "thumb": ("cover.jpg", cover, "image/jpeg")}).json()
    except (requests.RequestException, ValueError) as exc:
        return {"error": {"message": f"network error {type(exc).__name__}"}}


def test_upload(token, page, video, cover, text) -> bool:
    result = upload(token, page, video, cover, text, False)
    if not result.get("id"):
        print(f"yayımlanmamış deneme yüklenemedi: {error_text(result)}", file=sys.stderr)
        return False
    check = graph_call("GET", result["id"], token, {"fields": "published,description,permalink_url"})
    gone = requests.delete(f"{GRAPH}/{result['id']}", params=auth_params(token), timeout=30).json()
    print(f"yayımlanmamış deneme {result['id']}: yayında={check.get('published')} "
          f"metin_aynı={str(check.get('description', '')).strip() == text} silindi={gone.get('success')}")
    return check.get("published") is False


def share(folder, config, dry, test=False) -> int:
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
        text = (folder / f"{lang}.txt").read_text(encoding="utf-8").strip()
        video, cover = (folder / f"{lang}.mp4").read_bytes(), (folder / f"{lang}.jpg").read_bytes()
        recent = graph_call("GET", f"{page}/videos", token, {"fields": "id,description", "limit": "25"})
        if "data" not in recent:
            failures += 1
            print(f"{name}: son videolar okunamadı: {error_text(recent)}", file=sys.stderr)
            continue
        old = [v["id"] for v in recent["data"] if str(v.get("description", "")).strip()[:60] == text[:60]]
        if old:
            print(f"{name}: zaten paylaşılmış {old[0]}")
            continue
        if dry:
            print(f"{name}: hazır ({len(video)} bayt video, {len(text)} karakter, son {len(recent['data'])} video okundu); prova")
            if test and lang == "tr":
                failures += not test_upload(token, page, video, cover, text)
            continue
        result = upload(token, page, video, cover, text, True)
        if not result.get("id"):
            failures += 1
            print(f"{name}: paylaşılamadı: {error_text(result)}", file=sys.stderr)
            continue
        check = graph_call("GET", result["id"], token, {"fields": "permalink_url,published,description"})
        print(f"{name}: paylaşıldı {result['id']} https://www.facebook.com{check.get('permalink_url')} "
              f"yayında={check.get('published')} metin_aynı={str(check.get('description', '')).strip() == text}")
    return failures


def main() -> int:
    dry = os.environ.get("DRY_RUN") != "0"
    config = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    # a run that waited in GitHub's queue past midnight still belongs to the evening before
    day = (datetime.now(TR_TZ) - timedelta(hours=4)).date().isoformat()
    base = ROOT / "oneoff"
    folders = sorted(p for p in base.iterdir() if p.is_dir()) if dry else [base / day]
    if not folders or not folders[0].is_dir():
        print(f"{day} için video yok", file=sys.stderr)
        return 1
    test = (base / "PROVA").exists()
    return 1 if sum([share(f, config, dry, test and f == folders[0]) for f in folders]) else 0


if __name__ == "__main__":
    raise SystemExit(main())
