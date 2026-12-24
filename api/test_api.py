"""Offline unittest suite for PokeMarket TH FastAPI routes and DB helpers."""
from __future__ import annotations

import unittest
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any

from fastapi.testclient import TestClient

from api.db import get_db, row_to_dict, serialize_value
from api.main import app


class FakeUniqueViolation(Exception):
    """Simulated psycopg SQLSTATE 23505 unique constraint exception."""

    def __init__(self, message: str = "duplicate key violates uq_escrow_active_listing") -> None:
        super().__init__(message)
        self.sqlstate = "23505"


class FakeCursor:
    """Lightweight DB-API cursor stub recording executed SQL & parameters."""

    def __init__(self, conn: FakeConnection) -> None:
        self.conn = conn
        self.description: list[tuple[str]] = []
        self._rows: list[tuple[Any, ...]] = []
        self._idx = 0

    def __enter__(self) -> FakeCursor:
        return self

    def __exit__(self, *_args: Any) -> None:
        return None

    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> None:
        self.conn.executed.append((sql, params))
        columns, rows = self.conn.handler(sql, params, self.conn)
        self.description = [(col,) for col in columns]
        self._rows = list(rows)
        self._idx = 0

    def fetchone(self) -> tuple[Any, ...] | None:
        if self._idx >= len(self._rows):
            return None
        row = self._rows[self._idx]
        self._idx += 1
        return row

    def fetchall(self) -> list[tuple[Any, ...]]:
        remaining = self._rows[self._idx :]
        self._idx = len(self._rows)
        return remaining


class FakeConnection:
    """Lightweight DB connection stub tracking commit/rollback/close."""

    def __init__(self, handler: Any) -> None:
        self.handler = handler
        self.executed: list[tuple[str, tuple[Any, ...]]] = []
        self.committed = False
        self.rolled_back = False
        self.closed = False

    def cursor(self) -> FakeCursor:
        return FakeCursor(self)

    def commit(self) -> None:
        self.committed = True

    def rollback(self) -> None:
        self.rolled_back = True

    def close(self) -> None:
        self.closed = True


class TestDbSerialization(unittest.TestCase):
    def test_decimal_and_datetime_serialization(self) -> None:
        now = datetime(2026, 12, 24, 10, 30, tzinfo=timezone.utc)
        today = date(2026, 12, 24)
        row = row_to_dict(
            ["price", "created_at", "release_date", "meta"],
            (Decimal("5200.50"), now, today, {"fee": Decimal("104.01")}),
        )
        self.assertEqual(row["price"], 5200.5)
        self.assertIsInstance(row["price"], float)
        self.assertEqual(row["created_at"], now.isoformat())
        self.assertEqual(row["release_date"], "2026-12-24")
        self.assertEqual(row["meta"], {"fee": 104.01})
        self.assertIsNone(serialize_value(None))


