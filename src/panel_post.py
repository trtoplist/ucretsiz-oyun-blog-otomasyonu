"""Share a post Recep wrote in the admin panel (picture, text in two languages, optional vote).

Not about one game and not on the blog: it goes straight to the chosen places. The panel's server checks
the admin, then starts .github/workflows/panel-post.yml with the post as JSON (PANEL_POST). Turkish text
goes to the Turkish Page, English text to the English Page and the Telegram channel. Telegram gets a
real poll; Facebook has no poll for Page posts in its API, so there the options become a numbered
list and people vote in the comments. Results go to data/panel_custom.json, one entry per place,
saved after each place; a place that already has the post is never sent it again.
"""
from __future__ import annotations

import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import requests

from .facebook_share import check_page, error_text, graph_call
from .telegram_share import CONFIG_PATH, telegram_call

RESULTS_PATH = Path(__file__).resolve().parents[1] / "data" / "panel_custom.json"
KEEP_DAYS = 90
IMAGE_HOST = "itkhvgsumbpyelnllkvc.supabase.co"
IMAGE_PATH = "/storage/v1/object/sign/panel-posts/"
MAX_IMAGE = 4 * 1024 * 1024
PLACES = {"tg": "en", "fb": "tr", "fb_en": "en"}  # place -> language of its text
UUID_RE = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")
VOTE = {"tr": "👇 Oyunu yorumlara yaz!", "en": "👇 Vote in the comments!"}
QUESTION = {"tr": "Senin seçimin hangisi?", "en": "Which one is your pick?"}
TEXT_LIMIT = 3000
CAPTION_LIMIT = 1024  # Telegram photo caption


def clean(value: Any, limit: int) -> str:
    return str(value).replace("\r\n", "\n").strip()[:limit] if isinstance(value, str) else ""


def read_post(raw: str) -> dict[str, Any]:
    data = json.loads(raw or "{}")
    if not isinstance(data, dict) or not UUID_RE.fullmatch(str(data.get("id") or "")):
        raise ValueError("geçersiz gönderi kimliği")
    places = data.get("channels")
    if not isinstance(places, list) or not places or any(p not in PLACES for p in places):
        raise ValueError("geçersiz paylaşım yeri")
    post: dict[str, Any] = {"id": data["id"], "channels": [p for p in PLACES if p in places]}
    for lang in ("tr", "en"):
        part = data.get(lang) if isinstance(data.get(lang), dict) else {}
        options = [clean(o, 100) for o in part.get("options") or [] if clean(o, 100)]
        if len(options) == 1 or len(options) > 10:
            raise ValueError("ankette 2-10 seçenek olmalı")
        image = clean(part.get("image"), 2000)
        url = urlparse(image)
        if image and not (url.scheme == "https" and url.netloc == IMAGE_HOST and url.path.startswith(IMAGE_PATH)):
            raise ValueError("geçersiz resim adresi")
        post[lang] = {"text": clean(part.get("text"), TEXT_LIMIT), "options": options, "image": image,
                      "question": clean(part.get("question"), 300) or QUESTION[lang]}
    if any(not post[PLACES[p]]["text"] for p in post["channels"]):
        raise ValueError("seçilen yerin dilinde metin yok")
    return post


def download(url: str) -> bytes:
    response = requests.get(url, timeout=30, allow_redirects=False)
    response.raise_for_status()
    if not response.content.startswith(b"\xff\xd8\xff") or len(response.content) > MAX_IMAGE:
        raise ValueError("resim JPEG değil ya da çok büyük")
    return response.content


def unsure(error: str) -> str:
    """No answer is not the same as not shared, so the panel must say to look before trying again."""
    return "Yanıt gelmedi, gönderi gitmiş olabilir. Tekrar denemeden önce sayfaya bak." if "network error" in error else error[:200]


def facebook_text(part: dict[str, Any], lang: str) -> str:
    if not part["options"]:
        return part["text"]
    marks = ["1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣", "6️⃣", "7️⃣", "8️⃣", "9️⃣", "🔟"]
    return "\n\n".join([part["text"], "\n".join(f"{m} {o}" for m, o in zip(marks, part["options"])), VOTE[lang]])


