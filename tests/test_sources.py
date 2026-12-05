"""Offline tests: fixtures stand in for store responses (no network).

NOTE: GOG fixtures follow the documented/observed response shapes;
they prove the parsing and filtering logic, not that the live endpoints are unchanged.
Verify live behaviour with the "dry_run" workflow input before relying on a source.
"""
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from src import common
from src.sources import epic, gog, steam


def iso(delta_hours):
    return (datetime.now(timezone.utc) + timedelta(hours=delta_hours)).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def epic_item(**over):
    item = {
        "id": "abc", "title": "Free Game", "offerType": "BASE_GAME", "description": "A fun game.",
        "price": {"totalPrice": {"discountPrice": 0, "originalPrice": 1999}},
        "catalogNs": {"mappings": [{"pageSlug": "free-game"}]},
        "keyImages": [{"url": "https://cdn1.epicgames.com/x.jpg"}],
        "promotions": {"promotionalOffers": [{"promotionalOffers": [{"startDate": iso(-5), "endDate": iso(48)}]}]},
        "pcRequirements": {"minimum": "<p>8 GB RAM</p>"},
    }
    item.update(over)
    return item


class EpicTests(unittest.TestCase):
    def run_epic(self, items, seen=None):
        payload = {"data": {"Catalog": {"searchStore": {"elements": items}}}}
        with mock.patch.object(common, "get_json", return_value=payload):
            problems = []
            return epic.source_epic(seen if seen is not None else {}, problems), problems

    def test_active_free_base_game_found(self):
        offers, _ = self.run_epic([epic_item()])
        self.assertEqual(len(offers), 1)
        o = offers[0]
        self.assertEqual((o.store, o.title), ("Epic Games", "Free Game"))
        self.assertTrue(o.timed and o.end_at)
        self.assertTrue(o.url.startswith("https://store.epicgames.com/tr/p/free-game"))

    def test_rejects_dlc_paid_upcoming_and_zero_original(self):
        upcoming = epic_item(promotions={"promotionalOffers": [], "upcomingPromotionalOffers": []})
        items = [epic_item(offerType="DLC"), epic_item(price={"totalPrice": {"discountPrice": 500, "originalPrice": 1999}}),
                 upcoming, epic_item(price={"totalPrice": {"discountPrice": 0, "originalPrice": 0}}),
                 epic_item(title="Cool Demo")]
        offers, _ = self.run_epic(items)
        self.assertEqual(offers, [])

    def test_untrusted_image_host_dropped(self):
        offers, _ = self.run_epic([epic_item(keyImages=[{"url": "https://evil.example/x.jpg"}])])
        self.assertEqual(offers[0].thumbnail, "")

    def test_seen_campaign_skipped(self):
        first, _ = self.run_epic([epic_item()])
        again, _ = self.run_epic([epic_item()], seen={first[0].id: {}})
        self.assertEqual(again, [])

    def test_network_error_reported_not_raised(self):
        import requests
        with mock.patch.object(common, "get_json", side_effect=requests.ConnectionError()):
            problems = []
            self.assertEqual(epic.source_epic({}, problems), [])
        self.assertTrue(problems)


STEAM_PAGE = '<a class="search_result_row ds_collapse_flag" data-ds-appid="111"></a><a class="search_result_row" data-ds-appid="222,²³"></a>'


class SteamTests(unittest.TestCase):
    def test_parser_ignores_non_ascii_digits(self):
        p = steam.SteamResultParser()
        p.feed(STEAM_PAGE)
        self.assertEqual(p.ids, ["111", "222"])

    def test_f2p_game_found_old_game_stops(self):
        today = datetime.now(timezone.utc).strftime("%d %b %Y")
        details = {
            "111": {"type": "game", "is_free": True, "name": "New F2P", "short_description": "Short text.",
                    "release_date": {"date": today}, "genres": [{"description": "Free to Play"}, {"description": "Action"}],
                    "header_image": "https://shared.akamai.steamstatic.com/h.jpg",
                    "supported_languages": "English, Turkish"},
            "222": {"type": "game", "is_free": True, "name": "Old F2P", "short_description": "x",
                    "release_date": {"date": "1 Jan 2015"}, "genres": [{"description": "Free to Play"}]},
        }
        with mock.patch.object(common, "get_text", return_value=STEAM_PAGE), \
                mock.patch.object(steam, "steam_app_details", side_effect=lambda a: details[a]):
            offers = steam.source_steam({}, [], 120)
        self.assertEqual([o.title for o in offers], ["New F2P"])
        self.assertFalse(offers[0].timed)
        self.assertIn("Türkçe dil desteği listeleniyor", offers[0].language_support)


