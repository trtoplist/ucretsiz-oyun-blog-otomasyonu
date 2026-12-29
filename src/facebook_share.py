"""Share newly published Blogger posts to ONE Facebook Page (Turkish only).

Runs in the same workflow as src/telegram_share.py (started by cron-job.org every 2 hours). It reads
the blog's live posts, and posts each one not yet in data/facebook_sent.json to the Page as a photo
(the cover with the store badge) with a Turkish caption, hashtags and the blog link.

Safety: the only Page this code ever writes to is config.json's facebook_page_id. The token in the
FACEBOOK_PAGE_TOKEN secret is a Page access token; before posting, the code asks Facebook which Page
the token belongs to and stops if it is not exactly that Page. No other Page or group is touched.
With the FACEBOOK_APP_SECRET secret set (and "Require App Secret" on in the Meta app), every call
also carries appsecret_proof, so a leaked Page token alone cannot be used to post.

By default (config facebook_link_in_comment, true) the post body has no link: it ends with
"link ilk yorumda" and the Page then adds the blog link as the first comment, the way large game
Pages do it (Facebook shows posts with outbound links to fewer people). Needs pages_manage_engagement.
A comment that fails is retried on later runs.

Each new post also goes to the Page's story (config facebook_story_enabled, true by default): a
vertical image from src/facebook_story.py, uploaded as an unpublished photo and then published
with /photo_stories. Page stories through the API can only be a photo or video (no link sticker),
so the image says the link is in the Page's post. A story that fails is reported, not retried.

Each new post also goes out as a Reel (config facebook_reel_enabled, true by default): a vertical
video from src/facebook_reel.py, narrated in the Page's language by an offline CC0 voice
(src/facebook_voice.py; as long as the text, at most 89 seconds; 9 seconds without a voice), made
with ffmpeg in the workflow (no music), with its
finished picture as first frame and as the Reel's cover via /{video_id}/thumbnails), uploaded
with the Reels API (/video_reels start, upload to rupload.facebook.com, finish as PUBLISHED). A Reel
cannot carry a clickable link, so the Page adds the blog link as the Reel's first comment (only on a
video that Facebook says belongs to this Page) and the text says so. A Reel that fails is reported,
not retried.

English Page (run with --lang en): the same flow, in English, on a second Page, "Free Game Alarm"
(config facebook_en_enabled / facebook_en_page_id, secret FACEBOOK_EN_PAGE_TOKEN, record
data/facebook_en_sent.json). The same safety holds: its token must belong to exactly that Page,
and appsecret_proof is sent. It never posts stories (Facebook shares Reels to the story itself).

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
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import requests

from .facebook_reel import reel_video
from .facebook_story import story_image
from .store_badge import cover_with_badge
from .telegram_share import end_time, live_posts, parse_post, wanted_on

ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = ROOT / "config.json"
SENT_PATH = ROOT / "data" / "facebook_sent.json"
SENT_PATH_EN = ROOT / "data" / "facebook_en_sent.json"
LANG = "tr"  # "en" while main() runs for the English Page
GRAPH = "https://graph.facebook.com/v27.0"
RUPLOAD = "https://rupload.facebook.com/video-upload/v27.0"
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


EN_MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
EN_BASE_TAGS = ["#FreeGames", "#FreePCGames"]
EN_TAIL_TAGS = ["#PCGaming", "#Giveaway"]


def sent_path() -> Path:
    return SENT_PATH_EN if LANG == "en" else SENT_PATH


def en_date(moment: datetime) -> str:
    utc = moment.astimezone(timezone.utc)
    return f"{EN_MONTHS[utc.month - 1]} {utc.day}, {utc.year}, {utc:%H:%M} UTC"


def tr_date(moment: datetime) -> str:
    local = moment.astimezone(TR_TZ)
    return f"{local.day} {MONTHS[local.month - 1]} {local.year}, {local:%H:%M}"


def game_hashtag(title: str) -> str:
    words = re.findall(r"[0-9A-Za-zÇĞİÖŞÜçğıöşü]+", title)
    tag = "".join(w[:1].upper() + w[1:] for w in words)
    return f"#{tag}" if 2 <= len(tag) <= 40 and not tag.isdigit() else ""


def hashtags(info: dict[str, str]) -> str:
    store = info.get("store", "").strip().lower()
    tags = list(EN_BASE_TAGS if LANG == "en" else BASE_TAGS)
    if STORE_TAG.get(store):
        tags.append(STORE_TAG[store])
    tags += EN_TAIL_TAGS if LANG == "en" else TAIL_TAGS
    game = game_hashtag(info.get("title", ""))
    if game and game not in tags:
        tags.append(game)
    return " ".join(tags)


COMMENT_HINT = "👇 Nasıl alınır? Adım adım anlatım ve link ilk yorumda!"
MAX_COMMENT_ATTEMPTS = 5
# seconds between reads of a just-published Reel before its link comment
REEL_READ_WAITS = (15, 30, 45)
pause = time.sleep


EN_COMMENT_HINT = "👇 How to claim it? Step-by-step guide and link in the first comment!"


def link_line(url: str, link_in_comment: bool) -> str:
    if LANG == "en":
        return EN_COMMENT_HINT if link_in_comment else f"👉 How to claim: {url}"
    return COMMENT_HINT if link_in_comment else f"👉 Nasıl alınır: {url}"


def comment_text(info: dict[str, str]) -> str:
    if info.get("kind") == "free_weekend":
        if LANG == "en":
            return f"🎮 How to play {info['title']} free (and until when) 👉 {info['url']}"
        return f"🎮 {info['title']} nasıl ücretsiz oynanır, ne zamana kadar 👉 {info['url']}"
    if LANG == "en":
        return f"🎁 How to claim {info['title']}, step by step 👉 {info['url']}"
    return f"🎁 {info['title']} nasıl alınır, adım adım anlattık 👉 {info['url']}"


def en_where(info: dict[str, str]) -> str:
    store = info.get("store", "").strip()
    return f" on {store}" if store else ""


def build_message_en(info: dict[str, str], link_in_comment: bool = True) -> str:
    free_to_play = info.get("timed") == "0"
    lines = ["🚨 FREE GAME ALERT! 🚨", "", f"🎮 {info['title']} is 100% FREE{en_where(info)} right now!"]
    if info.get("price"):
        lines.append(f"💸 Regular price {info['price']}, today FREE 🔥")
    end = end_time(info)
    if end:
        lines.append(f"⏰ Free until: {en_date(end)}")
    elif free_to_play:
        lines.append("⏰ Free to Play, no time limit")
    else:
        lines.append("⏰ Limited time, don't miss it!")
    lines.append("Add it to your library and play anytime ✅" if free_to_play
                 else "Claim it once, keep it forever ✅")
    lines += ["", link_line(info["url"], link_in_comment), "", "Tag a friend so they don't miss it 👇", "",
              hashtags(info)]
    return "\n".join(lines)


def build_free_weekend_message(info: dict[str, str], link_in_comment: bool = True) -> str:
    """A Steam Free Weekend post: play free until the end, the game does not stay in the library."""
    end = end_time(info)
    sale = info.get("sale_price") and info.get("discount") and info.get("price")
    tags = hashtags(info).split()
    extra = ["#SteamFreeWeekend", "#FreeWeekend"] if LANG == "en" else ["#ÜcretsizHaftaSonu", "#SteamFreeWeekend"]
    tags = " ".join(dict.fromkeys(extra + [t for t in tags if t not in ("#FreeGames", "#FreePCGames", "#Giveaway",
                                                                         "#BedavaOyun", "#ÜcretsizOyun")]))
    if LANG == "en":
        lines = ["🎮 STEAM FREE WEEKEND! 🎮", "",
                 f"🕹️ {info['title']} is FREE TO PLAY{en_where(info)} until {en_date(end) if end else 'the end of the weekend'}!",
                 "⚠️ Temporary: free to play, NOT free to keep. The game will not stay in your library "
                 "after the free weekend."]
        if sale:
            lines.append(f"💸 Want to keep it? It's {info['discount']}% off: {info['price']} → {info['sale_price']}")
        hint = ("👇 How to play it free: guide and link in the first comment!" if link_in_comment
                else f"👉 How to play it free: {info['url']}")
        lines += ["", hint, "", "Tag a friend to play together 👇", "", tags]
        return "\n".join(lines)
    store = info.get("store", "").strip()
    where = STORE_LOCATIVE.get(store.lower(), f"{store} mağazasında" if store else "")
    lines = ["🎮 STEAM ÜCRETSİZ HAFTA SONU! 🎮", "",
             f"🕹️ {info['title']} {where} {tr_date(end) + ' (TR saati)' if end else 'hafta sonu boyunca'} "
             "tarihine kadar ÜCRETSİZ OYNANABİLİYOR!".replace("  ", " "),
             "⚠️ Geçici: hediye değil. Süre bitince oyun kütüphanende KALMAZ."]
    if sale:
        lines.append(f"💸 Kalıcı almak istersen %{info['discount']} indirimde: {info['price']} → {info['sale_price']}")
    hint = ("👇 Nasıl ücretsiz oynanır? Adım adım anlatım ve link ilk yorumda!" if link_in_comment
            else f"👉 Nasıl oynanır: {info['url']}")
    lines += ["", hint, "", "Arkadaşını etiketle, birlikte oynayın 👇", "", tags]
    return "\n".join(lines)


def build_message(info: dict[str, str], link_in_comment: bool = True) -> str:
    if info.get("kind") == "free_weekend":
        return build_free_weekend_message(info, link_in_comment)
    if LANG == "en":
        return build_message_en(info, link_in_comment)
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
    lines += ["", link_line(info["url"], link_in_comment), "", "Arkadaşını etiketle, o da kaçırmasın 👇", "",
              hashtags(info)]
    return "\n".join(lines)


def build_reminder(info: dict[str, str], now: datetime, link_in_comment: bool = True) -> str:
    end = end_time(info)
    assert end is not None
    left = end - now
    hours = int(left.total_seconds() // 3600)
    if LANG == "en":
        return "\n".join([
            "⏰ LAST CHANCE! Free game ending soon ⏰", "",
            f"🎮 {'Less than 1 hour' if hours < 1 else f'About {hours} hours'} left to grab {info['title']}!",
            f"Free until: {en_date(end)}", "",
            "Grab it now and keep it forever ✅",
            link_line(info["url"], link_in_comment), "",
            hashtags(info),
        ])
    remaining = "1 saatten az" if hours < 1 else f"yaklaşık {hours} saat"
    return "\n".join([
        "⏰ SON ŞANS! Bedava oyun bitiyor ⏰", "",
        f"🎮 {info['title']} için {remaining} kaldı!",
        f"Son gün: {tr_date(end)} (TR saati)", "",
        "Hâlâ almadıysan hemen al, sonsuza kadar senin kalsın ✅",
        link_line(info["url"], link_in_comment), "",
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


def publish(token: str, page_id: str, info: dict[str, str], message: str,
            fallback_message: str | None = None) -> tuple[bool, str, bool]:
    """Photo post with the badged cover; falls back to a link post. Always to page_id only.

    Returns (ok, post id or error, whether the link is already in the post body).
    """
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
            return True, str(result.get("post_id") or result.get("id")), False
        print(f"Fotoğraflı paylaşım olmadı, bağlantılı gönderi deneniyor: {error_text(result)}")
    result = graph_call("POST", f"{page_id}/feed", token,
                        {"message": fallback_message or message, "link": info["url"]})
    if result.get("id"):
        return True, str(result["id"]), True
    return False, error_text(result), False


def add_link_comment(token: str, page_id: str, post_id: str, info: dict[str, str]) -> tuple[bool, str]:
    """The blog link as a comment by the Page, only on this Page's own posts."""
    if not post_id.startswith(f"{page_id}_"):
        return False, f"gönderi {post_id} bu sayfaya ait değil; yorum yazılmadı"
    result = graph_call("POST", f"{post_id}/comments", token, {"message": comment_text(info)})
    if result.get("id"):
        return True, str(result["id"])
    return False, error_text(result)


