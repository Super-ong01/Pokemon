# -*- coding: utf-8 -*-
"""
Backfill official Japanese & canonical Thai Pokémon card image URLs from TCGdex v2.

card_db.json ships image URLs for 100% of EN cards (20,776) but empty strings for
all JP cards (13,803). This script fetches `https://api.tcgdex.net/v2/ja/sets/{set_code}`
(one request per set), normalizes each card's image URL with `/high.webp`, updates
missing `cards.image_url` rows in PostgreSQL, and propagates canonical images to TH
prints missing their own artwork.

Usage:
  python -X utf8 db/backfill_card_images.py --sets SV2a,SV4a,SV8,SV8a,SV2D --dry-run
  python -X utf8 db/backfill_card_images.py --sets SV2a,SV4a,SV8,SV8a,SV2D
  python -X utf8 db/backfill_card_images.py --all-jp-sets --limit-sets 20
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from db.fetch_thai_cards import normalize_tcgdex_image_url  # noqa: E402
from db.load_catalog import parse_card_number_int  # noqa: E402

TCGDEX_JA_SET_URL = "https://api.tcgdex.net/v2/ja/sets/{set_code}"
USER_AGENT = "PokeMarketTH/1.0 (+https://github.com/Super-ong01/Pokemon)"
DEFAULT_SETS = [
    "SV2a", "SV4a", "SV8", "SV8a", "SV2D",
    "SV1S", "SV1V", "SV3", "SV5a", "SV6",
    "SV7", "SV9", "S12a", "S6a", "S8b",
]


def http_get_json(url: str, timeout: float = 20.0) -> Any:
    req = Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    with urlopen(req, timeout=timeout) as resp:
        charset = resp.headers.get_content_charset() or "utf-8"
        return json.loads(resp.read().decode(charset, errors="replace"))


def fetch_jp_set_images(
    set_codes: list[str],
    delay: float = 0.1,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Fetch image URL mappings for the requested JP set codes."""
    rows: list[dict[str, Any]] = []
    skipped: list[str] = []

    for idx, set_code in enumerate(set_codes):
        if idx > 0 and delay > 0:
            time.sleep(delay)
        url = TCGDEX_JA_SET_URL.format(set_code=quote(set_code, safe=""))
        try:
            payload = http_get_json(url)
        except (HTTPError, URLError, ValueError, OSError) as exc:
            print(f"[backfill_card_images] Skip {set_code}: {exc}", file=sys.stderr)
            skipped.append(set_code)
            continue

        cards = payload.get("cards") if isinstance(payload, dict) else None
        if not isinstance(cards, list):
            skipped.append(set_code)
            continue

        found_in_set = 0
        for c in cards:
            if not isinstance(c, dict):
                continue
            raw_img = c.get("image")
            img_url = normalize_tcgdex_image_url(raw_img)
            if not img_url:
                continue
            raw_id = str(c.get("id") or "").strip()
            local_id = str(c.get("localId") or "").strip()
            rows.append(
                {
                    "set_code": set_code,
                    "card_id": f"ja:{raw_id}" if raw_id else None,
                    "local_id": local_id,
                    "card_number_int": parse_card_number_int(local_id),
                    "image_url": img_url,
                }
            )
            found_in_set += 1
        print(f"[backfill_card_images] {set_code}: {found_in_set} image URLs")

    return rows, skipped


def list_jp_sets_missing_images(database_url: str, limit_sets: int | None = None) -> list[str]:
    from db import pg_connect

    with pg_connect.connect(database_url) as conn:
        with conn.cursor() as cur:
            sql = """
                SELECT cs.set_code, COUNT(*) AS missing_cnt
                FROM cards c
                JOIN card_sets cs ON cs.set_id = c.set_id
                WHERE cs.lang = 'JP' AND c.image_url IS NULL
                GROUP BY cs.set_code
                ORDER BY missing_cnt DESC, cs.set_code ASC
            """
            params: list[Any] = []
            if limit_sets is not None:
                sql += " LIMIT %s"
                params.append(limit_sets)
            cur.execute(sql, params)
            return [r[0] for r in cur.fetchall()]


