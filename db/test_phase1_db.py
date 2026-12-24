# -*- coding: utf-8 -*-
"""
Offline Phase 1 verification tests for PostgreSQL schema, demo seed, analytics,
catalog ETL (real 34,579-card dataset), and SQLite migration (temp fixture).
"""
from __future__ import annotations

import json
import re
import sqlite3
import tempfile
import unittest
from datetime import date, timedelta, timezone
from pathlib import Path

from db.load_catalog import (
    CARDS_TH_PATH,
    CARD_DB_PATH,
    NAMES_CSV_PATH,
    kana,
    normalize_date,
    normalize_rarity,
    parse_catalog,
)
from db.migrate_sqlite import (
    BANGKOK_TZ,
    attach_bangkok_tz,
    extract_sqlite_dataset,
    main as migrate_main,
    make_listing_key,
)

BASE_DIR = Path(__file__).resolve().parent.parent
DB_DIR = BASE_DIR / "db"
SCHEMA_PATH = DB_DIR / "01_schema.sql"
SEED_PATH = DB_DIR / "02_seed_demo.sql"
ANALYTICS_PATH = DB_DIR / "03_analytics_queries.sql"


def _extract_table_block(sql: str, table_name: str) -> str:
    m = re.search(
        rf"CREATE TABLE IF NOT EXISTS\s+{re.escape(table_name)}\s*\((.*?)\);",
        sql,
        re.S | re.I,
    )
    if not m:
        raise AssertionError(f"Table {table_name} not found in schema")
    return m.group(1)


