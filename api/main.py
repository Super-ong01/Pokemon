"""FastAPI application and endpoints for PokeMarket TH."""
from __future__ import annotations

import secrets
from typing import Any, Literal

from fastapi import Depends, FastAPI, HTTPException, Query, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from api.config import CORS_ORIGINS
from api.db import DatabaseUnavailableError, fetch_all_dicts, fetch_one_dict, get_db
from api.schemas import (
    CardDetailResponse,
    CardsListResponse,
    CompareListResponse,
    DealsListResponse,
    EscrowCreateRequest,
    EscrowCreateResponse,
    EscrowListResponse,
    HealthResponse,
    IngestBatchRequest,
    IngestBatchResponse,
    ListingsListResponse,
    SetsListResponse,
    StatsResponse,
    UsersListResponse,
)

app = FastAPI(
    title="PokeMarket TH API",
    version="1.0.0",
    description="Pokemon Card Marketplace & Price Comparison Platform API",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(DatabaseUnavailableError)
def handle_db_unavailable(_request: Request, exc: DatabaseUnavailableError) -> JSONResponse:
    """Return HTTP 503 whenever the PostgreSQL connection cannot be established."""
    return JSONResponse(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        content={"status": "error", "database": "error", "detail": str(exc)},
    )


_COMPARE_SORT_CLAUSES: dict[str, str] = {
    "diff_asc": "v.diff_vs_market_pct ASC NULLS LAST, v.active_count DESC, v.min_price_thb ASC",
    "price_asc": "v.min_price_thb ASC NULLS LAST, v.diff_vs_market_pct ASC NULLS LAST",
    "active_desc": "v.active_count DESC, v.diff_vs_market_pct ASC NULLS LAST",
}


def _where_clause(conditions: list[str]) -> str:
    return f" WHERE {' AND '.join(conditions)}" if conditions else ""


def _like_term(q: str) -> str:
    return f"%{q.strip()}%"


def _is_unique_violation(exc: Exception) -> bool:
    sqlstate = getattr(exc, "sqlstate", None)
    if sqlstate == "23505":
        return True
    name = exc.__class__.__name__
    msg = str(exc).lower()
    return name == "UniqueViolation" or "23505" in msg or "uq_escrow_active_listing" in msg


def _is_foreign_key_violation(exc: Exception) -> bool:
    sqlstate = getattr(exc, "sqlstate", None)
    return sqlstate == "23503" or exc.__class__.__name__ == "ForeignKeyViolation"


@app.get("/api/health", response_model=HealthResponse)
def health(conn: Any = Depends(get_db)) -> HealthResponse | JSONResponse:
    """Verify database connectivity via SELECT 1."""
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT 1")
            cur.fetchone()
    except Exception as exc:
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={"status": "error", "database": "error", "detail": str(exc)},
        )
    return HealthResponse(status="ok", database="ok")


@app.get("/api/stats", response_model=StatsResponse)
def get_stats(conn: Any = Depends(get_db)) -> StatsResponse:
    """Return marketplace, catalog, market price, deal, and escrow summary counts."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT
                (SELECT COUNT(*) FROM card_sets) AS total_sets,
                (SELECT COUNT(*) FROM cards) AS total_cards,
                (SELECT COUNT(*) FROM pokemon_species) AS total_species,
                (SELECT COUNT(*) FROM card_listings
                 WHERE is_active AND status IN ('available', 'auction_open')) AS active_listings,
                (SELECT COUNT(*) FROM market_prices) AS total_market_prices,
                (SELECT COUNT(*) FROM v_active_deals_below_market) AS deals_below_market,
                (SELECT COUNT(*) FROM escrow_orders
                 WHERE order_status NOT IN ('completed', 'cancelled', 'refunded')) AS active_escrow_orders
            """
        )
        counts = fetch_one_dict(cur) or {}

        cur.execute(
            """
            SELECT cs.lang, COUNT(*) AS card_count
            FROM cards c
            JOIN card_sets cs ON cs.set_id = c.set_id
            GROUP BY cs.lang
            """
        )
        lang_rows = fetch_all_dicts(cur)

    cards_by_lang: dict[str, int] = {"EN": 0, "JP": 0, "TH": 0}
    for row in lang_rows:
        lang = row.get("lang")
        if lang in cards_by_lang:
            cards_by_lang[lang] = int(row.get("card_count") or 0)

    return StatsResponse(
        total_sets=int(counts.get("total_sets") or 0),
        total_cards=int(counts.get("total_cards") or 0),
        cards_by_lang=cards_by_lang,
        total_species=int(counts.get("total_species") or 0),
        active_listings=int(counts.get("active_listings") or 0),
        total_market_prices=int(counts.get("total_market_prices") or 0),
        deals_below_market=int(counts.get("deals_below_market") or 0),
        active_escrow_orders=int(counts.get("active_escrow_orders") or 0),
    )


