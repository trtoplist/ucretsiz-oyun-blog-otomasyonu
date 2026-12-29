"""Share newly published Blogger posts to the Telegram channel (English only).

Blogger has no "post published" webhook, so the workflow (started from cron-job.org every 2 hours)
polls the blog. It reads the blog's live posts through the Blogger API, sends each post that is not
yet in data/telegram_sent.json to the channel as a photo with an English caption and a button to
the blog post, and records it so it is never sent twice.

The first run only records the posts that are already live and sends nothing, so the channel is
not flooded with old posts. A shared offer that ends within 24 hours gets one "last chance"
reply in the channel. Data for the caption comes from the hidden .fgd-meta block that
src/pipeline.py writes into every draft; posts without it get a shorter caption.
"""
from __future__ import annotations

import html
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import requests

from .common import clean_html
from .store_badge import cover_with_badge

ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = ROOT / "config.json"
SENT_PATH = ROOT / "data" / "telegram_sent.json"
ORIGINALS_PATH = ROOT / "data" / "originals.json"
API = "https://api.telegram.org/bot{token}/{method}"
CAPTION_LIMIT = 1024  # Telegram limit for photo captions
MAX_PER_RUN = 5
LIVE_POSTS_TO_CHECK = 20
REMINDER_WINDOW = timedelta(hours=24)  # "last chance" post when this little time is left
REMINDER_MIN_AGE = timedelta(hours=6)  # never right after the post itself was shared


