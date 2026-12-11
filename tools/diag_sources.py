"""Tek seferlik onarım: boşalan/bozulan iki yayının gövdesini botun özgün içeriğiyle yeniden yazar."""
import json, os
from src import pipeline
from src.common import Offer, clean_html, clean_store_description
from src.sources import steam as S
from src.telegram_share import PostParser

APPS = {"5094790": "QUTAS67", "5467680": "Charmosaic"}
cfg = json.load(open("config.json"))
svc = pipeline.blogger_service(); blog = os.environ["BLOGGER_BLOG_ID"]
live = svc.posts().list(blogId=blog, status="LIVE", maxResults=20, fetchBodies=True).execute().get("items") or []
used = 0
for app, key in APPS.items():
    post = next(p for p in live if str(p.get("title", "")).startswith(key))
    d = S.steam_app_details(app)
    genres = S.steam_genres(d)
    rel = str((d.get("release_date") or {}).get("date") or "").strip()
    offer = Offer(f"steam:{app}", str(d["name"]).strip(), clean_store_description(d.get("short_description")), "Steam",
                  f"https://store.steampowered.com/app/{app}/", S.steam_image(d), genres[:3],
                  clean_html((d.get("pc_requirements") or {}).get("minimum") or ""),
                  "Süresiz ücretsiz (oynaması ücretsiz)", None, f"Steam Türkiye resmî mağaza kataloğu · çıkış: {rel}",
                  language_support=S.steam_language_support(d))
    src_text = offer.description
    tr, ch, status = pipeline.translate_description(src_text, used); used += ch
    if not tr:
        print(key, "çeviri olmadı:", status); continue
    offer.description_en, ch = pipeline.english_description(src_text, used); used += ch
    offer.description = tr; offer.translation_status = status
    content, labels, _ = pipeline.build_content(offer, cfg.get("timezone", "Europe/Istanbul"))
    pp = PostParser(); pp.feed(content)
    print(key, "| eski içerik:", len(str(post.get("content") or "")), "| yeni:", len(content), "| meta:", bool(pp.meta),
          "| görsel:", bool(pp.first_image), "| EN açıklama:", bool(offer.description_en))
    res = svc.posts().patch(blogId=blog, postId=post["id"], body={"content": content}).execute()
    print(key, "güncellendi:", res.get("url"), "| içerik:", len(str(res.get("content") or "")))
