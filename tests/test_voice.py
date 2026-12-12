"""Reels narration: what the voice says, and how English words are respelled for the Turkish voice."""
from __future__ import annotations

import unittest
from datetime import datetime, timezone
from unittest import mock

from src import facebook_voice as voice
from src import tr_pronounce
from src.free_weekend import reel_description, reel_info

START = datetime(2026, 12, 10, 18, 0, tzinfo=timezone.utc)
END = datetime(2026, 12, 17, 18, 0, tzinfo=timezone.utc)
KEEP = {"title": "Call of Juarez: Gunslinger", "store": "Steam", "price": "₺199,00", "timed": "1",
        "desc_tr": "Vahşi Batı efsanelerinin peşinde bir ödül avcısı.", "desc_en": "A bounty hunter in the Wild West."}
WEEKEND = {"kind": "free_weekend", "title": "ARK: Survival Ascended", "store": "Steam", "discount": "75",
           "desc_tr": "Ark, Unreal Engine 5 ile yeniden yapıldı.", "desc_en": "Rebuilt with Unreal Engine 5."}


class IpaTest(unittest.TestCase):
    def test_english_sounds_in_turkish_letters(self):
        self.assertEqual(tr_pronounce.ipa_to_turkish("sɚvˈaɪvəl"), "sırvayvıl")
        self.assertEqual(tr_pronounce.ipa_to_turkish("ˈɛndʒɪn"), "encin")
        self.assertEqual(tr_pronounce.ipa_to_turkish("wˈɪtʃɚ"), "viçır")
        self.assertEqual(tr_pronounce.ipa_to_turkish("stˈiːm"), "stim")


class SpeakableTest(unittest.TestCase):
    def test_store_names_and_suffix(self):
        text = tr_pronounce.turkish_speakable("Oyun şu an Steam'de ve Epic Games'te bedava.")
        self.assertIn("stimde", text)
        self.assertIn("epik geymste", text)
        self.assertIn("Oyun şu an", text)

    def test_turkish_words_untouched(self):
        sentence = "Dinozorları evcilleştir, hayatta kal ve dünyayı keşfet."
        self.assertEqual(tr_pronounce.turkish_speakable(sentence), sentence)

    def test_title_words_respelled_everywhere(self):
        with mock.patch.object(tr_pronounce, "respell", side_effect=lambda w: f"<{w.lower()}>"):
            text = tr_pronounce.turkish_speakable("Lumanto çıktı. Lumanto harika.", "Lumanto")
        self.assertEqual(text, "<lumanto> çıktı. <lumanto> harika.")

    def test_turkish_title_left_alone(self):
        self.assertEqual(tr_pronounce.title_words("Gölge Avcısı"), set())

    def test_roman_numerals(self):
        with mock.patch.object(tr_pronounce, "respell", side_effect=lambda w: w.lower()):
            self.assertEqual(tr_pronounce.turkish_speakable("Assassin's Creed II", "Assassin's Creed II"),
                             "assassins creed 2")


class NarrationTest(unittest.TestCase):
    def test_keep_offer_turkish(self):
        text = voice.narration_text(KEEP, END, "tr")
        self.assertTrue(any(text.startswith(o.format(title=KEEP["title"], where="Steam'de").split("{")[0][:12])
                            for o in voice.TR_OPEN["keep"]))
        self.assertIn("Normal fiyatı 199 lira, bugün sıfır lira.", text)
        self.assertIn("Vahşi Batı", text)
        self.assertIn("Son gün 17 Aralık, saat 21.", text)
        self.assertIn("Link ilk yorumda", text)

    def test_keep_offer_english(self):
        text = voice.narration_text({**KEEP, "price": "$9.99"}, END, "en")
        self.assertIn("It normally costs 9 dollars 99 cents", text)
        self.assertIn("The offer ends on December 17.", text)
        self.assertIn("first comment", text)

    def test_free_to_play(self):
        info = {**KEEP, "timed": "0"}
        tr = voice.narration_text(info, None, "tr")
        self.assertNotIn("Normal fiyatı", tr)
        self.assertIn("süresiz ücretsiz", tr)
        self.assertIn("no time limit", voice.narration_text(info, None, "en"))

    def test_free_weekend_says_temporary(self):
        tr = voice.narration_text(WEEKEND, END, "tr", START)
        self.assertIn("ARK: Survival Ascended bu hafta", tr)
        self.assertIn("10 Aralık ile 17 Aralık arasında", tr)
        self.assertIn("kütüphanende kalmıyor", tr)
        self.assertIn("yüzde 75 indirimde", tr)
        self.assertNotIn("sonsuza", tr)
        en = voice.narration_text(WEEKEND, END, "en", START)
        self.assertIn("won't stay in your library", en)
        self.assertNotIn("forever", en)

    def test_short_window_is_weekend(self):
        tr = voice.narration_text(WEEKEND, END, "tr", datetime(2026, 12, 14, 18, 0, tzinfo=timezone.utc))
        self.assertIn("bu hafta sonu", tr)

    def test_lines_stable_per_game_and_varied(self):
        self.assertEqual(voice.narration_text(KEEP, END, "tr"), voice.narration_text(KEEP, END, "tr"))
        openings = {voice.narration_text({**KEEP, "title": f"Game {n}"}, END, "tr").split("!")[0] for n in range(30)}
        self.assertGreater(len(openings), 2)

    def test_description_limit(self):
        long = {**KEEP, "desc_tr": "Bu çok uzun bir cümle. " * 60}
        self.assertLess(len(voice.narration_text(long, END, "tr", desc_limit=250)),
                        len(voice.narration_text(long, END, "tr", desc_limit=700)))
        self.assertNotIn("uzun", voice.narration_text(long, END, "tr", desc_limit=0))

    def test_no_voice_no_narration(self):
        with mock.patch.dict("os.environ", {"PIPER_VOICE_TR": "", "PIPER_VOICE_EN": ""}):
            self.assertIsNone(voice.narrate(KEEP, END, "tr"))

    def test_narrate_shortens_until_it_fits(self):
        calls = []

        def fake(text, lang):
            calls.append(text)
            return b"long" if len(calls) < 3 else b"short"

        with mock.patch.object(voice, "voice_path", return_value="/x.onnx"), \
                mock.patch.object(voice, "synthesize", side_effect=fake), \
                mock.patch.object(voice, "wav_seconds", side_effect=lambda a: 120.0 if a == b"long" else 40.0):
            self.assertEqual(voice.narrate({**KEEP, "desc_tr": "Uzun cümle. " * 100}, END, "tr"), b"short")
        self.assertEqual(len(calls), 3)


class FreeWeekendReelTest(unittest.TestCase):
    GAME = {"appid": "2399830", "title": "ARK: Survival Ascended", "start": START, "end": END,
            "url": "https://store.steampowered.com/app/2399830/", "image": "https://x/y.jpg",
            "desc": "Rebuilt with Unreal Engine 5.", "price": "$44.99", "sale_price": "$11.24", "discount": 75}

    def test_reel_info(self):
        info = reel_info(self.GAME)
        self.assertEqual(info["kind"], "free_weekend")
        self.assertEqual(info["discount"], "75")
        self.assertEqual(info["desc_en"], self.GAME["desc"])

    def test_reel_description_is_honest(self):
        text = reel_description(self.GAME)
        self.assertIn("NOT free to keep", text)
        self.assertIn("first comment", text)
        self.assertNotIn("http", text)


if __name__ == "__main__":
    unittest.main()
