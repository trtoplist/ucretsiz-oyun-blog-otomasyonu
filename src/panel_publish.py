"""Publish the games Recep approved in the admin panel's "Blog" tab (free-game-alarm.web.app).

The panel never talks to Blogger, Telegram or Facebook. Its server checks that the signed-in user is
the admin, then starts .github/workflows/panel-publish.yml with the approved games as JSON (PANEL_ITEMS).
For each game this module publishes the bot's own waiting draft, or writes the post first when the bot
has none, and records the result in data/panel_posts.json, which the panel reads back. The normal
sharing workflow then sends the new posts to Telegram and both Facebook Pages.

The admin also picks where a post goes (Telegram, Turkish Page, English Page; the blog always, because the
others link to it). The choice is written into the post's hidden fgd-meta block before it goes live, so
no sharing run can ever see the post without it.

Approving twice is harmless: a game whose post is already live is only reported, never posted again.
"""
from __future__ import annotations

import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from . import pipeline
from .common import Offer, is_https_url, parse_date
from .sources import store_hosts
from .telegram_share import PostParser, is_damaged, parse_post, steam_app_id, wanted_on

RESULTS_PATH = Path(__file__).resolve().parents[1] / "data" / "panel_posts.json"
RESULTS_KEEP_DAYS = 60
MAX_ITEMS = 3  # Facebook shares at most 3 posts per run
POSTS_TO_CHECK = 50
# The same game can be given away again later; an older live post does not block a new one.
SAME_OFFER_DAYS = 30
STORES = {"steam": "Steam", "epic": "Epic Games", "gog": "GOG"}
CHANNELS = ("tg", "fb", "fb_en")
OFFER_TYPES = {
    "f2p": "Süresiz ücretsiz oynanabilir",
    "permanent": "Süresiz ücretsiz",
    "timed100": "Süreli ücretsiz kampanya",
}
UUID_RE = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")


class PanelError(Exception):
    """A reason the panel can show as is (Turkish, no private details)."""


def norm(title: str) -> str:
    return re.sub(r"\W+", "", str(title or "").casefold())


def read_items(raw: str) -> list[dict[str, Any]]:
    items = json.loads(raw or "[]")
    if not isinstance(items, list) or not items or len(items) > MAX_ITEMS:
        raise ValueError("PANEL_ITEMS 1-3 oyunluk bir liste olmalı")
    for item in items:
        if not isinstance(item, dict) or not UUID_RE.fullmatch(str(item.get("id") or "")):
            raise ValueError("Geçersiz oyun kimliği")
        chosen = item.setdefault("channels", list(CHANNELS))
        if not isinstance(chosen, list) or any(c not in CHANNELS for c in chosen):
            raise ValueError("Geçersiz paylaşım yeri")
    return items


def text(item: dict[str, Any], key: str, limit: int) -> str:
    value = item.get(key)
    return re.sub(r"\s+", " ", value).strip()[:limit] if isinstance(value, str) else ""


def to_offer(item: dict[str, Any], now: datetime) -> Offer:
    store = STORES.get(text(item, "store", 20))
    kind = text(item, "type", 20)
    title, url = text(item, "title", 200), text(item, "url", 500)
    if not store:
        raise PanelError("Blog bu mağazayı desteklemiyor")
    if kind not in OFFER_TYPES:
        raise PanelError("Bu tür yalnızca botun taslağı varsa paylaşılabilir")
    url_hosts, image_hosts = store_hosts(store)
    if not title or not is_https_url(url, url_hosts):
        raise PanelError("Mağaza bağlantısı doğrulanamadı")
    end_at = parse_date(item.get("ends_at"))
    if end_at and end_at <= now:
        raise PanelError("Teklifin süresi dolmuş")
    image = text(item, "image", 500)
    return Offer(
        id=f"panel:{item['id']}", title=title, description=text(item, "desc", 1500), store=store, url=url,
        thumbnail=image if is_https_url(image, image_hosts) else "", genres=[], requirements="",
        offer_type=OFFER_TYPES[kind], end_at=end_at, source_note="Mağaza bilgisi yönetim panelinden onaylandı",
        is_timed=kind == "timed100", original_price=text(item, "price", 40),
        claim_url="https://www.gog.com/" if store == "GOG" and kind == "timed100" else "",
    )


