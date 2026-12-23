# -*- coding: utf-8 -*-
"""
Offline Phase 2 verification tests for Thai card fetchers and market price fetchers.
Zero live HTTP calls and zero PostgreSQL dependency required.
"""
from __future__ import annotations

import ast
import tempfile
import unittest
from datetime import date, datetime, timezone
from decimal import Decimal
from email.message import Message
from io import BytesIO
from pathlib import Path
from urllib.error import HTTPError, URLError

from db.fetch_market_prices import (
    STATIC_FX_RATES,
    build_en_set_index,
    candidate_local_ids,
    convert_to_thb,
    extract_cardmarket_price,
    extract_tcgplayer_price,
    fetch_fx_rates_to_thb,
    fetch_tcgdex_en_prices,
    main as market_main,
    normalize_en_set_code,
    normalize_recorded_at_utc,
    parse_frankfurter_fx,
    parse_market_csv,
    parse_open_er_api_fx,
    resolve_tcgdex_en_set_id,
)
from db.fetch_thai_cards import (
    build_th_species_matcher,
    enrich_asia_cards,
    fetch_tcgdex_th_catalog,
    main as thai_main,
    match_th_species,
    normalize_tcgdex_image_url,
    normalize_tcgdex_th_set,
    parse_asia_th_html,
    resolve_set_name_en,
    safe_normalize_date,
    validate_card_id,
)

BASE_DIR = Path(__file__).resolve().parent.parent