def gog_product(**over):
    p = {"id": "1207", "title": "Gift Game", "slug": "gift_game",
         "storeLink": "https://www.gog.com/en/game/gift_game?utm=1",
         "coverHorizontal": "https://images.gog-statics.com/abc.png",
         "genres": [{"name": "Strategy", "slug": "strategy"}],
         "price": {"finalMoney": {"amount": "0.00", "currency": "TRY"}, "baseMoney": {"amount": "199.99", "currency": "TRY"}}}
    p.update(over)
    return p


class GogTests(unittest.TestCase):
    DETAILS = {"description": {"lead": "Lead text here.<br>More"}, "languages": {"en": "English", "tr": "Turkish"}}

    def run_gog(self, products, details=None, seen=None):
        def fake(url, params=None):
            return {"products": products} if "catalog.gog.com" in url else (details or self.DETAILS)
        with mock.patch.object(common, "get_json", side_effect=fake):
            problems = []
            return gog.source_gog(seen or {}, problems), problems

    def test_giveaway_found(self):
        offers, _ = self.run_gog([gog_product()])
        o = offers[0]
        self.assertEqual((o.id, o.store, o.url), ("gog:1207", "GOG", "https://www.gog.com/en/game/gift_game"))
        self.assertTrue(o.is_timed and o.end_at is None)
        self.assertEqual(o.genres, ["Strategy"])
        self.assertIn("Türkçe dil desteği listeleniyor", o.language_support)

    def test_permanently_free_and_paid_rejected(self):
        free_forever = gog_product(price={"finalMoney": {"amount": "0.00"}, "baseMoney": {"amount": "0.00"}})
        paid = gog_product(id="2", price={"finalMoney": {"amount": "50.00"}, "baseMoney": {"amount": "100.00"}})
        missing = gog_product(id="3", price={})
        offers, _ = self.run_gog([free_forever, paid, missing])
        self.assertEqual(offers, [])

    def test_untrusted_link_falls_back_to_slug_and_bad_slug_rejected(self):
        offers, _ = self.run_gog([gog_product(storeLink="https://evil.example/game/x")])
        self.assertEqual(offers[0].url, "https://www.gog.com/en/game/gift_game")
        offers, _ = self.run_gog([gog_product(storeLink="https://evil.example/", slug="../bad")])
        self.assertEqual(offers, [])

    def test_untrusted_image_and_empty_description(self):
        offers, _ = self.run_gog([gog_product(coverHorizontal="https://evil.example/a.png")])
        self.assertEqual(offers[0].thumbnail, "")
        offers, _ = self.run_gog([gog_product()], details={"description": {}})
        self.assertEqual(offers, [])

    def test_excluded_title_non_digit_id_and_seen(self):
        offers, _ = self.run_gog([gog_product(title="Gift Game Demo"), gog_product(id="12a"),
                                  gog_product(id="9")], seen={"gog:9": {}})
        self.assertEqual(offers, [])

    def test_catalog_failure_reported(self):
        import requests
        with mock.patch.object(common, "get_json", side_effect=requests.Timeout()):
            problems = []
            self.assertEqual(gog.source_gog({}, problems), [])
        self.assertEqual(len(problems), 1)


