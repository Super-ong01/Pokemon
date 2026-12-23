# -*- coding: utf-8 -*-
"""
Fetch external market prices (TCGplayer USD, Cardmarket EUR, JP/custom CSV)
with live FX conversion to THB and idempotent daily snapshots in PostgreSQL.

Usage:
  python -X utf8 db/fetch_market_prices.py --dry-run --card-ids en:sv3pt5-199 --offline-fx
  python -X utf8 db/fetch_market_prices.py --dry-run --import-csv prices_jp.csv --offline-fx
  python -X utf8 db/fetch_market_prices.py --mode active-listings --database-url postgresql://...
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
import time
from datetime import date, datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from db.load_catalog import (  # noqa: E402
    CARD_DB_PATH,
    normalize_empty,
    parse_card_number_int,
)

FX_PRIMARY_URL = "https://open.er-api.com/v6/latest/THB"
FX_FALLBACK_URL = "https://api.frankfurter.dev/v2/rates?base=THB&quotes=USD,EUR,JPY"
STATIC_FX_RATES: dict[str, float] = {
    "USD": 34.50,
    "EUR": 37.20,
    "JPY": 0.23,
    "THB": 1.00,
}

TCGDEX_EN_BASE = "https://api.tcgdex.net/v2/en"
USER_AGENT = "PokemonMarketplaceDB/1.0 (+https://api.tcgdex.net)"

MARKET_PRICE_SOURCES: list[dict[str, Any]] = [
    {
        "source_code": "tcgdex_tcgplayer",
        "source_name": "TCGplayer (via TCGdex)",
        "base_url": "https://www.tcgplayer.com",
        "default_currency": "USD",
    },
    {
        "source_code": "tcgdex_cardmarket",
        "source_name": "Cardmarket (via TCGdex)",
        "base_url": "https://www.cardmarket.com",
        "default_currency": "EUR",
    },
    {
        "source_code": "jp_market_csv",
        "source_name": "Japan Market CSV Import",
        "base_url": None,
        "default_currency": "JPY",
    },
]

TCGPLAYER_VARIANT_PRIORITY = (
    "holofoil",
    "normal",
    "reverseHolofoil",
    "1stEditionHolofoil",
    "unlimitedHolofoil",
)
TCGPLAYER_PRICE_KEYS = ("marketPrice", "market", "midPrice", "mid", "lowPrice", "low")
CARDMARKET_PRICE_KEYS = (
    "trendPrice",
    "trend",
    "averageSellPrice",
    "avg",
    "avg7",
    "avg30",
    "lowPrice",
    "low",
)

_CURRENCY_RE = re.compile(r"^[A-Z]{3}$")
_PT_DOT_RE = re.compile(r"pt(\d+)")
_LEADING_ZERO_RE = re.compile(r"^([a-z-]+?)0+(\d)")
_TWO_DEC = Decimal("0.01")


def http_get_json(url: str, timeout: float = 20.0) -> Any:
    """Perform a polite HTTP GET request and decode JSON via stdlib urllib."""
    req = Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/json, */*;q=0.8",
        },
    )
    with urlopen(req, timeout=timeout) as resp:
        charset = resp.headers.get_content_charset() or "utf-8"
        return json.loads(resp.read().decode(charset, errors="replace"))


def _invert_thb_rates(raw_rates: dict[str, Any]) -> dict[str, float]:
    """Convert THB->foreign rates into foreign->THB multipliers."""
    out: dict[str, float] = {"THB": 1.0}
    for cur in ("USD", "EUR", "JPY"):
        val = raw_rates.get(cur)
        if val is None:
            raise ValueError(f"Missing FX currency {cur}")
        fval = float(val)
        if fval <= 0:
            raise ValueError(f"Non-positive FX rate for {cur}: {val}")
        out[cur] = 1.0 / fval
    return out


def parse_open_er_api_fx(payload: Any) -> dict[str, float]:
    """Parse https://open.er-api.com/v6/latest/THB JSON response."""
    if not isinstance(payload, dict) or not isinstance(payload.get("rates"), dict):
        raise ValueError("Invalid open.er-api.com FX payload")
    return _invert_thb_rates(payload["rates"])