def apply_backfill_to_postgres(
    rows: list[dict[str, Any]],
    database_url: str,
) -> dict[str, int]:
    """Update missing JP image URLs and propagate canonical images to TH cards."""
    from db import pg_connect

    updated_jp = 0
    propagated_th = 0

    with pg_connect.connect(database_url) as conn:
        with conn.cursor() as cur:
            # Index JP sets and cards needing image URLs
            cur.execute(
                """
                SELECT cs.set_code, c.card_id, c.card_number, c.card_number_int
                FROM cards c
                JOIN card_sets cs ON cs.set_id = c.set_id
                WHERE cs.lang = 'JP' AND c.image_url IS NULL
                """
            )
            by_id: dict[str, str] = {}
            by_set_num: dict[tuple[str, str], list[str]] = {}
            by_set_int: dict[tuple[str, int], list[str]] = {}
            for set_code, card_id, card_number, card_number_int in cur.fetchall():
                by_id[card_id] = card_id
                sc_low = set_code.lower()
                by_set_num.setdefault((sc_low, card_number), []).append(card_id)
                if card_number_int is not None:
                    by_set_int.setdefault((sc_low, card_number_int), []).append(card_id)

            updates: dict[str, str] = {}
            for r in rows:
                img_url = r["image_url"]
                cid = r["card_id"]
                matched_ids: list[str] = []
                if cid and cid in by_id:
                    matched_ids = [cid]
                else:
                    sc_low = r["set_code"].lower()
                    if r["local_id"] and (sc_low, r["local_id"]) in by_set_num:
                        matched_ids = by_set_num[(sc_low, r["local_id"])]
                    elif r["card_number_int"] is not None and (sc_low, r["card_number_int"]) in by_set_int:
                        matched_ids = by_set_int[(sc_low, r["card_number_int"])]
                for target_id in matched_ids:
                    updates.setdefault(target_id, img_url)

            if updates:
                cur.executemany(
                    """
                    UPDATE cards
                    SET image_url = %s
                    WHERE card_id = %s AND image_url IS NULL
                    """,
                    [(img_url, card_id) for card_id, img_url in updates.items()],
                )
                updated_jp = cur.rowcount or len(updates)

            # Propagate canonical artwork to TH prints missing their own image_url
            cur.execute(
                """
                UPDATE cards c
                SET image_url = canon.image_url
                FROM cards canon
                WHERE c.canonical_card_id = canon.card_id
                  AND c.image_url IS NULL
                  AND canon.image_url IS NOT NULL
                """
            )
            propagated_th = cur.rowcount or 0
        conn.commit()

    return {"updated_jp": updated_jp, "propagated_th": propagated_th, "fetched_urls": len(rows)}


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Backfill official TCGdex JP/TH card image URLs.")
    p.add_argument("--sets", help="Comma-separated JP set codes (e.g. SV2a,SV4a,SV8a).")
    p.add_argument("--all-jp-sets", action="store_true", help="Fetch all JP sets missing images.")
    p.add_argument("--limit-sets", type=int, default=None, help="Cap number of sets to fetch.")
    p.add_argument("--delay", type=float, default=0.1, help="Delay in seconds between requests.")
    p.add_argument("--dry-run", action="store_true", help="Fetch and report counts without DB writes.")
    p.add_argument(
        "--database-url",
        default=os.environ.get(
            "DATABASE_URL",
            "postgresql://postgres:changeme_local_only@localhost:5433/pokemon_marketplace",
        ),
        help="PostgreSQL connection string (defaults to DATABASE_URL env var).",
    )
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.sets:
        set_codes = [s.strip() for s in args.sets.split(",") if s.strip()]
    elif args.all_jp_sets:
        set_codes = list_jp_sets_missing_images(args.database_url, limit_sets=args.limit_sets)
    else:
        set_codes = list(DEFAULT_SETS)

    if args.limit_sets is not None and not args.all_jp_sets:
        set_codes = set_codes[: args.limit_sets]

    rows, skipped = fetch_jp_set_images(set_codes, delay=args.delay)
    if args.dry_run:
        print(
            f"[backfill_card_images] --dry-run sets={len(set_codes)} "
            f"skipped={len(skipped)} fetched_urls={len(rows)}"
        )
        return 0

    stats = apply_backfill_to_postgres(rows, args.database_url)
    print(
        f"[backfill_card_images] PostgreSQL updated: "
        f"jp_cards={stats['updated_jp']} th_propagated={stats['propagated_th']} "
        f"fetched_urls={stats['fetched_urls']} skipped_sets={len(skipped)}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
