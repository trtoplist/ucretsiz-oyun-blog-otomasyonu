import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from src import panel_publish, pipeline
from src.common import Offer
from src.telegram_share import parse_post, wanted_on

NOW = datetime.now(timezone.utc)
UID = "11111111-2222-3333-4444-555555555555"
TR = "Bu oyun için bir macera ve hayatta kalma dünyası, keşfet ve savaş."


def item(**kw):
    base = dict(id=UID, store="steam", type="f2p", title="Test Game", url="https://store.steampowered.com/app/42/",
                image="https://shared.akamai.steamstatic.com/a.jpg", desc=TR, desc_en="A game about the sea and the wind.")
    base.update(kw)
    return base


def post(pid="d1", app="42", title="Test Game", end=None, **kw):
    o = Offer(id="steam:" + app, title=title, description=TR, store="Steam", thumbnail="", genres=[], requirements="",
              url=f"https://store.steampowered.com/app/{app}/", offer_type="x", end_at=end, source_note="k")
    return {"id": pid, "title": title, "content": pipeline.build_content(o, "Europe/Istanbul")[0], **kw}


class Call:
    def __init__(self, value): self.value = value
    def execute(self, **_): return self.value


class Blogger:
    def __init__(self, live=(), drafts=()):
        self.lists = {"LIVE": list(live), "DRAFT": list(drafts)}
        self.log, self.body, self.keeps = [], "", True
    def posts(self): return self
    def list(self, status, **_): return Call({"items": self.lists[status]})
    def insert(self, body, isDraft, **_):
        assert isDraft
        self.log.append(("insert", body["title"])); return Call({"id": "n1"})
    def patch(self, postId, body, **_): self.log.append(("patch", postId)); self.body = body["content"]; return Call(body if self.keeps else {"content": ""})
    def publish(self, postId, **_): self.log.append(("publish", postId)); return Call({"url": f"https://b/{postId}"})


class PanelPublishTests(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory(); self.addCleanup(d.cleanup)
        self.results, self.originals = Path(d.name) / "p.json", Path(d.name) / "o.json"
        for target, path in ((panel_publish, "RESULTS_PATH"), (pipeline, "ORIGINALS_PATH")):
            p = mock.patch.object(target, path, self.results if path == "RESULTS_PATH" else self.originals)
            p.start(); self.addCleanup(p.stop)

    def run_it(self, service, items, **env):
        with mock.patch.dict(os.environ, {"BLOGGER_BLOG_ID": "1", "PANEL_ITEMS": json.dumps(items), "DRY_RUN": "0", **env}):
            code = panel_publish.main(service)
        saved = json.loads(self.results.read_text())["posts"] if self.results.exists() else {}
        return code, saved

    def test_waiting_draft_is_published(self):
        s = Blogger(drafts=[post("d0", "7", "Other"), post("d1")])
        code, saved = self.run_it(s, [item()])
        self.assertEqual((code, s.log), (0, [("publish", "d1")]))
        self.assertEqual((saved[UID]["status"], saved[UID]["url"]), ("live", "https://b/d1"))

    def test_live_post_is_never_posted_again(self):
        s = Blogger(live=[post("l1", published=NOW.isoformat(), url="https://b/l1")], drafts=[post("d1")])
        code, saved = self.run_it(s, [item()])
        self.assertEqual((code, s.log, saved[UID]["already"]), (0, [], True))

    def test_new_post_when_bot_has_no_draft(self):
        s = Blogger()
        code, _ = self.run_it(s, [item()])
        self.assertEqual((code, [x[0] for x in s.log]), (0, ["insert", "publish"]))

    def test_game_without_a_real_description_gets_a_short_text(self):
        for desc, translated in (("Test Game", None), ("A long enough English description of this game.", (None, 0, "kota"))):
            s = Blogger()
            with mock.patch.object(pipeline, "translate_description", return_value=translated) as translate, \
                    mock.patch.object(pipeline, "insert_draft", wraps=pipeline.insert_draft) as insert:
                code, _ = self.run_it(s, [item(desc=desc, desc_en=desc)])
            self.assertEqual((code, [x[0] for x in s.log]), (0, ["insert", "publish"]))
            self.assertEqual(translate.called, translated is not None)
            self.assertIn("mağazasında", insert.call_args[0][3])

    def test_emptied_draft_is_restored_first(self):
        whole = post("d1")
        self.originals.write_text(json.dumps({"d1": {"content": whole["content"]}}))
        s = Blogger(drafts=[{"id": "d1", "title": "Test Game", "content": ""}])
        self.run_it(s, [item()])
        self.assertEqual(s.log, [("patch", "d1"), ("publish", "d1")])

    def test_expired_foreign_or_unsupported_games_are_refused(self):
        old = (NOW - timedelta(hours=1)).isoformat()
        for bad in (item(url="https://evil.example/app/42/"), item(type="timed100", ends_at=old),
                    item(store="google_play"), item(type="demo")):
            s = Blogger()
            code, saved = self.run_it(s, [bad])
            self.assertEqual((code, s.log, saved[UID]["status"]), (1, [], "failed"), bad)

    def test_expired_draft_is_not_published(self):
        s = Blogger(drafts=[post("d1", end=NOW - timedelta(hours=1))])
        self.run_it(s, [item(type="timed100", ends_at=(NOW - timedelta(hours=1)).isoformat())])
        self.assertEqual(s.log, [])

    def test_dry_run_writes_nothing(self):
        s = Blogger(drafts=[post("d1")])
        code, saved = self.run_it(s, [item()], DRY_RUN="1")
        self.assertEqual((code, s.log, saved), (0, [], {}))

    def test_bad_lists_are_refused(self):
        for bad in ([], [item()] * 4, [{"id": "x"}], {"a": 1}):
            s = Blogger()
            self.assertEqual(self.run_it(s, bad)[0], 2)
            self.assertEqual(s.log, [])

    def test_chosen_places_are_marked_before_publishing(self):
        for chosen in (["tg"], ["fb", "fb_en"], []):
            for drafts in ([post("d1")], []):
                s = Blogger(drafts=drafts)
                code, saved = self.run_it(s, [item(channels=chosen)])
                self.assertEqual((code, [x[0] for x in s.log][-2:]), (0, ["patch", "publish"]))
                got = {"content": s.body}
                self.assertEqual([c for c in panel_publish.CHANNELS if wanted_on(got, c)], chosen)
                self.assertEqual(parse_post(got)["title"], "Test Game")
                self.assertEqual(saved[UID]["channels"], chosen)

    def test_not_published_when_blogger_drops_the_choice(self):
        s = Blogger(drafts=[post("d1")]); s.keeps = False
        code, _ = self.run_it(s, [item(channels=["tg"])])
        self.assertEqual((code, s.log), (1, [("patch", "d1")]))

    def test_ordinary_posts_go_everywhere(self):
        self.assertTrue(all(wanted_on(post(), c) for c in panel_publish.CHANNELS))

    def test_unknown_place_is_refused(self):
        self.assertEqual(self.run_it(Blogger(), [item(channels=["x"])])[0], 2)

    def test_scan_skips_games_published_from_panel(self):
        self.run_it(Blogger(), [item()])
        o = Offer(id="steam:42", title="Test Game", description="", store="Steam", url="", thumbnail="", genres=[],
                  requirements="", offer_type="", end_at=None, source_note="")
        self.assertTrue(panel_publish.published_from_panel(o, NOW))
        o.title = "Another"
        self.assertFalse(panel_publish.published_from_panel(o, NOW))


if __name__ == "__main__":
    unittest.main()