class HelperTests(unittest.TestCase):
    def test_is_https_url(self):
        hosts = frozenset({"store.epicgames.com"})
        self.assertTrue(common.is_https_url("https://store.epicgames.com/x", hosts))
        self.assertFalse(common.is_https_url("http://store.epicgames.com/x", hosts))
        self.assertFalse(common.is_https_url("https://store.epicgames.com.evil.com/x", hosts))
        self.assertFalse(common.is_https_url("https://user@store.epicgames.com/x", hosts))

    def test_clean_store_description_takes_first_paragraph(self):
        self.assertEqual(common.clean_store_description("<p>One &amp; two</p><p>Three</p>"), "One & two")


if __name__ == "__main__":
    unittest.main()


class GogRobustnessTests(unittest.TestCase):
    """Malformed or surprising API responses must never raise or produce a draft."""

    def run_with(self, catalog, details=None):
        def fake(url, params=None):
            return catalog if "catalog.gog.com" in url else (details if details is not None else GogTests.DETAILS)
        with mock.patch.object(common, "get_json", side_effect=fake):
            problems = []
            return gog.source_gog({}, problems), problems

    def test_garbage_catalog_shapes(self):
        for catalog in (None, [], "text", {}, {"products": None}, {"products": "x"}, {"products": [None, 5, "a", []]}):
            offers, problems = self.run_with(catalog)
            self.assertEqual(offers, [], catalog)

    def test_garbage_details_shapes(self):
        for details in (None, [], "x", {"description": "plain string"}, {"description": None}):
            offers, _ = self.run_with({"products": [gog_product()]}, details if details is not None else [])
            self.assertEqual(offers, [], details)

    def test_money_with_odd_values(self):
        for price in ({"finalMoney": {"amount": None}, "baseMoney": {"amount": "10"}},
                      {"finalMoney": {"amount": "abc"}, "baseMoney": {"amount": "10"}},
                      {"finalMoney": "0.00", "baseMoney": "10"},
                      {"finalMoney": {"amount": "-1"}, "baseMoney": {"amount": "10"}}):
            offers, _ = self.run_with({"products": [gog_product(price=price)]})
            self.assertEqual(offers, [], price)

    def test_details_failure_for_one_product_does_not_hide_others(self):
        import requests

        def fake(url, params=None):
            if "catalog.gog.com" in url:
                return {"products": [gog_product(id="1", slug="a_game", storeLink="", title="A"),
                                     gog_product(id="2", slug="b_game", storeLink="", title="B")]}
            if url.endswith("/1"):
                raise requests.Timeout()
            return GogTests.DETAILS
        with mock.patch.object(common, "get_json", side_effect=fake):
            problems = []
            offers = gog.source_gog({}, problems)
        self.assertEqual([o.id for o in offers], ["gog:2"])
        self.assertEqual(len(problems), 1)

    def test_candidate_cap(self):
        products = [gog_product(id=str(i), slug=f"g_{i}", storeLink="", title=f"G{i}") for i in range(1, 60)]
        offers, _ = self.run_with({"products": products})
        self.assertEqual(len(offers), gog.MAX_CANDIDATES)

    def test_requests_use_turkey_catalog_and_discount_filters(self):
        seen_calls = []

        def fake(url, params=None):
            seen_calls.append((url, params))
            return {"products": []}
        with mock.patch.object(common, "get_json", side_effect=fake):
            gog.source_gog({}, [])
        url, params = seen_calls[0]
        self.assertEqual(url, "https://catalog.gog.com/v1/catalog")
        self.assertEqual((params["price"], params["discounted"], params["productType"]),
                         ("between:0,0", "eq:true", "in:game"))
        self.assertEqual(params["countryCode"], "TR")
        self.assertEqual(params["locale"], "en-US")  # tr-TR is not a documented GOG locale