def share(token: str, page_id: str, info: dict[str, str], link_in_comment: bool) -> tuple[bool, dict[str, Any], str]:
    """Post, then the link comment. Returns (posted, fields to record, comment error or "")."""
    message = build_message(info, link_in_comment)
    ok, detail, link_in_body = publish(token, page_id, info, message, build_message(info, False))
    if not ok:
        return False, {}, detail
    record: dict[str, Any] = {"post_id": detail}
    if not link_in_comment or link_in_body:
        return True, record, ""
    done, comment = add_link_comment(token, page_id, detail, info)
    if done:
        record["comment_id"] = comment
        return True, record, ""
    record.update({"comment_pending": True, "comment_attempts": 1})
    return True, record, comment


def retry_comments(token: str, page_id: str, sent: dict[str, Any], state: dict[str, Any]) -> int:
    """Link comments that failed earlier (for example a missing permission) are tried again."""
    failures = 0
    for record in sent.values():
        if not isinstance(record, dict) or not record.get("comment_pending"):
            continue
        if int(record.get("comment_attempts") or 0) >= MAX_COMMENT_ATTEMPTS:
            continue
        info = {"title": str(record.get("title") or ""), "url": str(record.get("url") or "")}
        target = str(record.get("comment_on") or record.get("post_id") or "")
        done, detail = add_link_comment(token, page_id, target, info)
        record["comment_attempts"] = int(record.get("comment_attempts") or 0) + 1
        if done:
            record.pop("comment_pending", None)
            record["comment_id"] = detail
            print(f"Bekleyen link yorumu eklendi: {info['title']}")
        else:
            failures += 1
            print(f"Link yorumu yine eklenemedi ({info['title']}): {detail}", file=sys.stderr)
        save_state(state)
    return failures


