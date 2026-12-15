"""Offline tests: fixtures stand in for store responses (no network).

NOTE: GOG fixtures follow the documented/observed response shapes;
they prove the parsing and filtering logic, not that the live endpoints are unchanged.
Verify live behaviour with the "dry_run" workflow input before relying on a source.
"""
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from src import common, pipeline
from src.sources import epic, gog, steam

steam.STEAM_DETAILS_DELAY = 0  # no real waiting in tests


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
    def test_free_game_listed_as_others_without_price_or_mapping(self):
        # Skull and Bones Deluxe Edition on 2026-12-10: OTHERS, price 0/0, no mappings, only productSlug.
        promo = epic_item()["promotions"]
        promo["promotionalOffers"][0]["promotionalOffers"][0]["discountSetting"] = {
            "discountType": "PERCENTAGE", "discountPercentage": 0}
        item = epic_item(title="Skull and Bones Deluxe Edition", offerType="OTHERS", catalogNs={"mappings": []},
                         offerMappings=[], productSlug="skull-and-bones--deluxe-edition", promotions=promo,
                         price={"totalPrice": {"discountPrice": 0, "originalPrice": 0}})
        mystery = dict(item, title="Mystery Game 2 - Holiday Sale 2026")
        no_discount = epic_item(offerType="OTHERS", price={"totalPrice": {"discountPrice": 0, "originalPrice": 0}})
        offers, _ = self.run_epic([item, mystery, no_discount])
        self.assertEqual([o.title for o in offers], ["Skull and Bones Deluxe Edition"])
        self.assertEqual(offers[0].url, "https://store.epicgames.com/tr/p/skull-and-bones--deluxe-edition")
        self.assertEqual(offers[0].original_price, "")
        self.assertIn("sınırlı süre için ücretsiz", offers[0].description)  # Epic gave only the title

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


def steam_row(app_id, released, reviews=0):
    tip = f'data-tooltip-html="Positive&lt;br&gt;90% of the {reviews:,} user reviews for this game are positive."' if reviews else ""
    return (f'<a href="https://store.steampowered.com/app/{app_id}/x/" data-ds-appid="{app_id}" class="search_result_row ds_collapse_flag">'
            f'<span class="title">Game {app_id}</span><div class="search_released responsive_secondrow">{released}</div>'
            f'<span class="search_review_summary positive" {tip}></span></a>')


def steam_results(*rows):
    return {"success": 1, "results_html": "".join(rows), "total_count": len(rows)}


class SteamTests(unittest.TestCase):
    def test_parser_ignores_non_ascii_digits(self):
        p = steam.SteamResultParser()
        p.feed(STEAM_PAGE)
        self.assertEqual(p.ids, ["111", "222"])

    def test_cjk_titles_left_out(self):
        for title in ["星空轨迹", "ネコぱら セカイコネクト", "《爱，死亡，我的女儿》", "1.76流派传奇"]:
            self.assertTrue(steam.NON_LATIN_TITLE_RE.search(title), title)
        for title in ["Lumanto", "İğüşöç Oyun", "Pokémon-like: Déjà Vu", "Terminus: Day Zero"]:
            self.assertFalse(steam.NON_LATIN_TITLE_RE.search(title), title)

    def test_review_threshold_on_row_and_details(self):
        today = datetime.now(timezone.utc).strftime("%d %b %Y")
        base = {"type": "game", "is_free": True, "short_description": "Short text.", "release_date": {"date": today},
                "genres": [{"description": "Free to Play"}]}
        # appdetails often reports no recommendations for new games (Lumanto: 73 reviews, total 0),
        # so only the search row's count is used
        details = {"111": dict(base, name="Popular"), "333": dict(base, name="Also popular", recommendations={"total": 0})}
        page = steam_results(steam_row("111", today, 80), steam_row("222", today, 12), steam_row("333", today, 60))
        with mock.patch.object(common, "get_json", return_value=page), \
                mock.patch.object(steam.time, "sleep"), \
                mock.patch.object(steam, "steam_app_details", side_effect=lambda a: details[a]) as app_details:
            offers = steam.source_steam({}, [], 30, 50)
        self.assertEqual([c.args[0] for c in app_details.call_args_list], ["111", "333"])  # 222 skipped on the row
        self.assertEqual([o.title for o in offers], ["Popular", "Also popular"])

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
        page = steam_results(steam_row("111", today), steam_row("222", "1 Jan, 2015"))
        with mock.patch.object(common, "get_json", return_value=page) as get_json, \
                mock.patch.object(steam, "steam_app_details", side_effect=lambda a: details[a]) as app_details:
            offers = steam.source_steam({}, [], 10)
        self.assertEqual(get_json.call_args.kwargs["params"]["maxprice"], "free")
        self.assertEqual(get_json.call_count, 1)  # the old row ends the paging
        self.assertEqual([c.args[0] for c in app_details.call_args_list], ["111"])
        self.assertEqual([o.title for o in offers], ["New F2P"])
        self.assertFalse(offers[0].timed)
        self.assertIn("Türkçe dil desteği listeleniyor", offers[0].language_support)


