"""One-off (this branch only, not for main): the approved Epic weekly question on both Facebook Pages.

Safe to rerun: a Page that already has the post is skipped. DRY_RUN=1 checks everything and posts nothing.
"""
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import requests

from .facebook_share import ROOT, check_page, error_text, graph_call

EPIC = "https://store-site-backend-static-ipv4.ak.epicgames.com/freeGamesPromotions?locale=en-US&country=TR&allowCountries=TR"


def survivalists_free() -> bool:
    now = datetime.now(timezone.utc)
    data = requests.get(EPIC, timeout=30).json()
    for game in data["data"]["Catalog"]["searchStore"]["elements"]:
        if game["title"] != "The Survivalists":
            continue
        for group in (game.get("promotions") or {}).get("promotionalOffers", []):
            for offer in group["promotionalOffers"]:
                start, end = (datetime.fromisoformat(offer[k].replace("Z", "+00:00")) for k in ("startDate", "endDate"))
                if offer["discountSetting"]["discountPercentage"] == 0 and start <= now < end:
                    return True
    return False


def main() -> int:
    dry = os.environ.get("DRY_RUN") != "0"
    live = survivalists_free()
    print(f"The Survivalists şu an ücretsiz mi: {live}")
    if not live and not dry:
        print("Metin henüz doğru değil; hiçbir şey paylaşılmadı.", file=sys.stderr)
        return 1
    config = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    failures = 0
    for lang, key, secret in (("tr", "facebook_page_id", "FACEBOOK_PAGE_TOKEN"),
                              ("en", "facebook_en_page_id", "FACEBOOK_EN_PAGE_TOKEN")):
        page, token = str(config[key]), os.environ.get(secret, "").strip()
        ok, name = check_page(token, page)
        if not ok:
            failures += 1
            print(f"{lang}: {name}", file=sys.stderr)
            continue
        message = Path(ROOT / "oneoff" / f"metin-{lang}.txt").read_text(encoding="utf-8").strip()
        photo = Path(ROOT / "oneoff" / f"epic-oylama-{lang}.jpg").read_bytes()
        recent = graph_call("GET", f"{page}/posts", token, {"fields": "id,message", "limit": "10"})
        if "data" not in recent:
            failures += 1
            print(f"{name}: son gönderiler okunamadı: {error_text(recent)}", file=sys.stderr)
            continue
        first = message.splitlines()[0]
        old = [p["id"] for p in recent["data"] if str(p.get("message", "")).startswith(first)]
        if old:
            print(f"{name}: zaten paylaşılmış {old[0]}")
            continue
        if dry:
            print(f"{name}: hazır ({len(photo)} bayt görsel, {len(message)} karakter); prova, paylaşılmadı")
            continue
        result = graph_call("POST", f"{page}/photos", token, {"message": message, "published": "true"}, photo=photo)
        post = str(result.get("post_id") or "")
        if not post:
            failures += 1
            print(f"{name}: paylaşılamadı: {error_text(result)}", file=sys.stderr)
            continue
        check = graph_call("GET", post, token, {"fields": "permalink_url,is_published,message"})
        print(f"{name}: paylaşıldı {post} {check.get('permalink_url')} yayında={check.get('is_published')} "
              f"metin_aynı={check.get('message') == message}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