def retry_reel_comments(token: str, page_id: str, sent: dict[str, Any], state: dict[str, Any]) -> int:
    """Reel link comments that failed after publishing are tried again in later runs.

    Returns how many gave up for good in this run (only those are reported as failures)."""
    failures = 0
    for record in sent.values():
        if not isinstance(record, dict) or not record.get("reel") or not record.get("reel_comment_error"):
            continue
        attempts = int(record.get("reel_comment_attempts") or 1)
        if attempts >= MAX_COMMENT_ATTEMPTS:
            continue
        info = {"title": str(record.get("title") or ""), "url": str(record.get("url") or "")}
        if not info["url"]:
            continue
        done, detail = comment_on_reel(token, page_id, str(record["reel"]), info, waits=())
        record["reel_comment_attempts"] = attempts + 1
        if done:
            record.pop("reel_comment_error", None)
            record["reel_comment_id"] = detail
            print(f"Bekleyen Reels link yorumu eklendi: {info['title']}")
        else:
            record["reel_comment_error"] = detail
            if attempts + 1 >= MAX_COMMENT_ATTEMPTS:
                failures += 1
                print(f"Reels link yorumu {MAX_COMMENT_ATTEMPTS} denemede eklenemedi ({info['title']}): {detail}",
                      file=sys.stderr)
            else:
                print(f"Reels link yorumu yine eklenemedi, sonra denenecek ({info['title']}): {detail}")
        save_state(state)
    return failures