class TestSchemaAndSqlInvariants(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.schema_sql = SCHEMA_PATH.read_text(encoding="utf-8")
        cls.seed_sql = SEED_PATH.read_text(encoding="utf-8")
        cls.analytics_sql = ANALYTICS_PATH.read_text(encoding="utf-8")

    def test_14_tables_order_and_zero_extension(self) -> None:
        expected_tables = [
            "card_sets",
            "cards",
            "pokemon_species",
            "species_aliases",
            "card_species",
            "market_price_sources",
            "market_prices",
            "facebook_groups",
            "fb_posts",
            "fb_comments",
            "media_assets",
            "marketplace_users",
            "card_listings",
            "escrow_orders",
        ]
        found_tables = re.findall(
            r"CREATE TABLE IF NOT EXISTS\s+([a-z_]+)\s*\(",
            self.schema_sql,
            re.I,
        )
        self.assertEqual(found_tables, expected_tables)
        self.assertLess(
            found_tables.index("marketplace_users"),
            found_tables.index("card_listings"),
        )
        self.assertNotIn("CREATE EXTENSION", self.schema_sql.upper())

    def test_normalization_and_anti_pattern_guards(self) -> None:
        cards_block = _extract_table_block(self.schema_sql, "cards")
        self.assertNotRegex(cards_block, r"(?m)^\s*lang\b")
        self.assertNotRegex(cards_block, r"UNIQUE\s*\(\s*set_id\s*,\s*card_number\s*\)")

        listings_block = _extract_table_block(self.schema_sql, "card_listings")
        self.assertNotRegex(listings_block, r"(?m)^\s*seller_name\b")
        self.assertNotRegex(listings_block, r"UNIQUE\s*\(\s*post_id\s*,\s*item_index\s*\)")
        self.assertIn("FOREIGN KEY (post_id, comment_key)", listings_block)
        self.assertIn("FOREIGN KEY (post_id, primary_asset_id)", listings_block)

        comments_block = _extract_table_block(self.schema_sql, "fb_comments")
        self.assertIn("FOREIGN KEY (post_id, parent_comment_key)", comments_block)

        media_block = _extract_table_block(self.schema_sql, "media_assets")
        self.assertIn("FOREIGN KEY (post_id, comment_key)", media_block)

    def test_indexes_partial_indexes_and_views(self) -> None:
        expected_indexes = [
            "ix_cards_set_num",
            "ix_cards_canonical",
            "ix_cards_name_en_lower",
            "ix_cards_name_th_lower",
            "ix_species_aliases_lower",
            "ix_card_species_species",
            "ix_market_prices_latest",
            "ix_posts_recheck",
            "ix_comments_post_ord",
            "ix_media_post",
            "ix_media_comment",
            "ix_listings_compare",
            "ix_listings_open_post",
            "ix_escrow_buyer",
            "ix_escrow_seller",
        ]
        for idx_name in expected_indexes:
            self.assertRegex(
                self.schema_sql,
                rf"CREATE INDEX IF NOT EXISTS\s+{re.escape(idx_name)}\b",
            )

        self.assertIn("uq_official_species_alias", self.schema_sql)
        self.assertIn("uq_escrow_active_listing", self.schema_sql)

        for view_name in (
            "v_latest_market_prices",
            "v_card_price_comparison",
            "v_active_deals_below_market",
        ):
            self.assertRegex(
                self.schema_sql,
                rf"CREATE OR REPLACE VIEW\s+{re.escape(view_name)}\s+AS",
            )

    def test_seed_demo_valid_tables_and_real_card_ids(self) -> None:
        schema_tables = set(
            re.findall(r"CREATE TABLE IF NOT EXISTS\s+([a-z_]+)\s*\(", self.schema_sql, re.I)
        )
        seed_tables = re.findall(r"INSERT INTO\s+([a-z_]+)\s*\(", self.seed_sql, re.I)
        self.assertTrue(len(seed_tables) >= 14)
        for tbl in seed_tables:
            self.assertIn(tbl, schema_tables)
        self.assertIn("ON CONFLICT", self.seed_sql)
        self.assertIn("th:sv2a-201", self.seed_sql)
        self.assertIn("299453794859662", self.seed_sql)

        raw = json.loads(CARD_DB_PATH.read_text(encoding="utf-8"))
        id_idx = raw["cols"].index("id")
        real_ids = {r[id_idx] for r in raw["cards"]}
        for cid in (
            "ja:SV2a-201",
            "ja:SV2a-151",
            "ja:SV4a-349",
            "ja:SV8a-217",
            "ja:SV8-132",
            "ja:SV2D-096",
            "en:sv3pt5-199",
            "en:sv8-238",
        ):
            self.assertIn(cid, self.seed_sql)
            self.assertIn(cid, real_ids)

    def test_analytics_has_8_queries(self) -> None:
        query_headers = re.findall(r"--\s*Query\s+\d+:", self.analytics_sql)
        self.assertEqual(len(query_headers), 8)
        statements = [s.strip() for s in self.analytics_sql.split(";") if s.strip()]
        self.assertEqual(len(statements), 8)

    def test_infra_files_present_and_valid(self) -> None:
        compose = (BASE_DIR / "docker-compose.yml").read_text(encoding="utf-8")
        env_ex = (BASE_DIR / ".env.example").read_text(encoding="utf-8")
        req_db = (DB_DIR / "requirements-db.txt").read_text(encoding="utf-8")
        self.assertIn("postgres:16-alpine", compose)
        self.assertIn("${PGPORT:-5433}:5432", compose)
        self.assertIn("./db/01_schema.sql:/docker-entrypoint-initdb.d/01_schema.sql:ro", compose)
        self.assertIn("./db/02_seed_demo.sql:/docker-entrypoint-initdb.d/02_seed_demo.sql:ro", compose)
        self.assertIn("pg_isready", compose)
        for var in ("POSTGRES_DB", "POSTGRES_USER", "POSTGRES_PASSWORD", "PGPORT", "DATABASE_URL"):
            self.assertIn(var, env_ex)
        self.assertIn("psycopg[binary]>=3.2", req_db)

    def test_optional_06_sql_scripts_mirror_parity(self) -> None:
        mirror_schema = BASE_DIR.parent.parent / "06_SQL_Scripts" / "01_schema.sql"
        local_mirror = BASE_DIR / "06_SQL_Scripts" / "01_schema.sql"
        for candidate in (local_mirror, mirror_schema):
            if candidate.exists():
                self.assertEqual(
                    candidate.read_text(encoding="utf-8").strip(),
                    self.schema_sql.strip(),
                )


class TestLoadCatalogRealData(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.catalog = parse_catalog(CARD_DB_PATH, NAMES_CSV_PATH, CARDS_TH_PATH)

    def test_exact_counts(self) -> None:
        st = self.catalog["stats"]
        self.assertEqual(st["cards"], 34579)
        self.assertEqual(st["sets"], 310)
        self.assertEqual(st["species"], 1036)
        self.assertEqual(st["trainers"], 11)
        self.assertGreaterEqual(st["aliases"], 4000)

    def test_normalization_helpers(self) -> None:
        self.assertEqual(normalize_date("2019/08/23"), date(2019, 8, 23))
        self.assertEqual(normalize_date("2023-06-16"), date(2023, 6, 16))
        self.assertIsNone(normalize_date(""))
        self.assertIsNone(normalize_rarity("None"))
        self.assertIsNone(normalize_rarity(""))
        self.assertEqual(normalize_rarity("Special illustration rare"), "Special Illustration Rare")
        self.assertEqual(normalize_rarity("MEGA_ATTACK_RARE"), "Mega Attack Rare")
        self.assertEqual(normalize_rarity("Rare Holo ex"), "Rare Holo ex")
        self.assertEqual(kana("エリカの招待"), "エリカノ招待")

    def test_no_broken_fks_and_no_null_violations(self) -> None:
        set_keys = {(s["lang"], s["set_code"]) for s in self.catalog["card_sets"]}
        for s in self.catalog["card_sets"]:
            self.assertTrue(s["set_name"])
            self.assertIn(s["lang"], ("EN", "JP", "TH", "CN", "KR"))
            if s["total_cards"] is not None:
                self.assertGreater(s["total_cards"], 0)
            self.assertTrue(s["source"])

        sv2a_jp = next(s for s in self.catalog["card_sets"] if s["lang"] == "JP" and s["set_code"] == "SV2a")
        self.assertEqual(sv2a_jp["set_name_en"], "Pokemon Card 151")
        self.assertEqual(sv2a_jp["source"], "tcgdex")

        card_ids = set()
        for c in self.catalog["cards"]:
            self.assertIn((c["lang"], c["set_code"]), set_keys)
            self.assertTrue(c["card_id"])
            self.assertTrue(c["card_number"])
            self.assertTrue(c["name_en"] or c["name_ja"] or c["name_th"])
            if c["name_th"]:
                self.assertNotIn("[ซัพพอร์ต]", c["name_th"])
            card_ids.add(c["card_id"])

        species_codes = set()
        official_pairs = set()
        for sp in self.catalog["pokemon_species"]:
            species_codes.add(sp["species_code"])
            self.assertTrue(sp["name_en"])
            if sp["entity_kind"] == "pokemon":
                self.assertIsNotNone(sp["dex_number"])
            else:
                self.assertIsNone(sp["dex_number"])

        for al in self.catalog["species_aliases"]:
            self.assertIn(al["species_code"], species_codes)
            if al["is_official"]:
                pair = (al["species_code"], al["lang"])
                self.assertNotIn(pair, official_pairs)
                official_pairs.add(pair)

        cs_map: dict[str, set[str]] = {}
        for cid, sc in self.catalog["card_species"]:
            self.assertIn(cid, card_ids)
            self.assertIn(sc, species_codes)
            cs_map.setdefault(cid, set()).add(sc)

        # Backfill checks for dex=[] cards
        self.assertIn("p0197", cs_map.get("ja:SV8a-217", set()))
        self.assertIn("t2", cs_map.get("ja:SV2D-096", set()))
        # Ensure Dragonite (カイリュー) does not falsely match Irida (t9 = カイ)
        for c in self.catalog["cards"]:
            if c["name_ja"] == "カイリュー":
                self.assertNotIn("t9", cs_map.get(c["card_id"], set()))


class TestMigrateSqliteFixture(unittest.TestCase):
    def _build_fixture_dbs(self, tmp_dir: Path) -> tuple[Path, Path]:
        data_db = tmp_dir / "data.db"
        ocr_db = tmp_dir / "ocr.db"

        con = sqlite3.connect(str(data_db))
        con.executescript(
            """
            CREATE TABLE posts(
                post_id TEXT PRIMARY KEY, group_id TEXT, url TEXT, post_author TEXT,
                post_text TEXT, first_seen TEXT, last_scraped TEXT, n_comments INTEGER,
                fb_count INTEGER, img_done INTEGER, images_hidden INTEGER,
                feed_count INTEGER, unavailable INTEGER, last_full TEXT, text_ok INTEGER
            );
            CREATE TABLE comments(
                ckey TEXT PRIMARY KEY, post_id TEXT, comment_id TEXT, kind TEXT, depth INTEGER,
                parent_top INTEGER, ord INTEGER, author TEXT, label TEXT, text TEXT,
                images TEXT, first_seen TEXT, last_seen TEXT
            );
            CREATE TABLE images(
                img_key TEXT PRIMARY KEY, post_id TEXT, owner TEXT, ord INTEGER, path TEXT, url TEXT
            );
            CREATE TABLE pilot(post_id TEXT PRIMARY KEY);
            """
        )
        con.execute(
            """
            INSERT INTO posts VALUES (
                '999001', '299453794859662',
                'https://www.facebook.com/groups/299453794859662/posts/999001/',
                'Seller A', 'ขาย ลิซาร์ดอน ex ราคาในเมนต์', '2026-12-20T10:00:00',
                '2026-12-20T12:00:00', 3, 3, 5, 0, 3, 0, '2026-12-20T12:00:00', 1
            )
            """
        )
        con.execute("INSERT INTO pilot VALUES ('999001')")
        # Top-level comment 1 (ord=1), top-level comment 2 (ord=2), reply to comment 2 (parent_top=2, ord=3)
        con.execute(
            """
            INSERT INTO comments VALUES
                ('ck_1', '999001', 'fc_1', 'comment', 0, NULL, 1, 'Buyer X', 'Comment by Buyer X', 'สวยครับ', '[]',
                 '2026-12-20T10:05:00', '2026-12-20T12:00:00'),
                ('ck_2', '999001', 'fc_2', 'comment', 0, NULL, 2, 'Seller A', 'Comment by Seller A', '5,200 บาท',
                 '["images\\\\999001_c2.jpg"]', '2026-12-20T10:06:00', '2026-12-20T12:00:00'),
                ('ck_3', '999001', 'fc_3', 'reply', 1, 2, 3, 'Buyer Y', 'Reply by Buyer Y', 'F', '[]',
                 '2026-12-20T10:10:00', '2026-12-20T12:00:00')
            """
        )
        # Images: one valid Windows path, one hads-ak background icon to exclude, one negative-cached image
        con.execute(
            """
            INSERT INTO images VALUES
                ('ik_post', '999001', 'post', 0, 'images\\999001_p0.jpg', 'https://scontent.example/p0.jpg'),
                ('ik_hads', '999001', 'post', 1, 'images\\hads.jpg', 'https://static.xx.fbcdn.net/rsrc.php/hads-ak/bg.png'),
                ('ik_c2', '999001', 'ck_2', 0, 'images\\999001_c2.jpg', 'https://scontent.example/c2.jpg')
            """
        )
        con.commit()
        con.close()

        ocon = sqlite3.connect(str(ocr_db))
        ocon.execute(
            "CREATE TABLE card_ids(k TEXT PRIMARY KEY, card TEXT, how TEXT, score INTEGER, v INTEGER)"
        )
        ocon.execute(
            "INSERT INTO card_ids VALUES ('images\\999001_c2.jpg||JP|6|Charizard ex|201', 'ja:SV2a-201', 'number', 100, 1)"
        )
        ocon.execute(
            "INSERT INTO card_ids VALUES ('images\\999001_p0.jpg||JP|25|Pikachu|', '', '', 12, 1)"
        )
        ocon.commit()
        ocon.close()
        return data_db, ocr_db

    def test_sqlite_migration_dry_run_invariants(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            data_db, ocr_db = self._build_fixture_dbs(tmp_dir)

            dcon = sqlite3.connect(str(data_db))
            ocon = sqlite3.connect(str(ocr_db))
            try:
                ds1 = extract_sqlite_dataset(dcon, ocon)
                ds2 = extract_sqlite_dataset(dcon, ocon)
            finally:
                dcon.close()
                ocon.close()

            self.assertEqual(ds1["stats"]["posts"], 1)
            self.assertEqual(ds1["stats"]["comments"], 2)
            self.assertEqual(ds1["stats"]["replies"], 1)
            self.assertEqual(ds1["stats"]["media_assets"], 2)  # hads-ak excluded
            self.assertEqual(ds1["stats"]["listings"], 1)
            self.assertEqual(ds1["stats"]["identified_listings"], 1)

            post = ds1["fb_posts"][0]
            self.assertTrue(post["is_pilot"])
            self.assertEqual(post["first_seen_at"].utcoffset(), timedelta(hours=7))

            # depth=0 comes before depth=1 reply, and parent_top=2 maps to ck_2
            comments = ds1["fb_comments"]
            self.assertEqual([c["depth"] for c in comments], [0, 0, 1])
            reply = comments[2]
            self.assertEqual(reply["comment_key"], "ck_3")
            self.assertEqual(reply["parent_comment_key"], "ck_2")

            # Backslashes normalized to forward slashes, hads-ak excluded
            storage_keys = [m["storage_key"] for m in ds1["media_assets"]]
            self.assertEqual(storage_keys, ["images/999001_p0.jpg", "images/999001_c2.jpg"])

            # Listing key determinism and card_id resolution
            l1 = ds1["card_listings"][0]
            l2 = ds2["card_listings"][0]
            self.assertEqual(l1["listing_key"], l2["listing_key"])
            self.assertEqual(len(l1["listing_key"]), 64)
            self.assertEqual(l1["card_id"], "ja:SV2a-201")
            self.assertEqual(l1["status"], "reserved")
            self.assertEqual(l1["buyer_or_bidder_name"], "Buyer Y")
            self.assertEqual(l1["comment_key"], "ck_2")
            self.assertEqual(l1["primary_asset_id"], "ik_c2")

            # CLI --dry-run exit code 0
            rc = migrate_main([
                "--dry-run",
                "--data-db", str(data_db),
                "--ocr-db", str(ocr_db),
            ])
            self.assertEqual(rc, 0)

    def test_negative_cached_card_ids_and_timezone_helper(self) -> None:
        dt = attach_bangkok_tz("2026-12-20T10:00:00")
        self.assertEqual(dt.tzinfo, BANGKOK_TZ)
        dt_aware = attach_bangkok_tz("2026-12-20T10:00:00+00:00")
        self.assertEqual(dt_aware.utcoffset(), timedelta(0))

        # Verify negative-cached '' -> None when listing uses post_0 image
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            data_db, ocr_db = self._build_fixture_dbs(tmp_dir)
            con = sqlite3.connect(str(data_db))
            con.execute(
                """
                INSERT INTO posts VALUES (
                    '999002', '299453794859662',
                    'https://www.facebook.com/groups/299453794859662/posts/999002/',
                    'Seller B', 'ขาย พิคาชู 500 บาท', '2026-12-20T11:00:00',
                    '2026-12-20T12:00:00', 0, 0, 5, 0, 0, 0, '2026-12-20T12:00:00', 1
                )
                """
            )
            con.execute(
                "INSERT INTO images VALUES ('ik_neg', '999002', 'post', 0, 'images\\999001_p0.jpg', 'https://scontent.example/neg.jpg')"
            )
            con.commit()
            ocon = sqlite3.connect(str(ocr_db))
            try:
                ds = extract_sqlite_dataset(con, ocon)
            finally:
                con.close()
                ocon.close()
            neg_listings = [x for x in ds["card_listings"] if x["post_id"] == "999002"]
            self.assertEqual(len(neg_listings), 1)
            self.assertIsNone(neg_listings[0]["card_id"])
            self.assertIsNone(neg_listings[0]["id_method"])
            self.assertEqual(ds["stats"]["negative_cached_hits"], 1)
            self.assertEqual(
                make_listing_key("p", "post_text", "#1", 500, "ev", None, 0),
                make_listing_key("p", "post_text", "#1", 500, "ev", None, 0),
            )


if __name__ == "__main__":
    unittest.main()