def same_game(item: dict[str, Any], post: dict[str, Any]) -> bool:
    info = parse_post(post)
    if info["store"] and info["store"] != STORES.get(text(item, "store", 20)):
        return False
    app = steam_app_id(text(item, "url", 500))
    if app and info["steam_app"]:
        return app == info["steam_app"]
    return bool(norm(info["title"])) and norm(info["title"]) == norm(text(item, "title", 200))


def blog_posts(service: Any, blog_id: str, status: str) -> list[dict[str, Any]]:
    response = service.posts().list(
        blogId=blog_id, status=status, view="ADMIN", orderBy="UPDATED", maxResults=POSTS_TO_CHECK,
        fetchBodies=True, fetchImages=False,
    ).execute(num_retries=3)
    items = response.get("items") if isinstance(response, dict) else None
    return [item for item in (items or []) if isinstance(item, dict) and item.get("id")]


def with_originals(posts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Give drafts that Blogger's editor emptied their own body back (see pipeline.ORIGINALS_PATH)."""
    try:
        originals = json.loads(pipeline.ORIGINALS_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        originals = {}
    for post in posts:
        if is_damaged(str(post.get("content") or "")):
            content = str((originals.get(str(post["id"])) or {}).get("content") or "")
            if content:
                post["content"], post["_restore"] = content, True
    return posts


def draft_end(post: dict[str, Any]) -> datetime | None:
    parser = PostParser()
    parser.feed(str(post.get("content") or ""))
    return parse_date(parser.meta.get("end"))


def with_channels(content: str, chosen: list[str]) -> str:
    """The post body with the chosen places in its fgd-meta block (none chosen = blog only)."""
    value = " ".join(c for c in CHANNELS if c in chosen) or "none"
    content = re.sub(r'(<div class="fgd-meta"[^>]*?) data-channels="[^"]*"', r"\1", content)
    marked, count = re.subn(r'<div class="fgd-meta"', f'<div class="fgd-meta" data-channels="{value}"', content, count=1)
    if not count:
        raise PanelError("Paylaşım yerleri yazıya işlenemedi")
    return marked


def plain_text(offer: Offer, item: dict[str, Any], lang: str) -> str:
    """Facts only, for a game whose store text is missing or could not be translated (The Survivalists, 2026-12-29)."""
    timed = text(item, "type", 20) == "timed100"
    if lang == "tr":
        return (f"{offer.title}, {offer.store} mağazasında sınırlı süre için ücretsiz. Kampanya bitmeden hesabına "
                "eklediğin oyun kütüphanende kalıcı olarak kalır." if timed else f"{offer.title}, {offer.store} mağazasında ücretsiz.")
    return (f"{offer.title} is free on {offer.store} for a limited time. Add it to your account before the offer ends "
            "and it stays in your library." if timed else f"{offer.title} is free on {offer.store}.")


def new_post(service: Any, blog_id: str, item: dict[str, Any], config: dict[str, Any], now: datetime) -> dict[str, Any]:
    """Write the post for a game the bot has no draft of. Returns the draft."""
    offer = to_offer(item, now)
    source = offer.description
    source_en = text(item, "desc_en", 1500) or source
    # Epic sometimes gives only the title as the description; there is nothing to translate then.
    usable = lambda value: len(value) >= 40 and norm(value) != norm(offer.title)  # noqa: E731
    description, status = None, "Mağaza açıklama vermemiş"
    if usable(source):
        description, _, status = pipeline.translate_description(source, 0)
    if not description:
        print(f"{offer.title}: kısa metin kullanıldı ({status})")
        description = plain_text(offer, item, "tr")
    offer.description_en = pipeline.english_description(source_en, 0)[0] if usable(source_en) else ""
    offer.description_en = offer.description_en or plain_text(offer, item, "en")
    offer.description, offer.translation_status = description, status
    content, labels, _ = pipeline.build_content(offer, config.get("timezone", "Europe/Istanbul"))
    result = pipeline.insert_draft(service, blog_id, offer, content, labels, now)
    if not result.get("id"):
        raise PanelError("Blogger taslağı oluşturamadı")
    return {"id": str(result["id"]), "title": offer.title, "content": content}


def publish_item(service: Any, blog_id: str, item: dict[str, Any], drafts: list[dict[str, Any]],
                 live: list[dict[str, Any]], config: dict[str, Any], now: datetime, dry_run: bool) -> dict[str, Any]:
    recent = now - timedelta(days=SAME_OFFER_DAYS)
    for post in live:
        published = parse_date(post.get("published"))
        if published and published >= recent and same_game(item, post):
            return {"status": "live", "post_id": str(post["id"]), "url": str(post.get("url") or ""), "already": True}
    draft = next((p for p in drafts if same_game(item, p) and not ((end := draft_end(p)) and end <= now)), None)
    if dry_run:
        if draft is None:
            to_offer(item, now)  # the same checks as a real run
        return {"status": "dry_run", "post_id": str((draft or {}).get("id") or ""), "url": "",
                "from": "draft" if draft else "new"}
    post = draft or new_post(service, blog_id, item, config, now)
    post_id = str(post["id"])
    everywhere = set(item["channels"]) == set(CHANNELS)
    if not everywhere:
        content = with_channels(str(post.get("content") or ""), item["channels"])
        saved = service.posts().patch(blogId=blog_id, postId=post_id, body={"content": content}).execute(num_retries=3)
        # Without the mark the post would go everywhere, so it stays a draft unless Blogger kept it.
        if any(wanted_on(saved, c) != (c in item["channels"]) for c in CHANNELS):
            raise PanelError("Paylaşım yerleri yazıya işlenemedi")
        pipeline.remember_original(post_id, text(item, "title", 200), content, now)
    elif post.get("_restore"):
        service.posts().patch(blogId=blog_id, postId=post_id, body={"content": post["content"]}).execute(num_retries=3)
    # Not retried automatically: a lost answer is settled by the next run's "already live" check.
    result = service.posts().publish(blogId=blog_id, postId=post_id).execute()
    return {"status": "live", "post_id": post_id, "url": str(result.get("url") or ""),
            "from": "draft" if draft else "new"}


def load_results() -> dict[str, Any]:
    try:
        data = json.loads(RESULTS_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) and isinstance(data.get("posts"), dict) else {"posts": {}}
    except (OSError, ValueError):
        return {"posts": {}}


def save_results(data: dict[str, Any], now: datetime) -> None:
    cutoff = (now - timedelta(days=RESULTS_KEEP_DAYS)).isoformat()
    data["posts"] = {k: v for k, v in data["posts"].items() if str(v.get("at", "")) >= cutoff}
    RESULTS_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = RESULTS_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    os.replace(tmp, RESULTS_PATH)


def published_from_panel(offer: Offer, now: datetime) -> bool:
    """True when this game's post came from the panel lately, so a scan must not draft it a second time."""
    cutoff = (now - timedelta(days=SAME_OFFER_DAYS)).isoformat()
    return any(v.get("status") == "live" and v.get("store") == offer.store and norm(v.get("title", "")) == norm(offer.title)
               and str(v.get("at", "")) >= cutoff for v in load_results()["posts"].values())


def main(service: Any = None) -> int:
    dry_run = os.environ.get("DRY_RUN") == "1"
    config = json.loads(pipeline.CONFIG_PATH.read_text(encoding="utf-8"))
    blog_id = os.environ.get("BLOGGER_BLOG_ID", "").strip()
    if not blog_id:
        print("BLOGGER_BLOG_ID secret eksik.", file=sys.stderr)
        return 2
    try:
        items = read_items(os.environ.get("PANEL_ITEMS", ""))
    except ValueError as exc:
        print(f"Panelden gelen liste geçersiz: {exc}", file=sys.stderr)
        return 2
    service = service or pipeline.blogger_service()
    now = datetime.now(timezone.utc)
    live = blog_posts(service, blog_id, "LIVE")
    drafts = with_originals(blog_posts(service, blog_id, "DRAFT"))
    results = load_results()
    failures = 0
    for item in items:
        title = text(item, "title", 200)
        try:
            result = publish_item(service, blog_id, item, drafts, live, config, now, dry_run)
        except PanelError as exc:
            result = {"status": "failed", "error": str(exc)}
        except Exception as exc:  # noqa: BLE001 - one game must not stop the others; details stay out of public logs
            result = {"status": "failed", "error": f"Beklenmeyen hata ({type(exc).__name__})"}
        failures += result["status"] == "failed"
        result.update(title=title, store=STORES.get(text(item, "store", 20), ""), channels=item["channels"], at=now.isoformat())
        print(f"{title}: {json.dumps(result, ensure_ascii=False)}")
        if not dry_run:
            results["posts"][item["id"]] = result
            save_results(results, now)  # after each game: a later crash must not hide what was published
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