def post_story(token: str, page_id: str, info: dict[str, str]) -> tuple[bool, str]:
    """The offer's vertical story image as a Page story, only to page_id."""
    image = story_image(info, end_time(info))
    if image is None:
        return False, "hikâye görseli çizilemedi (kapak indirilemedi)"
    photo = graph_call("POST", f"{page_id}/photos", token, {"published": "false"}, photo=image)
    if not photo.get("id"):
        return False, f"görsel yüklenemedi: {error_text(photo)}"
    result = graph_call("POST", f"{page_id}/photo_stories", token, {"photo_id": str(photo["id"])})
    story = result.get("post_id") or result.get("id")
    if result.get("success") or story:
        return True, str(story or photo["id"])
    return False, error_text(result)


def reel_text(info: dict[str, str]) -> str:
    if info.get("kind") == "free_weekend":
        end = end_time(info)
        if LANG == "en":
            lines = [f"🎮 {info['title']} is FREE TO PLAY{en_where(info)} until {en_date(end) if end else 'the weekend ends'}!",
                     "⚠️ Temporary: free to play, NOT free to keep.", EN_COMMENT_HINT.replace("claim", "play")]
        else:
            lines = [f"🎮 {info['title']} {tr_date(end) + ' (TR saati)' if end else 'hafta sonu'} tarihine kadar ÜCRETSİZ oynanabiliyor!",
                     "⚠️ Geçici: hediye değil, oyun kütüphanende kalmaz.",
                     "👇 Nasıl oynanır? Link ilk yorumda!"]
        return "\n".join(lines + ["", build_free_weekend_message(info).split("\n")[-1] + " #Reels"])
    if LANG == "en":
        lines = [f"🎮 {info['title']} is FREE{en_where(info)} right now!"]
        end = end_time(info)
        if end:
            lines.append(f"⏰ Free until: {en_date(end)}")
        lines += [EN_COMMENT_HINT, "", hashtags(info) + " #Reels"]
        return "\n".join(lines)
    store = info.get("store", "").strip()
    where = STORE_LOCATIVE.get(store.lower(), f"{store} mağazasında" if store else "")
    lines = [f"🎮 {info['title']} şu an {where} ÜCRETSİZ!".replace("  ", " ")]
    end = end_time(info)
    if end:
        lines.append(f"⏰ Son gün: {tr_date(end)} (TR saati)")
    lines += ["👇 Nasıl alınır? Adım adım anlatım ve link ilk yorumda!", "", hashtags(info) + " #Reels"]
    return "\n".join(lines)


