import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from src import pipeline
from src.common import Offer


def offer(oid="gog:1", store="GOG", url="https://www.gog.com/en/game/x", end_at=None, is_timed=True, desc="A short description of the game."):
    return Offer(oid, f"Title {oid}", desc, store, url, "", ["Action"], "", "Süreli ücretsiz kampanya", end_at,
                 "kaynak", is_timed=is_timed)


class BuildContentTests(unittest.TestCase):
    def test_timed_unknown_end_never_claims_permanent(self):
        html, labels, _ = pipeline.build_content(offer(), "Europe/Istanbul")
        self.assertNotIn("süresiz ücretsiz listeliyor", html)
        self.assertIn("Bitiş tarihi mağaza verisinde yer almıyor", html)
        self.assertIn("Süreli Kampanya", labels)
        self.assertNotIn("Süresiz Ücretsiz", labels)

    def test_permanent_and_dated(self):
        _, labels, _ = pipeline.build_content(offer(is_timed=False), "Europe/Istanbul")
        self.assertIn("Süresiz Ücretsiz", labels)
        end = datetime.now(timezone.utc) + timedelta(days=2)
        html, labels, _ = pipeline.build_content(offer(end_at=end, is_timed=False), "Europe/Istanbul")
        self.assertIn("Türkiye saati", html)
        self.assertIn("Süreli Kampanya", labels)

    def test_html_is_escaped(self):
        o = offer(desc="<script>alert(1)</script> text")
        o.title = '"><img src=x onerror=1>'
        html, _, _ = pipeline.build_content(o, "Europe/Istanbul")
        self.assertNotIn("<script>", html)
        self.assertNotIn("<img src=x", html)

    def test_search_description_variants_and_length(self):
        self.assertIn("süreli ücretsiz", pipeline.search_description(offer()))
        self.assertLessEqual(len(pipeline.search_description(offer(desc="x " * 400))), 150)


class FetchOffersTests(unittest.TestCase):
    def test_failing_source_isolated_unknown_key_reported_order(self):
        good = offer("gog:1")
        dated = offer("epic:1", "Epic Games", "https://store.epicgames.com/tr/p/a",
                      end_at=datetime.now(timezone.utc) + timedelta(days=1), is_timed=False)
        perm = offer("steam:1", "Steam", "https://store.steampowered.com/app/1/", is_timed=False)
        fakes = {
            "epic": mock.Mock(order=10, store="Epic Games", key="epic", fetch=lambda s, p, c: [perm, dated]),
            "gog": mock.Mock(order=20, store="GOG", key="gog", fetch=mock.Mock(side_effect=RuntimeError("boom"))),
            "steam": mock.Mock(order=40, store="Steam", key="steam", fetch=lambda s, p, c: [good]),
        }
        with mock.patch.object(pipeline, "SOURCES", fakes):
            offers, problems = pipeline.fetch_offers({"enabled_sources": ["steam", "gog", "epic", "nope"]}, {})
        self.assertEqual([o.id for o in offers], ["epic:1", "gog:1", "steam:1"])  # dated, undated-timed, permanent
        self.assertTrue(any("nope" in p for p in problems))
        self.assertTrue(any("beklenmeyen hata RuntimeError" in p for p in problems))


class MainTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.seen_path, self.config_path = root / "data" / "seen.json", root / "config.json"
        self.config = {"publishing_enabled": True, "draft_only": True, "steam_max_drafts_per_run": 1,
                       "enabled_sources": ["gog"], "timezone": "Europe/Istanbul", "campaign_safety_hours": 2}
        self.config_path.write_text(json.dumps(self.config), encoding="utf-8")
        patches = [mock.patch.object(pipeline, "SEEN_PATH", self.seen_path),
                   mock.patch.object(pipeline, "CONFIG_PATH", self.config_path),
                   # CI sets DRY_RUN=1 for dry-run runs and GITHUB_STEP_SUMMARY always: isolate both.
                   mock.patch.dict("os.environ", {"BLOGGER_BLOG_ID": "123", "DRY_RUN": "0"}, clear=False),
                   mock.patch.object(pipeline, "write_summary")]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self.tmp.cleanup)

    def state(self):
        return json.loads(self.seen_path.read_text(encoding="utf-8"))

    def test_untranslatable_first_offer_does_not_block_second(self):
        bad = offer("gog:1", desc="Zzz qqq xxx vvv bbb nnn mmm lll kkk jjj hhh ggg")
        good = offer("gog:2", desc="Bu oyun için bir macera ve strateji dünyasında geçer ile ücretsiz.")
        created = []
        with mock.patch.object(pipeline, "fetch_offers", return_value=([bad, good], [])), \
                mock.patch.object(pipeline, "translate_description",
                                  side_effect=lambda t, u: (None, 0, "Çeviri Türkçe olarak doğrulanamadı") if "Zzz" in t else (t, 0, "Mağazanın Türkçe açıklaması")), \
                mock.patch.object(pipeline, "blogger_service", return_value=object()), \
                mock.patch.object(pipeline, "create_draft", side_effect=lambda s, b, o, c, l: created.append(o.id) or "ok"):
            self.assertEqual(pipeline.main([]), 0)
        self.assertEqual(created, ["gog:2"])
        self.assertIn("gog:2", self.state()["seen"])
        self.assertEqual(self.state()["translation_failures"], {"gog:1": 1})

    def test_repeated_bad_translation_is_skipped_permanently(self):
        bad = offer("gog:1")
        self.seen_path.parent.mkdir(parents=True)
        self.seen_path.write_text(json.dumps({"seen": {}, "translation_failures": {"gog:1": 2}}), encoding="utf-8")
        with mock.patch.object(pipeline, "fetch_offers", return_value=([bad], [])), \
                mock.patch.object(pipeline, "translate_description", return_value=(None, 0, "Çeviri Türkçe olarak doğrulanamadı")):
            pipeline.main([])
        st = self.state()
        self.assertIn("skipped", st["seen"]["gog:1"])
        self.assertNotIn("gog:1", st["translation_failures"])

    def test_transient_translation_failure_not_counted(self):
        with mock.patch.object(pipeline, "fetch_offers", return_value=([offer("gog:1")], [])), \
                mock.patch.object(pipeline, "translate_description", return_value=(None, 0, "Ücretsiz çeviri günlük sınırına ulaşıldı")):
            pipeline.main([])
        self.assertEqual(self.state()["translation_failures"], {})
        self.assertNotIn("gog:1", self.state()["seen"])

    def test_seen_saved_even_if_later_draft_crashes(self):
        a, b = offer("gog:1"), offer("gog:2")
        calls = []

        def create(s, blog, o, c, l):
            calls.append(o.id)
            if o.id == "gog:2":
                raise RuntimeError("network died")
            return "ok"
        with mock.patch.object(pipeline, "fetch_offers", return_value=([a, b], [])), \
                mock.patch.object(pipeline, "translate_description", side_effect=lambda t, u: (t, 0, "Mağazanın Türkçe açıklaması")), \
                mock.patch.object(pipeline, "blogger_service", return_value=object()), \
                mock.patch.object(pipeline, "create_draft", side_effect=create):
            with self.assertRaises(RuntimeError):
                pipeline.main([])
        self.assertIn("gog:1", self.state()["seen"])  # no duplicate draft for gog:1 next run

    def test_only_steam_is_capped(self):
        steam_offers = [offer(f"steam:{i}", "Steam", f"https://store.steampowered.com/app/{i}/", is_timed=False)
                        for i in (1, 2)]
        offers = [offer("gog:1"), offer("gog:2"), *steam_offers, offer("gog:3")]
        created = []
        with mock.patch.object(pipeline, "fetch_offers", return_value=(offers, [])), \
                mock.patch.object(pipeline, "translate_description", side_effect=lambda t, u: (t, 0, "Mağazanın Türkçe açıklaması")), \
                mock.patch.object(pipeline, "english_description", side_effect=lambda t, u: (t, 0)), \
                mock.patch.object(pipeline, "blogger_service", return_value=object()), \
                mock.patch.object(pipeline, "create_draft", side_effect=lambda s, b, o, c, l: created.append(o.id) or "ok"):
            self.assertEqual(pipeline.main([]), 0)
        self.assertEqual(sorted(created), ["gog:1", "gog:2", "gog:3", "steam:1"])
        self.assertNotIn("steam:2", self.state()["seen"])

    def test_dry_run_touches_nothing(self):
        with mock.patch.object(pipeline, "fetch_offers", return_value=([offer("gog:1")], [])), \
                mock.patch.object(pipeline, "translate_description") as tr, \
                mock.patch.object(pipeline, "blogger_service") as bs, \
                mock.patch.dict("os.environ", {"BLOGGER_BLOG_ID": ""}):
            self.assertEqual(pipeline.main(["--dry-run"]), 0)
        tr.assert_not_called()
        bs.assert_not_called()
        self.assertFalse(self.seen_path.exists())

    def test_dry_run_env_variable_enables_dry_run(self):
        with mock.patch.object(pipeline, "fetch_offers", return_value=([offer("gog:1")], [])), \
                mock.patch.object(pipeline, "translate_description") as tr, \
                mock.patch.object(pipeline, "blogger_service") as bs, \
                mock.patch.dict("os.environ", {"DRY_RUN": "1", "BLOGGER_BLOG_ID": ""}):
            self.assertEqual(pipeline.main([]), 0)
        tr.assert_not_called()
        bs.assert_not_called()
        self.assertFalse(self.seen_path.exists())

    def test_draft_only_guard(self):
        self.config["draft_only"] = False
        self.config_path.write_text(json.dumps(self.config), encoding="utf-8")
        self.assertEqual(pipeline.main([]), 2)

    def test_untrusted_offer_url_rejected(self):
        evil = offer("gog:1", url="https://evil.example/game")
        created = []
        with mock.patch.object(pipeline, "fetch_offers", return_value=([evil], [])), \
                mock.patch.object(pipeline, "blogger_service", return_value=object()), \
                mock.patch.object(pipeline, "create_draft", side_effect=lambda *a: created.append(1)):
            pipeline.main([])
        self.assertEqual(created, [])


if __name__ == "__main__":
    unittest.main()


class TranslationQuotaTests(unittest.TestCase):
    def test_email_raises_limit_and_is_sent(self):
        with mock.patch.dict("os.environ", {"MYMEMORY_EMAIL": "test@example.invalid"}):
            self.assertEqual(pipeline.translation_daily_limit(), 50000)
            self.assertEqual(pipeline.translation_params("x", "en|tr")["de"], "test@example.invalid")
        with mock.patch.dict("os.environ", {"MYMEMORY_EMAIL": ""}):
            self.assertEqual(pipeline.translation_daily_limit(), 5000)
            self.assertNotIn("de", pipeline.translation_params("x", "en|tr"))

    def test_quota_answer_is_transient(self):
        reply = mock.Mock(status_code=429)
        with mock.patch.object(pipeline.requests, "get", return_value=reply):
            text, charge, status = pipeline.translate_description("A cozy puzzle game about sorting things.", 0)
        self.assertIsNone(text)
        self.assertEqual(charge, 0)
        self.assertIn(status, pipeline.TRANSIENT_TRANSLATION_STATUSES)
