import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from src import facebook_share
from tests.test_telegram import offer, post_from

PAGE = "123456"


class MessageTests(unittest.TestCase):
    def test_turkish_message_with_price_end_link_and_hashtags(self):
        end = datetime(2026, 12, 10, 16, 0, tzinfo=timezone.utc)
        info = facebook_share.parse_post(post_from(offer(original_price="₺299,00", end_at=end)))
        info["url"] = "https://example.blogspot.com/x.html"
        msg = facebook_share.build_message(info)
        self.assertTrue(msg.startswith("🚨 BEDAVA OYUN ALARMI! 🚨"))
        self.assertIn("🎮 Die Young şu an GOG'da tamamen ÜCRETSİZ!", msg)
        self.assertIn("Normal fiyatı ₺299,00, bugün 0 ₺ 🔥", msg)
        self.assertIn("⏰ Son gün: 10 Aralık 2026, 19:00 (TR saati)", msg)
        self.assertNotIn("https://", msg)  # link goes in the first comment
        self.assertIn("link ilk yorumda", msg)
        self.assertIn("👉 Nasıl alınır: https://example.blogspot.com/x.html", facebook_share.build_message(info, False))
        self.assertIn("#BedavaOyun #ÜcretsizOyun #GOG #PCOyun #OyunFırsatı #DieYoung", msg)

    def test_store_suffixes_and_free_to_play(self):
        info = facebook_share.parse_post(post_from(offer(store="Epic Games", is_timed=False)))
        info["timed"] = "0"
        msg = facebook_share.build_message(info)
        self.assertIn("Epic Games'te tamamen", msg)
        self.assertIn("Süresiz ücretsiz", msg)
        self.assertIn("#EpicGames", msg)
        self.assertEqual(facebook_share.game_hashtag("Half-Life 2: Deathmatch"), "#HalfLife2Deathmatch")


class MainTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.sent_path, self.config_path = root / "data" / "facebook_sent.json", root / "config.json"
        self.config_path.write_text(json.dumps({"facebook_enabled": True, "facebook_page_id": PAGE,
                                                "facebook_story_enabled": False,
                                                "facebook_reel_enabled": False}), encoding="utf-8")
        for p in [mock.patch.object(facebook_share, "SENT_PATH", self.sent_path),
                  mock.patch.object(facebook_share, "CONFIG_PATH", self.config_path),
                  mock.patch.object(facebook_share, "cover_with_badge", return_value=b"jpg"),
                  mock.patch.object(facebook_share, "pause"),
                  mock.patch.dict("os.environ", {"BLOGGER_BLOG_ID": "1", "FACEBOOK_PAGE_TOKEN": "t",
                                                 "DRY_RUN": "0", "FACEBOOK_TEST_LATEST": "0"})]:
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self.tmp.cleanup)

    def service(self, posts):
        svc = mock.Mock()
        svc.posts.return_value.list.return_value.execute.return_value = {"items": posts}
        return svc

    def graph(self, *results, me=PAGE):
        responses = [{"id": me, "name": "Sayfa"}, *results]
        return mock.patch.object(facebook_share, "graph_call", side_effect=responses)

    def test_token_for_another_page_stops_everything(self):
        with self.graph(me="999") as call:
            self.assertEqual(facebook_share.main([], service=self.service([post_from(offer())])), 1)
        self.assertEqual(call.call_count, 1)  # only the identity check, no post
        self.assertFalse(self.sent_path.exists())

    def test_first_run_baseline_then_new_post_as_photo_to_configured_page(self):
        with self.graph() as call:
            facebook_share.main([], service=self.service([post_from(offer())]))
        self.assertEqual(call.call_count, 1)
        with self.graph({"id": "ph", "post_id": f"{PAGE}_9"}, {"id": "c1"}) as call:
            self.assertEqual(facebook_share.main([], service=self.service(
                [post_from(offer()), post_from(offer(title="New Game"), "p2", "2026-12-07T10:00:00Z")])), 0)
        method, path, _, data = call.call_args_list[1][0][:4]
        self.assertEqual((method, path), ("POST", f"{PAGE}/photos"))
        self.assertEqual(call.call_args_list[1][1]["photo"], b"jpg")
        self.assertIn("New Game", data["message"])
        self.assertNotIn("https://", data["message"])
        method, path, _, data = call.call_args_list[2][0][:4]
        self.assertEqual((method, path), ("POST", f"{PAGE}_9/comments"))
        self.assertIn("https://example.blogspot.com/2026/12/x.html", data["message"])
        record = json.loads(self.sent_path.read_text())["sent"]["p2"]
        self.assertEqual((record["post_id"], record["comment_id"]), (f"{PAGE}_9", "c1"))
        with self.graph() as call:
            facebook_share.main([], service=self.service([post_from(offer(title="New Game"), "p2")]))
        self.assertEqual(call.call_count, 1)  # not posted twice

    def test_failure_is_not_recorded(self):
        self.sent_path.parent.mkdir(parents=True)
        self.sent_path.write_text(json.dumps({"sent": {}}))
        err = {"error": {"message": "x", "code": 200}}
        with self.graph(err, err, err):
            self.assertEqual(facebook_share.main([], service=self.service([post_from(offer())])), 1)
        self.assertNotIn("p1", json.loads(self.sent_path.read_text())["sent"])

    def test_last_chance_once(self):
        now = datetime.now(timezone.utc)
        self.sent_path.parent.mkdir(parents=True)
        self.sent_path.write_text(json.dumps({"sent": {"r": {"title": "Die Young", "url": "https://e.com/x.html",
                                                              "sent_at": (now - timedelta(hours=30)).isoformat()}}}))
        svc = self.service([post_from(offer(end_at=now + timedelta(hours=5)), "r")])
        with self.graph({"id": f"{PAGE}_3"}, {"id": "c2"}) as call:
            self.assertEqual(facebook_share.main([], service=svc), 0)
        self.assertEqual(call.call_args_list[1][0][1], f"{PAGE}/feed")
        self.assertIn("SON ŞANS", call.call_args_list[1][0][3]["message"])
        self.assertNotIn("link", call.call_args_list[1][0][3])
        self.assertEqual(call.call_args_list[2][0][1], f"{PAGE}_3/comments")
        with self.graph() as call:
            facebook_share.main([], service=svc)
        self.assertEqual(call.call_count, 1)

    def test_failed_comment_keeps_post_and_is_retried_next_run(self):
        self.sent_path.parent.mkdir(parents=True)
        self.sent_path.write_text(json.dumps({"sent": {}}))
        err = {"error": {"message": "(#200) permission", "code": 200}}
        with self.graph({"id": "ph", "post_id": f"{PAGE}_5"}, err):
            self.assertEqual(facebook_share.main([], service=self.service([post_from(offer())])), 1)
        record = json.loads(self.sent_path.read_text())["sent"]["p1"]
        self.assertTrue(record["comment_pending"])
        with self.graph({"id": "c9"}) as call:  # next run: only the comment, the post is not repeated
            self.assertEqual(facebook_share.main([], service=self.service([post_from(offer())])), 0)
        self.assertEqual(call.call_args_list[1][0][1], f"{PAGE}_5/comments")
        record = json.loads(self.sent_path.read_text())["sent"]["p1"]
        self.assertEqual(record["comment_id"], "c9")
        self.assertNotIn("comment_pending", record)

    def enable_story(self):
        self.config_path.write_text(json.dumps({"facebook_enabled": True, "facebook_page_id": PAGE,
                                                "facebook_reel_enabled": False}), encoding="utf-8")
        self.sent_path.parent.mkdir(parents=True)
        self.sent_path.write_text(json.dumps({"sent": {}}))

    def test_new_post_also_goes_to_page_story(self):
        self.enable_story()
        with mock.patch.object(facebook_share, "story_image", return_value=b"story") as draw, \
                self.graph({"id": "ph", "post_id": f"{PAGE}_5"}, {"id": "c1"}, {"id": "up1"},
                           {"success": True, "post_id": "st1"}) as call:
            self.assertEqual(facebook_share.main([], service=self.service([post_from(offer())])), 0)
        self.assertEqual(draw.call_args[0][0]["title"], "Die Young")
        upload, story = call.call_args_list[3], call.call_args_list[4]
        self.assertEqual(upload[0][1], f"{PAGE}/photos")
        self.assertEqual(upload[0][3], {"published": "false"})
        self.assertEqual(upload[1]["photo"], b"story")
        self.assertEqual((story[0][1], story[0][3]), (f"{PAGE}/photo_stories", {"photo_id": "up1"}))
        self.assertEqual(json.loads(self.sent_path.read_text())["sent"]["p1"]["story"], "st1")

    def test_failed_story_keeps_post_and_reports(self):
        self.enable_story()
        with mock.patch.object(facebook_share, "story_image", return_value=None), \
                self.graph({"id": "ph", "post_id": f"{PAGE}_5"}, {"id": "c1"}) as call:
            self.assertEqual(facebook_share.main([], service=self.service([post_from(offer())])), 1)
        self.assertEqual(call.call_count, 3)  # no upload without an image
        record = json.loads(self.sent_path.read_text())["sent"]["p1"]
        self.assertEqual(record["post_id"], f"{PAGE}_5")
        self.assertIn("story_error", record)

    def enable_reel(self):
        self.config_path.write_text(json.dumps({"facebook_enabled": True, "facebook_page_id": PAGE,
                                                "facebook_story_enabled": False}), encoding="utf-8")
        self.sent_path.parent.mkdir(parents=True)
        self.sent_path.write_text(json.dumps({"sent": {}}))

    def test_new_post_also_goes_out_as_reel_on_this_page(self):
        self.enable_reel()
        with mock.patch.object(facebook_share, "reel_video", return_value=(b"mp4", b"jpg")) as make, \
                mock.patch.object(facebook_share, "upload_video", return_value={"success": True}) as up, \
                self.graph({"id": "ph", "post_id": f"{PAGE}_5"}, {"id": "c1"}, {"video_id": "777"}, {"success": True},
                           {"success": True, "post_id": "rl1"}, {"from": {"id": PAGE}}, {"id": "rc1"}) as call:
            self.assertEqual(facebook_share.main([], service=self.service([post_from(offer())])), 0)
        self.assertEqual(make.call_args[0][0]["title"], "Die Young")
        start, thumb, finish = call.call_args_list[3], call.call_args_list[4], call.call_args_list[5]
        self.assertEqual((thumb[0][1], thumb[0][3], thumb[1]["photo"]), ("777/thumbnails", {"is_preferred": "true"}, b"jpg"))
        self.assertEqual((start[0][1], start[0][3]), (f"{PAGE}/video_reels", {"upload_phase": "start"}))
        self.assertEqual(up.call_args[0][1:], ("777", b"mp4"))
        self.assertEqual(finish[0][1], f"{PAGE}/video_reels")
        self.assertEqual(finish[0][3]["video_state"], "PUBLISHED")
        self.assertIn("link ilk yorumda", finish[0][3]["description"])
        self.assertNotIn("http", finish[0][3]["description"])
        comment = call.call_args_list[7]
        self.assertEqual(comment[0][1], "777/comments")
        self.assertIn("https://", comment[0][3]["message"])
        record = json.loads(self.sent_path.read_text())["sent"]["p1"]
        self.assertEqual(record["reel"], "777")
        self.assertNotIn("reel_comment_error", record)

    NOT_READY = {"error": {"message": "Object with ID '777' does not exist", "code": 100}}

    def test_reel_still_processing_is_read_again_before_the_comment(self):
        responses = [self.NOT_READY, self.NOT_READY, {"from": {"id": PAGE}}, {"id": "rc1"}]
        with mock.patch.object(facebook_share, "graph_call", side_effect=responses) as call:
            ok, detail = facebook_share.comment_on_reel("t", PAGE, "777", {"title": "x", "url": "https://e.com"})
        self.assertEqual((ok, detail), (True, "rc1"))
        self.assertEqual(facebook_share.pause.call_count, 2)
        self.assertEqual(call.call_args_list[3][0][1], "777/comments")

    def test_unreadable_reel_comment_waits_for_next_run_without_alert_then_succeeds(self):
        self.enable_reel()
        not_ready = [self.NOT_READY] * (1 + len(facebook_share.REEL_READ_WAITS))
        with mock.patch.object(facebook_share, "reel_video", return_value=(b"mp4", b"jpg")), \
                mock.patch.object(facebook_share, "upload_video", return_value={"success": True}), \
                self.graph({"id": "ph", "post_id": f"{PAGE}_5"}, {"id": "c1"}, {"video_id": "777"}, {"success": True},
                           {"success": True}, *not_ready):
            self.assertEqual(facebook_share.main([], service=self.service([post_from(offer())])), 0)
        record = json.loads(self.sent_path.read_text())["sent"]["p1"]
        self.assertEqual((record["reel"], record["reel_comment_attempts"]), ("777", 1))
        self.assertIn("okunamadı", record["reel_comment_error"])
        with self.graph({"from": {"id": PAGE}}, {"id": "rc9"}) as call:
            self.assertEqual(facebook_share.main([], service=self.service([post_from(offer())])), 0)
        self.assertEqual(call.call_args_list[2][0][1], "777/comments")
        record = json.loads(self.sent_path.read_text())["sent"]["p1"]
        self.assertEqual(record["reel_comment_id"], "rc9")
        self.assertNotIn("reel_comment_error", record)

    def test_reel_comment_that_never_works_alerts_once_after_last_attempt(self):
        self.enable_reel()
        last = facebook_share.MAX_COMMENT_ATTEMPTS - 1
        self.sent_path.write_text(json.dumps({"sent": {"p1": {
            "title": "Die Young", "url": "https://e.com/x.html", "reel": "777",
            "reel_comment_error": "x", "reel_comment_attempts": last}}}))
        with self.graph(self.NOT_READY):
            self.assertEqual(facebook_share.main([], service=self.service([post_from(offer())])), 1)
        with self.graph() as call:  # attempts used up: no more calls, no more alerts
            self.assertEqual(facebook_share.main([], service=self.service([post_from(offer())])), 0)
        self.assertEqual(call.call_count, 1)

    def test_reel_comment_never_on_another_pages_video(self):
        with mock.patch.object(facebook_share, "graph_call", side_effect=[{"from": {"id": "999"}}]) as call:
            ok, _ = facebook_share.comment_on_reel("t", PAGE, "777", {"title": "x", "url": "https://e.com"})
        self.assertFalse(ok)
        self.assertEqual(call.call_count, 1)  # only the owner check

    def test_failed_reel_keeps_post_and_reports(self):
        self.enable_reel()
        with mock.patch.object(facebook_share, "reel_video", return_value=(b"mp4", b"jpg")), \
                mock.patch.object(facebook_share, "upload_video", return_value={"error": {"message": "x"}}), \
                self.graph({"id": "ph", "post_id": f"{PAGE}_5"}, {"id": "c1"}, {"video_id": "777"}) as call:
            self.assertEqual(facebook_share.main([], service=self.service([post_from(offer())])), 1)
        self.assertEqual(call.call_count, 4)  # never published after a failed upload
        record = json.loads(self.sent_path.read_text())["sent"]["p1"]
        self.assertEqual(record["post_id"], f"{PAGE}_5")
        self.assertIn("reel_error", record)

    def test_comment_never_goes_to_another_pages_post(self):
        ok, detail = facebook_share.add_link_comment("t", PAGE, "999_1", {"title": "x", "url": "https://e.com"})
        self.assertFalse(ok)

    def test_missing_token_or_disabled_is_skipped_quietly(self):
        with mock.patch.dict("os.environ", {"FACEBOOK_PAGE_TOKEN": ""}), self.graph() as call:
            self.assertEqual(facebook_share.main([], service=mock.Mock()), 0)
        call.assert_not_called()
        self.config_path.write_text(json.dumps({"facebook_enabled": True, "facebook_page_id": ""}))
        self.assertEqual(facebook_share.main([], service=mock.Mock()), 0)