def parse_frankfurter_fx(payload: Any) -> dict[str, float]:
    """Parse api.frankfurter.dev v2 list or v1 dict FX payload."""
    raw_rates: dict[str, Any] = {}
    if isinstance(payload, list):
        for item in payload:
            if isinstance(item, dict) and item.get("quote"):
                raw_rates[str(item["quote"]).upper()] = item.get("rate")
    elif isinstance(payload, dict):
        if isinstance(payload.get("rates"), dict):
            raw_rates = payload["rates"]
        elif isinstance(payload.get("quotes"), dict):
            raw_rates = payload["quotes"]
        else:
            raw_rates = payload
    else:
        raise ValueError("Invalid Frankfurter FX payload")
    return _invert_thb_rates(raw_rates)


def fetch_fx_rates_to_thb(
    offline: bool = False,
    get_json: Callable[[str], Any] | None = None,
) -> dict[str, float]:
    """Fetch foreign->THB FX multipliers with Frankfurter and static fallbacks."""
    if offline:
        print(
            "[fetch_market_prices] Warning: --offline-fx set, using static FX rates.",
            file=sys.stderr,
        )
        return dict(STATIC_FX_RATES)

    getter = get_json or http_get_json
    try:
        return parse_open_er_api_fx(getter(FX_PRIMARY_URL))
    except (HTTPError, URLError, ValueError, TypeError) as exc1:
        print(
            f"[fetch_market_prices] Warning: primary FX failed ({exc1}); trying Frankfurter.",
            file=sys.stderr,
        )

    try:
        return parse_frankfurter_fx(getter(FX_FALLBACK_URL))
    except (HTTPError, URLError, ValueError, TypeError) as exc2:
        print(
            f"[fetch_market_prices] Warning: fallback FX failed ({exc2}); using static FX rates.",
            file=sys.stderr,
        )
        return dict(STATIC_FX_RATES)


def normalize_en_set_code(code: str | None) -> str:
    """Canonicalize set codes so sv3pt5 <-> sv03.5 and sv8 <-> sv08 match."""
    s = (code or "").strip().lower()
    if not s:
        return ""
    s = _PT_DOT_RE.sub(r".\1", s)
    s = _LEADING_ZERO_RE.sub(r"\1\2", s)
    return s


def normalize_en_set_name(name: str | None) -> str:
    """Normalize set display names for fallback matching."""
    s = (name or "").strip().lower()
    if not s:
        return ""
    s = re.sub(r"^pok[eé]mon\s+(?:card\s+)?", "", s)
    s = re.sub(r"\s+set$", "", s)
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def build_en_set_index(en_sets: list[dict[str, Any]]) -> dict[str, dict[str, str]]:
    """Index TCGdex EN sets by exact id, normalized code, abbreviation, and name."""
    by_exact_id: dict[str, str] = {}
    by_norm_code: dict[str, str] = {}
    by_abbr: dict[str, str] = {}
    by_name: dict[str, str] = {}

    for s in en_sets or []:
        if not isinstance(s, dict):
            continue
        sid = normalize_empty(s.get("id"))
        if not sid:
            continue
        by_exact_id.setdefault(sid.lower(), sid)
        norm_code = normalize_en_set_code(sid)
        if norm_code:
            by_norm_code.setdefault(norm_code, sid)

        abbr_raw = s.get("abbreviation")
        abbr = abbr_raw.get("official") if isinstance(abbr_raw, dict) else abbr_raw
        for cand_abbr in (abbr, s.get("tcgOnline")):
            clean_abbr = normalize_empty(cand_abbr)
            if clean_abbr:
                by_abbr.setdefault(clean_abbr.lower(), sid)

        norm_name = normalize_en_set_name(s.get("name"))
        if norm_name:
            by_name.setdefault(norm_name, sid)

    return {
        "by_exact_id": by_exact_id,
        "by_norm_code": by_norm_code,
        "by_abbr": by_abbr,
        "by_name": by_name,
    }