def to_facebook(place: str, part: dict[str, Any], photo: bytes | None, config: dict[str, Any], dry_run: bool) -> dict[str, Any]:
    prefix, secret = ("facebook_en_", "FACEBOOK_EN_PAGE_TOKEN") if place == "fb_en" else ("facebook_", "FACEBOOK_PAGE_TOKEN")
    page_id, token = str(config.get(f"{prefix}page_id") or ""), os.environ.get(secret, "").strip()
    if not page_id.isdigit() or not token:
        return {"ok": False, "error": "Facebook anahtarı ya da sayfa kimliği eksik"}
    ok, detail = check_page(token, page_id)
    if not ok:
        print(f"Facebook güvenlik denetimi: {detail}", file=sys.stderr)
        return {"ok": False, "error": "Facebook anahtarı bu sayfaya ait değil"}
    message = facebook_text(part, PLACES[place])
    if dry_run:
        return {"ok": True, "dry_run": True}
    if photo:
        result = graph_call("POST", f"{page_id}/photos", token, {"message": message, "published": "true"}, photo=photo)
    else:
        result = graph_call("POST", f"{page_id}/feed", token, {"message": message})
    post_id = str(result.get("post_id") or result.get("id") or "")
    if not post_id:
        return {"ok": False, "error": unsure(error_text(result))}
    return {"ok": True, "url": f"https://www.facebook.com/{post_id}"}


def to_telegram(part: dict[str, Any], photo: bytes | None, config: dict[str, Any], dry_run: bool) -> dict[str, Any]:
    token, chat = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip(), str(config.get("telegram_chat_id") or "")
    if not token or not chat:
        return {"ok": False, "error": "Telegram anahtarı ya da kanal eksik"}
    if photo and len(part["text"].encode("utf-16-le")) // 2 > CAPTION_LIMIT:
        return {"ok": False, "error": f"Telegram'da resimli gönderinin metni en fazla {CAPTION_LIMIT} karakter olabilir"}
    if dry_run:
        return {"ok": True, "dry_run": True}
    # No parse_mode: the text goes out exactly as written.
    if photo:
        result = telegram_call(token, "sendPhoto", {"chat_id": chat, "caption": part["text"]}, photo=photo)
    else:
        result = telegram_call(token, "sendMessage", {"chat_id": chat, "text": part["text"]})
    if not result.get("ok"):
        return {"ok": False, "error": unsure(str(result.get("description") or "bilinmeyen hata"))}
    done = {"ok": True, "url": f"https://t.me/{chat.lstrip('@')}/{(result.get('result') or {}).get('message_id', '')}"}
    if part["options"]:
        poll = telegram_call(token, "sendPoll", {"chat_id": chat, "question": part["question"],
                                                 "options": [{"text": o} for o in part["options"]], "is_anonymous": True})
        if not poll.get("ok"):
            done["warning"] = "Gönderi gitti ama anket eklenemedi: " + str(poll.get("description") or "")[:150]
    return done


def load_results() -> dict[str, Any]:
    try:
        data = json.loads(RESULTS_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) and isinstance(data.get("posts"), dict) else {"posts": {}}
    except (OSError, ValueError):
        return {"posts": {}}


def save_results(data: dict[str, Any], now: datetime) -> None:
    cutoff = (now - timedelta(days=KEEP_DAYS)).isoformat()
    data["posts"] = {k: v for k, v in data["posts"].items() if str(v.get("at", "")) >= cutoff}
    RESULTS_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = RESULTS_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    os.replace(tmp, RESULTS_PATH)


def main() -> int:
    dry_run = os.environ.get("DRY_RUN") == "1"
    config = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    try:
        post = read_post(os.environ.get("PANEL_POST", ""))
    except ValueError as exc:
        print(f"Panelden gelen gönderi geçersiz: {exc}", file=sys.stderr)
        return 2
    now = datetime.now(timezone.utc)
    results = load_results()
    record = results["posts"].setdefault(post["id"], {"places": {}})
    record["at"] = now.isoformat()
    photos: dict[str, bytes] = {}
    failures = 0
    for place in post["channels"]:
        if (record["places"].get(place) or {}).get("ok"):
            print(f"{place}: zaten paylaşılmış, atlandı")
            continue
        part = post[PLACES[place]]
        try:
            if part["image"] and part["image"] not in photos:
                photos[part["image"]] = download(part["image"])
            photo = photos.get(part["image"])
            result = to_telegram(part, photo, config, dry_run) if place == "tg" else to_facebook(place, part, photo, config, dry_run)
        except (requests.RequestException, ValueError) as exc:
            result = {"ok": False, "error": f"Resim alınamadı ({type(exc).__name__})"}
        failures += not result["ok"]
        print(f"{place}: {json.dumps(result, ensure_ascii=False)}")
        if not dry_run:
            record["places"][place] = result
            save_results(results, now)  # after each place: a later crash must not hide what went out
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
