"""Steam Free Weekends: share them ONLY to the Telegram channel and the English Facebook Page.

A Steam Free Weekend lets everyone play a paid game for a few days; the game does NOT stay in
the library afterwards. That is not a giveaway, so it never becomes a blog post and never goes
to the Turkish Page (Recep, 2026-12-12). Every message says plainly that it is temporary and
when it ends.

Detection uses Steam's own store data only. IStoreBrowseService/GetItems returns a
``free_weekend`` block (start_time, end_time) for an app while it is in a free weekend. Steam has
no list of free-weekend games, so the candidates are the apps on the store's front-page lists
(featured categories), its discounted games (free weekends nearly always come with a sale) and
its top sellers; GetItems is asked about all of them in batches.

Runs in the same workflow as src/telegram_share.py (cron-job.org, every 2 hours). Each game is
shared once per free weekend (record: data/free_weekend_sent.json, key "<appid>:<end_time>"), and
each channel is recorded on its own, so a channel that failed is tried again on the next run.
"""
from __future__ import annotations

import html
import io
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import requests
from PIL import Image, ImageDraw

from . import common
from .sources.steam import NON_LATIN_TITLE_RE, STEAM_JUNK_RE, parse_search_rows
from .store_badge import MAX_WIDTH, _font, download_image, draw_badge

ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = ROOT / "config.json"
SENT_PATH = ROOT / "data" / "free_weekend_sent.json"

GET_ITEMS_URL = "https://api.steampowered.com/IStoreBrowseService/GetItems/v1/"
SEARCH_URL = "https://store.steampowered.com/search/results/"
FEATURED_URL = "https://store.steampowered.com/api/featuredcategories"
ASSET_BASE = "https://shared.akamai.steamstatic.com/store_item_assets/"
SPECIALS_PAGES = 10      # 100 discounted games per page, most relevant first
TOPSELLER_PAGES = 3
BATCH = 50               # apps per GetItems call
REQUEST_DELAY = 0.5      # seconds between Steam calls
MAX_PER_RUN = 3          # new free-weekend posts per channel per run
MIN_TIME_LEFT = timedelta(hours=6)  # do not announce a free weekend that is about to end
KEEP_RECORDS = timedelta(days=30)
EN_MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
EN_DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def en_date(moment: datetime) -> str:
    utc = moment.astimezone(timezone.utc)
    return f"{EN_DAYS[utc.weekday()]}, {EN_MONTHS[utc.month - 1]} {utc.day}, {utc:%H:%M} UTC"


def short_date(moment: datetime) -> str:
    utc = moment.astimezone(timezone.utc)
    return f"{EN_MONTHS[utc.month - 1]} {utc.day}"


# ---------------------------------------------------------------- Steam data

def candidate_ids(problems: list[str]) -> list[str]:
    """App ids worth asking GetItems about, most visible first, without duplicates."""
    ids: list[str] = []

    def add(app_id: Any) -> None:
        value = str(app_id or "")
        if value.isascii() and value.isdigit() and value not in ids:
            ids.append(value)

    try:
        featured = common.get_json(FEATURED_URL, params={"cc": "us", "l": "english"}) or {}
        for block in featured.values() if isinstance(featured, dict) else []:
            for item in (block or {}).get("items") or [] if isinstance(block, dict) else []:
                if not isinstance(item, dict):
                    continue
                if item.get("type") == 0:
                    add(item.get("id"))
                match = re.search(r"store\.steampowered\.com/app/(\d+)", str(item.get("url") or ""))
                if match:
                    add(match.group(1))
    except (requests.RequestException, ValueError) as exc:
        problems.append(f"Steam öne çıkanlar okunamadı: {type(exc).__name__}")

    lists = [({"specials": 1}, SPECIALS_PAGES), ({"filter": "topsellers"}, TOPSELLER_PAGES)]
    for extra, pages in lists:
        for page in range(pages):
            time.sleep(REQUEST_DELAY)
            try:
                payload = common.get_json(SEARCH_URL, params={
                    **extra, "category1": "998", "cc": "us", "l": "english",
                    "start": page * 100, "count": 100, "infinite": 1})
            except (requests.RequestException, ValueError) as exc:
                problems.append(f"Steam arama ({extra}) sayfa {page + 1}: {type(exc).__name__}")
                break
            rows = parse_search_rows(str((payload or {}).get("results_html") or ""))
            if not rows:
                break
            for app_id, _, _ in rows:
                add(app_id)
    return ids


