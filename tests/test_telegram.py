import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from src import pipeline, telegram_share
from src.common import Offer


def offer(**kw):
    base = dict(id="gog:1", title="Die Young", description="Bu oyun için bir macera ve hayatta kalma dünyası.",
                store="GOG", url="https://www.gog.com/en/game/die_young",
                thumbnail="https://images.gog-statics.com/a.jpg", genres=[], requirements="",
                offer_type="Süreli ücretsiz kampanya", end_at=None, source_note="kaynak", is_timed=True)
    base.update(kw)
    return Offer(**base)


def post_from(o, pid="p1", published="2026-12-06T10:00:00Z"):
    content, _, _ = pipeline.build_content(o, "Europe/Istanbul")
    return {"id": pid, "url": "http://example.blogspot.com/2026/12/x.html", "published": published,
            "title": f"{o.title} Free on {o.store} | Ücretsiz", "content": content}


class BilingualContentTests(unittest.TestCase):
    def test_english_first_then_turkish_with_switch_and_meta(self):
        o = offer(description_en="Survive & explore <an> open world.", original_price="₺299.00")
        html, _, _ = pipeline.build_content(o, "Europe/Istanbul")
        self.assertLess(html.index('id="en"'), html.index('id="tr"'))
        self.assertIn('href="#tr"', html)
        self.assertIn("Survive &amp; explore &lt;an&gt; open world.", html)
        self.assertIn("<s>₺299.00</s> → FREE", html)
        self.assertIn("<s>₺299.00</s> → ÜCRETSİZ", html)
        self.assertIn('class="fgd-meta"', html)

    def test_english_description_keeps_english_and_rejects_untranslatable(self):
        self.assertEqual(pipeline.english_description("A fast game about the sea.", 0), ("A fast game about the sea.", 0))
        with mock.patch.object(pipeline.requests, "get", side_effect=pipeline.requests.ConnectionError()):
            text, _ = pipeline.english_description("Bu oyun için bir macera ve strateji dünyası.", 0)
        self.assertEqual(text, "")


class CaptionTests(unittest.TestCase):
    def test_caption_from_meta(self):
        end = datetime(2026, 12, 10, 15, 0, tzinfo=timezone.utc)
        o = offer(end_at=end, description_en="Ready for survival? " * 3, original_price="₺299.00")
        info = telegram_share.parse_post(post_from(o))
        self.assertEqual(info["title"], "Die Young")
        self.assertEqual(info["image"], "https://images.gog-statics.com/a.jpg")
        cap = telegram_share.build_caption(info)
        self.assertIn("<b>Die Young (GOG)</b>", cap)
        self.assertIn("<s>₺299.00</s> ➔ <b>FREE</b>", cap)
        self.assertIn("Until 10 Dec 2026, 15:00 UTC", cap)
        self.assertIn("📝 <i>Ready for survival?", cap)

    def test_caption_escapes_and_respects_limit(self):
        info = {"title": "<b>x</b>", "store": "Steam", "price": "", "end": "", "timed": "0", "image": "",
                "desc_en": "word " * 600, "url": "https://x", "id": "1", "published": ""}
        cap = telegram_share.build_caption(info)
        self.assertIn("&lt;b&gt;x&lt;/b&gt;", cap)
        self.assertIn("Free to Play", cap)
        self.assertLessEqual(len(cap), telegram_share.CAPTION_LIMIT)

    def test_old_post_without_meta_uses_title_and_first_image(self):
        info = telegram_share.parse_post({"id": "9", "url": "https://b/x", "title": "Old Game ücretsiz: Steam fırsatı",
                                          "content": '<p>Türkçe</p><img src="https://img/x.jpg">'})
        self.assertEqual(info["image"], "https://img/x.jpg")
        self.assertEqual(info["desc_en"], "")
        self.assertIn("Limited Time", telegram_share.build_caption(info))
        self.assertEqual((info["title"], info["store"]), ("Old Game", "Steam"))
        cap = telegram_share.build_caption(info)
        self.assertIn("<b>Old Game (Steam)</b>", cap)
        self.assertNotIn("ücretsiz", cap)
        labelled = telegram_share.parse_post({"id": "8", "url": "https://b/y", "title": "Some Title",
                                              "labels": ["GOG", "Ücretsiz Oyun"], "content": ""})
        self.assertEqual(labelled["store"], "GOG")