def upload_video(token: str, video_id: str, video: bytes) -> dict[str, Any]:
    """The video bytes to Facebook's upload host (Reels API step 2). The token is sent in headers only."""
    if not video_id.isdigit():
        return {"error": {"message": "geçersiz video kimliği"}}
    params = {k: v for k, v in auth_params(token).items() if k != "access_token"}
    try:
        response = requests.post(f"{RUPLOAD}/{video_id}", params=params, data=video, timeout=180,
                                 headers={"Authorization": f"OAuth {token}", "offset": "0",
                                          "file_size": str(len(video)), "Content-Type": "application/octet-stream"})
        payload = response.json()
    except (requests.RequestException, ValueError) as exc:
        return {"error": {"message": f"network error {type(exc).__name__}"}}
    return payload if isinstance(payload, dict) else {"error": {"message": "unexpected response"}}


def comment_on_reel(token: str, page_id: str, video_id: str, info: dict[str, str],
                    message: str | None = None, waits: tuple[int, ...] = REEL_READ_WAITS) -> tuple[bool, str]:
    """The blog link as the Page's comment on its own Reel; never on a video of another Page."""
    owner: dict[str, Any] = {}
    # Right after publishing, Facebook can answer "does not exist" (code 100) while the Reel is still
    # processing (seen on the English Page, 2026-12-20..24); only an unreadable video is asked again.
    for wait in (0, *waits):
        if wait:
            pause(wait)
        owner = graph_call("GET", video_id, token, {"fields": "from"}) if video_id.isdigit() else {}
        if owner.get("from") or not video_id.isdigit():
            break
    if str((owner.get("from") or {}).get("id") or "") != page_id:
        return False, f"video {video_id} bu sayfaya ait değil ya da okunamadı: {error_text(owner)}"
    result = graph_call("POST", f"{video_id}/comments", token, {"message": message or comment_text(info)})
    if result.get("id"):
        return True, str(result["id"])
    return False, error_text(result)