@app.get("/api/compare", response_model=CompareListResponse)
def compare_prices(
    q: str | None = Query(default=None),
    lang: str | None = Query(default=None),
    grading: str | None = Query(default=None),
    sort: Literal["diff_asc", "price_asc", "active_desc"] = Query(default="diff_asc"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    conn: Any = Depends(get_db),
) -> CompareListResponse:
    """Compare active FB marketplace prices against reference market prices."""
    conditions: list[str] = []
    params: list[Any] = []

    if q and q.strip():
        pattern = _like_term(q)
        conditions.append(
            "("
            "LOWER(v.card_id) LIKE LOWER(%s) "
            "OR LOWER(COALESCE(v.name_en, '')) LIKE LOWER(%s) "
            "OR LOWER(COALESCE(v.name_ja, '')) LIKE LOWER(%s) "
            "OR LOWER(COALESCE(v.name_th, '')) LIKE LOWER(%s) "
            "OR LOWER(v.set_code) LIKE LOWER(%s) "
            "OR EXISTS ("
            "SELECT 1 FROM card_species cs "
            "JOIN species_aliases sa ON sa.species_code = cs.species_code "
            "WHERE cs.card_id = v.card_id AND LOWER(sa.alias_name) LIKE LOWER(%s)"
            ")"
            ")"
        )
        params.extend([pattern, pattern, pattern, pattern, pattern, pattern])

    if lang and lang.strip():
        conditions.append("UPPER(v.print_lang) = UPPER(%s)")
        params.append(lang.strip())

    if grading and grading.strip():
        conditions.append("UPPER(v.grading) = UPPER(%s)")
        params.append(grading.strip())

    where_sql = _where_clause(conditions)
    order_sql = _COMPARE_SORT_CLAUSES[sort]

    with conn.cursor() as cur:
        cur.execute(
            f"SELECT COUNT(*) AS total FROM v_card_price_comparison v{where_sql}",
            tuple(params),
        )
        total_row = fetch_one_dict(cur) or {}
        total = int(total_row.get("total") or 0)

        cur.execute(
            f"""
            SELECT
                v.card_id,
                v.canonical_card_id,
                v.set_code,
                v.set_name_en,
                v.card_number,
                v.name_en,
                v.name_ja,
                v.name_th,
                COALESCE(c.image_url, cc.image_url) AS image_url,
                v.print_lang,
                v.grading,
                v.active_count,
                v.min_price_thb,
                v.avg_price_thb,
                v.max_price_thb,
                v.market_price_thb,
                v.diff_vs_market_pct
            FROM v_card_price_comparison v
            LEFT JOIN cards c ON c.card_id = v.card_id
            LEFT JOIN cards cc ON cc.card_id = v.canonical_card_id
            {where_sql}
            ORDER BY {order_sql}
            LIMIT %s OFFSET %s
            """,
            tuple(params + [limit, offset]),
        )
        items = fetch_all_dicts(cur)

    return CompareListResponse(items=items, total=total, limit=limit, offset=offset)


@app.get("/api/deals", response_model=DealsListResponse)
def get_deals(
    lang: str | None = Query(default=None),
    grading: str | None = Query(default=None),
    min_discount: float | None = Query(default=None, ge=0, le=100),
    limit: int = Query(default=20, ge=1, le=100),
    conn: Any = Depends(get_db),
) -> DealsListResponse:
    """Return active listings priced strictly below reference market price."""
    conditions: list[str] = []
    params: list[Any] = []

    if lang and lang.strip():
        conditions.append("UPPER(d.print_lang) = UPPER(%s)")
        params.append(lang.strip())

    if grading and grading.strip():
        conditions.append("UPPER(d.grading) = UPPER(%s)")
        params.append(grading.strip())

    if min_discount is not None:
        conditions.append("d.discount_pct >= %s")
        params.append(min_discount)

    where_sql = _where_clause(conditions)

    with conn.cursor() as cur:
        cur.execute(
            f"SELECT COUNT(*) AS total FROM v_active_deals_below_market d{where_sql}",
            tuple(params),
        )
        total_row = fetch_one_dict(cur) or {}
        total = int(total_row.get("total") or 0)

        cur.execute(
            f"""
            SELECT
                d.listing_id,
                d.listing_key,
                d.post_id,
                d.post_url,
                d.seller_name,
                cl.seller_user_id,
                d.card_id,
                d.canonical_card_id,
                d.set_code,
                d.card_number,
                d.name_en,
                d.name_ja,
                d.name_th,
                COALESCE(c.image_url, cc.image_url) AS image_url,
                d.print_lang,
                d.grading,
                d.status,
                d.price_type,
                d.price_thb,
                d.market_price_thb,
                d.discount_thb,
                d.discount_pct,
                d.updated_at
            FROM v_active_deals_below_market d
            JOIN card_listings cl ON cl.listing_id = d.listing_id
            LEFT JOIN cards c ON c.card_id = d.card_id
            LEFT JOIN cards cc ON cc.card_id = d.canonical_card_id
            {where_sql}
            ORDER BY d.discount_pct DESC, d.price_thb ASC
            LIMIT %s
            """,
            tuple(params + [limit]),
        )
        items = fetch_all_dicts(cur)

    return DealsListResponse(items=items, total=total)


@app.get("/api/cards", response_model=CardsListResponse)
def list_cards(
    q: str | None = Query(default=None),
    lang: str | None = Query(default=None),
    set_code: str | None = Query(default=None),
    rarity: str | None = Query(default=None),
    limit: int = Query(default=24, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    conn: Any = Depends(get_db),
) -> CardsListResponse:
    """Search and paginate the card catalog, including Thai species aliases."""
    conditions: list[str] = []
    params: list[Any] = []

    if q and q.strip():
        pattern = _like_term(q)
        conditions.append(
            "("
            "LOWER(c.card_id) LIKE LOWER(%s) "
            "OR LOWER(c.card_number) LIKE LOWER(%s) "
            "OR LOWER(cs.set_code) LIKE LOWER(%s) "
            "OR LOWER(COALESCE(c.name_en, '')) LIKE LOWER(%s) "
            "OR LOWER(COALESCE(c.name_ja, '')) LIKE LOWER(%s) "
            "OR LOWER(COALESCE(c.name_th, '')) LIKE LOWER(%s) "
            "OR EXISTS ("
            "SELECT 1 FROM card_species csp "
            "JOIN species_aliases sa ON sa.species_code = csp.species_code "
            "WHERE csp.card_id = c.card_id AND LOWER(sa.alias_name) LIKE LOWER(%s)"
            ")"
            ")"
        )
        params.extend([pattern, pattern, pattern, pattern, pattern, pattern, pattern])

    if lang and lang.strip():
        conditions.append("UPPER(cs.lang) = UPPER(%s)")
        params.append(lang.strip())

    if set_code and set_code.strip():
        conditions.append("LOWER(cs.set_code) = LOWER(%s)")
        params.append(set_code.strip())

    if rarity and rarity.strip():
        conditions.append("LOWER(COALESCE(c.rarity, '')) = LOWER(%s)")
        params.append(rarity.strip())

    where_sql = _where_clause(conditions)

    with conn.cursor() as cur:
        cur.execute(
            f"""
            SELECT COUNT(*) AS total
            FROM cards c
            JOIN card_sets cs ON cs.set_id = c.set_id
            {where_sql}
            """,
            tuple(params),
        )
        total_row = fetch_one_dict(cur) or {}
        total = int(total_row.get("total") or 0)

        cur.execute(
            f"""
            SELECT
                c.card_id,
                cs.lang,
                cs.set_code,
                cs.set_name,
                cs.set_name_en,
                c.card_number,
                c.card_number_int,
                c.name_en,
                c.name_ja,
                c.name_th,
                c.rarity,
                COALESCE(c.image_url, cc.image_url) AS image_url,
                c.canonical_card_id
            FROM cards c
            JOIN card_sets cs ON cs.set_id = c.set_id
            LEFT JOIN cards cc ON cc.card_id = c.canonical_card_id
            {where_sql}
            ORDER BY (COALESCE(c.image_url, cc.image_url) IS NULL) ASC, cs.release_date DESC NULLS LAST, cs.set_code ASC, c.card_number_int ASC NULLS LAST, c.card_id ASC
            LIMIT %s OFFSET %s
            """,
            tuple(params + [limit, offset]),
        )
        items = fetch_all_dicts(cur)

    return CardsListResponse(items=items, total=total, limit=limit, offset=offset)


@app.get("/api/cards/{card_id}", response_model=CardDetailResponse)
def get_card_detail(card_id: str, conn: Any = Depends(get_db)) -> CardDetailResponse:
    """Return full card details, species + aliases, canonical print, market prices, and listings."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT
                c.card_id,
                c.set_id,
                cs.lang,
                cs.set_code,
                cs.set_name,
                cs.set_name_en,
                cs.set_abbreviation,
                cs.release_date,
                c.card_number,
                c.card_number_int,
                c.name_en,
                c.name_ja,
                c.name_th,
                c.rarity,
                COALESCE(c.image_url, cc.image_url) AS image_url,
                c.canonical_card_id
            FROM cards c
            JOIN card_sets cs ON cs.set_id = c.set_id
            LEFT JOIN cards cc ON cc.card_id = c.canonical_card_id
            WHERE c.card_id = %s
            """,
            (card_id,),
        )
        card_row = fetch_one_dict(cur)
        if card_row is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Card not found")

        canonical_card: dict[str, Any] | None = None
        canonical_id = card_row.get("canonical_card_id")
        if canonical_id:
            cur.execute(
                """
                SELECT
                    c.card_id,
                    cs.lang,
                    cs.set_code,
                    cs.set_name_en,
                    c.card_number,
                    c.name_en,
                    c.name_ja,
                    c.name_th,
                    c.rarity,
                    c.image_url
                FROM cards c
                JOIN card_sets cs ON cs.set_id = c.set_id
                WHERE c.card_id = %s
                """,
                (canonical_id,),
            )
            canonical_card = fetch_one_dict(cur)

        cur.execute(
            """
            SELECT
                ps.species_code,
                ps.dex_number,
                ps.entity_kind,
                ps.name_en,
                ps.name_ja,
                ps.name_romaji
            FROM card_species csp
            JOIN pokemon_species ps ON ps.species_code = csp.species_code
            WHERE csp.card_id = %s
            ORDER BY ps.dex_number ASC NULLS LAST, ps.species_code ASC
            """,
            (card_id,),
        )
        species_rows = fetch_all_dicts(cur)

        aliases_by_species: dict[str, list[dict[str, Any]]] = {}
        if species_rows:
            species_codes = [row["species_code"] for row in species_rows]
            placeholders = ", ".join(["%s"] * len(species_codes))
            cur.execute(
                f"""
                SELECT species_code, lang, alias_name, is_official
                FROM species_aliases
                WHERE species_code IN ({placeholders})
                ORDER BY is_official DESC, lang ASC, alias_name ASC
                """,
                tuple(species_codes),
            )
            for alias_row in fetch_all_dicts(cur):
                code = alias_row["species_code"]
                aliases_by_species.setdefault(code, []).append(
                    {
                        "lang": alias_row["lang"],
                        "alias_name": alias_row["alias_name"],
                        "is_official": alias_row["is_official"],
                    }
                )

        species_list = [
            {
                **sp,
                "aliases": aliases_by_species.get(sp["species_code"], []),
            }
            for sp in species_rows
        ]

        price_card_ids = [card_id] + ([canonical_id] if canonical_id else [])
        price_placeholders = ", ".join(["%s"] * len(price_card_ids))
        cur.execute(
            f"""
            SELECT
                v.price_id,
                v.card_id,
                v.source_id,
                v.source_code,
                v.source_name,
                mps.base_url,
                v.grading,
                v.condition,
                v.price_original,
                v.currency,
                v.price_thb,
                v.recorded_at
            FROM v_latest_market_prices v
            JOIN market_price_sources mps ON mps.source_id = v.source_id
            WHERE v.card_id IN ({price_placeholders})
            ORDER BY (v.card_id = %s) DESC, v.grading ASC, v.price_thb ASC
            """,
            tuple(price_card_ids + [card_id]),
        )
        market_prices = fetch_all_dicts(cur)

        cur.execute(
            """
            SELECT
                cl.listing_id,
                cl.listing_key,
                cl.post_id,
                fp.post_url,
                fp.post_author AS seller_name,
                cl.seller_user_id,
                cl.card_id,
                cl.raw_name_text,
                cl.product_type,
                cl.print_lang,
                cl.grading,
                cl.price_thb,
                cl.price_type,
                cl.status,
                cl.buyer_or_bidder_name,
                cl.n_bids,
                cl.evidence_text,
                cl.is_active,
                cl.updated_at
            FROM card_listings cl
            JOIN fb_posts fp ON fp.post_id = cl.post_id
            WHERE cl.card_id = %s
            ORDER BY cl.is_active DESC, cl.price_thb ASC NULLS LAST, cl.updated_at DESC
            """,
            (card_id,),
        )
        listings = fetch_all_dicts(cur)

    return CardDetailResponse(
        **card_row,
        canonical_card=canonical_card,
        species=species_list,
        market_prices=market_prices,
        listings=listings,
    )


@app.get("/api/sets", response_model=SetsListResponse)
def list_sets(
    lang: str | None = Query(default=None),
    q: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    conn: Any = Depends(get_db),
) -> SetsListResponse:
    """List card sets with card counts, optionally filtered by language and query."""
    conditions: list[str] = []
    params: list[Any] = []

    if lang and lang.strip():
        conditions.append("UPPER(cs.lang) = UPPER(%s)")
        params.append(lang.strip())

    if q and q.strip():
        pattern = _like_term(q)
        conditions.append(
            "("
            "LOWER(cs.set_code) LIKE LOWER(%s) "
            "OR LOWER(cs.set_name) LIKE LOWER(%s) "
            "OR LOWER(COALESCE(cs.set_name_en, '')) LIKE LOWER(%s) "
            "OR LOWER(COALESCE(cs.set_abbreviation, '')) LIKE LOWER(%s)"
            ")"
        )
        params.extend([pattern, pattern, pattern, pattern])

    where_sql = _where_clause(conditions)

    with conn.cursor() as cur:
        cur.execute(
            f"""
            SELECT COUNT(*) AS total
            FROM card_sets cs
            {where_sql}
            """,
            tuple(params),
        )
        total_row = fetch_one_dict(cur) or {}
        total = int(total_row.get("total") or 0)

        cur.execute(
            f"""
            SELECT
                cs.set_id,
                cs.lang,
                cs.set_code,
                cs.set_name,
                cs.set_name_en,
                cs.set_abbreviation,
                cs.total_cards,
                cs.release_date,
                cs.source,
                COUNT(c.card_id) AS card_count
            FROM card_sets cs
            LEFT JOIN cards c ON c.set_id = cs.set_id
            {where_sql}
            GROUP BY cs.set_id
            ORDER BY cs.release_date DESC NULLS LAST, cs.lang ASC, cs.set_code ASC
            LIMIT %s
            """,
            tuple(params + [limit]),
        )
        items = fetch_all_dicts(cur)

    return SetsListResponse(items=items, total=total)


@app.get("/api/listings", response_model=ListingsListResponse)
def list_listings(
    status_filter: str | None = Query(default=None, alias="status"),
    lang: str | None = Query(default=None),
    grading: str | None = Query(default=None),
    q: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    conn: Any = Depends(get_db),
) -> ListingsListResponse:
    """List Facebook card listings and auctions joined with post and card metadata."""
    conditions: list[str] = []
    params: list[Any] = []

    if status_filter and status_filter.strip():
        conditions.append("cl.status = %s")
        params.append(status_filter.strip())

    if lang and lang.strip():
        conditions.append("UPPER(COALESCE(cl.print_lang, '')) = UPPER(%s)")
        params.append(lang.strip())

    if grading and grading.strip():
        conditions.append("UPPER(cl.grading) = UPPER(%s)")
        params.append(grading.strip())

    if q and q.strip():
        pattern = _like_term(q)
        conditions.append(
            "("
            "LOWER(COALESCE(cl.raw_name_text, '')) LIKE LOWER(%s) "
            "OR LOWER(COALESCE(fp.post_author, '')) LIKE LOWER(%s) "
            "OR LOWER(COALESCE(cl.card_id, '')) LIKE LOWER(%s) "
            "OR LOWER(COALESCE(c.name_en, '')) LIKE LOWER(%s) "
            "OR LOWER(COALESCE(c.name_ja, '')) LIKE LOWER(%s) "
            "OR LOWER(COALESCE(c.name_th, '')) LIKE LOWER(%s) "
            "OR LOWER(COALESCE(cs.set_code, '')) LIKE LOWER(%s) "
            "OR EXISTS ("
            "SELECT 1 FROM card_species csp "
            "JOIN species_aliases sa ON sa.species_code = csp.species_code "
            "WHERE csp.card_id = cl.card_id AND LOWER(sa.alias_name) LIKE LOWER(%s)"
            ")"
            ")"
        )
        params.extend([pattern] * 8)

    where_sql = _where_clause(conditions)

    with conn.cursor() as cur:
        cur.execute(
            f"""
            SELECT COUNT(*) AS total
            FROM card_listings cl
            JOIN fb_posts fp ON fp.post_id = cl.post_id
            LEFT JOIN cards c ON c.card_id = cl.card_id
            LEFT JOIN card_sets cs ON cs.set_id = c.set_id
            {where_sql}
            """,
            tuple(params),
        )
        total_row = fetch_one_dict(cur) or {}
        total = int(total_row.get("total") or 0)

        cur.execute(
            f"""
            SELECT
                cl.listing_id,
                cl.listing_key,
                cl.post_id,
                fp.post_url,
                fp.post_author AS seller_name,
                cl.seller_user_id,
                cl.card_id,
                c.name_en AS card_name_en,
                c.name_th AS card_name_th,
                cs.set_code,
                c.card_number,
                COALESCE(c.image_url, cc.image_url) AS image_url,
                cl.raw_name_text,
                cl.product_type,
                cl.print_lang,
                cl.grading,
                cl.price_thb,
                cl.price_type,
                cl.status,
                cl.buyer_or_bidder_name,
                cl.n_bids,
                cl.updated_at
            FROM card_listings cl
            JOIN fb_posts fp ON fp.post_id = cl.post_id
            LEFT JOIN cards c ON c.card_id = cl.card_id
            LEFT JOIN cards cc ON cc.card_id = c.canonical_card_id
            LEFT JOIN card_sets cs ON cs.set_id = c.set_id
            {where_sql}
            ORDER BY cl.updated_at DESC, cl.listing_id DESC
            LIMIT %s OFFSET %s
            """,
            tuple(params + [limit, offset]),
        )
        items = fetch_all_dicts(cur)

    return ListingsListResponse(items=items, total=total, limit=limit, offset=offset)


@app.get("/api/users", response_model=UsersListResponse)
def list_users(conn: Any = Depends(get_db)) -> UsersListResponse:
    """Return public user trust directory (never selects or exposes email/phone PII)."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT
                user_id,
                display_name,
                fb_profile_name,
                role,
                trust_score,
                is_verified
            FROM marketplace_users
            ORDER BY is_verified DESC, trust_score DESC, user_id ASC
            """
        )
        items = fetch_all_dicts(cur)

    return UsersListResponse(items=items, total=len(items))