class SteamPromoTests(unittest.TestCase):
    def test_hundred_percent_off_paid_game_found_with_end_and_price(self):
        details = {
            "204450": {"type": "game", "is_free": True, "name": "Call of Juarez: Gunslinger",
                       "short_description": "A wild west shooter.", "genres": [{"description": "Action"}],
                       "price_overview": {"initial": 9900, "final": 99, "discount_percent": 100,
                                          "initial_formatted": "₺99,00"},
                       "header_image": "https://shared.akamai.steamstatic.com/h.jpg"},
            "333": {"type": "game", "is_free": True, "name": "F2P", "short_description": "Always free game."},
            "444": {"type": "game", "is_free": False, "name": "Half off", "short_description": "Half price.",
                    "price_overview": {"initial": 9900, "final": 4950, "discount_percent": 50}},
        }
        page = steam_results(steam_row("204450", "1 Jan, 2013"), steam_row("333", "1 Jan, 2020"),
                             steam_row("444", "1 Jan, 2020"))
        end = int(datetime.now(timezone.utc).timestamp()) + 86400 * 3
        html = f"<script>InitDailyDealTimer( $DiscountCountdown, {end} );</script>"
        with mock.patch.object(common, "get_json", return_value=page) as get_json, \
                mock.patch.object(steam, "steam_app_details", side_effect=lambda a: details[a]), \
                mock.patch.object(steam.time, "sleep"), \
                mock.patch.object(steam.requests, "get", return_value=mock.Mock(text=html, raise_for_status=lambda: None)):
            offers = steam.source_steam_promos({"steam:999:promo": {}}, [])
        self.assertEqual(get_json.call_args.kwargs["params"]["specials"], "1")
        self.assertEqual([o.id for o in offers], ["steam:204450:promo"])
        o = offers[0]
        self.assertTrue(o.timed)
        self.assertEqual(int(o.end_at.timestamp()), end)
        self.assertEqual(o.original_price, "₺99,00")
        with mock.patch.object(common, "get_json", return_value=page), \
                mock.patch.object(steam, "steam_app_details", side_effect=lambda a: details[a]), \
                mock.patch.object(steam.time, "sleep"), mock.patch.object(steam, "promo_end", return_value=None):
            self.assertEqual(steam.source_steam_promos({"steam:204450:promo": {}}, []), [])

    def test_end_from_keep_before_text_in_pacific_time(self):
        now = datetime(2026, 12, 10, 17, 0, tzinfo=timezone.utc)
        end = steam.parse_promo_end("Free to keep when you get it before 11 Dec @ 10:00am.\t", now)
        self.assertEqual(end, datetime(2026, 12, 11, 18, 0, tzinfo=timezone.utc))  # 21:00 in Türkiye
        self.assertIsNone(steam.parse_promo_end("no date here", now))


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
        self.assertEqual(len(problems), 2)  # homepage sections + catalog