class OldPostDescriptionTests(unittest.TestCase):
    def test_turkish_paragraph_is_translated_for_caption(self):
        content = "<h2>Oyun hakkında</h2>\n<p>Bu oyun için bir macera ve bulmaca dünyası.</p>"
        info = telegram_share.parse_post({"id": "1", "url": "https://b/x", "title": "Cats ücretsiz: Steam fırsatı",
                                          "content": content})
        self.assertEqual(info["desc_tr"], "Bu oyun için bir macera ve bulmaca dünyası.")
        with mock.patch.object(pipeline, "english_description", return_value=("A cozy puzzle adventure.", 10)) as tr:
            telegram_share.ensure_english_description(info)
        tr.assert_called_once()
        self.assertIn("A cozy puzzle adventure.", telegram_share.build_caption(info))

    def test_steam_post_uses_english_store_text_and_free_to_play_label(self):
        content = ('<h2>Oyun hakk&#305;nda</h2><p>T\u00fcrk\u00e7e a\u00e7\u0131klama burada ve \u00e7ok g\u00fczel.</p>'
                   '<a href="https://store.steampowered.com/app/123/">Steam</a>')
        info = telegram_share.parse_post({"id": "1", "url": "https://b/x", "title": "X ücretsiz: Steam fırsatı",
                                          "labels": ["Steam", "Süresiz Ücretsiz"], "content": content})
        self.assertTrue(info["desc_tr"])
        self.assertEqual((info["steam_app"], info["timed"]), ("123", "0"))
        payload = {"123": {"data": {"short_description": "Find 100 cats in Russia."}}}
        with mock.patch("src.common.get_json", return_value=payload), \
                mock.patch.object(pipeline, "english_description") as tr:
            telegram_share.ensure_english_description(info)
        tr.assert_not_called()
        cap = telegram_share.build_caption(info)
        self.assertIn("Find 100 cats in Russia.", cap)
        self.assertIn("Free to Play", cap)

    def test_existing_english_text_is_not_retranslated(self):
        info = {"desc_en": "Already English.", "desc_tr": "Türkçe"}
        with mock.patch.object(pipeline, "english_description") as tr:
            telegram_share.ensure_english_description(info)
        tr.assert_not_called()


class MainTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.sent_path, self.config_path = root / "data" / "telegram_sent.json", root / "config.json"
        self.config_path.write_text(json.dumps({"telegram_enabled": True, "telegram_chat_id": "@chan"}), encoding="utf-8")
        for p in [mock.patch.object(telegram_share, "SENT_PATH", self.sent_path),
                  mock.patch.object(telegram_share, "CONFIG_PATH", self.config_path),
                  mock.patch.object(pipeline, "english_description", return_value=("English text.", 0)),
                  mock.patch.object(telegram_share, "cover_with_badge", return_value=None),
                  mock.patch.dict("os.environ", {"BLOGGER_BLOG_ID": "1", "TELEGRAM_BOT_TOKEN": "t", "DRY_RUN": "0", "TEST_LATEST": "0"})]:
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self.tmp.cleanup)

    def service(self, posts):
        svc = mock.Mock()
        svc.posts.return_value.list.return_value.execute.return_value = {"items": posts}
        return svc

    def test_first_run_records_baseline_and_sends_nothing(self):
        with mock.patch.object(telegram_share, "telegram_call") as call:
            self.assertEqual(telegram_share.main([], service=self.service([post_from(offer())])), 0)
        call.assert_not_called()
        self.assertIn("p1", json.loads(self.sent_path.read_text())["sent"])

    def test_new_post_sent_once_with_blog_button(self):
        self.sent_path.parent.mkdir(parents=True)
        self.sent_path.write_text(json.dumps({"sent": {"old": {}}}))
        svc = self.service([post_from(offer(), "new")])
        with mock.patch.object(telegram_share, "telegram_call", return_value={"ok": True, "result": {"message_id": 5}}) as call:
            telegram_share.main([], service=svc)
            telegram_share.main([], service=svc)
        self.assertEqual(call.call_count, 1)
        method, payload = call.call_args[0][1], call.call_args[0][2]
        self.assertEqual(method, "sendPhoto")
        self.assertEqual(payload["chat_id"], "@chan")
        self.assertEqual(payload["reply_markup"]["inline_keyboard"][0][0]["url"], "https://example.blogspot.com/2026/12/x.html")

    def test_post_approved_without_telegram_is_not_sent(self):
        self.sent_path.parent.mkdir(parents=True)
        self.sent_path.write_text(json.dumps({"sent": {}}))
        p = post_from(offer())
        p["content"] = p["content"].replace('class="fgd-meta"', 'class="fgd-meta" data-channels="fb fb_en"')
        with mock.patch.object(telegram_share, "telegram_call") as call:
            self.assertEqual(telegram_share.main([], service=self.service([p])), 0)
        call.assert_not_called()

    def test_photo_failure_falls_back_to_text_and_failure_not_recorded(self):
        self.sent_path.parent.mkdir(parents=True)
        self.sent_path.write_text(json.dumps({"sent": {}}))
        with mock.patch.object(telegram_share, "telegram_call", side_effect=[
                {"ok": False, "description": "bad photo"}, {"ok": True, "result": {"message_id": 1}}]):
            self.assertEqual(telegram_share.main([], service=self.service([post_from(offer(), "a")])), 0)
        self.assertIn("a", json.loads(self.sent_path.read_text())["sent"])
        with mock.patch.object(telegram_share, "telegram_call", return_value={"ok": False, "description": "x"}):
            self.assertEqual(telegram_share.main([], service=self.service([post_from(offer(), "b")])), 1)
        self.assertNotIn("b", json.loads(self.sent_path.read_text())["sent"])

    def test_test_latest_sends_newest_without_recording(self):
        posts = [post_from(offer(), "a", "2026-12-01T00:00:00Z"), post_from(offer(title="Newest"), "b", "2026-12-05T00:00:00Z")]
        with mock.patch.dict("os.environ", {"TEST_LATEST": "1"}), \
                mock.patch.object(telegram_share, "telegram_call", return_value={"ok": True, "result": {}}) as call:
            self.assertEqual(telegram_share.main([], service=self.service(posts)), 0)
        self.assertIn("Newest", call.call_args[0][2]["caption"])
        self.assertFalse(self.sent_path.exists())

    def reminder_state(self, sent_hours_ago=30, **extra):
        self.sent_path.parent.mkdir(parents=True, exist_ok=True)
        sent_at = (datetime.now(timezone.utc) - timedelta(hours=sent_hours_ago)).isoformat()
        record = {"title": "t", "url": "https://example.blogspot.com/x.html", "sent_at": sent_at, "message_id": "7", **extra}
        self.sent_path.write_text(json.dumps({"sent": {"r": record}}))

    def test_last_day_reminder_sent_once_as_reply(self):
        self.reminder_state()
        ends = datetime.now(timezone.utc) + timedelta(hours=10)
        svc = self.service([post_from(offer(end_at=ends), "r")])
        with mock.patch.object(telegram_share, "telegram_call", return_value={"ok": True, "result": {"message_id": 9}}) as call:
            self.assertEqual(telegram_share.main([], service=svc), 0)
            self.assertEqual(telegram_share.main([], service=svc), 0)
        self.assertEqual(call.call_count, 1)
        method, payload = call.call_args[0][1], call.call_args[0][2]
        self.assertEqual(method, "sendMessage")
        self.assertIn("LAST CHANCE", payload["text"])
        self.assertIn("Die Young (GOG)", payload["text"])
        self.assertEqual(payload["reply_parameters"]["message_id"], 7)
        self.assertEqual(payload["reply_markup"]["inline_keyboard"][0][0]["url"], "https://example.blogspot.com/x.html")
        self.assertIn("reminded_at", json.loads(self.sent_path.read_text())["sent"]["r"])

    def test_no_reminder_when_far_off_ended_baseline_or_just_shared(self):
        now = datetime.now(timezone.utc)
        cases = [({}, now + timedelta(hours=40)), ({}, now - timedelta(hours=1)), ({}, None),
                 ({"baseline": True}, now + timedelta(hours=5))]
        for extra, ends in cases:
            self.reminder_state(**extra)
            with mock.patch.object(telegram_share, "telegram_call") as call:
                telegram_share.main([], service=self.service([post_from(offer(end_at=ends), "r")]))
            call.assert_not_called()
        self.reminder_state(sent_hours_ago=2)
        with mock.patch.object(telegram_share, "telegram_call") as call:
            telegram_share.main([], service=self.service([post_from(offer(end_at=now + timedelta(hours=5)), "r")]))
        call.assert_not_called()

    def test_failed_reminder_is_retried_and_fails_the_run(self):
        self.reminder_state()
        svc = self.service([post_from(offer(end_at=datetime.now(timezone.utc) + timedelta(hours=3)), "r")])
        with mock.patch.object(telegram_share, "telegram_call", return_value={"ok": False, "description": "x"}):
            self.assertEqual(telegram_share.main([], service=svc), 1)
        self.assertNotIn("reminded_at", json.loads(self.sent_path.read_text())["sent"]["r"])

    def test_disabled_does_nothing(self):
        self.config_path.write_text(json.dumps({"telegram_enabled": False}))
        self.assertEqual(telegram_share.main([], service=mock.Mock()), 0)
        self.assertFalse(self.sent_path.exists())


if __name__ == "__main__":
    unittest.main()


class BloggerRequestTests(unittest.TestCase):
    def test_list_parameters_are_valid_for_the_real_blogger_api(self):
        # Builds the request against Blogger's bundled discovery document: invalid enum values raise TypeError.
        from googleapiclient.discovery import build
        service = build("blogger", "v3", developerKey="x", static_discovery=True)
        captured = {}

        class Capture:
            def __getattr__(self, name):
                return getattr(service, name)

            def posts(self):
                posts = service.posts()

                class P:
                    def list(self, **kw):
                        captured["request"] = posts.list(**kw)
                        return mock.Mock(execute=mock.Mock(return_value={"items": []}))
                return P()
        telegram_share.live_posts(Capture(), "123")
        self.assertIn("status=LIVE", captured["request"].uri)


