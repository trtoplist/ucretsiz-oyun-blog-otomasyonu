import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from src import free_weekend

NOW = datetime(2026, 12, 12, 14, 0, tzinfo=timezone.utc)
START = int(datetime(2026, 12, 10, 18, 0, tzinfo=timezone.utc).timestamp())
END = int(datetime(2026, 12, 14, 18, 0, tzinfo=timezone.utc).timestamp())


def item(**kw):
    base = {
        "item_type": 0, "id": 1623730, "appid": 1623730, "success": 1, "visible": True, "type": 0,
        "name": "Palworld",
        "basic_info": {"short_description": "Fight, farm, build and work alongside mysterious creatures."},
        "reviews": {"summary_filtered": {"review_count": 250000, "review_score_label": "Very Positive"}},
        "assets": {"asset_url_format": "steam/apps/1623730/${FILENAME}?t=1", "main_capsule": "abc/capsule_616x353.jpg"},
        "best_purchase_option": {"formatted_final_price": "$20.99", "formatted_original_price": "$29.99",
                                 "discount_pct": 30},
        "free_weekend": {"start_time": START, "end_time": END},
    }
    base.update(kw)
    return base


class DetectionTests(unittest.TestCase):
    def test_running_free_weekend_game_is_found(self):
        game = free_weekend.free_weekend_game(item(), NOW, 100)
        self.assertEqual(game["title"], "Palworld")
        self.assertEqual(game["key"], f"1623730:{END}")
        self.assertEqual(game["url"], "https://store.steampowered.com/app/1623730/")
        self.assertEqual(game["image"], "https://shared.akamai.steamstatic.com/store_item_assets/"
                                        "steam/apps/1623730/abc/capsule_616x353.jpg?t=1")
        self.assertEqual((game["price"], game["sale_price"], game["discount"]), ("$29.99", "$20.99", 30))

    def test_rejects_non_free_weekend_and_noise(self):
        cases = [
            item(free_weekend=None),                                     # normal game
            item(free_weekend={"start_time": END, "end_time": END + 9}),  # not started yet
            item(free_weekend={"start_time": START, "end_time": int(NOW.timestamp()) + 3600}),  # ends in 1 h
            item(type=4),                                                 # not a game (DLC etc.)
            item(reviews={"summary_filtered": {"review_count": 12}}),     # unknown game
            item(name="幻兽帕鲁"),                                        # non-Latin title
            item(name="Palworld Demo"),
        ]
        for case in cases:
            self.assertIsNone(free_weekend.free_weekend_game(case, NOW, 100), case.get("name"))

    def test_candidates_come_from_featured_specials_and_topsellers(self):
        row = '<a href="x" data-ds-appid="{0}" class="search_result_row "><div class="search_released">Jan 1, 2020</div></a>'

        def fake_get_json(url, params=None):
            if url == free_weekend.FEATURED_URL:
                return {"0": {"items": [{"url": "https://store.steampowered.com/app/1623730"}]},
                        "specials": {"items": [{"id": 2399830, "type": 0}, {"id": 99, "type": 2}]}}
            if params.get("start") == 0:
                return {"results_html": row.format(2375530 if "specials" in params else 1623730)}
            return {"results_html": ""}

        with mock.patch.object(free_weekend.common, "get_json", side_effect=fake_get_json), \
                mock.patch.object(free_weekend.time, "sleep"):
            self.assertEqual(free_weekend.candidate_ids([]), ["1623730", "2399830", "2375530"])


class MessageTests(unittest.TestCase):
    def setUp(self):
        self.game = free_weekend.free_weekend_game(item(), NOW, 100)

    def test_telegram_says_it_is_temporary_and_when_it_ends(self):
        text = free_weekend.telegram_caption(self.game)
        self.assertIn("STEAM FREE WEEKEND", text)
        self.assertIn("Free to play until:</b> Mon, Dec 14, 18:00 UTC", text)
        self.assertIn("NOT a giveaway", text)
        self.assertIn("will NOT stay in your library", text)
        self.assertIn("<s>$29.99</s> ➔ <b>$20.99</b> (-30%)", text)
        self.assertLessEqual(len(text), 1024)

    def test_facebook_english_message_and_link_comment(self):
        text = free_weekend.facebook_message(self.game)
        self.assertIn("Palworld is FREE TO PLAY on Steam until Mon, Dec 14, 18:00 UTC!", text)
        self.assertIn("NOT free to keep", text)
        self.assertNotIn("https://", text)
        self.assertIn("#SteamFreeWeekend #FreeWeekend #Steam #PCGaming #Palworld", text)
        self.assertEqual(free_weekend.facebook_comment(self.game),
                         "🎮 Play Palworld free on Steam until Dec 14 👉 https://store.steampowered.com/app/1623730/")