class HelperTests(unittest.TestCase):
    def test_is_https_url(self):
        hosts = frozenset({"store.epicgames.com"})
        self.assertTrue(common.is_https_url("https://store.epicgames.com/x", hosts))
        self.assertFalse(common.is_https_url("http://store.epicgames.com/x", hosts))
        self.assertFalse(common.is_https_url("https://store.epicgames.com.evil.com/x", hosts))
        self.assertFalse(common.is_https_url("https://user@store.epicgames.com/x", hosts))

    def test_clean_store_description_takes_first_paragraph(self):
        self.assertEqual(common.clean_store_description("<p>One &amp; two</p><p>Three</p>"), "One & two")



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
        url, params = next(call for call in seen_calls if "catalog.gog.com" in call[0])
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
        self.assertIn("iki filtre de çalışıyor ve birleşimleri boş: katalogda şu an %100 indirimli oyun yok", text)
        broken = self.run_diag(self.api(combined_empty=True, giveaways=0, free_filter_works=False))
        self.assertIn("'fiyat 0' filtresi DOĞRULANAMADI", broken)
        self.assertIn("'hediye yok' sonucuna güvenilmemeli", broken)
        self.assertNotIn("katalogda şu an %100 indirimli oyun yok", broken)
        broken = self.run_diag(self.api(combined_empty=True, giveaways=0, discounted_filter_works=False))
        self.assertIn("'indirimli' filtresi DOĞRULANAMADI", broken)

    def test_combined_filter_missing_a_real_giveaway_is_flagged(self):
        text = self.run_diag(self.api(combined_empty=True, giveaways=1))
        self.assertIn("UYARI: birleşik filtre boş döndü ama indirimli listede 1 hediye var", text)
        self.assertNotIn("katalogda şu an %100 indirimli oyun yok", text)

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


class SteamFilterTests(unittest.TestCase):
    def run_steam(self, extra):
        today = datetime.now(timezone.utc).strftime("%d %b %Y")
        base = {"type": "game", "is_free": True, "name": "Real Game", "short_description": "Short text.",
                "release_date": {"date": today}, "genres": [{"description": "Free to Play"}],
                "recommendations": {"total": 500}}
        base.update(extra)
        page = steam_results(steam_row("111", today, 500))
        with mock.patch.object(common, "get_json", side_effect=[page, steam_results()]), \
                mock.patch.object(steam, "steam_app_details", return_value=base):
            return steam.source_steam({}, [], 10)

    def test_popular_game_kept(self):
        self.assertEqual([o.title for o in self.run_steam({})], ["Real Game"])

    def test_junk_titles_and_genres_skipped(self):
        for extra in ({"name": "Bus Terminal Simulator: Prologue"}, {"name": "DeskHugs: Desktop Friends"},
                      {"name": "Pixel Pause: Color by Number"}, {"name": "Mini Legends Idle"},
                      {"name": "Task Bar Quest"}, {"name": "IdleBound"},
                      {"genres": [{"description": "Free to Play"}, {"description": "Utilities"}]}):
            self.assertEqual(self.run_steam(extra), [], extra)

    def test_idle_only_as_word_or_prefix(self):
        # "Idlewild" or "idleness" are not idle games; "IdleBound" is.
        for title in ("Idlewild", "Deluge: Raintime", "Okey Online"):
            self.assertIsNone(steam.STEAM_JUNK_RE.search(title), title)

    def test_unreviewed_games_checked_seen_skipped(self):
        today = datetime.now(timezone.utc).strftime("%d %b, %Y")
        page = steam_results(steam_row("111", today), steam_row("222", today, 1500), steam_row("333", today, 900))
        with mock.patch.object(common, "get_json", side_effect=[page, steam_results()]), \
                mock.patch.object(steam, "steam_app_details", return_value=None) as app_details:
            steam.source_steam({"steam:333": {}}, [], 10)
        self.assertEqual([c.args[0] for c in app_details.call_args_list], ["111", "222"])

    def test_paging_stops_at_ten_day_cutoff(self):
        today = datetime.now(timezone.utc).date()
        recent = steam_results(*(steam_row(str(i), (today - timedelta(days=2)).strftime("%d %b, %Y")) for i in range(1, 4)))
        older = steam_results(steam_row("50", (today - timedelta(days=9)).strftime("%d %b, %Y")),
                              steam_row("60", (today - timedelta(days=11)).strftime("%d %b, %Y")))
        with mock.patch.object(common, "get_json", side_effect=[recent, older]) as get_json, \
                mock.patch.object(steam, "steam_app_details", return_value=None) as app_details:
            steam.source_steam({}, [], 10)
        self.assertEqual(get_json.call_count, 2)
        self.assertEqual([c.args[0] for c in app_details.call_args_list], ["1", "2", "3", "50"])

    def test_throttled_details_reported_and_stop(self):
        today = datetime.now(timezone.utc).strftime("%d %b, %Y")
        page = steam_results(*(steam_row(str(i), today, 500) for i in range(1, 6)))
        problems = []
        with mock.patch.object(common, "get_json", side_effect=[page, steam_results()] + [None] * 5):
            self.assertEqual(steam.source_steam({}, problems, 10), [])
        self.assertTrue(any("sınırladı" in p for p in problems), problems)

    def test_parse_search_rows(self):
        rows = steam.parse_search_rows(steam_row("42", "7 Dec, 2026", 1234) + steam_row("43", "Coming soon"))
        self.assertEqual(rows[0][0], "42")
        self.assertEqual(rows[0][1].isoformat(), "2026-12-07")
        self.assertEqual(rows[0][2], 1234)
        self.assertEqual(rows[1], ("43", None, 0))

    def test_empty_search_is_reported(self):
        problems = []
        with mock.patch.object(common, "get_json", return_value=steam_results()):
            self.assertEqual(steam.source_steam({}, problems, 10), [])
        self.assertTrue(any("arama sonucu boş" in p for p in problems))

    def test_unreviewed_game_kept(self):
        self.assertEqual(len(self.run_steam({"recommendations": None})), 1)