class RegistryAndEndToEndTests(unittest.TestCase):
    def test_registry_contents_and_hosts(self):
        from src import sources
        self.assertEqual(sorted(sources.SOURCES), ["epic", "gog", "steam"])
        self.assertEqual(sources.supported_stores(), {"Epic Games", "GOG", "Steam"})
        urls, images = sources.store_hosts("GOG")
        self.assertEqual(urls, frozenset({"www.gog.com"}))
        self.assertTrue(common.is_https_url("https://images.gog-statics.com/a.png", images))
        self.assertFalse(common.is_https_url("https://gog-statics.com.evil.io/a.png", images))

    def test_duplicate_registration_rejected(self):
        from src import sources
        with self.assertRaises(ValueError):
            sources.register(sources.SOURCES["gog"])

    def test_gog_end_to_end_through_fetch_offers_and_build_content(self):
        from src import pipeline

        def fake(url, params=None):
            return {"products": [gog_product()]} if "catalog.gog.com" in url else GogTests.DETAILS
        with mock.patch.object(common, "get_json", side_effect=fake):
            offers, problems = pipeline.fetch_offers({"enabled_sources": ["gog"], "requested_stores": ["GOG", "itch.io"]}, {})
        self.assertEqual([o.id for o in offers], ["gog:1207"])
        self.assertTrue(any("itch.io" in p for p in problems) and not any("GOG" in p for p in problems))
        html, labels, _ = pipeline.build_content(offers[0], "Europe/Istanbul")
        self.assertIn("https://www.gog.com/en/game/gift_game", html)
        self.assertIn("GOG hesabı gerekir", html)
        self.assertIn("Süreli Kampanya", labels)
        self.assertNotIn("süresiz ücretsiz listeliyor", html)


class GogDiagnoseTests(unittest.TestCase):
    FREE_FOREVER = {"finalMoney": {"amount": "0.00"}, "baseMoney": {"amount": "0.00"}}
    ON_SALE = {"finalMoney": {"amount": "9.99"}, "baseMoney": {"amount": "19.99"}}

    def run_diag(self, responder):
        with mock.patch.object(common, "get_json", side_effect=responder):
            return "\n".join(gog.diagnose())

    def api(self, giveaways=1, discounted_filter_works=True, free_filter_works=True, combined_empty=False):
        """Fake GOG catalog that honours (or ignores) each server-side filter."""
        def responder(url, params=None):
            if "catalog.gog.com" not in url:
                return GogTests.DETAILS
            params = params or {}
            disc, free = bool(params.get("discounted")), bool(params.get("price"))
            if disc and free:
                return {"products": [] if combined_empty else [gog_product() for _ in range(giveaways)]}
            if disc:
                items = [gog_product(id="7", price=self.ON_SALE)] + [gog_product() for _ in range(giveaways if combined_empty else 0)]
                return {"products": items if discounted_filter_works else []}
            if free:
                return {"products": [gog_product(id="8", price={"finalMoney": {"amount": "0.00"}, "baseMoney": {"amount": "0.00"}})]
                        if free_filter_works else []}
            return {"products": [gog_product(id="5", price=self.ON_SALE)]}
        return responder

    def test_healthy_api_reports_everything_readable(self):
        text = self.run_diag(self.api())
        self.assertIn("fiyat alanları okunabiliyor", text)
        self.assertIn("ürün bağlantısı üretilebiliyor", text)
        self.assertIn("ürün açıklaması okunabiliyor", text)
        self.assertIn("1 tanesi hediye ölçütünü karşılıyor", text)
        self.assertIn("'indirimli' filtresi çalışıyor", text)
        self.assertIn("'fiyat 0' filtresi çalışıyor", text)

    def test_zero_giveaways_is_trusted_only_when_both_filters_verified(self):
        text = self.run_diag(self.api(combined_empty=True, giveaways=0))
        self.assertIn("iki filtre de çalışıyor ve birleşimleri boş: şu an aktif GOG hediyesi yok", text)
        broken = self.run_diag(self.api(combined_empty=True, giveaways=0, free_filter_works=False))
        self.assertIn("'fiyat 0' filtresi DOĞRULANAMADI", broken)
        self.assertIn("'hediye yok' sonucuna güvenilmemeli", broken)
        self.assertNotIn("şu an aktif GOG hediyesi yok", broken)
        broken = self.run_diag(self.api(combined_empty=True, giveaways=0, discounted_filter_works=False))
        self.assertIn("'indirimli' filtresi DOĞRULANAMADI", broken)

    def test_combined_filter_missing_a_real_giveaway_is_flagged(self):
        text = self.run_diag(self.api(combined_empty=True, giveaways=1))
        self.assertIn("UYARI: birleşik filtre boş döndü ama indirimli listede 1 hediye var", text)
        self.assertNotIn("şu an aktif GOG hediyesi yok", text)

    def test_changed_schema_is_flagged(self):
        text = self.run_diag(lambda url, params=None: {"items": []})
        self.assertIn("API biçimi değişmiş olabilir", text)
        renamed = self.run_diag(lambda url, params=None: {"products": [{"id": "5", "title": "X", "price": {"final": "$1"}}]}
                                if "catalog.gog.com" in url else {})
        self.assertIn("fiyat alanları OKUNAMIYOR", renamed)
        self.assertIn("ürün açıklaması OKUNAMIYOR", renamed)

    def test_network_failures_are_reported_not_raised(self):
        import requests

        def boom(url, params=None):
            raise requests.ConnectionError()
        self.assertIn("erişilemedi", self.run_diag(boom))

    def test_filtered_query_failure_is_reported(self):
        import requests
        base = self.api()

        def responder(url, params=None):
            if params and params.get("price") and params.get("discounted"):
                raise requests.Timeout()
            return base(url, params)
        self.assertIn("filtreli sorgu başarısız (Timeout)", self.run_diag(responder))