class RunTests(unittest.TestCase):
    def test_each_channel_once_per_free_weekend_and_never_turkish_page_or_blog(self):
        game = free_weekend.free_weekend_game(item(), NOW, 100)
        with tempfile.TemporaryDirectory() as tmp:
            sent_path = Path(tmp) / "free_weekend_sent.json"
            env = {"TELEGRAM_BOT_TOKEN": "t", "FACEBOOK_EN_PAGE_TOKEN": "f", "FACEBOOK_PAGE_TOKEN": "tr", "DRY_RUN": "0"}
            config = Path(tmp) / "config.json"
            config.write_text(json.dumps({**json.loads(free_weekend.CONFIG_PATH.read_text()),
                                          "steam_free_weekend_direct": True}))
            with mock.patch.object(free_weekend, "SENT_PATH", sent_path), \
                    mock.patch.object(free_weekend, "CONFIG_PATH", config), \
                    mock.patch.dict(free_weekend.os.environ, env), \
                    mock.patch.object(free_weekend, "find_free_weekends", return_value=[game]), \
                    mock.patch.object(free_weekend, "cover_image", return_value=b"jpg"), \
                    mock.patch("src.facebook_share.check_page", return_value=(True, "Free Game Alarm")) as check, \
                    mock.patch.object(free_weekend, "send_telegram", return_value=(True, "55")) as tg, \
                    mock.patch.object(free_weekend, "send_facebook",
                                      return_value=(True, {"post_id": "1496993810169803_1"}, "")) as fb, \
                    mock.patch.object(free_weekend, "send_facebook_reel",
                                      return_value=(True, {"video_id": "99"}, "")) as reel:
                self.assertEqual(free_weekend.main([]), 0)
                self.assertEqual(free_weekend.main([]), 0)  # second run: nothing new
            self.assertEqual(tg.call_count, 1)
            self.assertEqual(fb.call_count, 1)
            self.assertEqual(reel.call_count, 1)
            self.assertEqual(reel.call_args[0][1], "1496993810169803")
            self.assertEqual(fb.call_args[0][1], "1496993810169803")  # the English Page only
            self.assertEqual(check.call_args[0], ("f", "1496993810169803"))
            record = json.loads(sent_path.read_text())["sent"][game["key"]]
            self.assertEqual(record["telegram"]["message_id"], "55")
            self.assertEqual(record["facebook_en"]["post_id"], "1496993810169803_1")
            self.assertEqual(record["facebook_en_reel"]["video_id"], "99")

    def test_failed_channel_is_retried_next_run(self):
        game = free_weekend.free_weekend_game(item(), NOW, 100)
        with tempfile.TemporaryDirectory() as tmp:
            sent_path = Path(tmp) / "s.json"
            config = Path(tmp) / "config.json"
            config.write_text(json.dumps({**json.loads(free_weekend.CONFIG_PATH.read_text()),
                                          "steam_free_weekend_direct": True}))
            with mock.patch.object(free_weekend, "SENT_PATH", sent_path), \
                    mock.patch.object(free_weekend, "CONFIG_PATH", config), \
                    mock.patch.dict(free_weekend.os.environ, {"TELEGRAM_BOT_TOKEN": "t", "FACEBOOK_EN_PAGE_TOKEN": "", "DRY_RUN": "0"}), \
                    mock.patch.object(free_weekend, "find_free_weekends", return_value=[game]), \
                    mock.patch.object(free_weekend, "cover_image", return_value=None), \
                    mock.patch.object(free_weekend, "send_telegram", side_effect=[(False, "x"), (True, "7")]) as tg:
                self.assertEqual(free_weekend.main([]), 1)
                self.assertEqual(free_weekend.main([]), 0)
            self.assertEqual(tg.call_count, 2)


if __name__ == "__main__":
    unittest.main()


class DirectSharingOffTests(unittest.TestCase):
    def test_direct_sharing_is_off_by_default_now(self):
        with mock.patch.object(free_weekend, "find_free_weekends") as find:
            self.assertEqual(free_weekend.main([]), 0)
        find.assert_not_called()