def giveaway_api(section_props=None, sections=None, catalog=None):
    """Fake sections.gog.com + catalog + product API, shaped like the live responses."""
    props = section_props if section_props is not None else {
        "endDate": "2099-12-08T13:59:00+00:00",
        "product": {"id": "1207", "title": "Gift Game", "slug": "gift_game",
                    "coverHorizontal": "https://images.gog-statics.com/gift.png"}}
    page = {"sections": sections if sections is not None else [
        {"sectionId": "530a9d97-d94f-48a8-891c-f69524d9c543", "sectionType": "TAKEOVER_SECTION"},
        {"sectionId": "aaaabbbb-1111-2222-3333-444455556666", "sectionType": "GIVEAWAY_SECTION"}]}

    def fake(url, params=None):
        if url == gog.GOG_HOME_SECTIONS_URL:
            return page
        if url.startswith("https://sections.gog.com/"):
            return {"properties": props, "colors": []}
        if "catalog.gog.com" in url:
            return catalog if catalog is not None else {"products": []}
        return GogTests.DETAILS
    return fake


class GogHomepageGiveawayTests(unittest.TestCase):
    def fetch(self, fake, seen=None):
        with mock.patch.object(common, "get_json", side_effect=fake):
            problems = []
            return gog.source_gog(seen or {}, problems), problems

    def test_homepage_giveaway_found_with_end_date(self):
        offers, problems = self.fetch(giveaway_api())
        self.assertEqual(problems, [])
        o = offers[0]
        self.assertEqual((o.id, o.title, o.url), ("gog:1207", "Gift Game", "https://www.gog.com/en/game/gift_game"))
        self.assertEqual(o.end_at, datetime(2099, 12, 8, 13, 59, tzinfo=timezone.utc))
        self.assertEqual(o.thumbnail, "https://images.gog-statics.com/gift.png")
        self.assertIn("ana sayfa", o.source_note)

    def test_not_duplicated_when_catalog_also_lists_it(self):
        offers, _ = self.fetch(giveaway_api(catalog={"products": [gog_product()]}))
        self.assertEqual([o.id for o in offers], ["gog:1207"])

    def test_no_giveaway_section_and_seen_and_expired(self):
        self.assertEqual(self.fetch(giveaway_api(sections=[]))[0], [])
        self.assertEqual(self.fetch(giveaway_api(), seen={"gog:1207": {}})[0], [])
        expired = {"endDate": "2020-01-01T00:00:00+00:00", "product": {"id": "1", "title": "Old", "slug": "old"}}
        self.assertEqual(self.fetch(giveaway_api(section_props=expired))[0], [])

    def test_missing_id_is_resolved_through_catalog_slug(self):
        props = {"endDate": "", "product": {"title": "Gift Game", "slug": "gift_game"}}
        offers, _ = self.fetch(giveaway_api(section_props=props, catalog={"products": [gog_product(id="99")]}))
        self.assertEqual(offers[0].id, "gog:99")
        self.assertIsNone(offers[0].end_at)
        self.assertTrue(offers[0].timed)

    def test_garbage_section_shapes_never_raise(self):
        for sections in ({}, "x", [None, 5, {"sectionType": "GIVEAWAY_SECTION", "sectionId": "../x"}]):
            self.assertEqual(self.fetch(giveaway_api(sections=sections))[0], [], sections)
        for props in ({}, {"product": None}, {"product": {"title": "X", "slug": "../bad"}}):
            offers, _ = self.fetch(giveaway_api(section_props=props))
            self.assertEqual(offers, [], props)

    def test_diagnose_reports_homepage_giveaway(self):
        with mock.patch.object(common, "get_json", side_effect=giveaway_api()):
            text = "\n".join(gog.diagnose())
        self.assertIn("ana sayfa hediyesi: Gift Game · kimlik=1207", text)
        with mock.patch.object(common, "get_json", side_effect=giveaway_api(sections=[])):
            text = "\n".join(gog.diagnose())
        self.assertIn("ana sayfada hediye bölümü (GIVEAWAY_SECTION) yok", text)