def post_reel(token: str, page_id: str, info: dict[str, str], made: tuple[bytes, bytes] | None = None,
              description: str | None = None, comment: str | None = None) -> tuple[bool, str, str]:
    """The offer's video as a Reel on page_id only (start, upload, publish), then the link comment.

    made, description and comment default to the blog post's Reel; free_weekend.py passes its own.
    Returns (published, Reel id or error, comment error or "").
    """
    if made is None:
        from .telegram_share import start_time
        made = reel_video(info, end_time(info), LANG, start_time(info))
    if made is None:
        return False, "Reels videosu üretilemedi (kapak indirilemedi ya da ffmpeg hatası)", ""
    video, cover = made
    start = graph_call("POST", f"{page_id}/video_reels", token, {"upload_phase": "start"})
    video_id = str(start.get("video_id") or "")
    if not video_id:
        return False, f"Reels başlatılamadı: {error_text(start)}", ""
    uploaded = upload_video(token, video_id, video)
    if not uploaded.get("success"):
        return False, f"video yüklenemedi: {error_text(uploaded)}", ""
    # a clear cover instead of Facebook's own pick; the Reel still goes out if this fails
    thumb = graph_call("POST", f"{video_id}/thumbnails", token, {"is_preferred": "true"}, photo=cover)
    if not thumb.get("success"):
        print(f"Reels kapak resmi eklenemedi: {error_text(thumb)}", file=sys.stderr)
    result = graph_call("POST", f"{page_id}/video_reels", token,
                        {"upload_phase": "finish", "video_id": video_id, "video_state": "PUBLISHED",
                         "description": description or reel_text(info)})
    if not result.get("success"):
        return False, f"Reels yayımlanamadı: {error_text(result)}", ""
    done, problem = comment_on_reel(token, page_id, video_id, info, comment)
    return True, video_id, "" if done else problem


def save_state(state: dict[str, Any]) -> None:
    path = sent_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def https_url(url: str) -> str:
    return "https://" + url.split("://", 1)[-1]


def send_reminders(token: str, page_id: str, posts: list[dict[str, Any]], sent: dict[str, Any],
                   state: dict[str, Any], now: datetime, dry_run: bool, link_in_comment: bool = True) -> int:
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
        info["url"] = str(record.get("url") or "") or https_url(info["url"])
        text = build_reminder(info, now, link_in_comment)
        if dry_run:
            print(f"--- SON ŞANS: {info['title']}\n{text}\n")
            continue
        data = {"message": text} if link_in_comment else {"message": text, "link": info["url"]}
        result = graph_call("POST", f"{page_id}/feed", token, data)
        if result.get("id"):
            record["reminded_at"] = now.isoformat()
            if link_in_comment:
                done, detail = add_link_comment(token, page_id, str(result["id"]), info)
                if done:
                    record["reminder_comment_id"] = detail
                else:
                    failures += 1
                    print(f"Son şans link yorumu eklenemedi ({info['title']}): {detail}", file=sys.stderr)
            save_state(state)
            print(f"Facebook son şans gönderisi paylaşıldı: {info['title']}")
        else:
            failures += 1
            print(f"Facebook son şans gönderisi paylaşılamadı ({info['title']}): {error_text(result)}", file=sys.stderr)
    return failures


def main(argv: list[str] | None = None, service: Any = None) -> int:
    global LANG
    args = sys.argv[1:] if argv is None else argv
    LANG = "en" if "--lang=en" in args else "tr"
    try:
        return run(args, service)
    finally:
        LANG = "tr"