class EnglishPageTests(unittest.TestCase):
    EN_PAGE = "777000"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.tr_path, self.en_path = root / "data" / "facebook_sent.json", root / "data" / "facebook_en_sent.json"
        self.config_path = root / "config.json"
        self.config_path.write_text(json.dumps({"facebook_enabled": True, "facebook_page_id": PAGE,
                                                "facebook_en_enabled": True, "facebook_en_page_id": self.EN_PAGE,
                                                "facebook_en_reel_enabled": False}), encoding="utf-8")
        self.en_path.parent.mkdir(parents=True)
        self.en_path.write_text(json.dumps({"sent": {}}))
        for p in [mock.patch.object(facebook_share, "SENT_PATH", self.tr_path),
                  mock.patch.object(facebook_share, "SENT_PATH_EN", self.en_path),
                  mock.patch.object(facebook_share, "CONFIG_PATH", self.config_path),
                  mock.patch.object(facebook_share, "cover_with_badge", return_value=b"jpg"),
                  mock.patch.dict("os.environ", {"BLOGGER_BLOG_ID": "1", "FACEBOOK_EN_PAGE_TOKEN": "en",
                                                 "FACEBOOK_PAGE_TOKEN": "tr", "DRY_RUN": "0",
                                                 "FACEBOOK_TEST_LATEST": "0"})]:
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self.tmp.cleanup)

    def test_english_message(self):
        end = datetime(2026, 12, 10, 16, 0, tzinfo=timezone.utc)
        info = facebook_share.parse_post(post_from(offer(original_price="$19.99", end_at=end)))
        info["url"] = "https://example.blogspot.com/x.html"
        with mock.patch.object(facebook_share, "LANG", "en"):
            msg = facebook_share.build_message(info)
            reel = facebook_share.reel_text(info)
            comment = facebook_share.comment_text(info)
        self.assertTrue(msg.startswith("🚨 FREE GAME ALERT! 🚨"))
        self.assertIn("🎮 Die Young is 100% FREE on GOG right now!", msg)
        self.assertIn("⏰ Free until: Dec 10, 2026, 16:00 UTC", msg)
        self.assertIn("link in the first comment", msg)
        self.assertNotIn("https://", msg)
        self.assertIn("#FreeGames #FreePCGames #GOG #PCGaming #Giveaway #DieYoung", msg)
        self.assertNotIn("ı", msg + reel)  # no Turkish words
        self.assertIn("https://example.blogspot.com/x.html", comment)
        self.assertTrue(facebook_share.build_message(info).startswith("🚨 BEDAVA"))  # Turkish again outside

    def test_english_page_posts_only_to_its_own_page_with_its_own_token(self):
        responses = [{"id": self.EN_PAGE, "name": "Free Game Alarm"}, {"id": "ph", "post_id": f"{self.EN_PAGE}_5"},
                     {"id": "c1"}]
        with mock.patch.object(facebook_share, "graph_call", side_effect=responses) as call, \
                mock.patch.object(facebook_share, "post_story") as story:
            self.assertEqual(facebook_share.main(["--lang=en"], service=MainTests.service(None, [post_from(offer())])), 0)
        self.assertEqual(call.call_args_list[0][0][2], "en")
        self.assertEqual(call.call_args_list[1][0][1], f"{self.EN_PAGE}/photos")
        self.assertIn("FREE GAME ALERT", call.call_args_list[1][0][3]["message"])
        self.assertIn("How to claim", call.call_args_list[2][0][3]["message"])
        story.assert_not_called()  # Facebook makes stories from Reels itself
        self.assertIn("p1", json.loads(self.en_path.read_text())["sent"])
        self.assertFalse(self.tr_path.exists())  # Turkish record untouched

    def test_post_approved_for_other_places_is_not_shared(self):
        p = post_from(offer())
        for lang, chosen, calls in (("en", "tg fb", 1), ("tr", "tg fb_en", 1), ("en", "none", 1)):
            q = dict(p, content=p["content"].replace('class="fgd-meta"', f'class="fgd-meta" data-channels="{chosen}"'))
            self.assertIn("data-channels", q["content"])
            page = self.EN_PAGE if lang == "en" else PAGE
            for path in (self.tr_path, self.en_path):
                path.write_text(json.dumps({"sent": {}}))
            with mock.patch.object(facebook_share, "graph_call", side_effect=[{"id": page, "name": "x"}]) as call:
                self.assertEqual(facebook_share.main([f"--lang={lang}"], service=MainTests.service(None, [q])), 0)
            self.assertEqual(call.call_count, calls)  # only the Page check

    def test_turkish_token_on_english_step_stops(self):
        with mock.patch.object(facebook_share, "graph_call", side_effect=[{"id": PAGE}]) as call:
            self.assertEqual(facebook_share.main(["--lang=en"], service=mock.Mock()), 1)
        self.assertEqual(call.call_count, 1)

    def test_english_reel_frames(self):
        from PIL import Image
        from src.facebook_reel import frames, en_end_text
        cover = Image.new("RGB", (460, 215), (40, 90, 160))
        end = datetime(2026, 12, 10, 16, 0, tzinfo=timezone.utc)
        self.assertEqual(en_end_text(end, False), "Ends Dec 10, 16:00 UTC")
        self.assertEqual(next(frames(cover, {"title": "Die Young", "store": "GOG", "price": "$9.99"}, end, lang="en")).size,
                         (1080, 1920))