class DryRunDiagnoseTests(unittest.TestCase):
    def test_dry_run_prints_diagnostics_and_survives_diagnose_crash(self):
        import json, tempfile
        from pathlib import Path
        from src import pipeline
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "config.json"
            cfg.write_text(json.dumps({"draft_only": True, "enabled_sources": ["gog"]}), encoding="utf-8")
            lines = []
            crashing = mock.Mock(order=20, store="GOG", key="gog", fetch=lambda s, p, c: [], diagnose=mock.Mock(side_effect=RuntimeError("x")))
            with mock.patch.object(pipeline, "CONFIG_PATH", cfg), mock.patch.object(pipeline, "SEEN_PATH", Path(tmp) / "seen.json"), \
                    mock.patch.object(pipeline, "SOURCES", {"gog": crashing}), \
                    mock.patch.object(pipeline, "write_summary", side_effect=lines.extend), \
                    mock.patch.dict("os.environ", {"DRY_RUN": "0"}):
                self.assertEqual(pipeline.main(["--dry-run"]), 0)
        self.assertTrue(any("tanılama: beklenmeyen hata RuntimeError" in l for l in lines))


class GogDiagnoseVariantTests(unittest.TestCase):
    def test_empty_production_response_probes_variants_and_shows_which_works(self):
        def responder(url, params=None):
            if params and set(params) == {"limit", "order"}:
                return {"products": [gog_product()], "pages": 3}
            return {"products": [], "pages": 0}
        with mock.patch.object(common, "get_json", side_effect=responder):
            text = "\n".join(gog.diagnose())
        self.assertIn("API biçimi değişmiş olabilir", text)
        self.assertIn("[sade (yalnızca limit ve order)] -> yanıt anahtarları=[pages,products] products=1", text)
        self.assertIn("[eski ayar locale=tr-TR] -> yanıt anahtarları=[pages,products] products=0", text)

    def test_http_error_status_is_reported_in_probes(self):
        import requests

        def responder(url, params=None):
            response = requests.Response()
            response.status_code = 400
            raise requests.HTTPError(response=response)
        with mock.patch.object(common, "get_json", side_effect=responder):
            text = "\n".join(gog.diagnose())
        self.assertIn("HTTP 400", text)
        self.assertIn("[sade (yalnızca limit ve order)] -> HTTP 400", text)

    def test_non_json_body_is_reported(self):
        def responder(url, params=None):
            raise ValueError("not json")
        with mock.patch.object(common, "get_json", side_effect=responder):
            text = "\n".join(gog.diagnose())
        self.assertIn("erişilemedi (ValueError)", text)