def run(args: list[str], service: Any = None) -> int:
    dry_run = "--dry-run" in args or os.environ.get("DRY_RUN") == "1"
    config = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    prefix, secret = ("facebook_en_", "FACEBOOK_EN_PAGE_TOKEN") if LANG == "en" else ("facebook_", "FACEBOOK_PAGE_TOKEN")
    page_id = str(config.get(f"{prefix}page_id") or "").strip()
    if not config.get(f"{prefix}enabled") or not page_id.isdigit():
        print(f"Facebook paylaşımı kapalı (config.json: {prefix}enabled / {prefix}page_id).")
        return 0
    token = os.environ.get(secret, "").strip()
    blog_id = os.environ.get("BLOGGER_BLOG_ID", "").strip()
    if not token and not dry_run:
        print(f"{secret} secret'ı yok; Facebook paylaşımı atlandı.")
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
    link_in_comment = config.get(f"{prefix}link_in_comment", True) is not False

    # the English Page never posts stories: Facebook turns its Reels into stories by itself
    story_enabled = LANG != "en" and config.get("facebook_story_enabled", True) is not False
    reel_enabled = config.get(f"{prefix}reel_enabled", True) is not False

    if os.environ.get("FACEBOOK_REEL_TEST") == "1":
        newest = max(posts, key=lambda p: str(p.get("published") or ""), default=None)
        if newest is None:
            print("Blogda yayındaki yazı yok; örnek Reels paylaşılamadı.", file=sys.stderr)
            return 1
        info = parse_post(newest)
        print(f"ÖRNEK REELS: {info['title']}\n{reel_text(info)}")
        if dry_run:
            return 0
        info["url"] = https_url(info["url"])
        ok, detail, problem = post_reel(token, page_id, info)
        print("Örnek Reels Facebook'ta paylaşıldı." if ok else f"Facebook Reels hatası: {detail}")
        if problem:
            print(f"Reels link yorumu eklenemedi: {problem}")
        return 0 if ok and not problem else 1

    if os.environ.get("FACEBOOK_REEL_COMMENT_LATEST") == "1":
        # one-off: the link comment on the newest Reel, for the blog post its text names
        reels = graph_call("GET", f"{page_id}/video_reels", token, {"fields": "id,description", "limit": "1"})
        reel = (reels.get("data") or [{}])[0]
        if not reel.get("id"):
            print(f"Reels bulunamadı: {error_text(reels)}", file=sys.stderr)
            return 1
        text = str(reel.get("description") or "")
        matches = [parse_post(p) for p in posts]
        matches = [i for i in matches if i["title"] and f"🎮 {i['title']} " in text]
        if len(matches) != 1:
            print(f"Son Reels ({reel['id']}) tek bir blog yazısıyla eşleşmedi; yorum yazılmadı.", file=sys.stderr)
            return 1
        info = matches[0]
        info["url"] = https_url(info["url"])
        if dry_run:
            print(f"KURU: {reel['id']} -> {comment_text(info)}")
            return 0
        ok, detail = comment_on_reel(token, page_id, str(reel["id"]), info)
        print(f"Reels link yorumu eklendi: {info['title']}" if ok else f"Reels link yorumu eklenemedi: {detail}")
        return 0 if ok else 1

    if os.environ.get("FACEBOOK_STORY_TEST") == "1" and LANG != "en":
        newest = max(posts, key=lambda p: str(p.get("published") or ""), default=None)
        if newest is None:
            print("Blogda yayındaki yazı yok; örnek hikâye paylaşılamadı.", file=sys.stderr)
            return 1
        info = parse_post(newest)
        print(f"ÖRNEK HİKÂYE: {info['title']}")
        if dry_run:
            return 0
        ok, detail = post_story(token, page_id, info)
        print("Örnek hikâye Facebook'ta paylaşıldı." if ok else f"Facebook hikâye hatası: {detail}")
        return 0 if ok else 1

    if os.environ.get("FACEBOOK_TEST_LATEST") == "1":
        newest = max(posts, key=lambda p: str(p.get("published") or ""), default=None)
        if newest is None:
            print("Blogda yayındaki yazı yok; örnek paylaşılamadı.", file=sys.stderr)
            return 1
        info = parse_post(newest)
        info["url"] = https_url(info["url"])
        print(f"ÖRNEK: {info['title']}\n{build_message(info, link_in_comment)}")
        if link_in_comment:
            print(f"İLK YORUM: {comment_text(info)}")
        if dry_run:
            return 0
        ok, record, problem = share(token, page_id, info, link_in_comment)
        if not ok:
            print(f"Facebook hatası: {problem}")
            return 1
        print("Örnek Facebook'ta paylaşıldı." + (f" Link yorumu eklenemedi: {problem}" if problem else ""))
        return 1 if problem else 0

    if not sent_path().exists():
        if dry_run:
            print(f"KURU ÇALIŞTIRMA: ilk kurulum {len(posts)} eski yazıyı paylaşılmış sayardı.")
        else:
            save_state({"initialized_at": now_dt.isoformat(), "page_id": page_id, "sent": {
                str(p["id"]): {"title": str(p.get("title") or ""), "baseline": True} for p in posts}})
            print(f"İlk kurulum: {len(posts)} yayındaki yazı paylaşılmış sayıldı; sayfaya eski yazı atılmadı.")
        return 0

    state = json.loads(sent_path().read_text(encoding="utf-8"))
    sent: dict[str, Any] = state.setdefault("sent", {})
    pending = sorted((p for p in posts if str(p["id"]) not in sent), key=lambda p: str(p.get("published") or ""))
    failures = 0 if dry_run else retry_comments(token, page_id, sent, state)
    if not dry_run and reel_enabled:
        failures += retry_reel_comments(token, page_id, sent, state)
    # An empty body (Blogger's editor, 2026-12-11) is repaired by the Telegram step when the bot has the
    # original; one that is still empty here is not shared until it is fixed.
    pending = [p for p in pending if str(p.get("content") or "").strip()
               and wanted_on(p, "fb_en" if LANG == "en" else "fb")]
    for post in pending[:MAX_PER_RUN]:
        info = parse_post(post)
        if not re.match(r"https?://", info["url"]):
            continue
        info["url"] = https_url(info["url"])
        if dry_run:
            print(f"--- {info['title']}\n{build_message(info, link_in_comment)}\n")
            continue
        ok, record, problem = share(token, page_id, info, link_in_comment)
        if ok:
            sent[info["id"]] = {"title": info["title"], "url": info["url"], "sent_at": now_dt.isoformat(), **record}
            save_state(state)
            print(f"Facebook'ta paylaşıldı: {info['title']}")
            if story_enabled:
                story_ok, story_detail = post_story(token, page_id, info)
                sent[info["id"]]["story" if story_ok else "story_error"] = story_detail
                save_state(state)
                if story_ok:
                    print(f"Facebook hikâyesi paylaşıldı: {info['title']}")
                else:
                    failures += 1
                    print(f"Facebook hikâyesi paylaşılamadı ({info['title']}): {story_detail}", file=sys.stderr)
            if reel_enabled:
                reel_ok, reel_detail, reel_problem = post_reel(token, page_id, info)
                sent[info["id"]]["reel" if reel_ok else "reel_error"] = reel_detail
                if reel_problem:
                    sent[info["id"]].update({"reel_comment_error": reel_problem, "reel_comment_attempts": 1})
                save_state(state)
                if reel_ok:
                    print(f"Facebook Reels paylaşıldı: {info['title']}")
                    if reel_problem:
                        # tried again in the next runs; reported only if it never succeeds
                        print(f"Reels link yorumu eklenemedi, sonraki çalışmada denenecek ({info['title']}): "
                              f"{reel_problem}")
                else:
                    failures += 1
                    print(f"Facebook Reels paylaşılamadı ({info['title']}): {reel_detail}", file=sys.stderr)
            if problem:
                failures += 1
                print(f"Link yorumu eklenemedi, sonraki çalışmada denenecek ({info['title']}): {problem}", file=sys.stderr)
        else:
            failures += 1
            print(f"Facebook hatası ({info['title']}): {problem}", file=sys.stderr)
    if not pending:
        print("Facebook'ta paylaşılacak yeni blog yazısı yok.")
    failures += send_reminders(token, page_id, posts, sent, state, now_dt, dry_run, link_in_comment)
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