class StoryImageTests(unittest.TestCase):
    def test_story_is_vertical_jpeg_for_each_store_and_any_title(self):
        import io
        from PIL import Image
        from src.facebook_story import render_story
        cover = Image.new("RGB", (460, 215), (40, 90, 160))
        end = datetime(2026, 12, 10, 16, 0, tzinfo=timezone.utc)
        for store, title in [("Steam", "牛来沉默"), ("Epic Games", "A " * 60), ("GOG", "Die Young"), ("Other", "İğüşöç")]:
            data = render_story(cover, {"title": title, "store": store, "price": "₺99,00", "timed": "1"}, end)
            image = Image.open(io.BytesIO(data))
            self.assertEqual((image.format, image.size), ("JPEG", (1080, 1920)))


class ReelVideoTests(unittest.TestCase):
    @unittest.skipUnless(__import__("shutil").which("ffmpeg"), "ffmpeg yok")
    def test_reel_is_vertical_9s_h264_with_48k_audio(self):
        import json as _json, subprocess, tempfile as _tf
        from PIL import Image
        from src.facebook_reel import render_reel
        cover = Image.new("RGB", (460, 215), (40, 90, 160))
        end = datetime(2026, 12, 10, 16, 0, tzinfo=timezone.utc)
        data = render_reel(cover, {"title": "牛来沉默", "store": "Other", "price": "₺99,00", "timed": "1"}, end)
        with _tf.NamedTemporaryFile(suffix=".mp4") as f:
            f.write(data)
            f.flush()
            probe = _json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json",
                                                f.name], capture_output=True, check=True).stdout)
        video = next(s for s in probe["streams"] if s["codec_type"] == "video")
        audio = next(s for s in probe["streams"] if s["codec_type"] == "audio")
        self.assertEqual((video["codec_name"], video["width"], video["height"]), ("h264", 1080, 1920))
        self.assertEqual((audio["codec_name"], audio["sample_rate"]), ("aac", "48000"))
        self.assertAlmostEqual(float(probe["format"]["duration"]), 9.0, delta=0.2)

    def test_reel_frames_for_each_store_and_title(self):
        from PIL import Image
        from src.facebook_reel import frames
        cover = Image.new("RGB", (300, 450), (90, 40, 160))  # tall cover too
        for store, title in [("Steam", "A " * 60), ("Epic Games", "İğüşöç"), ("GOG", "Die Young")]:
            gen = frames(cover, {"title": title, "store": store, "timed": "0"}, None)
            first = next(gen)
            self.assertEqual(first.size, (1080, 1920))
        from src.facebook_reel import poster
        self.assertTrue(poster(cover, {"title": "Die Young", "store": "GOG"}).startswith(b"\xff\xd8"))


class SecurityTests(unittest.TestCase):
    def test_appsecret_proof_added_only_with_secret(self):
        with mock.patch.dict("os.environ", {"FACEBOOK_APP_SECRET": ""}):
            self.assertEqual(facebook_share.auth_params("tok"), {"access_token": "tok"})
        with mock.patch.dict("os.environ", {"FACEBOOK_APP_SECRET": "sec"}):
            proof = facebook_share.auth_params("tok")["appsecret_proof"]
        import hashlib, hmac
        self.assertEqual(proof, hmac.new(b"sec", b"tok", hashlib.sha256).hexdigest())

    def test_workflows_cannot_be_started_by_outsiders(self):
        # Only manual/API dispatch (needs write access). No pull_request/issue/fork triggers that could reach secrets.
        import re
        for path in Path(__file__).resolve().parents[1].joinpath(".github", "workflows").glob("*.yml"):
            block = re.search(r"^on:\n((?:[ #].*\n|\n)*)", path.read_text(encoding="utf-8"), re.M).group(1)
            triggers = set(re.findall(r"^  ([a-z_]+):", block, re.M))
            self.assertEqual(triggers, {"workflow_dispatch"}, path.name)


if __name__ == "__main__":
    unittest.main()