class StoreBadgeTests(unittest.TestCase):
    def test_badge_is_drawn_for_known_store_only(self):
        from PIL import Image
        from src import store_badge
        cover = Image.new("RGB", (460, 215), "#ffffff")
        out = store_badge.draw_badge(cover, "Steam")
        self.assertEqual(out.size, cover.size)
        self.assertNotEqual(out.getpixel((20, 200)), (255, 255, 255))  # bottom-left corner changed
        self.assertEqual(out.getpixel((440, 10)), (255, 255, 255))
        self.assertIs(store_badge.draw_badge(cover, "Unknown Store"), cover)
        self.assertIsNotNone(store_badge.badge_for("Prime Gaming"))

    def test_badged_photo_is_uploaded_and_falls_back_to_url(self):
        info = telegram_share.parse_post(post_from(offer()))
        info["url"] = "https://b/x"
        with mock.patch.object(telegram_share, "cover_with_badge", return_value=b"jpeg"), \
                mock.patch.object(telegram_share, "telegram_call", side_effect=[
                    {"ok": False, "description": "upload failed"}, {"ok": True, "result": {"message_id": 3}}]) as call:
            self.assertEqual(telegram_share.send_post("t", "@c", info), (True, "3"))
        self.assertEqual(call.call_args_list[0].kwargs.get("photo"), b"jpeg")
        self.assertEqual(call.call_args_list[1].args[2]["photo"], info["image"])

    def test_multipart_form_encodes_keyboard_as_json(self):
        with mock.patch.object(telegram_share.requests, "post") as post:
            post.return_value.json.return_value = {"ok": True}
            telegram_share.telegram_call("t", "sendPhoto", {"chat_id": "@c", "reply_markup": {"a": 1}}, photo=b"x")
        kwargs = post.call_args.kwargs
        self.assertEqual(kwargs["data"]["reply_markup"], '{"a": 1}')
        self.assertIn("photo", kwargs["files"])


class DamagedPostRestoreTests(unittest.TestCase):
    """Blogger's editor published QUTAS67 with an empty body and Charmosaic without fgd-meta (2026-12-11)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "originals.json"
        self.patch = mock.patch.object(telegram_share, "ORIGINALS_PATH", self.path)
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        self.tmp.cleanup()

    def test_pipeline_keeps_original_and_empty_or_stripped_post_is_restored(self):
        good = post_from(offer(description_en="An English line about the game."), pid="p1")
        with mock.patch.object(pipeline, "ORIGINALS_PATH", self.path):
            pipeline.remember_original("p1", "Die Young", good["content"], datetime.now(timezone.utc))
            pipeline.remember_original("p2", "Other", good["content"], datetime.now(timezone.utc))
        empty = dict(good, content="")
        stripped = dict(good, id="p2", content=good["content"].split('<div class="fgd-meta"')[0])
        self.assertTrue(telegram_share.is_damaged(empty["content"]))
        self.assertTrue(telegram_share.is_damaged(stripped["content"]))
        self.assertFalse(telegram_share.is_damaged(good["content"]))
        service = mock.Mock()
        broken = telegram_share.restore_damaged_posts(service, "blog", [empty, stripped], set())
        self.assertEqual(broken, 0)
        self.assertEqual(service.posts().patch.call_count, 2)
        self.assertEqual(empty["content"], good["content"])
        self.assertEqual(telegram_share.parse_post(stripped)["desc_en"], "An English line about the game.")

    def test_empty_post_without_original_is_held_back(self):
        service = mock.Mock()
        post = {"id": "x", "title": "Empty", "content": ""}
        self.assertEqual(telegram_share.restore_damaged_posts(service, "blog", [post], set()), 1)
        self.assertTrue(post["_empty"])
        service.posts().patch.assert_not_called()

    def test_already_shared_posts_are_left_alone(self):
        service = mock.Mock()
        post = {"id": "x", "title": "Old", "content": ""}
        self.assertEqual(telegram_share.restore_damaged_posts(service, "blog", [post], {"x"}), 0)
        service.posts().patch.assert_not_called()

    def test_old_originals_are_pruned(self):
        with mock.patch.object(pipeline, "ORIGINALS_PATH", self.path):
            now = datetime.now(timezone.utc)
            pipeline.remember_original("old", "Old", "<p>x</p>", now - timedelta(days=60))
            pipeline.remember_original("new", "New", "<p>y</p>", now)
        self.assertEqual(set(json.loads(self.path.read_text(encoding="utf-8"))), {"new"})