@app.get("/api/escrow", response_model=EscrowListResponse)
def list_escrow_orders(conn: Any = Depends(get_db)) -> EscrowListResponse:
    """Return escrow orders joined with listing, card, and public user display names (no PII)."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT
                eo.order_id,
                eo.listing_id,
                cl.listing_key,
                cl.card_id,
                c.name_en AS card_name_en,
                c.name_th AS card_name_th,
                cl.raw_name_text,
                eo.buyer_user_id,
                buyer.display_name AS buyer_display_name,
                eo.seller_user_id,
                seller.display_name AS seller_display_name,
                eo.agreed_price_thb,
                eo.escrow_fee_thb,
                eo.order_status,
                eo.payment_gateway,
                eo.payment_token,
                eo.tracking_number,
                eo.buyer_rating,
                eo.created_at,
                eo.updated_at
            FROM escrow_orders eo
            JOIN card_listings cl ON cl.listing_id = eo.listing_id
            LEFT JOIN cards c ON c.card_id = cl.card_id
            JOIN marketplace_users buyer ON buyer.user_id = eo.buyer_user_id
            JOIN marketplace_users seller ON seller.user_id = eo.seller_user_id
            ORDER BY eo.created_at DESC, eo.order_id DESC
            """
        )
        items = fetch_all_dicts(cur)

    return EscrowListResponse(items=items, total=len(items))