class PostParser(HTMLParser):
    """Collects the .fgd-meta attributes and the first image of a post body."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.meta: dict[str, str] = {}
        self.first_image = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {key: value or "" for key, value in attrs}
        if tag == "div" and "fgd-meta" in values.get("class", "").split() and not self.meta:
            self.meta = {key[5:]: value for key, value in values.items() if key.startswith("data-")}
        elif tag == "img" and not self.first_image:
            self.first_image = values.get("src", "")


def parse_post(post: dict[str, Any]) -> dict[str, str]:
    parser = PostParser()
    parser.feed(str(post.get("content") or ""))
    meta = dict(parser.meta)
    timed_old = ""
    title = meta.get("title") or re.split(r"\s+\|\s+", str(post.get("title") or ""))[0].strip()
    store = meta.get("store", "")
    if not meta:
        # Posts drafted before the bilingual format: "<Game> ücretsiz: <Store> fırsatı" (Turkish).
        old = re.fullmatch(r"(.+?)\s+ücretsiz:\s+(.+?)\s+fırsatı", title, flags=re.I)
        if old:
            title, store = old.group(1).strip(), old.group(2).strip()
        labels = post.get("labels") if isinstance(post.get("labels"), list) else []
        known = {"steam": "Steam", "epic games": "Epic Games", "gog": "GOG"}
        store = store or next((known[str(l).lower()] for l in labels if str(l).lower() in known), "")
        lowered = {str(l).lower() for l in labels}
        timed_old = "0" if "süresiz ücretsiz" in lowered else ("1" if "süreli kampanya" in lowered else "")
    image = meta.get("image") or parser.first_image
    images = post.get("images") if isinstance(post.get("images"), list) else []
    if not image and images and isinstance(images[0], dict):
        image = str(images[0].get("url") or "")
    if not re.fullmatch(r"https://[^\s\"'<>]+", image):
        image = ""  # Telegram fetches the photo by URL: only plain https URLs
    return {
        "id": str(post.get("id") or ""),
        "url": str(post.get("url") or ""),
        "published": str(post.get("published") or ""),
        "title": title,
        "store": store,
        "price": meta.get("price", ""),
        "end": meta.get("end", ""),
        "timed": meta.get("timed", "") or (timed_old if not meta else ""),
        "image": image,
        "desc_en": meta.get("desc-en", ""),
        "desc_tr": turkish_description(str(post.get("content") or "")),
        "steam_app": steam_app_id(str(post.get("content") or "")),
        # Steam Free Weekend posts (play free for a few days, not keep): see src/pipeline.py meta_block
        "kind": meta.get("kind", ""),
        "start": meta.get("start", ""),
        "sale_price": meta.get("sale-price", ""),
        "discount": meta.get("discount", ""),
    }


def wanted_on(post: dict[str, Any], channel: str) -> bool:
    """False when the post was approved in the panel for other places only (src/panel_publish.py).

    channel: "tg", "fb" (Turkish Page) or "fb_en". Posts without a choice go everywhere, as always.
    """
    parser = PostParser()
    parser.feed(str(post.get("content") or ""))
    return "channels" not in parser.meta or channel in parser.meta["channels"].split()


def steam_app_id(content: str) -> str:
    match = re.search(r"https://store\.steampowered\.com/app/(\d+)", content)
    return match.group(1) if match else ""


def turkish_description(content: str) -> str:
    """The "Oyun hakkında" paragraph of a post, used when the post has no English text."""
    match = re.search(r"<h2[^>]*>\s*Oyun hakkında\s*</h2>\s*<p[^>]*>(.*?)</p>", html.unescape(content), flags=re.I | re.S)
    return clean_html(match.group(1)) if match else ""


def ensure_english_description(info: dict[str, str]) -> None:
    """Posts drafted before the bilingual format only have Turkish text: translate it for the caption."""
    if info.get("desc_en"):
        return
    if info.get("steam_app"):
        # Steam has the store's own English text: better than a machine translation.
        try:
            from .common import clean_store_description, get_json
            payload = get_json("https://store.steampowered.com/api/appdetails",
                               params={"appids": info["steam_app"], "l": "english"})
            data = ((payload or {}).get(info["steam_app"]) or {}).get("data") or {}
            info["desc_en"] = clean_store_description(data.get("short_description"))[:600]
        except (requests.RequestException, ValueError, AttributeError, TypeError) as exc:
            print(f"Steam İngilizce açıklaması alınamadı: {type(exc).__name__}")
    if not info.get("desc_en") and info.get("desc_tr"):
        from .pipeline import english_description
        info["desc_en"], _ = english_description(info["desc_tr"], 0)
    if not info.get("desc_en"):
        print(f"Uyarı: İngilizce açıklama bulunamadı ({info.get('title')}); "
              f"Türkçe paragraf {'var' if info.get('desc_tr') else 'yok'}.")


def availability(info: dict[str, str]) -> str:
    end = end_time(info)
    if end:
        return "Until " + end.astimezone(timezone.utc).strftime("%d %b %Y, %H:%M UTC")
    if info.get("timed") == "0":
        return "Free to Play"
    return "Limited Time"


def start_time(info: dict[str, str]) -> datetime | None:
    return end_time({"end": info.get("start", "")})


def build_free_weekend_caption(info: dict[str, str]) -> str:
    esc = html.escape
    end = end_time(info)
    until = end.astimezone(timezone.utc).strftime("%a, %b %d, %H:%M UTC") if end else "the end of the free weekend"
    lines = [
        f"🎮 <b>{esc(info.get('store') or 'STEAM').upper()} FREE WEEKEND</b> (play free, not keep)", "",
        f"🕹️ <b>{esc(info['title'])}</b>",
        f"⏳ <b>Free to play until:</b> {esc(until)}",
        "⚠️ <b>Temporary:</b> this is NOT a giveaway. You can play the full game for free until then, "
        "but it will NOT stay in your library afterwards.",
    ]
    if info.get("sale_price") and info.get("discount") and info.get("price"):
        lines.append(f"💰 <b>Want to keep it?</b> On sale: <s>{esc(info['price'])}</s> ➔ "
                     f"<b>{esc(info['sale_price'])}</b> (-{esc(info['discount'])}%)")
    lines += ["", "▶️ Open the store page, click <b>Play Game</b> and install it."]
    caption = "\n".join(lines)
    desc = re.sub(r"\s+", " ", info.get("desc_en", "")).strip()
    room = CAPTION_LIMIT - len(caption) - 40
    if desc and room > 80:
        if len(desc) > room:
            desc = desc[:room].rsplit(" ", 1)[0].rstrip(".,;: ") + "…"
        caption += f"\n\n📝 <i>{esc(desc)}</i>"
    return caption


def build_caption(info: dict[str, str]) -> str:
    if info.get("kind") == "free_weekend":
        return build_free_weekend_caption(info)
    esc = html.escape
    store = info.get("store", "")
    heading = f"{info['title']} ({store})" if store else info["title"]
    lines = ["🎁 <b>100% FREE GAME ALERT</b>", "", f"🎮 <b>{esc(heading)}</b>"]
    if info.get("price"):
        lines.append(f"🏷️ <b>Price:</b> <s>{esc(info['price'])}</s> ➔ <b>FREE</b> (100% OFF)")
    elif info.get("timed") == "0":
        lines.append("🏷️ <b>Price:</b> <b>FREE</b>")
    lines.append(f"🖥️ <b>Platform:</b> PC{', ' + esc(store) if store else ''}")
    lines.append(f"⏳ <b>Availability:</b> {esc(availability(info))}")
    caption = "\n".join(lines)
    desc = re.sub(r"\s+", " ", info.get("desc_en", "")).strip()
    if desc:
        room = CAPTION_LIMIT - len(caption) - 40
        if len(desc) > room:
            desc = desc[: max(room, 0)].rsplit(" ", 1)[0].rstrip(".,;: ") + "…"
        if desc:
            caption += f"\n\n📝 <i>{esc(desc)}</i>"
    return caption


def keyboard(url: str, free_weekend: bool = False) -> dict[str, Any]:
    text = "🎮 How to Play Free" if free_weekend else "🎁 Claim Free Game"
    return {"inline_keyboard": [[{"text": text, "url": url}]]}


def telegram_call(token: str, method: str, payload: dict[str, Any],
                  photo: bytes | None = None) -> dict[str, Any]:
    """Call the Bot API. Errors are reported without the URL, which contains the token.

    With photo, the image is uploaded as a file (multipart) instead of passing a URL.
    """
    url = API.format(token=token, method=method)
    try:
        if photo is not None:
            form = {key: json.dumps(value) if isinstance(value, dict) else str(value) for key, value in payload.items()}
            response = requests.post(url, data=form, files={"photo": ("cover.jpg", photo, "image/jpeg")}, timeout=60)
        else:
            response = requests.post(url, json=payload, timeout=30)
        data = response.json()
    except (requests.RequestException, ValueError) as exc:
        return {"ok": False, "description": f"network error {type(exc).__name__}"}
    return data if isinstance(data, dict) else {"ok": False, "description": "unexpected response"}


def send_post(token: str, chat_id: str, info: dict[str, str]) -> tuple[bool, str]:
    caption = build_caption(info)
    if info.get("image"):
        common = {"chat_id": chat_id, "caption": caption, "parse_mode": "HTML",
                  "reply_markup": keyboard(info["url"], info.get("kind") == "free_weekend")}
        badged = cover_with_badge(info["image"], info.get("store", ""))
        result = {"ok": False}
        if badged:
            result = telegram_call(token, "sendPhoto", common, photo=badged)
            if not result.get("ok"):
                print(f"Rozetli görsel gönderilemedi, orijinal görsel deneniyor: {result.get('description')}")
        if not result.get("ok"):
            result = telegram_call(token, "sendPhoto", {**common, "photo": info["image"]})
        if result.get("ok"):
            return True, str((result.get("result") or {}).get("message_id", ""))
        print(f"Fotoğraf gönderilemedi, metin olarak deneniyor: {result.get('description')}")
    result = telegram_call(token, "sendMessage", {
        "chat_id": chat_id, "text": caption, "parse_mode": "HTML",
        "reply_markup": keyboard(info["url"], info.get("kind") == "free_weekend"),
    })
    if result.get("ok"):
        return True, str((result.get("result") or {}).get("message_id", ""))
    return False, str(result.get("description") or "unknown error")


def end_time(info: dict[str, str]) -> datetime | None:
    try:
        end = datetime.fromisoformat(info["end"]) if info.get("end") else None
    except ValueError:
        return None
    if end is not None and end.tzinfo is None:
        end = end.replace(tzinfo=timezone.utc)
    return end


def build_reminder(info: dict[str, str], now: datetime) -> str:
    end = end_time(info)
    assert end is not None
    store = info.get("store", "")
    heading = f"{info['title']} ({store})" if store else info["title"]
    hours = max(1, int((end - now).total_seconds() // 3600))
    left = "less than 1 hour" if end - now < timedelta(hours=1) else f"about {hours} hour{'s' if hours != 1 else ''}"
    return "\n".join([
        "⏰ <b>LAST CHANCE: FREE GAME ENDING SOON</b>",
        "",
        f"🎮 <b>{html.escape(heading)}</b>",
        f"⌛ Free until <b>{end.astimezone(timezone.utc).strftime('%d %b %Y, %H:%M UTC')}</b> ({left} left).",
        "",
        "Claim it now and keep it forever 👇",
    ])


def send_reminders(token: str, chat_id: str, posts: list[dict[str, Any]], sent: dict[str, Any],
                   state: dict[str, Any], now: datetime, dry_run: bool) -> int:
    """Post one "last chance" message for shared timed offers that end within REMINDER_WINDOW."""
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
        if end is None or not (now < end <= now + REMINDER_WINDOW) or info.get("kind") == "free_weekend":
            continue  # no "keep it forever" reminder for a free weekend
        url = str(record.get("url") or "") or "https://" + info["url"].split("://", 1)[-1]
        text = build_reminder(info, now)
        if dry_run:
            print(f"--- SON GÜN: {info['title']}\n{text}\n")
            continue
        payload: dict[str, Any] = {"chat_id": chat_id, "text": text, "parse_mode": "HTML",
                                   "reply_markup": keyboard(url)}
        if str(record.get("message_id") or "").isdigit():
            payload["reply_parameters"] = {"message_id": int(record["message_id"]), "allow_sending_without_reply": True}
        result = telegram_call(token, "sendMessage", payload)
        if result.get("ok"):
            record["reminded_at"] = now.isoformat()
            save_state(state)
            print(f"Son gün hatırlatması gönderildi: {info['title']}")
        else:
            failures += 1
            print(f"Son gün hatırlatması gönderilemedi ({info['title']}): {result.get('description')}", file=sys.stderr)
    return failures


def live_posts(service: Any, blog_id: str) -> list[dict[str, Any]]:
    response = service.posts().list(
        blogId=blog_id, status="LIVE", orderBy="PUBLISHED", maxResults=LIVE_POSTS_TO_CHECK,
        fetchBodies=True, fetchImages=True,
    ).execute(num_retries=3)
    items = response.get("items") if isinstance(response, dict) else None
    return [item for item in (items or []) if isinstance(item, dict) and item.get("id")]


def is_damaged(content: str) -> bool:
    """Empty body, or the hidden fgd-meta block gone (Blogger's editor drops it at times)."""
    parser = PostParser()
    parser.feed(content or "")
    return not (content or "").strip() or not parser.meta


def restore_damaged_posts(service: Any, blog_id: str, posts: list[dict[str, Any]], skip: set[str],
                          dry_run: bool = False) -> int:
    """Put the bot's own body back into new posts that Blogger published empty or without fgd-meta.

    Runs before any sharing (Telegram is the first step of the job), so the Facebook steps, which
    read the posts again, also see the repaired body. Returns the number of posts that could not be
    repaired: those are left out of sharing until someone fixes them in Blogger.
    """
    try:
        originals = json.loads(ORIGINALS_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        originals = {}
    broken = 0
    for post in posts:
        post_id = str(post.get("id") or "")
        if post_id in skip or not is_damaged(str(post.get("content") or "")):
            continue
        original = originals.get(post_id) if isinstance(originals, dict) else None
        content = str((original or {}).get("content") or "")
        if not content:
            if not str(post.get("content") or "").strip():
                post["_empty"] = True
                broken += 1
                print(f"Uyarı: yazının gövdesi boş ve özgün kopyası yok; paylaşılmadı: {post.get('title')}",
                      file=sys.stderr)
            continue
        if dry_run:
            print(f"KURU ÇALIŞTIRMA: yazı onarılırdı: {post.get('title')}")
        else:
            service.posts().patch(blogId=blog_id, postId=post_id, body={"content": content}).execute(num_retries=3)
            print(f"Blogger'da bozulan yazı onarıldı: {post.get('title')}")
        post["content"] = content
    return broken


def save_state(state: dict[str, Any]) -> None:
    SENT_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = SENT_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, SENT_PATH)


def main(argv: list[str] | None = None, service: Any = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    dry_run = "--dry-run" in args or os.environ.get("DRY_RUN") == "1"
    config = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    chat_id = str(config.get("telegram_chat_id") or "").strip()
    if not config.get("telegram_enabled") or not chat_id:
        print("Telegram paylaşımı kapalı (config.json: telegram_enabled / telegram_chat_id).")
        return 0
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    blog_id = os.environ.get("BLOGGER_BLOG_ID", "").strip()
    if not blog_id or (not token and not dry_run):
        print("TELEGRAM_BOT_TOKEN veya BLOGGER_BLOG_ID secret eksik.", file=sys.stderr)
        return 2
    if service is None:
        from .pipeline import blogger_service
        service = blogger_service()
    posts = live_posts(service, blog_id)
    now_dt = datetime.now(timezone.utc)
    now = now_dt.isoformat()

    if os.environ.get("TEST_LATEST") == "1":
        # Manual format check: send the newest live post once, without touching the sent list.
        newest = max(posts, key=lambda p: str(p.get("published") or ""), default=None)
        if newest is None:
            print("Blogda yayındaki yazı yok; örnek gönderilemedi.", file=sys.stderr)
            return 1
        info = parse_post(newest)
        ensure_english_description(info)
        info["url"] = "https://" + info["url"].split("://", 1)[-1]
        print(f"ÖRNEK: {info['title']} → {info['url']}\n{build_caption(info)}")
        if dry_run:
            return 0
        ok, detail = send_post(token, chat_id, info)
        print("Örnek gönderildi." if ok else f"Telegram hatası: {detail}")
        return 0 if ok else 1

    if not SENT_PATH.exists():
        state = {"initialized_at": now, "sent": {
            str(p["id"]): {"title": str(p.get("title") or ""), "baseline": True} for p in posts}}
        if dry_run:
            print(f"KURU ÇALIŞTIRMA: ilk kurulum {len(posts)} eski yazıyı gönderilmiş sayardı.")
        else:
            save_state(state)
            print(f"İlk kurulum: {len(posts)} yayındaki yazı gönderilmiş sayıldı; kanala eski yazı atılmadı.")
        return 0

    state = json.loads(SENT_PATH.read_text(encoding="utf-8"))
    sent: dict[str, Any] = state.setdefault("sent", {})
    failures = restore_damaged_posts(service, blog_id, posts, set(sent), dry_run)
    pending = [p for p in posts if str(p["id"]) not in sent and not p.get("_empty") and wanted_on(p, "tg")]
    pending.sort(key=lambda p: str(p.get("published") or ""))  # oldest first, so the channel reads in order
    for post in pending[:MAX_PER_RUN]:
        info = parse_post(post)
        if not re.match(r"https?://", info["url"]):
            continue
        info["url"] = "https://" + info["url"].split("://", 1)[1]  # Blogger may report http:// links
        ensure_english_description(info)
        if dry_run:
            print(f"--- {info['title']} → {info['url']}\n{build_caption(info)}\n")
            continue
        ok, detail = send_post(token, chat_id, info)
        if ok:
            sent[info["id"]] = {"title": info["title"], "url": info["url"], "sent_at": now, "message_id": detail}
            save_state(state)  # persist after each message: a later crash must not repost it
            print(f"Telegram'a gönderildi: {info['title']}")
        else:
            failures += 1
            print(f"Telegram hatası ({info['title']}): {detail}", file=sys.stderr)
    if not pending:
        print("Telegram'a gönderilecek yeni blog yazısı yok.")
    failures += send_reminders(token, chat_id, posts, sent, state, now_dt, dry_run)
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