def resolve_tcgdex_en_set_id(
    set_code: str,
    set_name: str | None = None,
    set_name_en: str | None = None,
    set_abbreviation: str | None = None,
    en_index: dict[str, dict[str, str]] | None = None,
) -> str | None:
    """Resolve a DB card_set into its TCGdex EN set_id."""
    if not en_index:
        return None
    clean_code = normalize_empty(set_code)
    if clean_code:
        low = clean_code.lower()
        if low in en_index["by_exact_id"]:
            return en_index["by_exact_id"][low]
        norm = normalize_en_set_code(clean_code)
        if norm in en_index["by_norm_code"]:
            return en_index["by_norm_code"][norm]

    clean_abbr = normalize_empty(set_abbreviation)
    if clean_abbr and clean_abbr.lower() in en_index["by_abbr"]:
        return en_index["by_abbr"][clean_abbr.lower()]

    for cand_name in (set_name_en, set_name):
        norm_name = normalize_en_set_name(cand_name)
        if norm_name and norm_name in en_index["by_name"]:
            return en_index["by_name"][norm_name]
    return None


def candidate_local_ids(card_number: str, card_number_int: int | None = None) -> list[str]:
    """Generate ordered local_id candidates: raw, unpadded int, 3-digit zero-padded."""
    cands: list[str] = []
    raw = (card_number or "").strip()
    if raw:
        cands.append(raw)
        if "/" in raw:
            num_part = raw.split("/", 1)[0].strip()
            if num_part and num_part not in cands:
                cands.append(num_part)

    num_int = card_number_int if card_number_int is not None else parse_card_number_int(raw)
    if num_int is not None:
        for variant in (str(num_int), f"{num_int:03d}"):
            if variant not in cands:
                cands.append(variant)
    return cands


def normalize_recorded_at_utc(
    updated_at: Any,
    now_utc: datetime | None = None,
) -> datetime:
    """Normalize ISO date/datetime to UTC midnight YYYY-MM-DDT00:00:00+00:00."""
    raw = normalize_empty(updated_at)
    if raw:
        s = raw.replace("/", "-")
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        try:
            if len(s) == 10 and re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
                d = date.fromisoformat(s)
            else:
                dt = datetime.fromisoformat(s)
                if dt.tzinfo is not None:
                    dt = dt.astimezone(timezone.utc)
                d = dt.date()
            return datetime(d.year, d.month, d.day, 0, 0, 0, tzinfo=timezone.utc)
        except ValueError:
            pass

    base = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    return datetime(base.year, base.month, base.day, 0, 0, 0, tzinfo=timezone.utc)