class TestFetchThaiCards(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.matcher = build_th_species_matcher()
        cls.jp_lookup = {
            ("sv2a", 201): ("ja:SV2a-201", "Charizard ex", "リザードンex"),
            ("sv2a", 150): ("ja:SV2a-150", "Mewtwo", "ミュウツー"),
        }

    def test_image_date_and_card_id_normalization(self) -> None:
        self.assertEqual(
            normalize_tcgdex_image_url("https://assets.tcgdex.net/th/sv/sv2a/201"),
            "https://assets.tcgdex.net/th/sv/sv2a/201/high.webp",
        )
        self.assertEqual(
            normalize_tcgdex_image_url("https://assets.tcgdex.net/th/sv/sv2a/201/"),
            "https://assets.tcgdex.net/th/sv/sv2a/201/high.webp",
        )
        self.assertEqual(
            normalize_tcgdex_image_url("https://images.pokemontcg.io/sv3pt5/199.png"),
            "https://images.pokemontcg.io/sv3pt5/199.png",
        )
        self.assertEqual(
            normalize_tcgdex_image_url("https://cdn.example/card.webp"),
            "https://cdn.example/card.webp",
        )
        self.assertEqual(
            normalize_tcgdex_image_url("https://cdn.example/card.jpg"),
            "https://cdn.example/card.jpg",
        )
        self.assertIsNone(normalize_tcgdex_image_url("  "))

        self.assertEqual(safe_normalize_date("2023/08/18"), date(2023, 8, 18))
        self.assertEqual(safe_normalize_date("2023-08-18"), date(2023, 8, 18))
        self.assertIsNone(safe_normalize_date(""))
        self.assertIsNone(safe_normalize_date("invalid-date"))

        self.assertEqual(resolve_set_name_en("sv2a"), "Pokemon Card 151")
        self.assertEqual(validate_card_id("th:sv2a-201"), "th:sv2a-201")
        with self.assertRaises(ValueError):
            validate_card_id("th:" + ("x" * 40))

    def test_thai_species_longest_match_and_multi_species(self) -> None:
        # "มิวทู" must match Mewtwo (p0150) and NOT Mew (p0151)
        self.assertEqual(match_th_species("มิวทู ex", self.matcher), ["p0150"])
        # Both Mewtwo and Mew present in distinct spans -> both matched
        self.assertEqual(match_th_species("มิวทูและมิว GX", self.matcher), ["p0150", "p0151"])
        # Shared multi-species alias "3 เกลอ" -> Venusaur (p0003), Charizard (p0006), Blastoise (p0009)
        self.assertEqual(
            match_th_species("ฟุชิกิบานะ ลิซาร์ดอน คาเม็กซ์ (3 เกลอ)", self.matcher),
            ["p0003", "p0006", "p0009"],
        )
        # dexId detail supplements Thai name matching
        self.assertEqual(
            match_th_species("การ์ดปริศนา", self.matcher, dex_ids=[25, 150]),
            ["p0025", "p0150"],
        )

    def test_normalize_tcgdex_th_set_and_canonical_linking(self) -> None:
        set_payload = {
            "id": "sv2a",
            "name": "โปเกมอนการ์ด 151",
            "abbreviation": {"official": "SV2a"},
            "releaseDate": "2023/08/18",
            "cardCount": {"official": 0, "total": 0},
            "cards": [
                {
                    "id": "sv2a-201",
                    "localId": "201",
                    "name": "ลิซาร์ดอน ex",
                    "image": "https://assets.tcgdex.net/th/sv/sv2a/201",
                },
                {
                    "id": "sv2a-150",
                    "localId": "150",
                    "name": "มิวทู",
                    "image": "https://assets.tcgdex.net/th/sv/sv2a/150.png",
                },
                {
                    "id": "sv2a-999",
                    "localId": "999",
                    "name": "พิคาชู",
                    "image": None,
                },
            ],
        }
        details = {
            "sv2a-201": {"rarity": "Special_illustration_rare", "dexId": [6]},
            "sv2a-150": {"rarity": "None", "dexId": [150]},
        }
        res = normalize_tcgdex_th_set(
            set_payload,
            jp_lookup=self.jp_lookup,
            matcher=self.matcher,
            card_details_by_id=details,
        )
        cs = res["card_set"]
        self.assertEqual(cs["lang"], "TH")
        self.assertEqual(cs["set_code"], "sv2a")
        self.assertEqual(cs["set_name_en"], "Pokemon Card 151")
        self.assertEqual(cs["set_abbreviation"], "SV2a")
        self.assertIsNone(cs["total_cards"])  # 0 -> NULL
        self.assertEqual(cs["release_date"], date(2023, 8, 18))
        self.assertEqual(cs["source"], "tcgdex_th")

        cards_by_id = {c["card_id"]: c for c in res["cards"]}
        c201 = cards_by_id["th:sv2a-201"]
        self.assertEqual(c201["canonical_card_id"], "ja:SV2a-201")
        self.assertEqual(c201["name_en"], "Charizard ex")
        self.assertEqual(c201["name_ja"], "リザードンex")
        self.assertEqual(c201["rarity"], "Special Illustration Rare")
        self.assertEqual(c201["image_url"], "https://assets.tcgdex.net/th/sv/sv2a/201/high.webp")

        c150 = cards_by_id["th:sv2a-150"]
        self.assertEqual(c150["canonical_card_id"], "ja:SV2a-150")
        self.assertIsNone(c150["rarity"])
        self.assertEqual(c150["image_url"], "https://assets.tcgdex.net/th/sv/sv2a/150.png")

        c999 = cards_by_id["th:sv2a-999"]
        self.assertIsNone(c999["canonical_card_id"])
        self.assertIsNone(c999["name_en"])

        self.assertIn(("th:sv2a-150", "p0150"), res["card_species"])
        self.assertNotIn(("th:sv2a-150", "p0151"), res["card_species"])
        self.assertIn(("th:sv2a-999", "p0025"), res["card_species"])

    def test_fetch_tcgdex_th_catalog_mocked(self) -> None:
        responses = {
            "https://api.tcgdex.net/v2/th/sets": [{"id": "sv2a"}, {"id": "sv3"}],
            "https://api.tcgdex.net/v2/th/sets/sv2a": {
                "id": "sv2a",
                "name": "151 TH",
                "releaseDate": "bad-date",
                "cardCount": {"official": 165, "total": 210},
                "cards": [{"id": "sv2a-201", "localId": "201", "name": "ลิซาร์ดอน ex", "image": "https://x/201"}],
            },
            "https://api.tcgdex.net/v2/th/cards/sv2a-201": {
                "id": "sv2a-201",
                "rarity": "Special Illustration Rare",
                "dexId": [6],
            },
        }
        cat = fetch_tcgdex_th_catalog(
            limit_sets=1,
            with_details=True,
            delay=0.0,
            jp_lookup=self.jp_lookup,
            matcher=self.matcher,
            get_json=responses.__getitem__,
        )
        self.assertEqual(len(cat["card_sets"]), 1)
        self.assertEqual(cat["card_sets"][0]["total_cards"], 165)
        self.assertIsNone(cat["card_sets"][0]["release_date"])
        self.assertEqual(cat["cards"][0]["canonical_card_id"], "ja:SV2a-201")
        self.assertEqual(cat["cards"][0]["rarity"], "Special Illustration Rare")

    def test_parse_asia_th_html_and_cli_dry_run(self) -> None:
        sample_html = """
        <html>
          <head><title>โปเกมอนการ์ด 151 | Asia Pokemon Card</title></head>
          <body>
            <ul class="cardList">
              <li class="cardItem">
                <a href="/th/card-search/detail/54321/">
                  <img data-src="/assets/images/card_images/th/sv2a/201.png" alt="ลิซาร์ดอน ex" />
                  <span class="cardName">ลิซาร์ดอน ex</span>
                  <span class="cardNumber">201/165</span>
                </a>
              </li>
              <li class="cardItem">
                <a href="/th/card-search/detail/54322/">
                  <img src="https://asia.pokemon-card.com/th/card-img/150.png" alt="มิวทู" />
                  <p class="name">มิวทู</p>
                  <p class="number">150/165</p>
                </a>
              </li>
            </ul>
          </body>
        </html>
        """
        set_row, cards = parse_asia_th_html(sample_html, set_code="SV2a")
        self.assertEqual(set_row["lang"], "TH")
        self.assertEqual(set_row["set_code"], "SV2a")
        self.assertEqual(set_row["set_name_en"], "Pokemon Card 151")
        self.assertEqual(set_row["total_cards"], 165)
        self.assertEqual(set_row["source"], "asia_pokemon_th")
        self.assertEqual(len(cards), 2)
        self.assertEqual(cards[0]["card_id"], "th:SV2a-201")
        self.assertEqual(cards[0]["card_number"], "201/165")
        self.assertEqual(cards[0]["card_number_int"], 201)
        self.assertEqual(cards[0]["name_th"], "ลิซาร์ดอน ex")
        self.assertEqual(
            cards[0]["image_url"],
            "https://asia.pokemon-card.com/assets/images/card_images/th/sv2a/201.png",
        )

        enriched = enrich_asia_cards(set_row, cards, jp_lookup=self.jp_lookup, matcher=self.matcher)
        self.assertEqual(enriched["cards"][0]["canonical_card_id"], "ja:SV2a-201")
        self.assertIn(("th:SV2a-150", "p0150"), enriched["card_species"])
        self.assertNotIn(("th:SV2a-150", "p0151"), enriched["card_species"])

        with tempfile.TemporaryDirectory() as tmp:
            html_file = Path(tmp) / "asia_sv2a.html"
            html_file.write_text(sample_html, encoding="utf-8")
            rc = thai_main([
                "--asia-html", str(html_file),
                "--asia-set-code", "SV2a",
                "--dry-run",
            ])
            self.assertEqual(rc, 0)


class TestFetchMarketPrices(unittest.TestCase):
    def test_en_set_auto_mapper_and_local_id_candidates(self) -> None:
        self.assertEqual(normalize_en_set_code("sv3pt5"), "sv3.5")
        self.assertEqual(normalize_en_set_code("sv03.5"), "sv3.5")
        self.assertEqual(normalize_en_set_code("sv8"), "sv8")
        self.assertEqual(normalize_en_set_code("sv08"), "sv8")
        self.assertEqual(normalize_en_set_code("base1"), "base1")

        en_sets = [
            {"id": "sv03.5", "name": "151", "abbreviation": {"official": "MEW"}},
            {"id": "sv08", "name": "Surging Sparks", "abbreviation": {"official": "SSP"}},
            {"id": "base1", "name": "Base Set", "abbreviation": {"official": "BS"}},
        ]
        idx = build_en_set_index(en_sets)
        self.assertEqual(resolve_tcgdex_en_set_id("sv3pt5", en_index=idx), "sv03.5")
        self.assertEqual(resolve_tcgdex_en_set_id("sv03.5", en_index=idx), "sv03.5")
        self.assertEqual(resolve_tcgdex_en_set_id("sv8", en_index=idx), "sv08")
        self.assertEqual(resolve_tcgdex_en_set_id("base1", en_index=idx), "base1")
        self.assertEqual(
            resolve_tcgdex_en_set_id("unknown_code", set_abbreviation="MEW", en_index=idx),
            "sv03.5",
        )
        self.assertEqual(
            resolve_tcgdex_en_set_id("unknown_code", set_name="Base", en_index=idx),
            "base1",
        )

        self.assertEqual(candidate_local_ids("096", 96), ["096", "96"])
        self.assertEqual(candidate_local_ids("7", 7), ["7", "007"])
        self.assertEqual(candidate_local_ids("201/165", 201), ["201/165", "201"])

    def test_tcgplayer_and_cardmarket_flat_and_nested_extraction(self) -> None:
        fixed_now = datetime(2026, 12, 24, 15, 30, tzinfo=timezone.utc)

        # Flat TCGdex v2 style (holofoil preferred over reverseHolofoil; marketPrice > midPrice > lowPrice)
        flat_pricing = {
            "tcgplayer": {
                "updated": "2026-12-20T18:45:00Z",
                "reverseHolofoil": {"marketPrice": 12.0},
                "holofoil": {"lowPrice": 140.0, "midPrice": 150.0, "marketPrice": 165.25},
            },
            "cardmarket": {
                "updated": "2026-12-20",
                "trend": 142.80,
                "avg": 139.00,
                "low": 115.00,
            },
        }
        tcg = extract_tcgplayer_price(flat_pricing, now_utc=fixed_now)
        self.assertIsNotNone(tcg)
        self.assertEqual(tcg[0], 165.25)
        self.assertEqual(tcg[1].isoformat(), "2026-12-20T00:00:00+00:00")

        cm = extract_cardmarket_price(flat_pricing, now_utc=fixed_now)
        self.assertIsNotNone(cm)
        self.assertEqual(cm[0], 142.80)
        self.assertEqual(cm[1].isoformat(), "2026-12-20T00:00:00+00:00")

        # Nested prices dict style with <= 0 skipped and fallback to mid/avg7
        nested_pricing = {
            "tcgplayer": {
                "updatedAt": "2026/12/21",
                "prices": {
                    "holofoil": {"market": 0, "mid": None, "low": -1},
                    "normal": {"market": None, "mid": 8.75, "low": 5.0},
                },
            },
            "cardmarket": {
                "updatedAt": "2026-12-21T01:00:00+07:00",  # converts to 2026-12-20 UTC!
                "prices": {
                    "trendPrice": 0,
                    "averageSellPrice": None,
                    "avg7": 7.40,
                    "lowPrice": 4.00,
                },
            },
        }
        tcg2 = extract_tcgplayer_price(nested_pricing, now_utc=fixed_now)
        self.assertEqual(tcg2, (8.75, datetime(2026, 12, 21, 0, 0, tzinfo=timezone.utc)))

        cm2 = extract_cardmarket_price(nested_pricing, now_utc=fixed_now)
        self.assertEqual(cm2, (7.40, datetime(2026, 12, 20, 0, 0, tzinfo=timezone.utc)))

        # Zero/missing prices return None
        self.assertIsNone(extract_tcgplayer_price({"tcgplayer": {"normal": {"marketPrice": 0}}}))
        self.assertIsNone(extract_cardmarket_price({"cardmarket": {"trend": -5, "low": None}}))

        # Absent updatedAt uses today UTC midnight
        self.assertEqual(
            normalize_recorded_at_utc(None, now_utc=fixed_now).isoformat(),
            "2026-12-24T00:00:00+00:00",
        )

    def test_fx_parsers_fallbacks_and_thb_rounding(self) -> None:
        er_rates = parse_open_er_api_fx({
            "result": "success",
            "rates": {"USD": 0.025, "EUR": 0.02, "JPY": 4.0},
        })
        self.assertAlmostEqual(er_rates["USD"], 40.0)
        self.assertAlmostEqual(er_rates["EUR"], 50.0)
        self.assertAlmostEqual(er_rates["JPY"], 0.25)
        self.assertEqual(er_rates["THB"], 1.0)

        ff_v2 = parse_frankfurter_fx([
            {"base": "THB", "quote": "USD", "rate": 0.025},
            {"base": "THB", "quote": "EUR", "rate": 0.02},
            {"base": "THB", "quote": "JPY", "rate": 5.0},
        ])
        self.assertAlmostEqual(ff_v2["JPY"], 0.20)

        ff_v1 = parse_frankfurter_fx({"rates": {"USD": 0.025, "EUR": 0.02, "JPY": 4.0}})
        self.assertAlmostEqual(ff_v1["USD"], 40.0)

        # Primary fails -> Frankfurter succeeds
        def mock_ff_only(url: str):
            if "open.er-api.com" in url:
                raise URLError("primary down")
            return [{"quote": "USD", "rate": 0.025}, {"quote": "EUR", "rate": 0.02}, {"quote": "JPY", "rate": 4.0}]

        rates1 = fetch_fx_rates_to_thb(offline=False, get_json=mock_ff_only)
        self.assertAlmostEqual(rates1["USD"], 40.0)

        # Both fail -> static fallback
        def mock_all_fail(url: str):
            raise URLError("offline")

        rates2 = fetch_fx_rates_to_thb(offline=False, get_json=mock_all_fail)
        self.assertEqual(rates2, STATIC_FX_RATES)

        # Offline flag -> static fallback
        rates3 = fetch_fx_rates_to_thb(offline=True)
        self.assertEqual(rates3, STATIC_FX_RATES)

        # ROUND_HALF_UP to 2 decimals
        orig_dec, thb_dec = convert_to_thb(10.005, "USD", {"USD": 34.50})
        self.assertEqual(orig_dec, Decimal("10.01"))
        self.assertEqual(thb_dec, Decimal("345.17"))

    def test_fetch_tcgdex_en_prices_with_404_fallback_mocked(self) -> None:
        calls: list[str] = []

        def mock_get(url: str):
            calls.append(url)
            if url.endswith("/v2/en/sets"):
                return [{"id": "sv03.5", "name": "151", "abbreviation": {"official": "MEW"}}]
            if url.endswith("/v2/en/cards/sv03.5-7"):
                raise HTTPError(url, 404, "Not Found", Message(), BytesIO(b""))
            if url.endswith("/v2/en/cards/sv03.5-007"):
                return {
                    "id": "sv03.5-007",
                    "pricing": {
                        "tcgplayer": {"updated": "2026-12-22", "normal": {"marketPrice": 2.00}},
                        "cardmarket": {"updated": "2026-12-22", "trend": 1.50},
                    },
                }
            raise AssertionError(f"Unexpected URL: {url}")

        target_cards = [{
            "card_id": "en:sv3pt5-7",
            "lang": "EN",
            "set_code": "sv3pt5",
            "set_name": "151",
            "set_name_en": "151",
            "set_abbreviation": "MEW",
            "card_number": "7",
            "card_number_int": 7,
        }]
        rows = fetch_tcgdex_en_prices(
            target_cards,
            fx_rates={"USD": 34.50, "EUR": 37.20, "JPY": 0.23, "THB": 1.00},
            delay=0.0,
            get_json=mock_get,
        )
        self.assertEqual(len(rows), 2)
        self.assertIn("https://api.tcgdex.net/v2/en/cards/sv03.5-7", calls)
        self.assertIn("https://api.tcgdex.net/v2/en/cards/sv03.5-007", calls)
        by_src = {r["source_code"]: r for r in rows}
        self.assertEqual(by_src["tcgdex_tcgplayer"]["price_thb"], Decimal("69.00"))
        self.assertEqual(by_src["tcgdex_cardmarket"]["price_thb"], Decimal("55.80"))

    def test_csv_import_and_cli_dry_run(self) -> None:
        csv_content = (
            "card_id,source_code,grading,condition,price_original,currency,recorded_at\n"
            "ja:SV2a-201,,,,25000,JPY,2026-12-20\n"
            "ja:SV4a-349,pokeca_custom,PSA 10,NM,42000,JPY,2026/12/21\n"
            ",jp_market_csv,RAW,NM,1000,JPY,2026-12-20\n"
            "ja:SV2a-151,jp_market_csv,RAW,NM,0,JPY,2026-12-20\n"
            "ja:SV2a-151,jp_market_csv,RAW,NM,-50,JPY,2026-12-20\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = Path(tmp) / "prices.csv"
            csv_path.write_text(csv_content, encoding="utf-8")

            rows = parse_market_csv(csv_path, fx_rates=STATIC_FX_RATES)
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0]["card_id"], "ja:SV2a-201")
            self.assertEqual(rows[0]["source_code"], "jp_market_csv")
            self.assertEqual(rows[0]["grading"], "RAW")
            self.assertEqual(rows[0]["condition"], "NM")
            self.assertEqual(rows[0]["currency"], "JPY")
            self.assertEqual(rows[0]["price_thb"], Decimal("5750.00"))
            self.assertEqual(rows[0]["recorded_at"].isoformat(), "2026-12-20T00:00:00+00:00")

            self.assertEqual(rows[1]["source_code"], "pokeca_custom")
            self.assertEqual(rows[1]["grading"], "PSA 10")
            self.assertEqual(rows[1]["price_thb"], Decimal("9660.00"))
            self.assertEqual(rows[1]["recorded_at"].isoformat(), "2026-12-21T00:00:00+00:00")

            rc = market_main(["--dry-run", "--import-csv", str(csv_path), "--offline-fx"])
            self.assertEqual(rc, 0)

    def test_no_top_level_psycopg_imports(self) -> None:
        for rel in ("db/fetch_thai_cards.py", "db/fetch_market_prices.py"):
            tree = ast.parse((BASE_DIR / rel).read_text(encoding="utf-8"))
            top_imports: set[str] = set()
            for node in tree.body:
                if isinstance(node, ast.Import):
                    top_imports.update(alias.name.split(".")[0] for alias in node.names)
                elif isinstance(node, ast.ImportFrom) and node.module:
                    top_imports.add(node.module.split(".")[0])
            self.assertNotIn("psycopg", top_imports, f"psycopg must be lazily imported in {rel}")

    def test_pg_connect_windows_fallback_helpers(self) -> None:
        from db import pg_connect

        self.assertTrue(
            pg_connect._is_blocked_psycopg_binary_error(
                ImportError("DLL load failed while importing _psycopg: An Application Control policy has blocked this file.")
            )
        )
        self.assertFalse(
            pg_connect._is_blocked_psycopg_binary_error(ImportError("No module named 'psycopg'"))
        )
        self.assertGreater(
            pg_connect._version_key(Path(r"C:\Program Files\PostgreSQL\18\bin")),
            pg_connect._version_key(Path(r"C:\Program Files\PostgreSQL\16\bin")),
        )


if __name__ == "__main__":
    unittest.main()