class TestApiRoutes(unittest.TestCase):
    def tearDown(self) -> None:
        app.dependency_overrides.clear()

    def _override_db(self, handler: Any) -> FakeConnection:
        conn = FakeConnection(handler)

        def _dep() -> Any:
            try:
                yield conn
            finally:
                conn.close()

        app.dependency_overrides[get_db] = _dep
        return conn

    def test_health_ok_and_error(self) -> None:
        conn = self._override_db(lambda _sql, _params, _c: (["ok"], [(1,)]))
        client = TestClient(app)
        res = client.get("/api/health")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json(), {"status": "ok", "database": "ok"})
        self.assertTrue(conn.closed)

        def failing_handler(_sql: str, _params: tuple[Any, ...], _c: FakeConnection) -> Any:
            raise RuntimeError("pg down")

        self._override_db(failing_handler)
        res_err = client.get("/api/health")
        self.assertEqual(res_err.status_code, 503)
        self.assertEqual(res_err.json()["database"], "error")

    def test_stats_endpoint(self) -> None:
        def handler(sql: str, _params: tuple[Any, ...], _c: FakeConnection) -> Any:
            if "FROM card_sets" in sql and "total_sets" in sql:
                return (
                    [
                        "total_sets",
                        "total_cards",
                        "total_species",
                        "active_listings",
                        "total_market_prices",
                        "deals_below_market",
                        "active_escrow_orders",
                    ],
                    [(8, 34751, 1025, 12, 500, 5, 1)],
                )
            return (
                ["lang", "card_count"],
                [("EN", 15000), ("JP", 19000), ("TH", 751)],
            )

        self._override_db(handler)
        res = TestClient(app).get("/api/stats")
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertEqual(data["total_cards"], 34751)
        self.assertEqual(data["cards_by_lang"], {"EN": 15000, "JP": 19000, "TH": 751})

    def test_compare_thai_alias_parameterized(self) -> None:
        now = datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc)

        def handler(sql: str, _params: tuple[Any, ...], _c: FakeConnection) -> Any:
            if "SELECT COUNT(*)" in sql:
                return (["total"], [(1,)])
            return (
                [
                    "card_id",
                    "canonical_card_id",
                    "set_code",
                    "set_name_en",
                    "card_number",
                    "name_en",
                    "name_ja",
                    "name_th",
                    "image_url",
                    "print_lang",
                    "grading",
                    "active_count",
                    "min_price_thb",
                    "avg_price_thb",
                    "max_price_thb",
                    "market_price_thb",
                    "diff_vs_market_pct",
                ],
                [
                    (
                        "ja:SV2a-201",
                        None,
                        "SV2a",
                        "Pokemon Card 151",
                        "201",
                        "Charizard ex",
                        "リザードンex",
                        "ลิซาร์ดอนex",
                        None,
                        "JP",
                        "RAW",
                        2,
                        Decimal("5200.00"),
                        Decimal("5400.00"),
                        Decimal("5600.00"),
                        Decimal("5850.00"),
                        Decimal("-7.69"),
                    )
                ],
            )

        conn = self._override_db(handler)
        res = TestClient(app).get("/api/compare", params={"q": "ด้อน", "lang": "JP", "sort": "diff_asc"})
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertEqual(body["total"], 1)
        self.assertEqual(body["items"][0]["min_price_thb"], 5200.0)
        # Ensure Thai alias is passed as %s parameter, never interpolated into SQL
        sql_text, params = conn.executed[1]
        self.assertIn("species_aliases", sql_text)
        self.assertNotIn("ด้อน", sql_text)
        self.assertIn("%ด้อน%", params)

    def test_deals_and_sets_and_listings(self) -> None:
        now = datetime(2026, 12, 23, 14, 0, tzinfo=timezone.utc)

        def handler(sql: str, _params: tuple[Any, ...], _c: FakeConnection) -> Any:
            if "SELECT COUNT(*)" in sql:
                return (["total"], [(1,)])
            if "FROM v_active_deals_below_market" in sql:
                return (
                    [
                        "listing_id",
                        "listing_key",
                        "post_id",
                        "post_url",
                        "seller_name",
                        "seller_user_id",
                        "card_id",
                        "canonical_card_id",
                        "set_code",
                        "card_number",
                        "name_en",
                        "name_ja",
                        "name_th",
                        "image_url",
                        "print_lang",
                        "grading",
                        "status",
                        "price_type",
                        "price_thb",
                        "market_price_thb",
                        "discount_thb",
                        "discount_pct",
                        "updated_at",
                    ],
                    [
                        (
                            1,
                            "demo_list_1001_a",
                            "demo_post_1001",
                            "https://facebook.com/post/1",
                            "Somchai TCG",
                            1,
                            "ja:SV2a-201",
                            None,
                            "SV2a",
                            "201",
                            "Charizard ex",
                            "リザードンex",
                            "ลิซาร์ดอนex",
                            None,
                            "JP",
                            "RAW",
                            "available",
                            "asking",
                            Decimal("5200.00"),
                            Decimal("5850.00"),
                            Decimal("650.00"),
                            Decimal("11.11"),
                            now,
                        )
                    ],
                )
            if "FROM card_sets cs" in sql:
                return (
                    [
                        "set_id",
                        "lang",
                        "set_code",
                        "set_name",
                        "set_name_en",
                        "set_abbreviation",
                        "total_cards",
                        "release_date",
                        "source",
                        "card_count",
                    ],
                    [
                        (
                            1,
                            "JP",
                            "SV2a",
                            "ポケモンカード151",
                            "Pokemon Card 151",
                            "SV2a",
                            165,
                            date(2023, 6, 16),
                            "tcgdex",
                            165,
                        )
                    ],
                )
            return (
                [
                    "listing_id",
                    "listing_key",
                    "post_id",
                    "post_url",
                    "seller_name",
                    "seller_user_id",
                    "card_id",
                    "card_name_en",
                    "card_name_th",
                    "set_code",
                    "card_number",
                    "image_url",
                    "raw_name_text",
                    "product_type",
                    "print_lang",
                    "grading",
                    "price_thb",
                    "price_type",
                    "status",
                    "buyer_or_bidder_name",
                    "n_bids",
                    "updated_at",
                ],
                [
                    (
                        1,
                        "demo_list_1001_a",
                        "demo_post_1001",
                        "https://facebook.com/post/1",
                        "Somchai TCG",
                        1,
                        "ja:SV2a-201",
                        "Charizard ex",
                        "ลิซาร์ดอนex",
                        "SV2a",
                        "201",
                        None,
                        "ลิซาร์ดอน ex",
                        "single_or_unknown",
                        "JP",
                        "RAW",
                        Decimal("5200.00"),
                        "asking",
                        "available",
                        None,
                        0,
                        now,
                    )
                ],
            )

        self._override_db(handler)
        client = TestClient(app)

        deals_res = client.get("/api/deals", params={"min_discount": 10})
        self.assertEqual(deals_res.status_code, 200)
        self.assertEqual(deals_res.json()["items"][0]["discount_pct"], 11.11)

        sets_res = client.get("/api/sets", params={"lang": "JP"})
        self.assertEqual(sets_res.status_code, 200)
        self.assertEqual(sets_res.json()["items"][0]["set_code"], "SV2a")

        listings_res = client.get("/api/listings", params={"status": "available"})
        self.assertEqual(listings_res.status_code, 200)
        self.assertEqual(listings_res.json()["items"][0]["listing_key"], "demo_list_1001_a")

    def test_cards_search_and_detail_404(self) -> None:
        now = datetime(2026, 12, 23, 14, 0, tzinfo=timezone.utc)

        def handler(sql: str, params: tuple[Any, ...], _c: FakeConnection) -> Any:
            if "SELECT COUNT(*)" in sql:
                return (["total"], [(1,)])
            if "WHERE c.card_id = %s" in sql and params == ("missing:card",):
                return (["card_id"], [])
            if "WHERE c.card_id = %s" in sql and params == ("th:sv2a-201",):
                return (
                    [
                        "card_id",
                        "set_id",
                        "lang",
                        "set_code",
                        "set_name",
                        "set_name_en",
                        "set_abbreviation",
                        "release_date",
                        "card_number",
                        "card_number_int",
                        "name_en",
                        "name_ja",
                        "name_th",
                        "rarity",
                        "image_url",
                        "canonical_card_id",
                    ],
                    [
                        (
                            "th:sv2a-201",
                            8,
                            "TH",
                            "sv2a",
                            "โปเกมอนการ์ด 151 (ไทย)",
                            "Pokemon Card 151 (TH)",
                            "SV2a-TH",
                            date(2023, 8, 18),
                            "201/165",
                            201,
                            "Charizard ex",
                            "リザードンex",
                            "ลิซาร์ดอน ex",
                            "Special Illustration Rare",
                            None,
                            "ja:SV2a-201",
                        )
                    ],
                )
            if "WHERE c.card_id = %s" in sql:
                return (
                    [
                        "card_id",
                        "lang",
                        "set_code",
                        "set_name_en",
                        "card_number",
                        "name_en",
                        "name_ja",
                        "name_th",
                        "rarity",
                        "image_url",
                    ],
                    [
                        (
                            "ja:SV2a-201",
                            "JP",
                            "SV2a",
                            "Pokemon Card 151",
                            "201",
                            "Charizard ex",
                            "リザードンex",
                            "ลิซาร์ดอนex",
                            "Special Illustration Rare",
                            None,
                        )
                    ],
                )
            if "FROM card_species csp" in sql and "EXISTS" not in sql:
                return (
                    ["species_code", "dex_number", "entity_kind", "name_en", "name_ja", "name_romaji"],
                    [("p0006", 6, "pokemon", "Charizard", "リザードン", "Lizardon")],
                )
            if "FROM species_aliases" in sql:
                return (
                    ["species_code", "lang", "alias_name", "is_official"],
                    [("p0006", "TH", "ด้อน", False)],
                )
            if "FROM v_latest_market_prices" in sql:
                return (
                    [
                        "price_id",
                        "card_id",
                        "source_id",
                        "source_code",
                        "source_name",
                        "base_url",
                        "grading",
                        "condition",
                        "price_original",
                        "currency",
                        "price_thb",
                        "recorded_at",
                    ],
                    [
                        (
                            1,
                            "ja:SV2a-201",
                            1,
                            "japan_avg",
                            "Japan Market Average",
                            "https://pokeca-chart.com",
                            "RAW",
                            "NM",
                            Decimal("25000.00"),
                            "JPY",
                            Decimal("5750.00"),
                            now,
                        )
                    ],
                )
            if "FROM card_listings cl" in sql:
                return (
                    [
                        "listing_id",
                        "listing_key",
                        "post_id",
                        "post_url",
                        "seller_name",
                        "seller_user_id",
                        "card_id",
                        "raw_name_text",
                        "product_type",
                        "print_lang",
                        "grading",
                        "price_thb",
                        "price_type",
                        "status",
                        "buyer_or_bidder_name",
                        "n_bids",
                        "evidence_text",
                        "is_active",
                        "updated_at",
                    ],
                    [],
                )
            return (
                [
                    "card_id",
                    "lang",
                    "set_code",
                    "set_name",
                    "set_name_en",
                    "card_number",
                    "card_number_int",
                    "name_en",
                    "name_ja",
                    "name_th",
                    "rarity",
                    "image_url",
                    "canonical_card_id",
                ],
                [
                    (
                        "th:sv2a-201",
                        "TH",
                        "sv2a",
                        "โปเกมอนการ์ด 151 (ไทย)",
                        "Pokemon Card 151 (TH)",
                        "201/165",
                        201,
                        "Charizard ex",
                        "リザードンex",
                        "ลิซาร์ดอน ex",
                        "Special Illustration Rare",
                        None,
                        "ja:SV2a-201",
                    )
                ],
            )

        conn = self._override_db(handler)
        client = TestClient(app)

        cards_res = client.get("/api/cards", params={"q": "3 เกลอ"})
        self.assertEqual(cards_res.status_code, 200)
        self.assertEqual(cards_res.json()["items"][0]["card_id"], "th:sv2a-201")
        self.assertIn("%3 เกลอ%", conn.executed[1][1])

        detail_res = client.get("/api/cards/th:sv2a-201")
        self.assertEqual(detail_res.status_code, 200)
        detail = detail_res.json()
        self.assertEqual(detail["canonical_card"]["card_id"], "ja:SV2a-201")
        self.assertEqual(detail["species"][0]["aliases"][0]["alias_name"], "ด้อน")
        self.assertEqual(detail["market_prices"][0]["price_thb"], 5750.0)

        missing_res = client.get("/api/cards/missing:card")
        self.assertEqual(missing_res.status_code, 404)

    def test_users_and_escrow_zero_pii(self) -> None:
        now = datetime(2026, 12, 23, 14, 0, tzinfo=timezone.utc)

        def handler(sql: str, _params: tuple[Any, ...], _c: FakeConnection) -> Any:
            if "FROM marketplace_users" in sql:
                return (
                    ["user_id", "display_name", "fb_profile_name", "role", "trust_score", "is_verified"],
                    [(1, "Somchai TCG (Demo)", "Somchai TCG", "verified_seller", Decimal("4.95"), True)],
                )
            return (
                [
                    "order_id",
                    "listing_id",
                    "listing_key",
                    "card_id",
                    "card_name_en",
                    "card_name_th",
                    "raw_name_text",
                    "buyer_user_id",
                    "buyer_display_name",
                    "seller_user_id",
                    "seller_display_name",
                    "agreed_price_thb",
                    "escrow_fee_thb",
                    "order_status",
                    "payment_gateway",
                    "payment_token",
                    "tracking_number",
                    "buyer_rating",
                    "created_at",
                    "updated_at",
                ],
                [
                    (
                        1,
                        4,
                        "demo_list_1003_a",
                        "ja:SV8a-217",
                        "Umbreon ex",
                        "แบล็กกีex",
                        "แบล็กกี ex",
                        3,
                        "Anan Collector (Demo)",
                        1,
                        "Somchai TCG (Demo)",
                        Decimal("8300.00"),
                        Decimal("166.00"),
                        "paid_in_escrow",
                        "omise_demo",
                        "tok_demo_omise_0002",
                        None,
                        None,
                        now,
                        now,
                    )
                ],
            )

        conn = self._override_db(handler)
        client = TestClient(app)

        users_res = client.get("/api/users")
        self.assertEqual(users_res.status_code, 200)
        user_item = users_res.json()["items"][0]
        self.assertNotIn("email", user_item)
        self.assertNotIn("phone", user_item)
        self.assertNotIn("email", conn.executed[0][0].lower())
        self.assertNotIn("phone", conn.executed[0][0].lower())

        escrow_res = client.get("/api/escrow")
        self.assertEqual(escrow_res.status_code, 200)
        escrow_item = escrow_res.json()["items"][0]
        self.assertNotIn("email", escrow_item)
        self.assertNotIn("phone", escrow_item)

    def test_post_escrow_201_409_400_and_23505(self) -> None:
        now = datetime(2026, 12, 24, 10, 0, tzinfo=timezone.utc)

        # 1) 201 Created
        def handler_ok(sql: str, params: tuple[Any, ...], _c: FakeConnection) -> Any:
            if "FOR UPDATE" in sql:
                return (["listing_id", "status", "price_thb", "seller_user_id"], [(1, "available", Decimal("5200.00"), 1)])
            if "INSERT INTO escrow_orders" in sql:
                return (
                    [
                        "order_id",
                        "listing_id",
                        "buyer_user_id",
                        "seller_user_id",
                        "agreed_price_thb",
                        "escrow_fee_thb",
                        "order_status",
                        "payment_gateway",
                        "payment_token",
                        "created_at",
                        "updated_at",
                    ],
                    [(10, 1, 3, 1, params[3], params[4], "pending_payment", params[5], params[6], now, now)],
                )
            return ([], [])

        conn = self._override_db(handler_ok)
        client = TestClient(app)
        res = client.post(
            "/api/escrow",
            json={"listing_id": 1, "buyer_user_id": 3, "payment_gateway": "promptpay_demo"},
        )
        self.assertEqual(res.status_code, 201)
        data = res.json()
        self.assertEqual(data["agreed_price_thb"], 5200.0)
        self.assertEqual(data["escrow_fee_thb"], 104.0)
        self.assertTrue(data["payment_token"].startswith("tok_demo_"))
        self.assertTrue(conn.committed)

        # 2) 409 already sold
        self._override_db(
            lambda _s, _p, _c: (["listing_id", "status", "price_thb", "seller_user_id"], [(3, "sold", Decimal("6900.00"), 2)])
        )
        res_sold = client.post("/api/escrow", json={"listing_id": 3, "buyer_user_id": 3})
        self.assertEqual(res_sold.status_code, 409)

        # 3) 400 self-buy
        self._override_db(
            lambda _s, _p, _c: (["listing_id", "status", "price_thb", "seller_user_id"], [(1, "available", Decimal("5200.00"), 1)])
        )
        res_self = client.post("/api/escrow", json={"listing_id": 1, "buyer_user_id": 1})
        self.assertEqual(res_self.status_code, 400)

        # 4) 409 unique violation SQLSTATE 23505
        def handler_23505(sql: str, _params: tuple[Any, ...], _c: FakeConnection) -> Any:
            if "FOR UPDATE" in sql:
                return (["listing_id", "status", "price_thb", "seller_user_id"], [(1, "reserved", Decimal("5200.00"), 1)])
            if "INSERT INTO escrow_orders" in sql:
                raise FakeUniqueViolation()
            return ([], [])

        conn_dup = self._override_db(handler_23505)
        res_dup = client.post("/api/escrow", json={"listing_id": 1, "buyer_user_id": 3})
        self.assertEqual(res_dup.status_code, 409)
        self.assertTrue(conn_dup.rolled_back)
        self.assertFalse(conn_dup.committed)

    def test_post_ingest_listings(self) -> None:
        def handler(sql: str, _params: tuple[Any, ...], _c: FakeConnection) -> Any:
            if "INSERT INTO card_listings" in sql:
                return (["listing_id"], [(99,)])
            return ([], [])

        conn = self._override_db(handler)
        payload = {
            "groups": [
                {
                    "group_id": "299453794859662",
                    "group_name": "Pokemon Card TCG Thailand",
                    "group_url": "https://www.facebook.com/groups/299453794859662",
                    "is_active": True,
                }
            ],
            "posts": [
                {
                    "post_id": "post_999",
                    "group_id": "299453794859662",
                    "post_url": "https://www.facebook.com/groups/299453794859662/posts/post_999/",
                    "post_author": "Somchai TCG",
                    "post_type": "sale",
                    "n_comments": 0,
                }
            ],
            "listings": [
                {
                    "listing_key": "post_999_item_1",
                    "post_id": "post_999",
                    "card_id": "ja:SV2a-201",
                    "raw_name_text": "Charizard ex 151",
                    "print_lang": "JP",
                    "grading": "RAW",
                    "price_thb": 5100.0,
                    "price_type": "asking",
                    "status": "available",
                }
            ],
        }
        res = TestClient(app).post("/api/ingest/listings", json=payload)
        self.assertEqual(res.status_code, 200)
        self.assertEqual(
            res.json(),
            {
                "groups_upserted": 1,
                "posts_upserted": 1,
                "listings_upserted": 1,
                "listing_ids": [99],
            },
        )
        self.assertTrue(conn.committed)


if __name__ == "__main__":
    unittest.main()