class BlogDraftTests(unittest.TestCase):
    """Since 2026-12-12 a free weekend is a blog draft; once published it is shared like other posts."""

    def offer(self):
        from src.common import Offer
        return Offer("steam:1623730:fw:1", "Palworld", "Gizemli yaratıklarla savaş, çiftçilik yap.", "Steam",
                     "https://store.steampowered.com/app/1623730/", "https://shared.akamai.steamstatic.com/a.jpg",
                     ["Action"], "", "Ücretsiz hafta sonu (geçici; oyun kütüphanede kalmaz)",
                     datetime.fromtimestamp(END, timezone.utc), "Steam", is_timed=True, original_price="$29.99",
                     kind="free_weekend", starts_at=datetime.fromtimestamp(START, timezone.utc),
                     sale_price="$20.99", discount=30, description_en="Fight, farm and build with Pals.")

    def test_steam_source_drafts_free_weekends_but_not_ones_already_shared_directly(self):
        from src.sources import steam
        games = [free_weekend.free_weekend_game(item(), NOW, 100),
                 free_weekend.free_weekend_game(item(appid=2399830, id=2399830, name="ARK"), NOW, 100)]
        data = {"type": "game", "short_description": "Türkçe açıklama.", "genres": [],
                "price_overview": {"initial_formatted": "₺500,00", "final_formatted": "₺350,00", "discount_percent": 30}}
        with mock.patch.object(free_weekend, "find_free_weekends", return_value=games), \
                mock.patch.object(free_weekend, "shared_directly", return_value={games[1]["key"]}), \
                mock.patch.object(steam, "steam_app_details", return_value=data), \
                mock.patch.object(steam.time, "sleep"):
            offers = steam.source_steam_free_weekends({}, [], {})
        self.assertEqual([o.title for o in offers], ["Palworld"])
        o = offers[0]
        self.assertEqual(o.id, f"steam:1623730:fw:{END}")
        self.assertTrue(o.free_weekend and o.timed)
        self.assertEqual((o.original_price, o.sale_price, o.discount), ("₺500,00", "₺350,00", 30))
        with mock.patch.object(free_weekend, "find_free_weekends", return_value=games), \
                mock.patch.object(free_weekend, "shared_directly", return_value=set()), \
                mock.patch.object(steam, "steam_app_details", return_value=data), \
                mock.patch.object(steam.time, "sleep"):
            self.assertEqual(len(steam.source_steam_free_weekends({o.id: {}}, [], {})), 1)  # seen: skipped

    def test_blog_post_says_temporary_in_both_languages(self):
        from src import pipeline
        content, labels, _ = pipeline.build_content(self.offer(), "Europe/Istanbul")
        self.assertIn("not</strong> stay in your library", content)
        self.assertIn("kütüphanenizde <strong>kalmaz</strong>", content)
        self.assertIn("14.12.2026 21:00 (Türkiye saati)", content)
        self.assertIn('data-kind="free_weekend"', content)
        self.assertIn("Ücretsiz Hafta Sonu", labels)
        self.assertNotIn("Ücretsiz Oyun", labels)
        self.assertNotIn("Nasıl alınır", content)

    def published(self):
        from src import pipeline, telegram_share
        content, _, _ = pipeline.build_content(self.offer(), "Europe/Istanbul")
        info = telegram_share.parse_post({"id": "9", "url": "https://x.blogspot.com/p.html", "content": content,
                                          "title": "Palworld Free Weekend on Steam"})
        info["url"] = "https://x.blogspot.com/p.html"
        return info

    def test_telegram_caption_and_button_go_to_the_blog_post(self):
        from src import telegram_share
        info = self.published()
        self.assertEqual(info["kind"], "free_weekend")
        caption = telegram_share.build_caption(info)
        self.assertIn("STEAM FREE WEEKEND", caption)
        self.assertIn("NOT a giveaway", caption)
        self.assertIn("Mon, Dec 14, 18:00 UTC", caption)
        self.assertIn("<s>$29.99</s> ➔ <b>$20.99</b> (-30%)", caption)
        self.assertNotIn("100% FREE GAME", caption)
        self.assertEqual(telegram_share.keyboard(info["url"], True)["inline_keyboard"][0][0]["url"], info["url"])

    def test_facebook_both_pages_and_reel_say_temporary_with_blog_link_comment(self):
        from src import facebook_share
        info = self.published()
        tr = facebook_share.build_message(info)
        self.assertIn("ÜCRETSİZ OYNANABİLİYOR", tr)
        self.assertIn("kütüphanende KALMAZ", tr)
        self.assertNotIn("sonsuza kadar", tr)
        self.assertIn("https://x.blogspot.com/p.html", facebook_share.comment_text(info))
        facebook_share.LANG = "en"
        try:
            en = facebook_share.build_message(info)
            reel = facebook_share.reel_text(info)
            comment = facebook_share.comment_text(info)
        finally:
            facebook_share.LANG = "tr"
        self.assertIn("NOT free to keep", en)
        self.assertNotIn("keep it forever", en.lower())
        self.assertIn("NOT free to keep", reel)
        self.assertIn("https://x.blogspot.com/p.html", comment)
