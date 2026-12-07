"""Share newly published Blogger posts to ONE Facebook Page (Turkish only).

Runs in the same workflow as src/telegram_share.py (started by cron-job.org every 2 hours). It reads
the blog's live posts, and posts each one not yet in data/facebook_sent.json to the Page as a photo
(the cover with the store badge) with a Turkish caption, hashtags and the blog link.

Safety: the only Page this code ever writes to is config.json's facebook_page_id. The token in the
FACEBOOK_PAGE_TOKEN secret is a Page access token; before posting, the code asks Facebook which Page
the token belongs to and stops if it is not exactly that Page. No other Page or group is touched.
With the FACEBOOK_APP_SECRET secret set (and "Require App Secret" on in the Meta app), every call
also carries appsecret_proof, so a leaked Page token alone cannot be used to post.

The first run only records the posts that are already live, so the Page is not flooded with old
posts. A shared timed offer that ends within 24 hours gets one "son şans" post.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import requests

from .store_badge import cover_with_badge
from .telegram_share import end_time, live_posts, parse_post

ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = ROOT / "config.json"
SENT_PATH = ROOT / "data" / "facebook_sent.json"
GRAPH = "https://graph.facebook.com/v27.0"
MAX_PER_RUN = 3
REMINDER_WINDOW = timedelta(hours=24)
REMINDER_MIN_AGE = timedelta(hours=6)
TR_TZ = ZoneInfo("Europe/Istanbul")
MONTHS = ["Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran", "Temmuz", "Ağustos", "Eylül",
          "Ekim", "Kasım", "Aralık"]
# "<Store>'da" with the right Turkish suffix, and the store's hashtag.
STORE_LOCATIVE = {"steam": "Steam'de", "epic games": "Epic Games'te", "gog": "GOG'da"}
STORE_TAG = {"steam": "#Steam", "epic games": "#EpicGames", "gog": "#GOG"}
BASE_TAGS = ["#BedavaOyun", "#ÜcretsizOyun"]
TAIL_TAGS = ["#PCOyun", "#OyunFırsatı"]


def tr_date(moment: datetime) -> str:
    local = moment.astimezone(TR_TZ)
    return f"{local.day} {MONTHS[local.month - 1]} {local.year}, {local:%H:%M}"


def game_hashtag(title: str) -> str:
    words = re.findall(r"[0-9A-Za-zÇĞİÖŞÜçğıöşü]+", title)
    tag = "".join(w[:1].upper() + w[1:] for w in words)
    return f"#{tag}" if 2 <= len(tag) <= 40 and not tag.isdigit() else ""


def hashtags(info: dict[str, str]) -> str:
    store = info.get("store", "").strip().lower()
    tags = list(BASE_TAGS)
    if STORE_TAG.get(store):
        tags.append(STORE_TAG[store])
    tags += TAIL_TAGS
    game = game_hashtag(info.get("title", ""))
    if game and game not in tags:
        tags.append(game)
    return " ".join(tags)


def build_message(info: dict[str, str]) -> str:
    store = info.get("store", "").strip()
    where = STORE_LOCATIVE.get(store.lower(), f"{store} mağazasında" if store else "")
    free_to_play = info.get("timed") == "0"
    lines = ["🚨 BEDAVA OYUN ALARMI! 🚨", ""]
    lines.append(f"🎮 {info['title']} şu an {where} tamamen ÜCRETSİZ!".replace("  ", " "))
    if info.get("price"):
        lines.append(f"💸 Normal fiyatı {info['price']}, bugün 0 ₺ 🔥")
    end = end_time(info)
    if end:
        lines.append(f"⏰ Son gün: {tr_date(end)} (TR saati)")
    elif free_to_play:
        lines.append("⏰ Süresiz ücretsiz (Free to Play)")
    else:
        lines.append("⏰ Sınırlı süre, kaçırma!")
    lines.append("Hesabına ekle, dilediğin zaman oyna ✅" if free_to_play
                 else "Bir kez al, sonsuza kadar senin kalsın ✅")
    lines += ["", f"👉 Nasıl alınır: {info['url']}", "", "Arkadaşını etiketle, o da kaçırmasın 👇", "",
              hashtags(info)]
    return "\n".join(lines)


def build_reminder(info: dict[str, str], now: datetime) -> str:
    end = end_time(info)
    assert end is not None
    left = end - now
    hours = int(left.total_seconds() // 3600)
    remaining = "1 saatten az" if hours < 1 else f"yaklaşık {hours} saat"
    return "\n".join([
        "⏰ SON ŞANS! Bedava oyun bitiyor ⏰", "",
        f"🎮 {info['title']} için {remaining} kaldı!",
        f"Son gün: {tr_date(end)} (TR saati)", "",
        "Hâlâ almadıysan hemen al, sonsuza kadar senin kalsın ✅",
        f"👉 Nasıl alınır: {info['url']}", "",
        hashtags(info),
    ])


def auth_params(token: str) -> dict[str, str]:
    """access_token, plus appsecret_proof when the app secret is configured."""
    params = {"access_token": token}
    secret = os.environ.get("FACEBOOK_APP_SECRET", "").strip()
    if secret:
        params["appsecret_proof"] = hmac.new(secret.encode(), token.encode(), hashlib.sha256).hexdigest()
    return params


def graph_call(method: str, path: str, token: str, data: dict[str, Any] | None = None,
               photo: bytes | None = None) -> dict[str, Any]:
    """Call the Graph API. Errors are reported without the request, which holds the token."""
    url = f"{GRAPH}/{path}"
    try:
        if method == "GET":
            response = requests.get(url, params={**(data or {}), **auth_params(token)}, timeout=30)
        else:
            files = {"source": ("cover.jpg", photo, "image/jpeg")} if photo is not None else None
            response = requests.post(url, data={**(data or {}), **auth_params(token)}, files=files, timeout=90)
        payload = response.json()
    except (requests.RequestException, ValueError) as exc:
        return {"error": {"message": f"network error {type(exc).__name__}"}}
    return payload if isinstance(payload, dict) else {"error": {"message": "unexpected response"}}


def error_text(result: dict[str, Any]) -> str:
    error = result.get("error")
    if isinstance(error, dict):
        return f"{error.get('message', 'unknown error')} (code {error.get('code', '?')})"
    return "unknown error"


def check_page(token: str, page_id: str) -> tuple[bool, str]:
    """The token must belong to exactly the configured Page; anything else stops the run."""
    me = graph_call("GET", "me", token, {"fields": "id,name"})
    if str(me.get("id") or "") != page_id:
        return False, (f"belirteç {page_id} sayfasına ait değil (Facebook yanıtı: "
                       f"{me.get('id') or error_text(me)}); hiçbir şey paylaşılmadı")
    return True, str(me.get("name") or page_id)


def publish(token: str, page_id: str, info: dict[str, str], message: str) -> tuple[bool, str]:
    """Photo post with the badged cover; falls back to a link post. Always to page_id only."""
    if info.get("image"):
        badged = cover_with_badge(info["image"], info.get("store", ""))
        result: dict[str, Any] = {}
        if badged:
            result = graph_call("POST", f"{page_id}/photos", token, {"message": message, "published": "true"}, photo=badged)
            if not (result.get("post_id") or result.get("id")):
                print(f"Rozetli görsel paylaşılamadı, orijinal görsel deneniyor: {error_text(result)}")
        if not (result.get("post_id") or result.get("id")):
            result = graph_call("POST", f"{page_id}/photos", token,
                                {"message": message, "url": info["image"], "published": "true"})
        if result.get("post_id") or result.get("id"):
            return True, str(result.get("post_id") or result.get("id"))
        print(f"Fotoğraflı paylaşım olmadı, bağlantılı gönderi deneniyor: {error_text(result)}")
    result = graph_call("POST", f"{page_id}/feed", token, {"message": message, "link": info["url"]})
    if result.get("id"):
        return True, str(result["id"])
    return False, error_text(result)


def save_state(state: dict[str, Any]) -> None:
    SENT_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = SENT_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, SENT_PATH)


def https_url(url: str) -> str:
    return "https://" + url.split("://", 1)[-1]


def send_reminders(token: str, page_id: str, posts: list[dict[str, Any]], sent: dict[str, Any],
                   state: dict[str, Any], now: datetime, dry_run: bool) -> int:
    failures = 0
    for post in posts:
        record = sent.get(str(post["id"]))
        if not isinstance(record, dict) or record.get("baseline") or record.get("reminded_at"):
            continue
        try:
            shared_at = datetime.fromisoformat(str(record.get("sent_at") or ""))
        except ValueError:
            continue
        if now - shared_at < REMINDER_MIN_AGE:
            continue
        info = parse_post(post)
        end = end_time(info)
        if end is None or not (now < end <= now + REMINDER_WINDOW):
            continue
        info["url"] = str(record.get("url") or "") or https_url(info["url"])
        text = build_reminder(info, now)
        if dry_run:
            print(f"--- SON ŞANS: {info['title']}\n{text}\n")
            continue
        result = graph_call("POST", f"{page_id}/feed", token, {"message": text, "link": info["url"]})
        if result.get("id"):
            record["reminded_at"] = now.isoformat()
            save_state(state)
            print(f"Facebook son şans gönderisi paylaşıldı: {info['title']}")
        else:
            failures += 1
            print(f"Facebook son şans gönderisi paylaşılamadı ({info['title']}): {error_text(result)}", file=sys.stderr)
    return failures


def main(argv: list[str] | None = None, service: Any = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    dry_run = "--dry-run" in args or os.environ.get("DRY_RUN") == "1"
    config = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    page_id = str(config.get("facebook_page_id") or "").strip()
    if not config.get("facebook_enabled") or not page_id.isdigit():
        print("Facebook paylaşımı kapalı (config.json: facebook_enabled / facebook_page_id).")
        return 0
    token = os.environ.get("FACEBOOK_PAGE_TOKEN", "").strip()
    blog_id = os.environ.get("BLOGGER_BLOG_ID", "").strip()
    if not token and not dry_run:
        print("FACEBOOK_PAGE_TOKEN secret'ı yok; Facebook paylaşımı atlandı.")
        return 0
    if not blog_id:
        print("BLOGGER_BLOG_ID secret eksik.", file=sys.stderr)
        return 2
    if token:
        ok, detail = check_page(token, page_id)
        if not ok:
            print(f"Facebook güvenlik denetimi: {detail}", file=sys.stderr)
            return 1
        print(f"Facebook sayfası doğrulandı: {detail}")
    if service is None:
        from .pipeline import blogger_service
        service = blogger_service()
    posts = live_posts(service, blog_id)
    now_dt = datetime.now(timezone.utc)

    if os.environ.get("FACEBOOK_TEST_LATEST") == "1":
        newest = max(posts, key=lambda p: str(p.get("published") or ""), default=None)
        if newest is None:
            print("Blogda yayındaki yazı yok; örnek paylaşılamadı.", file=sys.stderr)
            return 1
        info = parse_post(newest)
        info["url"] = https_url(info["url"])
        message = build_message(info)
        print(f"ÖRNEK: {info['title']}\n{message}")
        if dry_run:
            return 0
        ok, detail = publish(token, page_id, info, message)
        print("Örnek Facebook'ta paylaşıldı." if ok else f"Facebook hatası: {detail}")
        return 0 if ok else 1

    if not SENT_PATH.exists():
        if dry_run:
            print(f"KURU ÇALIŞTIRMA: ilk kurulum {len(posts)} eski yazıyı paylaşılmış sayardı.")
        else:
            save_state({"initialized_at": now_dt.isoformat(), "page_id": page_id, "sent": {
                str(p["id"]): {"title": str(p.get("title") or ""), "baseline": True} for p in posts}})
            print(f"İlk kurulum: {len(posts)} yayındaki yazı paylaşılmış sayıldı; sayfaya eski yazı atılmadı.")
        return 0

    state = json.loads(SENT_PATH.read_text(encoding="utf-8"))
    sent: dict[str, Any] = state.setdefault("sent", {})
    pending = sorted((p for p in posts if str(p["id"]) not in sent), key=lambda p: str(p.get("published") or ""))
    failures = 0
    for post in pending[:MAX_PER_RUN]:
        info = parse_post(post)
        if not re.match(r"https?://", info["url"]):
            continue
        info["url"] = https_url(info["url"])
        message = build_message(info)
        if dry_run:
            print(f"--- {info['title']}\n{message}\n")
            continue
        ok, detail = publish(token, page_id, info, message)
        if ok:
            sent[info["id"]] = {"title": info["title"], "url": info["url"], "sent_at": now_dt.isoformat(), "post_id": detail}
            save_state(state)
            print(f"Facebook'ta paylaşıldı: {info['title']}")
        else:
            failures += 1
            print(f"Facebook hatası ({info['title']}): {detail}", file=sys.stderr)
    if not pending:
        print("Facebook'ta paylaşılacak yeni blog yazısı yok.")
    failures += send_reminders(token, page_id, posts, sent, state, now_dt, dry_run)
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