def _positive_float(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        num = float(val)
    except (TypeError, ValueError):
        return None
    return num if num > 0 else None


def extract_tcgplayer_price(
    pricing: dict[str, Any] | None,
    now_utc: datetime | None = None,
) -> tuple[float, datetime] | None:
    """Extract (price_usd, recorded_at_utc) from flat or nested TCGplayer pricing."""
    if not isinstance(pricing, dict):
        return None
    tcg = pricing.get("tcgplayer")
    if not isinstance(tcg, dict):
        return None

    updated_raw = tcg.get("updatedAt") or tcg.get("updated")
    container = tcg.get("prices") if isinstance(tcg.get("prices"), dict) else tcg

    ordered_keys = list(TCGPLAYER_VARIANT_PRIORITY) + [
        k for k in container.keys() if k not in TCGPLAYER_VARIANT_PRIORITY
    ]
    for variant_key in ordered_keys:
        variant_val = container.get(variant_key)
        if not isinstance(variant_val, dict):
            continue
        for price_key in TCGPLAYER_PRICE_KEYS:
            price = _positive_float(variant_val.get(price_key))
            if price is not None:
                return price, normalize_recorded_at_utc(updated_raw, now_utc=now_utc)
    return None


def extract_cardmarket_price(
    pricing: dict[str, Any] | None,
    now_utc: datetime | None = None,
) -> tuple[float, datetime] | None:
    """Extract (price_eur, recorded_at_utc) from flat or nested Cardmarket pricing."""
    if not isinstance(pricing, dict):
        return None
    cm = pricing.get("cardmarket")
    if not isinstance(cm, dict):
        return None

    updated_raw = cm.get("updatedAt") or cm.get("updated")
    container = cm.get("prices") if isinstance(cm.get("prices"), dict) else cm

    for price_key in CARDMARKET_PRICE_KEYS:
        price = _positive_float(container.get(price_key))
        if price is not None:
            return price, normalize_recorded_at_utc(updated_raw, now_utc=now_utc)
    return None


def convert_to_thb(
    price_original: float | Decimal,
    currency: str,
    fx_rates: dict[str, float],
) -> tuple[Decimal, Decimal]:
    """Return (price_original_2dp, price_thb_2dp) using ROUND_HALF_UP."""
    cur = currency.strip().upper()
    if not _CURRENCY_RE.fullmatch(cur):
        raise ValueError(f"Invalid currency code: {currency!r}")
    if cur not in fx_rates:
        raise ValueError(f"Unsupported currency for FX conversion: {cur}")

    orig_dec = Decimal(str(price_original)).quantize(_TWO_DEC, rounding=ROUND_HALF_UP)
    if orig_dec <= 0:
        raise ValueError(f"Non-positive original price: {price_original}")
    rate_dec = Decimal(str(fx_rates[cur]))
    thb_dec = (Decimal(str(price_original)) * rate_dec).quantize(_TWO_DEC, rounding=ROUND_HALF_UP)
    if thb_dec <= 0:
        raise ValueError(f"Converted THB price <= 0: {thb_dec}")
    return orig_dec, thb_dec


def build_price_row(
    card_id: str,
    source_code: str,
    price_original: float | Decimal,
    currency: str,
    fx_rates: dict[str, float],
    recorded_at: datetime,
    grading: str = "RAW",
    condition: str = "NM",
) -> dict[str, Any]:
    """Build a schema-validated market_prices row dict."""
    orig_dec, thb_dec = convert_to_thb(price_original, currency, fx_rates)
    return {
        "card_id": card_id.strip(),
        "source_code": source_code.strip(),
        "grading": (grading or "RAW").strip() or "RAW",
        "condition": (condition or "NM").strip() or "NM",
        "price_original": orig_dec,
        "currency": currency.strip().upper(),
        "price_thb": thb_dec,
        "recorded_at": recorded_at,
    }


def parse_market_csv(
    csv_path: Path,
    fx_rates: dict[str, float],
    now_utc: datetime | None = None,
) -> list[dict[str, Any]]:
    """Parse JP/custom CSV market prices with FX conversion to THB."""
    rows: list[dict[str, Any]] = []
    with csv_path.open("r", encoding="utf-8-sig", newline="") as f:
        for rec in csv.DictReader(f):
            card_id = normalize_empty(rec.get("card_id"))
            if not card_id:
                continue
            raw_price = normalize_empty(rec.get("price_original"))
            if not raw_price:
                continue
            try:
                price_val = float(raw_price.replace(",", ""))
            except ValueError:
                continue
            if price_val <= 0:
                continue

            source_code = normalize_empty(rec.get("source_code")) or "jp_market_csv"
            grading = normalize_empty(rec.get("grading")) or "RAW"
            condition = normalize_empty(rec.get("condition")) or "NM"
            currency = (normalize_empty(rec.get("currency")) or "JPY").upper()
            recorded_at = normalize_recorded_at_utc(rec.get("recorded_at"), now_utc=now_utc)

            try:
                rows.append(
                    build_price_row(
                        card_id=card_id,
                        source_code=source_code,
                        price_original=price_val,
                        currency=currency,
                        fx_rates=fx_rates,
                        recorded_at=recorded_at,
                        grading=grading,
                        condition=condition,
                    )
                )
            except ValueError:
                continue
    return rows


def load_cards_from_card_db(
    card_ids: list[str] | None = None,
    set_code: str | None = None,
    limit: int | None = None,
    card_db_path: Path = CARD_DB_PATH,
) -> list[dict[str, Any]]:
    """Load target cards offline from card_db.json for --dry-run runs without PostgreSQL."""
    want_ids = {c.strip() for c in (card_ids or []) if c.strip()}
    want_set = normalize_empty(set_code)

    if want_ids and not card_db_path.exists():
        # Fallback: parse card_id like en:sv3pt5-199
        out: list[dict[str, Any]] = []
        for cid in want_ids:
            if ":" in cid and "-" in cid:
                lang_part, rest = cid.split(":", 1)
                sc_part, num_part = rest.rsplit("-", 1)
                out.append({
                    "card_id": cid,
                    "lang": lang_part.upper(),
                    "set_code": sc_part,
                    "set_name": None,
                    "set_name_en": None,
                    "set_abbreviation": None,
                    "card_number": num_part,
                    "card_number_int": parse_card_number_int(num_part),
                })
        return out[:limit] if limit is not None else out

    if not card_db_path.exists():
        return []

    raw = json.loads(card_db_path.read_text(encoding="utf-8"))
    cols = raw["cols"]
    i_id = cols.index("id")
    i_lang = cols.index("lang")
    i_set = cols.index("set")
    i_setname = cols.index("setname")
    i_code = cols.index("code")
    i_num = cols.index("num")

    out = []
    for rec in raw["cards"]:
        cid = (rec[i_id] or "").strip()
        lang = (rec[i_lang] or "").strip()
        sc = (rec[i_set] or "").strip()
        if want_ids and cid not in want_ids:
            continue
        if want_set and sc.lower() != want_set.lower():
            continue
        if not want_ids and not want_set and lang != "EN":
            continue
        num = str(rec[i_num] or "").strip()
        out.append({
            "card_id": cid,
            "lang": lang,
            "set_code": sc,
            "set_name": normalize_empty(rec[i_setname]),
            "set_name_en": normalize_empty(rec[i_setname]),
            "set_abbreviation": normalize_empty(rec[i_code]),
            "card_number": num,
            "card_number_int": parse_card_number_int(num),
        })
        if limit is not None and len(out) >= limit:
            break
    return out


def fetch_tcgdex_en_prices(
    target_cards: list[dict[str, Any]],
    fx_rates: dict[str, float],
    delay: float = 0.15,
    get_json: Callable[[str], Any] | None = None,
    now_utc: datetime | None = None,
) -> list[dict[str, Any]]:
    """Fetch TCGplayer (USD) and Cardmarket (EUR) prices from TCGdex v2 EN API."""
    if not target_cards:
        return []

    getter = get_json or http_get_json
    en_sets = getter(f"{TCGDEX_EN_BASE}/sets") or []
    en_index = build_en_set_index(en_sets)

    price_rows: list[dict[str, Any]] = []
    fetched_count = 0

    for card in target_cards:
        if card.get("lang") and card["lang"] != "EN":
            continue

        tcgdex_set_id = resolve_tcgdex_en_set_id(
            set_code=card.get("set_code", ""),
            set_name=card.get("set_name"),
            set_name_en=card.get("set_name_en"),
            set_abbreviation=card.get("set_abbreviation"),
            en_index=en_index,
        )
        if not tcgdex_set_id:
            continue

        cands = candidate_local_ids(
            card.get("card_number", ""),
            card.get("card_number_int"),
        )
        payload: dict[str, Any] | None = None
        for local_id in cands:
            if fetched_count > 0 and delay > 0:
                time.sleep(delay)
            fetched_count += 1
            try:
                payload = getter(f"{TCGDEX_EN_BASE}/cards/{tcgdex_set_id}-{local_id}")
                if isinstance(payload, dict):
                    break
            except HTTPError as exc:
                code = exc.code
                exc.close()
                if code == 404:
                    continue
                print(
                    f"[fetch_market_prices] Warning: HTTP {code} for {tcgdex_set_id}-{local_id}",
                    file=sys.stderr,
                )
                break
            except (URLError, ValueError) as exc:
                print(
                    f"[fetch_market_prices] Warning: fetch failed for {tcgdex_set_id}-{local_id}: {exc}",
                    file=sys.stderr,
                )
                break

        if not isinstance(payload, dict):
            continue

        pricing = payload.get("pricing")
        tcg = extract_tcgplayer_price(pricing, now_utc=now_utc)
        if tcg is not None:
            price_usd, recorded_at = tcg
            try:
                price_rows.append(
                    build_price_row(
                        card_id=card["card_id"],
                        source_code="tcgdex_tcgplayer",
                        price_original=price_usd,
                        currency="USD",
                        fx_rates=fx_rates,
                        recorded_at=recorded_at,
                    )
                )
            except ValueError:
                pass

        cm = extract_cardmarket_price(pricing, now_utc=now_utc)
        if cm is not None:
            price_eur, recorded_at = cm
            try:
                price_rows.append(
                    build_price_row(
                        card_id=card["card_id"],
                        source_code="tcgdex_cardmarket",
                        price_original=price_eur,
                        currency="EUR",
                        fx_rates=fx_rates,
                        recorded_at=recorded_at,
                    )
                )
            except ValueError:
                pass

    return price_rows


def load_target_cards_from_postgres(
    database_url: str,
    mode: str = "active-listings",
    card_ids: list[str] | None = None,
    set_code: str | None = None,
    limit: int | None = None,
) -> list[dict[str, Any]]:
    """Query target cards from PostgreSQL for price fetching."""
    from db import pg_connect  # Lazy import so offline/--dry-run stays stdlib-only

    with pg_connect.connect(database_url) as conn:
        with conn.cursor() as cur:
            if card_ids:
                cur.execute(
                    """
                    SELECT c.card_id, cs.lang, cs.set_code, cs.set_name, cs.set_name_en,
                           cs.set_abbreviation, c.card_number, c.card_number_int
                    FROM cards c
                    JOIN card_sets cs ON cs.set_id = c.set_id
                    WHERE c.card_id = ANY(%s)
                    ORDER BY c.card_id
                    """,
                    (card_ids,),
                )
            elif set_code:
                cur.execute(
                    """
                    SELECT c.card_id, cs.lang, cs.set_code, cs.set_name, cs.set_name_en,
                           cs.set_abbreviation, c.card_number, c.card_number_int
                    FROM cards c
                    JOIN card_sets cs ON cs.set_id = c.set_id
                    WHERE LOWER(cs.set_code) = LOWER(%s)
                    ORDER BY c.card_number_int NULLS LAST, c.card_id
                    """,
                    (set_code.strip(),),
                )
            else:
                cur.execute(
                    """
                    WITH active_ids AS (
                        SELECT DISTINCT cl.card_id AS cid
                        FROM card_listings cl
                        WHERE cl.card_id IS NOT NULL AND cl.is_active
                        UNION
                        SELECT DISTINCT c.canonical_card_id AS cid
                        FROM card_listings cl
                        JOIN cards c ON c.card_id = cl.card_id
                        WHERE cl.card_id IS NOT NULL AND cl.is_active
                          AND c.canonical_card_id IS NOT NULL
                    )
                    SELECT c.card_id, cs.lang, cs.set_code, cs.set_name, cs.set_name_en,
                           cs.set_abbreviation, c.card_number, c.card_number_int
                    FROM active_ids a
                    JOIN cards c ON c.card_id = a.cid
                    JOIN card_sets cs ON cs.set_id = c.set_id
                    ORDER BY c.card_id
                    """
                )
            rows = cur.fetchall()

    out = [
        {
            "card_id": r[0],
            "lang": r[1],
            "set_code": r[2],
            "set_name": r[3],
            "set_name_en": r[4],
            "set_abbreviation": r[5],
            "card_number": r[6],
            "card_number_int": r[7],
        }
        for r in rows
    ]
    return out[:limit] if limit is not None else out


def upsert_market_prices_to_postgres(
    price_rows: list[dict[str, Any]],
    database_url: str,
) -> int:
    """Idempotently upsert market_price_sources and market_prices into PostgreSQL."""
    from db import pg_connect  # Lazy import so offline/--dry-run stays stdlib-only

    sources_by_code = {s["source_code"]: dict(s) for s in MARKET_PRICE_SOURCES}
    for row in price_rows:
        sc = row["source_code"]
        if sc not in sources_by_code:
            sources_by_code[sc] = {
                "source_code": sc,
                "source_name": sc,
                "base_url": None,
                "default_currency": row["currency"],
            }

    with pg_connect.connect(database_url) as conn:
        with conn.cursor() as cur:
            cur.executemany(
                """
                INSERT INTO market_price_sources (
                    source_code, source_name, base_url, default_currency
                ) VALUES (
                    %(source_code)s, %(source_name)s, %(base_url)s, %(default_currency)s
                )
                ON CONFLICT (source_code) DO UPDATE SET
                    source_name = EXCLUDED.source_name,
                    base_url = COALESCE(EXCLUDED.base_url, market_price_sources.base_url),
                    default_currency = EXCLUDED.default_currency
                """,
                list(sources_by_code.values()),
            )

            cur.execute("SELECT source_code, source_id FROM market_price_sources")
            source_id_map = {code: sid for code, sid in cur.fetchall()}

            if not price_rows:
                conn.commit()
                return 0

            candidate_cids = list({r["card_id"] for r in price_rows})
            cur.execute("SELECT card_id FROM cards WHERE card_id = ANY(%s)", (candidate_cids,))
            existing_cids = {r[0] for r in cur.fetchall()}

            params = []
            skipped = 0
            for r in price_rows:
                if r["card_id"] not in existing_cids:
                    skipped += 1
                    continue
                params.append({
                    "card_id": r["card_id"],
                    "source_id": source_id_map[r["source_code"]],
                    "grading": r["grading"],
                    "condition": r["condition"],
                    "price_original": r["price_original"],
                    "currency": r["currency"],
                    "price_thb": r["price_thb"],
                    "recorded_at": r["recorded_at"],
                })

            if skipped:
                print(
                    f"[fetch_market_prices] Warning: skipped {skipped} row(s) with unknown card_id.",
                    file=sys.stderr,
                )

            if params:
                cur.executemany(
                    """
                    INSERT INTO market_prices (
                        card_id, source_id, grading, condition,
                        price_original, currency, price_thb, recorded_at
                    ) VALUES (
                        %(card_id)s, %(source_id)s, %(grading)s, %(condition)s,
                        %(price_original)s, %(currency)s, %(price_thb)s, %(recorded_at)s
                    )
                    ON CONFLICT (card_id, source_id, grading, condition, recorded_at) DO UPDATE SET
                        price_original = EXCLUDED.price_original,
                        price_thb = EXCLUDED.price_thb
                    """,
                    params,
                )
        conn.commit()
    return len(params)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Fetch external market prices into PostgreSQL.")
    parser.add_argument(
        "--mode",
        choices=("active-listings",),
        default="active-listings",
        help="Target selection mode when querying PostgreSQL.",
    )
    parser.add_argument("--card-ids", default="", help="Comma-separated card_ids (e.g. en:sv3pt5-199).")
    parser.add_argument("--set", dest="set_code", default="", help="Filter target cards by set_code.")
    parser.add_argument("--limit", type=int, default=None, help="Max target cards to process.")
    parser.add_argument("--import-csv", default="", help="Import JP/custom market prices from CSV.")
    parser.add_argument("--offline-fx", action="store_true", help="Use static offline FX rates.")
    parser.add_argument("--delay", type=float, default=0.15, help="Delay in seconds between HTTP requests.")
    parser.add_argument("--dry-run", action="store_true", help="Compute prices without writing to PostgreSQL.")
    parser.add_argument("--database-url", default=os.environ.get("DATABASE_URL", ""), help="PostgreSQL DSN.")
    args = parser.parse_args(argv)

    if not args.dry_run and not args.database_url:
        print("Error: --database-url or DATABASE_URL is required unless --dry-run is set.", file=sys.stderr)
        return 2

    fx_rates = fetch_fx_rates_to_thb(offline=args.offline_fx)

    if args.import_csv:
        price_rows = parse_market_csv(Path(args.import_csv), fx_rates=fx_rates)
    else:
        card_ids = [c.strip() for c in args.card_ids.split(",") if c.strip()] if args.card_ids else None
        if args.database_url and (not args.dry_run or (not card_ids and not args.set_code)):
            target_cards = load_target_cards_from_postgres(
                args.database_url,
                mode=args.mode,
                card_ids=card_ids,
                set_code=args.set_code or None,
                limit=args.limit,
            )
        else:
            target_cards = load_cards_from_card_db(
                card_ids=card_ids,
                set_code=args.set_code or None,
                limit=args.limit,
            )
        price_rows = fetch_tcgdex_en_prices(target_cards, fx_rates=fx_rates, delay=args.delay)

    print(
        f"[fetch_market_prices] fx(USD={fx_rates['USD']:.2f}, EUR={fx_rates['EUR']:.2f}, "
        f"JPY={fx_rates['JPY']:.4f}) price_rows={len(price_rows)}"
    )
    if args.dry_run:
        print("[fetch_market_prices] --dry-run complete (no DB writes).")
        return 0

    upserted = upsert_market_prices_to_postgres(price_rows, args.database_url)
    print(f"[fetch_market_prices] PostgreSQL upserted market_prices={upserted}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