class GogClaimInstructionsTests(unittest.TestCase):
    def test_homepage_giveaway_post_points_to_homepage_banner(self):
        with mock.patch.object(common, "get_json", side_effect=giveaway_api()):
            offer = gog.source_gog({}, [])[0]
        html, _, _ = pipeline.build_content(offer, "Europe/Istanbul")
        self.assertEqual(offer.claim_url, "https://www.gog.com/en/")
        self.assertIn('href="https://www.gog.com/en/"', html)
        self.assertIn("hediye bandını", html)
        self.assertNotIn("fiyatın ücretsiz olduğunu", html)
        self.assertIn("(GOG hediyesi)", html)

    def test_catalog_offer_keeps_product_page_steps(self):
        with mock.patch.object(common, "get_json", side_effect=giveaway_api(sections=[], catalog={"products": [gog_product()]})):
            offer = gog.source_gog({}, [])[0]
        html, _, _ = pipeline.build_content(offer, "Europe/Istanbul")
        self.assertEqual(offer.claim_url, "")
        self.assertIn("fiyatın ücretsiz olduğunu", html)


if __name__ == "__main__":
    unittest.main()


class SteamFallbackTests(unittest.TestCase):
    """Recep (2026-12-15): a scan with no new game drafts one Steam game; new games first, then popular ones."""
    config = {"steam_recent_release_days": 30, "steam_min_reviews": 25, "steam_fallback_min_reviews": 10}

    @staticmethod
    def details(name, released, genres=("Free to Play",)):
        return {"type": "game", "is_free": True, "name": name, "short_description": "Short text.",
                "release_date": {"date": released}, "genres": [{"description": g} for g in genres]}

    def run_fallback(self, recent_page, popular_page, details, seen=None):
        def fake(url, params=None):
            if params.get("sort_by") == "Reviews_DESC":
                return popular_page if params["start"] == 0 else steam_results()
            return recent_page if params["start"] == 0 else steam_results()
        with mock.patch.object(common, "get_json", side_effect=fake), \
                mock.patch.object(steam, "steam_app_details", side_effect=lambda a: details.get(a)) as app_details:
            offers = steam.source_steam_fallback(seen or {}, [], self.config)
        return offers, [c.args[0] for c in app_details.call_args_list]

    def test_most_reviewed_new_game_below_threshold(self):
        today = datetime.now(timezone.utc).strftime("%d %b %Y")
        recent = steam_results(steam_row("1", today, 12), steam_row("2", today, 23), steam_row("3", today, 5),
                               steam_row("4", today, 300), steam_row("5", today, 22))
        details = {"2": self.details("Idle Clicker", today), "5": self.details("Good New Game", today),
                   "1": self.details("Other", today)}
        offers, checked = self.run_fallback(recent, steam_results(), details, seen={"steam:9": {}})
        # 4 is the normal source's (above 25), 3 is under 10; 2 is junk by name, so 5 wins
        self.assertEqual(checked, ["2", "5"])
        self.assertEqual([(o.title, o.fallback) for o in offers], [("Good New Game", "yeni çıkan")])

    def test_popular_game_when_no_new_candidate(self):
        today = datetime.now(timezone.utc).strftime("%d %b %Y")
        popular = steam_results(steam_row("10", "9 Jul 2013", 2000000), steam_row("11", "1 Jan 2020", 90000),
                                steam_row("12", "1 Jan 2021", 50000))
        details = {"11": self.details("Big F2P", "1 Jan 2020"), "12": self.details("Unity Tool", "1 Jan 2021", ("Utilities",)),
                   "13": self.details("Not shown", today)}
        offers, checked = self.run_fallback(steam_results(steam_row("13", today, 3)), popular, details,
                                            seen={"steam:10": {}})
        self.assertEqual(checked, ["11"])  # 10 already posted, 13 under the fallback minimum
        self.assertEqual([(o.title, o.fallback, o.id) for o in offers], [("Big F2P", "popüler", "steam:11")])

    def test_popular_game_needs_free_to_play_genre(self):
        popular = steam_results(steam_row("10", "1 Jan 2020", 9000), steam_row("11", "1 Jan 2020", 8000))
        details = {"10": self.details("Free but not F2P", "1 Jan 2020", ("Indie",)), "11": self.details("Real F2P", "1 Jan 2020")}
        offers, _ = self.run_fallback(steam_results(), popular, details)
        self.assertEqual([o.title for o in offers], ["Real F2P"])


