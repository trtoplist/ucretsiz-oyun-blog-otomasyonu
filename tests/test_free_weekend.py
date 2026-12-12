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
            with mock.patch.object(free_weekend, "SENT_PATH", sent_path), \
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
            with mock.patch.object(free_weekend, "SENT_PATH", sent_path), \
                    mock.patch.dict(free_weekend.os.environ, {"TELEGRAM_BOT_TOKEN": "t", "FACEBOOK_EN_PAGE_TOKEN": "", "DRY_RUN": "0"}), \
                    mock.patch.object(free_weekend, "find_free_weekends", return_value=[game]), \
                    mock.patch.object(free_weekend, "cover_image", return_value=None), \
                    mock.patch.object(free_weekend, "send_telegram", side_effect=[(False, "x"), (True, "7")]) as tg:
                self.assertEqual(free_weekend.main([]), 1)
                self.assertEqual(free_weekend.main([]), 0)
            self.assertEqual(tg.call_count, 2)


if __name__ == "__main__":
    unittest.main()