@app.post(
    "/api/escrow",
    response_model=EscrowCreateResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_escrow_order(
    payload: EscrowCreateRequest,
    conn: Any = Depends(get_db),
) -> EscrowCreateResponse:
    """Atomically lock a listing FOR UPDATE and create a tokenized escrow order."""
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT listing_id, status, price_thb, seller_user_id
                FROM card_listings
                WHERE listing_id = %s
                FOR UPDATE
                """,
                (payload.listing_id,),
            )
            listing = fetch_one_dict(cur)
            if listing is None:
                conn.rollback()
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Listing not found",
                )

            if listing["status"] not in ("available", "reserved"):
                conn.rollback()
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Listing is not available for escrow (status: {listing['status']})",
                )

            price_thb = listing.get("price_thb")
            if price_thb is None or float(price_thb) <= 0:
                conn.rollback()
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Listing does not have a valid price for escrow",
                )

            seller_user_id = listing.get("seller_user_id")
            if seller_user_id is None:
                seller_user_id = payload.seller_user_id
            if seller_user_id is None:
                conn.rollback()
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Listing has no assigned seller_user_id",
                )

            if payload.buyer_user_id == int(seller_user_id):
                conn.rollback()
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Buyer and seller cannot be the same user",
                )

            agreed_price_thb = round(float(price_thb), 2)
            escrow_fee_thb = round(agreed_price_thb * 0.02, 2)
            payment_token = f"tok_demo_{secrets.token_hex(8)}"

            cur.execute(
                """
                INSERT INTO escrow_orders (
                    listing_id,
                    buyer_user_id,
                    seller_user_id,
                    agreed_price_thb,
                    escrow_fee_thb,
                    order_status,
                    payment_gateway,
                    payment_token
                )
                VALUES (%s, %s, %s, %s, %s, 'pending_payment', %s, %s)
                RETURNING
                    order_id,
                    listing_id,
                    buyer_user_id,
                    seller_user_id,
                    agreed_price_thb,
                    escrow_fee_thb,
                    order_status,
                    payment_gateway,
                    payment_token,
                    created_at,
                    updated_at
                """,
                (
                    payload.listing_id,
                    payload.buyer_user_id,
                    int(seller_user_id),
                    agreed_price_thb,
                    escrow_fee_thb,
                    payload.payment_gateway,
                    payment_token,
                ),
            )
            order_row = fetch_one_dict(cur)

            cur.execute(
                """
                UPDATE card_listings
                SET status = 'reserved', updated_at = NOW()
                WHERE listing_id = %s
                """,
                (payload.listing_id,),
            )

        conn.commit()
    except HTTPException:
        raise
    except Exception as exc:
        conn.rollback()
        if _is_unique_violation(exc):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="An active escrow order already exists for this listing",
            ) from exc
        if _is_foreign_key_violation(exc):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid buyer_user_id or seller_user_id",
            ) from exc
        raise

    return EscrowCreateResponse(**order_row)


@app.post("/api/ingest/listings", response_model=IngestBatchResponse)
def ingest_listings(
    payload: IngestBatchRequest,
    conn: Any = Depends(get_db),
) -> IngestBatchResponse:
    """Idempotently upsert facebook_groups, fb_posts, and card_listings in one transaction."""
    groups_upserted = 0
    posts_upserted = 0
    listings_upserted = 0
    listing_ids: list[int] = []

    try:
        with conn.cursor() as cur:
            for group in payload.groups:
                cur.execute(
                    """
                    INSERT INTO facebook_groups (group_id, group_name, group_url, is_active)
                    VALUES (%s, %s, %s, %s)
                    ON CONFLICT (group_id) DO UPDATE SET
                        group_name = EXCLUDED.group_name,
                        group_url = EXCLUDED.group_url,
                        is_active = EXCLUDED.is_active
                    """,
                    (
                        group.group_id,
                        group.group_name,
                        group.group_url,
                        group.is_active,
                    ),
                )
                groups_upserted += 1

            for post in payload.posts:
                cur.execute(
                    """
                    INSERT INTO fb_posts (
                        post_id,
                        group_id,
                        post_url,
                        post_author,
                        post_text,
                        post_type,
                        price_location,
                        auction_end_at,
                        first_seen_at,
                        last_scraped_at,
                        n_comments,
                        is_unavailable,
                        is_pilot
                    )
                    VALUES (
                        %s, %s, %s, %s, %s, %s, %s, %s,
                        COALESCE(%s::timestamptz, NOW()),
                        COALESCE(%s::timestamptz, NOW()),
                        %s, %s, %s
                    )
                    ON CONFLICT (post_id) DO UPDATE SET
                        group_id = EXCLUDED.group_id,
                        post_url = EXCLUDED.post_url,
                        post_author = COALESCE(EXCLUDED.post_author, fb_posts.post_author),
                        post_text = COALESCE(EXCLUDED.post_text, fb_posts.post_text),
                        post_type = COALESCE(EXCLUDED.post_type, fb_posts.post_type),
                        price_location = COALESCE(EXCLUDED.price_location, fb_posts.price_location),
                        auction_end_at = COALESCE(EXCLUDED.auction_end_at, fb_posts.auction_end_at),
                        last_scraped_at = COALESCE(EXCLUDED.last_scraped_at, NOW()),
                        n_comments = EXCLUDED.n_comments,
                        is_unavailable = EXCLUDED.is_unavailable,
                        is_pilot = EXCLUDED.is_pilot
                    """,
                    (
                        post.post_id,
                        post.group_id,
                        post.post_url,
                        post.post_author,
                        post.post_text,
                        post.post_type,
                        post.price_location,
                        post.auction_end_at,
                        post.first_seen_at,
                        post.last_scraped_at,
                        post.n_comments,
                        post.is_unavailable,
                        post.is_pilot,
                    ),
                )
                posts_upserted += 1

            for item in payload.listings:
                cur.execute(
                    """
                    INSERT INTO card_listings (
                        listing_key,
                        post_id,
                        card_id,
                        seller_user_id,
                        item_label,
                        raw_name_text,
                        product_type,
                        print_lang,
                        lang_source,
                        grading,
                        card_number_raw,
                        price_thb,
                        price_type,
                        status,
                        buyer_or_bidder_name,
                        n_bids,
                        extract_source,
                        evidence_text,
                        id_method,
                        id_score,
                        id_version,
                        is_active,
                        updated_at
                    )
                    VALUES (
                        %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                        %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NOW()
                    )
                    ON CONFLICT (listing_key) DO UPDATE SET
                        post_id = EXCLUDED.post_id,
                        card_id = COALESCE(EXCLUDED.card_id, card_listings.card_id),
                        seller_user_id = COALESCE(EXCLUDED.seller_user_id, card_listings.seller_user_id),
                        item_label = COALESCE(EXCLUDED.item_label, card_listings.item_label),
                        raw_name_text = COALESCE(EXCLUDED.raw_name_text, card_listings.raw_name_text),
                        product_type = EXCLUDED.product_type,
                        print_lang = COALESCE(EXCLUDED.print_lang, card_listings.print_lang),
                        lang_source = COALESCE(EXCLUDED.lang_source, card_listings.lang_source),
                        grading = EXCLUDED.grading,
                        card_number_raw = COALESCE(EXCLUDED.card_number_raw, card_listings.card_number_raw),
                        price_thb = EXCLUDED.price_thb,
                        price_type = EXCLUDED.price_type,
                        status = EXCLUDED.status,
                        buyer_or_bidder_name = EXCLUDED.buyer_or_bidder_name,
                        n_bids = EXCLUDED.n_bids,
                        extract_source = COALESCE(EXCLUDED.extract_source, card_listings.extract_source),
                        evidence_text = COALESCE(EXCLUDED.evidence_text, card_listings.evidence_text),
                        id_method = COALESCE(EXCLUDED.id_method, card_listings.id_method),
                        id_score = COALESCE(EXCLUDED.id_score, card_listings.id_score),
                        id_version = COALESCE(EXCLUDED.id_version, card_listings.id_version),
                        is_active = EXCLUDED.is_active,
                        updated_at = NOW()
                    RETURNING listing_id
                    """,
                    (
                        item.listing_key,
                        item.post_id,
                        item.card_id,
                        item.seller_user_id,
                        item.item_label,
                        item.raw_name_text,
                        item.product_type,
                        item.print_lang,
                        item.lang_source,
                        item.grading,
                        item.card_number_raw,
                        item.price_thb,
                        item.price_type,
                        item.status,
                        item.buyer_or_bidder_name,
                        item.n_bids,
                        item.extract_source,
                        item.evidence_text,
                        item.id_method,
                        item.id_score,
                        item.id_version,
                        item.is_active,
                    ),
                )
                row = fetch_one_dict(cur)
                if row and row.get("listing_id") is not None:
                    listing_ids.append(int(row["listing_id"]))
                listings_upserted += 1

        conn.commit()
    except HTTPException:
        raise
    except Exception as exc:
        conn.rollback()
        if _is_foreign_key_violation(exc):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Foreign key reference error during ingest: {exc}",
            ) from exc
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Batch ingest failed: {exc}",
        ) from exc

    return IngestBatchResponse(
        groups_upserted=groups_upserted,
        posts_upserted=posts_upserted,
        listings_upserted=listings_upserted,
        listing_ids=listing_ids,
    )