class SteamFallbackPipelineTests(unittest.TestCase):
    def run_main(self, found, fallback):
        import json, tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "config.json"
            cfg.write_text(json.dumps({"draft_only": True, "publishing_enabled": True, "enabled_sources": ["steam"],
                                       "steam_fallback_enabled": True}), encoding="utf-8")
            fake_source = mock.Mock(order=40, store="Steam", key="steam", fetch=lambda s, p, c: list(found), diagnose=None)
            drafted = []
            with mock.patch.object(pipeline, "CONFIG_PATH", cfg), mock.patch.object(pipeline, "SEEN_PATH", Path(tmp) / "seen.json"), \
                    mock.patch.object(pipeline, "SOURCES", {"steam": fake_source}), \
                    mock.patch.object(pipeline, "source_steam_fallback", return_value=list(fallback)) as fb, \
                    mock.patch.object(pipeline, "translate_description", return_value=("Türkçe.", 5, "ok")), \
                    mock.patch.object(pipeline, "english_description", return_value=("English.", 0)), \
                    mock.patch.object(pipeline, "blogger_service"), mock.patch.object(pipeline, "write_summary"), \
                    mock.patch.object(pipeline, "create_draft", side_effect=lambda s, b, o, c, l: drafted.append(o.title) or "link"), \
                    mock.patch.dict("os.environ", {"DRY_RUN": "0", "BLOGGER_BLOG_ID": "1"}):
                self.assertEqual(pipeline.main([]), 0)
                seen = json.loads((Path(tmp) / "seen.json").read_text(encoding="utf-8"))["seen"]
        return drafted, fb.called, seen

    @staticmethod
    def offer(title, app_id):
        return common.Offer(f"steam:{app_id}", title, "Text.", "Steam", f"https://store.steampowered.com/app/{app_id}/",
                            "", [], "", "Süresiz ücretsiz (oynaması ücretsiz)", None, "Steam")

    def test_empty_scan_drafts_fallback_and_marks_it_seen(self):
        drafted, called, seen = self.run_main([], [self.offer("Backup", "7")])
        self.assertTrue(called)
        self.assertEqual(drafted, ["Backup"])
        self.assertIn("steam:7", seen)

    def test_no_fallback_when_scan_found_a_game(self):
        drafted, called, _ = self.run_main([self.offer("Normal", "8")], [self.offer("Backup", "7")])
        self.assertFalse(called)
        self.assertEqual(drafted, ["Normal"])