def get_items(app_ids: list[str], problems: list[str]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for start in range(0, len(app_ids), BATCH):
        request = {
            "ids": [{"appid": int(a)} for a in app_ids[start:start + BATCH]],
            "context": {"language": "english", "country_code": "US"},
            "data_request": {"include_basic_info": True, "include_reviews": True, "include_assets": True},
        }
        if start:
            time.sleep(REQUEST_DELAY)
        try:
            payload = common.get_json(GET_ITEMS_URL, params={"input_json": json.dumps(request)})
        except (requests.RequestException, ValueError) as exc:
            problems.append(f"Steam GetItems: {type(exc).__name__}")
            continue
        found = ((payload or {}).get("response") or {}).get("store_items") or []
        items.extend(i for i in found if isinstance(i, dict))
    return items


def image_url(item: dict[str, Any]) -> str:
    assets = item.get("assets") or {}
    template = str(assets.get("asset_url_format") or "")
    for key in ("main_capsule", "header"):
        name = str(assets.get(key) or "")
        if template and name and "${FILENAME}" in template:
            url = ASSET_BASE + template.replace("${FILENAME}", name)
            if re.fullmatch(r"https://[^\s\"'<>]+", url):
                return url
    return ""


def free_weekend_game(item: dict[str, Any], now: datetime, min_reviews: int) -> dict[str, Any] | None:
    """The game's data if it is a game in a running free weekend that is worth sharing, else None."""
    window = item.get("free_weekend") or {}
    try:
        start = datetime.fromtimestamp(int(window.get("start_time") or 0), timezone.utc)
        end = datetime.fromtimestamp(int(window.get("end_time") or 0), timezone.utc)
    except (TypeError, ValueError, OverflowError):
        return None
    if not window or not (start <= now < end) or end - now < MIN_TIME_LEFT:
        return None
    if item.get("type") != 0 or not item.get("visible") or item.get("success") != 1:
        return None  # 0 = game; no DLC, software, video...
    title = str(item.get("name") or "").strip()
    if (not title or common.EXCLUDED_RE.search(title) or STEAM_JUNK_RE.search(title)
            or NON_LATIN_TITLE_RE.search(title)):
        return None
    reviews = ((item.get("reviews") or {}).get("summary_filtered") or {})
    if int(reviews.get("review_count") or 0) < min_reviews:
        return None
    app_id = str(item.get("appid") or item.get("id") or "")
    if not app_id.isdigit():
        return None
    price = item.get("best_purchase_option") or {}
    basic = item.get("basic_info") or {}
    return {
        "appid": app_id,
        "title": title,
        "start": start,
        "end": end,
        "key": f"{app_id}:{int(end.timestamp())}",
        "url": f"https://store.steampowered.com/app/{app_id}/",
        "image": image_url(item),
        "desc": common.clean_store_description(basic.get("short_description"))[:500],
        "price": str(price.get("formatted_original_price") or price.get("formatted_final_price") or ""),
        "sale_price": str(price.get("formatted_final_price") or "") if price.get("discount_pct") else "",
        "discount": int(price.get("discount_pct") or 0),
        "reviews": int(reviews.get("review_count") or 0),
        "review_label": str(reviews.get("review_score_label") or ""),
    }


def find_free_weekends(problems: list[str], min_reviews: int, now: datetime | None = None) -> list[dict[str, Any]]:
    now = now or datetime.now(timezone.utc)
    ids = candidate_ids(problems)
    print(f"Steam ücretsiz hafta sonu: {len(ids)} aday oyun kontrol ediliyor.")
    games = [g for g in (free_weekend_game(i, now, min_reviews) for i in get_items(ids, problems)) if g]
    games.sort(key=lambda g: -g["reviews"])  # best-known games first
    return games


# ---------------------------------------------------------------- messages

def price_line(game: dict[str, Any]) -> str:
    if game.get("sale_price") and game.get("discount"):
        return f"{game['price']} → {game['sale_price']} (-{game['discount']}%)"
    return game.get("price", "")


def telegram_caption(game: dict[str, Any]) -> str:
    esc = html.escape
    lines = [
        "🎮 <b>STEAM FREE WEEKEND</b> (play free, not keep)", "",
        f"🕹️ <b>{esc(game['title'])}</b>",
        f"⏳ <b>Free to play until:</b> {esc(en_date(game['end']))}",
        "⚠️ <b>Temporary:</b> this is NOT a giveaway. You can play the full game for free until then, "
        "but it will NOT stay in your library afterwards.",
    ]
    if game.get("sale_price") and game.get("discount"):
        lines.append(f"💰 <b>Want to keep it?</b> On sale: <s>{esc(game['price'])}</s> ➔ "
                     f"<b>{esc(game['sale_price'])}</b> (-{game['discount']}%)")
    if game.get("review_label") and game.get("reviews"):
        lines.append(f"⭐ {esc(game['review_label'])} ({game['reviews']:,} Steam reviews)")
    lines += ["", "▶️ Open the Steam page, click <b>Play Game</b> and install it."]
    caption = "\n".join(lines)
    desc = re.sub(r"\s+", " ", game.get("desc") or "").strip()
    room = 1024 - len(caption) - 20
    if desc and room > 80:
        if len(desc) > room:
            desc = desc[:room].rsplit(" ", 1)[0].rstrip(".,;: ") + "…"
        caption += f"\n\n📝 <i>{esc(desc)}</i>"
    return caption


def game_hashtag(title: str) -> str:
    tag = "".join(w[:1].upper() + w[1:] for w in re.findall(r"[0-9A-Za-z]+", title))
    return f"#{tag}" if 2 <= len(tag) <= 40 and not tag.isdigit() else ""


def facebook_message(game: dict[str, Any]) -> str:
    lines = [
        "🎮 STEAM FREE WEEKEND! 🎮", "",
        f"🕹️ {game['title']} is FREE TO PLAY on Steam until {en_date(game['end'])}!",
        "⚠️ Temporary: free to play, NOT free to keep. The game will not stay in your library "
        "after the free weekend.",
    ]
    if game.get("sale_price") and game.get("discount"):
        lines.append(f"💸 Want to keep it? It's {game['discount']}% off: {game['price']} → {game['sale_price']}")
    lines += ["", "👇 Steam link in the first comment!", "", "Tag a friend to play together 👇", ""]
    tags = ["#SteamFreeWeekend", "#FreeWeekend", "#Steam", "#PCGaming"]
    if game_hashtag(game["title"]):
        tags.append(game_hashtag(game["title"]))
    lines.append(" ".join(tags))
    return "\n".join(lines)


def facebook_comment(game: dict[str, Any]) -> str:
    return f"🎮 Play {game['title']} free on Steam until {short_date(game['end'])} 👉 {game['url']}"


def reel_info(game: dict[str, Any]) -> dict[str, str]:
    """The game in the shape src/facebook_reel.py draws and narrates (kind free_weekend)."""
    return {"kind": "free_weekend", "title": game["title"], "store": "Steam", "image": game.get("image", ""),
            "url": game["url"], "price": game.get("price", ""), "desc_en": game.get("desc", ""),
            "discount": str(game.get("discount") or "") if game.get("sale_price") else ""}


def reel_description(game: dict[str, Any]) -> str:
    lines = [f"🎮 {game['title']} is FREE TO PLAY on Steam until {en_date(game['end'])}!",
             "⚠️ Temporary: free to play, NOT free to keep.",
             "👇 Steam link in the first comment!", ""]
    tags = ["#SteamFreeWeekend", "#FreeWeekend", "#Steam", "#PCGaming"]
    if game_hashtag(game["title"]):
        tags.append(game_hashtag(game["title"]))
    lines.append(" ".join(tags + ["#Reels"]))
    return "\n".join(lines)


def send_facebook_reel(token: str, page_id: str, game: dict[str, Any]) -> tuple[bool, dict[str, Any], str]:
    """The free weekend as a narrated Reel on the English Page, with the Steam link as its first comment."""
    from .facebook_reel import reel_video
    from .facebook_share import post_reel
    info = reel_info(game)
    made = reel_video(info, game["end"], "en", game.get("start"))
    if made is None:
        return False, {}, "Reels videosu üretilemedi"
    ok, detail, problem = post_reel(token, page_id, info, made, reel_description(game), facebook_comment(game))
    if not ok:
        return False, {}, detail
    return True, {"video_id": detail}, problem


def cover_image(game: dict[str, Any]) -> bytes | None:
    """The game's capsule with the Steam badge and a "FREE WEEKEND · until <date>" strip."""
    cover = download_image(game.get("image", ""))
    if cover is None:
        return None
    cover = cover.convert("RGB")
    if cover.width > MAX_WIDTH:
        cover = cover.resize((MAX_WIDTH, cover.height * MAX_WIDTH // cover.width), Image.LANCZOS)
    cover = draw_badge(cover, "Steam")
    strip = max(34, cover.height // 8)
    canvas = Image.new("RGB", (cover.width, cover.height + strip), "#c2410c")
    canvas.paste(cover, (0, 0))
    draw = ImageDraw.Draw(canvas)
    text = f"FREE WEEKEND · PLAY FREE UNTIL {short_date(game['end']).upper()} · NOT A GIVEAWAY"
    size = int(strip * 0.5)
    font = _font(size)
    while size > 10 and draw.textlength(text, font=font) > cover.width * 0.94:
        size -= 1
        font = _font(size)
    width = draw.textlength(text, font=font)
    draw.text(((cover.width - width) / 2, cover.height + (strip - size) / 2 - 1), text, fill="#ffffff", font=font)
    out = io.BytesIO()
    canvas.save(out, format="JPEG", quality=88)
    return out.getvalue()


# ---------------------------------------------------------------- sending

def send_telegram(token: str, chat_id: str, game: dict[str, Any], photo: bytes | None) -> tuple[bool, str]:
    from .telegram_share import telegram_call
    caption = telegram_caption(game)
    markup = {"inline_keyboard": [[{"text": "🎮 Play Free on Steam", "url": game["url"]}]]}
    common_args = {"chat_id": chat_id, "caption": caption, "parse_mode": "HTML", "reply_markup": markup}
    result: dict[str, Any] = {"ok": False}
    if photo:
        result = telegram_call(token, "sendPhoto", common_args, photo=photo)
    if not result.get("ok") and game.get("image"):
        result = telegram_call(token, "sendPhoto", {**common_args, "photo": game["image"]})
    if not result.get("ok"):
        result = telegram_call(token, "sendMessage", {"chat_id": chat_id, "text": caption, "parse_mode": "HTML",
                                                     "reply_markup": markup})
    if result.get("ok"):
        return True, str((result.get("result") or {}).get("message_id", ""))
    return False, str(result.get("description") or "unknown error")


def send_facebook(token: str, page_id: str, game: dict[str, Any], photo: bytes | None) -> tuple[bool, dict[str, Any], str]:
    """Photo post on the English Page only, then the Steam link as the Page's first comment."""
    from .facebook_share import error_text, graph_call
    message = facebook_message(game)
    result: dict[str, Any] = {}
    if photo:
        result = graph_call("POST", f"{page_id}/photos", token, {"message": message, "published": "true"}, photo=photo)
    if not (result.get("post_id") or result.get("id")) and game.get("image"):
        result = graph_call("POST", f"{page_id}/photos", token,
                            {"message": message, "url": game["image"], "published": "true"})
    post_id = str(result.get("post_id") or result.get("id") or "")
    if not post_id:
        return False, {}, error_text(result)
    record: dict[str, Any] = {"post_id": post_id}
    if not post_id.startswith(f"{page_id}_"):
        return True, record, f"gönderi {post_id} bu sayfaya ait değil; yorum yazılmadı"
    comment = graph_call("POST", f"{post_id}/comments", token, {"message": facebook_comment(game)})
    if comment.get("id"):
        record["comment_id"] = str(comment["id"])
        return True, record, ""
    return True, record, error_text(comment)


def shared_directly() -> set[str]:
    """Keys ("<appid>:<end>") of free weekends this module already sent to a channel itself."""
    return {key for key, record in load_state()["sent"].items()
            if isinstance(record, dict) and any(c in record for c in ("telegram", "facebook_en"))}


def load_state() -> dict[str, Any]:
    try:
        state = json.loads(SENT_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = {}
    if not isinstance(state, dict) or not isinstance(state.get("sent"), dict):
        state = {"sent": {}}
    return state


def save_state(state: dict[str, Any]) -> None:
    SENT_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = SENT_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, SENT_PATH)


def prune(state: dict[str, Any], now: datetime) -> None:
    for key in list(state["sent"]):
        try:
            end = datetime.fromtimestamp(int(key.split(":", 1)[1]), timezone.utc)
        except (IndexError, ValueError, OverflowError):
            continue
        if now - end > KEEP_RECORDS:
            del state["sent"][key]


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    dry_run = "--dry-run" in args or os.environ.get("DRY_RUN") == "1"
    config = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    if not config.get("steam_free_weekend_direct"):
        # Since 2026-12-12 (Recep) free weekends become blog drafts (src/sources/steam.py) and are
        # shared like every other post once published; this direct sharing stays off.
        print("Ücretsiz hafta sonları blog taslağı olarak geliyor; doğrudan paylaşım kapalı "
              "(config.json: steam_free_weekend_direct).")
        return 0
    min_reviews = int(config.get("steam_free_weekend_min_reviews", 100))
    chat_id = str(config.get("telegram_chat_id") or "").strip() if config.get("telegram_enabled") else ""
    tg_token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    page_id = str(config.get("facebook_en_page_id") or "").strip() if config.get("facebook_en_enabled") else ""
    fb_token = os.environ.get("FACEBOOK_EN_PAGE_TOKEN", "").strip()

    now = datetime.now(timezone.utc)
    problems: list[str] = []
    games = find_free_weekends(problems, min_reviews, now)
    for problem in problems:
        print(f"Uyarı: {problem}", file=sys.stderr)
    if not games:
        print("Şu an paylaşılacak Steam ücretsiz hafta sonu yok.")
        return 0
    print("Ücretsiz hafta sonundaki oyunlar: " + ", ".join(
        f"{g['title']} ({g['appid']}, {en_date(g['end'])}, {g['reviews']} inceleme)" for g in games))

    state = load_state()
    prune(state, now)
    sent: dict[str, Any] = state["sent"]
    channels: list[str] = []
    if chat_id and (tg_token or dry_run):
        channels.append("telegram")
    if page_id.isdigit() and (fb_token or dry_run):
        if fb_token:
            from . import facebook_share
            ok, detail = facebook_share.check_page(fb_token, page_id)
            if ok:
                print(f"İngilizce Facebook sayfası doğrulandı: {detail}")
                channels.append("facebook_en")
            else:
                print(f"Facebook güvenlik denetimi: {detail}", file=sys.stderr)
                problems.append("facebook")
        else:
            channels.append("facebook_en")
        if "facebook_en" in channels and config.get("facebook_reel_enabled", True):
            channels.append("facebook_en_reel")

    failures = 0
    done = {channel: 0 for channel in channels}
    for game in games:
        record = sent.setdefault(game["key"], {"title": game["title"], "end": game["end"].isoformat()}) \
            if not dry_run else dict(sent.get(game["key"]) or {})
        todo = [c for c in channels if c not in record and done[c] < MAX_PER_RUN]
        if not todo:
            continue
        if dry_run:
            print(f"--- TELEGRAM: {game['title']}\n{telegram_caption(game)}\n")
            print(f"--- FACEBOOK (İngilizce): {game['title']}\n{facebook_message(game)}\n"
                  f"İLK YORUM: {facebook_comment(game)}\n")
            for c in todo:
                done[c] += 1
            continue
        photo = cover_image(game)
        if "telegram" in todo:
            ok, detail = send_telegram(tg_token, chat_id, game, photo)
            if ok:
                record["telegram"] = {"message_id": detail, "sent_at": now.isoformat()}
                print(f"Telegram'a ücretsiz hafta sonu gönderildi: {game['title']}")
            else:
                failures += 1
                print(f"Telegram hatası ({game['title']}): {detail}", file=sys.stderr)
            done["telegram"] += 1
            save_state(state)
        if "facebook_en" in todo:
            ok, fb_record, problem = send_facebook(fb_token, page_id, game, photo)
            if ok:
                record["facebook_en"] = {**fb_record, "sent_at": now.isoformat()}
                print(f"İngilizce Facebook'ta ücretsiz hafta sonu paylaşıldı: {game['title']}")
            if problem:
                failures += 1
                print(f"Facebook {'yorum ' if ok else ''}hatası ({game['title']}): {problem}", file=sys.stderr)
            done["facebook_en"] += 1
            save_state(state)
        if "facebook_en_reel" in todo and "facebook_en" in record:
            ok, reel_record, problem = send_facebook_reel(fb_token, page_id, game)
            if ok:
                record["facebook_en_reel"] = {**reel_record, "sent_at": now.isoformat()}
                print(f"İngilizce Facebook'ta ücretsiz hafta sonu Reels'i paylaşıldı: {game['title']}")
            if problem:
                failures += 1
                print(f"Facebook Reels {'yorum ' if ok else ''}hatası ({game['title']}): {problem}", file=sys.stderr)
            done["facebook_en_reel"] += 1
            save_state(state)
    if not dry_run:
        save_state(state)
    return 1 if failures or "facebook" in problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
