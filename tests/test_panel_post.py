import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from src import panel_post as pp

UID = "11111111-2222-3333-4444-555555555555"
IMG = f"https://{pp.IMAGE_HOST}{pp.IMAGE_PATH}a.jpg?token=x"
CONFIG = {"telegram_chat_id": "@chan", "facebook_page_id": "11", "facebook_en_page_id": "22"}


def raw(**kw):
    part = {"text": "Metin", "options": ["A", "B"], "image": IMG}
    return {"id": UID, "channels": ["tg", "fb", "fb_en"], "tr": part, "en": dict(part, text="Text"), **kw}


class PanelPostTests(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory(); self.addCleanup(d.cleanup)
        self.path, cfg = Path(d.name) / "r.json", Path(d.name) / "c.json"
        cfg.write_text(json.dumps(CONFIG))
        self.graph = mock.Mock(side_effect=lambda m, path, token, data=None, photo=None: {"post_id": path.split("/")[0] + "_1"})
        self.tg = mock.Mock(return_value={"ok": True, "result": {"message_id": 7}})
        for p in (mock.patch.object(pp, "RESULTS_PATH", self.path), mock.patch.object(pp, "CONFIG_PATH", cfg),
                  mock.patch.object(pp, "graph_call", self.graph), mock.patch.object(pp, "telegram_call", self.tg),
                  mock.patch.object(pp, "check_page", side_effect=lambda t, p: (t == "t" + p, "x")),
                  mock.patch.object(pp, "download", return_value=b"jpg")):
            p.start(); self.addCleanup(p.stop)

    def go(self, post, **env):
        base = {"PANEL_POST": json.dumps(post), "DRY_RUN": "0", "TELEGRAM_BOT_TOKEN": "t", "FACEBOOK_PAGE_TOKEN": "t11", "FACEBOOK_EN_PAGE_TOKEN": "t22"}
        with mock.patch.dict(os.environ, {**base, **env}):
            code = pp.main()
        return code, (json.loads(self.path.read_text())["posts"][UID]["places"] if self.path.exists() else {})

    def test_each_place_gets_its_own_language(self):
        code, places = self.go(raw())
        self.assertEqual((code, sorted(places)), (0, ["fb", "fb_en", "tg"]))
        self.assertEqual([c[0][1] for c in self.graph.call_args_list], ["11/photos", "22/photos"])
        tr, en = (c[0][3]["message"] for c in self.graph.call_args_list)
        self.assertEqual(tr, "Metin\n\n1️⃣ A\n2️⃣ B\n\n👇 Oyunu yorumlara yaz!")
        self.assertTrue(en.startswith("Text\n\n1️⃣ A"))
        self.assertEqual([c[0][1] for c in self.tg.call_args_list], ["sendPhoto", "sendPoll"])
        self.assertEqual(self.tg.call_args[0][2]["options"], [{"text": "A"}, {"text": "B"}])

    def test_only_chosen_places_and_never_twice(self):
        self.go(raw(channels=["fb"])); self.go(raw())
        self.assertEqual([c[0][1] for c in self.graph.call_args_list], ["11/photos", "22/photos"])
        self.tg.assert_any_call("t", "sendPhoto", mock.ANY, photo=b"jpg")

    def test_wrong_page_token_shares_nothing_there(self):
        code, places = self.go(raw(channels=["fb"]), FACEBOOK_PAGE_TOKEN="t22")
        self.assertEqual((code, places["fb"]["ok"]), (1, False)); self.graph.assert_not_called()

    def test_text_only_post(self):
        p = {"text": "Selam"}
        self.go(raw(channels=["tg", "fb"], tr=p, en=p))
        self.assertEqual(self.graph.call_args[0][1], "11/feed")
        self.assertEqual([c[0][1] for c in self.tg.call_args_list], ["sendMessage"])

    def test_no_answer_warns_before_a_second_try(self):
        self.graph.side_effect = None
        self.graph.return_value = {"error": {"message": "network error Timeout"}}
        _, places = self.go(raw(channels=["fb"]))
        self.assertIn("gitmiş olabilir", places["fb"]["error"])

    def test_bad_posts_are_refused(self):
        part = raw()["tr"]
        for bad in (raw(id="x"), raw(channels=[]), raw(channels=["other"]), raw(tr={}), raw(tr=dict(part, options=["A"])),
                    raw(tr=dict(part, image="https://evil.example/a.jpg")), raw(tr=dict(part, options=["x"] * 11)),
                    raw(tr=dict(part, image=f"https://{pp.IMAGE_HOST}@evil.example{pp.IMAGE_PATH}a.jpg"))):
            self.assertEqual(self.go(bad)[0], 2, bad)
        self.graph.assert_not_called(); self.tg.assert_not_called()

    def test_dry_run_sends_nothing(self):
        self.assertEqual(self.go(raw(), DRY_RUN="1"), (0, {}))
        self.graph.assert_not_called(); self.tg.assert_not_called()


if __name__ == "__main__":
    unittest.main()
