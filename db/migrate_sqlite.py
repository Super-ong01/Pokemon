# -*- coding: utf-8 -*-
"""
Migrate scraped Facebook Group SQLite data (data.db + optional ocr.db) to PostgreSQL.

Supports offline --dry-run on stdlib only (no psycopg required) for verification/CI.

Usage:
  python -X utf8 db/migrate_sqlite.py --dry-run --data-db data.db --ocr-db ocr.db
  python -X utf8 db/migrate_sqlite.py --data-db data.db --ocr-db ocr.db --database-url postgresql://...
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import rules_extract as rx  # noqa: E402

BANGKOK_TZ = timezone(timedelta(hours=7))

VALID_POST_TYPES = {
    "sale", "f_sale", "auction", "wanted", "price_check",
    "admin_or_rules", "unrelated", "other", "unknown",
}
VALID_PRODUCT_TYPES = {"single_or_unknown", "graded", "sealed", "sealed?", "lot"}
VALID_LANGS = {"EN", "JP", "TH", "CN", "KR"}
VALID_PRICE_TYPES = {"asking", "starting_price", "opening_bid", "current_bid", "final_bid", "buy_offer"}
VALID_STATUSES = {"available", "reserved", "sold", "auction_open", "auction_closed", "wanted"}
VALID_EXTRACT_SOURCES = {"post_text", "seller_comment", "auction_item", "post_auction"}


def normalize_empty(val: Any) -> str | None:
    """Convert None or empty/whitespace strings to None."""
    if val is None:
        return None
    s = str(val).strip()
    return s if s else None


def normalize_path(path: str | None) -> str:
    """Normalize Windows backslashes to forward slashes."""
    return (path or "").replace("\\", "/").strip()


def attach_bangkok_tz(val: str | datetime | None) -> datetime | None:
    """Parse timestamp string/datetime and attach +07:00 (Asia/Bangkok) if naive."""
    if val is None or val == "":
        return None
    if isinstance(val, datetime):
        dt = val
    else:
        dt = datetime.fromisoformat(str(val).strip())
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=BANGKOK_TZ)
    return dt


def make_listing_key(
    post_id: str,
    extract_source: str | None,
    item_label: str | None,
    price_thb: float | int | None,
    evidence_text: str | None,
    grid_slot: str | None,
    occ_idx: int,
) -> str:
    """Generate a deterministic 64-char SHA-256 listing_key."""
    raw = "|".join([
        post_id,
        extract_source or "",
        item_label or "",
        "" if price_thb is None else str(price_thb),
        evidence_text or "",
        grid_slot or "",
        str(occ_idx),
    ])
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def safe_asset_id(img_key: str) -> str:
    """Ensure asset_id fits VARCHAR(64) deterministically."""
    if len(img_key) <= 64:
        return img_key
    return hashlib.sha256(img_key.encode("utf-8")).hexdigest()


def parse_card_id_cache(ocr_con: sqlite3.Connection | None) -> dict[str, dict[str, Any]]:
    """
    Read ocr.db card_ids cache and normalize negative-cached '' -> None.

    Returns mapping keyed by normalized image path (from card_ids.k before first '|').
    """
    if ocr_con is None:
        return {}
    has_table = ocr_con.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='card_ids'"
    ).fetchone()
    if not has_table:
        return {}

    by_img: dict[str, dict[str, Any]] = {}
    for k, card, how, score, ver in ocr_con.execute(
        "SELECT k, card, how, score, v FROM card_ids"
    ):
        img_path = normalize_path((k or "").split("|", 1)[0])
        if not img_path:
            continue
        card_id = normalize_empty(card)
        id_method = normalize_empty(how)
        rec = {
            "card_id": card_id,
            "id_method": id_method,
            "id_score": score,
            "id_version": ver,
        }
        prev = by_img.get(img_path)
        if prev is None:
            by_img[img_path] = rec
        else:
            # Prefer higher version, then identified card over negative cache
            prev_rank = (prev["id_version"] or 0, 1 if prev["card_id"] else 0, prev["id_score"] or 0)
            cur_rank = (rec["id_version"] or 0, 1 if rec["card_id"] else 0, rec["id_score"] or 0)
            if cur_rank > prev_rank:
                by_img[img_path] = rec
    return by_img


def extract_sqlite_dataset(
    data_con: sqlite3.Connection,
    ocr_con: sqlite3.Connection | None = None,
) -> dict[str, Any]:
    """Read SQLite data.db + optional ocr.db into normalized dicts matching 01_schema.sql."""
    # Ensure rules_extract compatible queries on older schemas
    rx._ensure_cols(data_con)

    tables = {
        r[0]
        for r in data_con.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    post_cols = {
        r[1] for r in data_con.execute("PRAGMA table_info(posts)")
    } if "posts" in tables else set()

    pilot_ids: set[str] = set()
    if "pilot" in tables:
        pilot_ids = {r[0] for r in data_con.execute("SELECT post_id FROM pilot")}

    card_id_cache = parse_card_id_cache(ocr_con)

    groups_map: dict[str, dict[str, Any]] = {}
    posts_rows: list[dict[str, Any]] = []
    comments_depth0: list[dict[str, Any]] = []
    comments_replies: list[dict[str, Any]] = []
    media_rows: list[dict[str, Any]] = []
    listings_rows: list[dict[str, Any]] = []

    if "posts" not in tables:
        return {
            "facebook_groups": [],
            "fb_posts": [],
            "fb_comments": [],
            "media_assets": [],
            "card_listings": [],
            "stats": {
                "groups": 0, "posts": 0, "comments": 0,
                "replies": 0, "media_assets": 0, "listings": 0,
                "identified_listings": 0, "negative_cached_hits": 0,
            },
        }

    # Build safe SELECT across optional columns in posts
    opt_cols = [
        ("fb_count", "NULL"),
        ("feed_count", "NULL"),
        ("img_done", "0"),
        ("images_hidden", "0"),
        ("text_ok", "1"),
        ("unavailable", "0"),
        ("last_full", "NULL"),
    ]
    select_exprs = [
        "post_id", "group_id", "url", "post_author", "post_text",
        "first_seen", "last_scraped", "COALESCE(n_comments, 0) AS n_comments",
    ] + [
        f"{col} AS {col}" if col in post_cols else f"{default} AS {col}"
        for col, default in opt_cols
    ]

    post_records = data_con.execute(
        f"SELECT {', '.join(select_exprs)} FROM posts ORDER BY post_id"
    ).fetchall()
    col_names = [
        "post_id", "group_id", "url", "post_author", "post_text",
        "first_seen", "last_scraped", "n_comments",
        "fb_count", "feed_count", "img_done", "images_hidden",
        "text_ok", "unavailable", "last_full",
    ]

    # Map top-level comment (post_id, ROW_NUMBER() over kind='comment') -> ckey
    top_rank_map: dict[tuple[str, int], str] = {}
    if "comments" in tables:
        top_rows = data_con.execute(
            """
            SELECT post_id,
                   ckey,
                   ROW_NUMBER() OVER (PARTITION BY post_id ORDER BY ord) AS top_rn
            FROM comments
            WHERE kind = 'comment'
            """
        ).fetchall()
        for pid, ckey, top_rn in top_rows:
            top_rank_map[(pid, int(top_rn))] = ckey

    # Preload images excluding Facebook hads-ak background icon
    images_by_post: dict[str, list[tuple[str, str, int, str, str]]] = {}
    if "images" in tables:
        for img_key, pid, owner, ord_val, path, url in data_con.execute(
            """
            SELECT img_key, post_id, owner, COALESCE(ord, 0), path, url
            FROM images
            WHERE COALESCE(url, '') NOT LIKE '%/hads-ak%'
            ORDER BY post_id, ord
            """
        ):
            if "/hads-ak" in (url or "").lower():
                continue
            images_by_post.setdefault(pid, []).append(
                (img_key, owner, int(ord_val), normalize_path(path), url or "")
            )

    neg_cache_hits = 0

    for raw_p in post_records:
        p = dict(zip(col_names, raw_p))
        pid = p["post_id"]
        gid = normalize_empty(p["group_id"]) or "unknown"
        if gid not in groups_map:
            groups_map[gid] = {
                "group_id": gid,
                "group_name": f"Facebook Group {gid}",
                "group_url": f"https://www.facebook.com/groups/{gid}",
                "is_active": True,
            }

        meta, extracted_listings = rx.extract_post(data_con, pid)
        post_type = (meta or {}).get("post_type")
        if post_type not in VALID_POST_TYPES:
            post_type = None
        price_location = normalize_empty((meta or {}).get("price_location"))
        auction_end_at = attach_bangkok_tz((meta or {}).get("auction_end") or None)

        posts_rows.append({
            "post_id": pid,
            "group_id": gid,
            "post_url": p["url"] or f"https://www.facebook.com/groups/{gid}/posts/{pid}/",
            "post_author": normalize_empty(p["post_author"]),
            "post_text": p["post_text"],
            "post_type": post_type,
            "price_location": price_location,
            "auction_end_at": auction_end_at,
            "first_seen_at": attach_bangkok_tz(p["first_seen"]) or datetime.now(BANGKOK_TZ),
            "last_scraped_at": attach_bangkok_tz(p["last_scraped"]),
            "last_full_at": attach_bangkok_tz(p["last_full"]),
            "n_comments": max(0, int(p["n_comments"] or 0)),
            "fb_comment_count": p["fb_count"],
            "feed_comment_count": p["feed_count"],
            "img_version": int(p["img_done"] or 0),
            "images_hidden_count": int(p["images_hidden"] or 0),
            "text_ok": bool(1 if p["text_ok"] is None else p["text_ok"]),
            "is_unavailable": bool(p["unavailable"] or 0),
            "is_pilot": pid in pilot_ids,
        })

        # Comments for this post (depth=0 before depth>0)
        valid_ckeys: set[str] = set()
        seller_comment_by_text: dict[str, str] = {}
        if "comments" in tables:
            c_rows = data_con.execute(
                """
                SELECT ckey, comment_id, kind, COALESCE(depth, 0), parent_top,
                       COALESCE(ord, 0), author, label, text, first_seen, last_seen
                FROM comments
                WHERE post_id = ?
                ORDER BY COALESCE(depth, 0) ASC, COALESCE(ord, 0) ASC
                """,
                (pid,),
            ).fetchall()
            for ckey, fb_cid, kind, depth, parent_top, ord_val, author, label, ctext, c_first, c_last in c_rows:
                valid_ckeys.add(ckey)
                parent_ckey = None
                if kind == "reply" and parent_top is not None:
                    parent_ckey = top_rank_map.get((pid, int(parent_top)))
                row_dict = {
                    "comment_key": ckey,
                    "post_id": pid,
                    "fb_comment_id": normalize_empty(fb_cid),
                    "parent_comment_key": parent_ckey,
                    "kind": kind if kind in ("comment", "reply") else ("comment" if int(depth) == 0 else "reply"),
                    "depth": max(0, int(depth)),
                    "ord": int(ord_val),
                    "author": normalize_empty(rx.clean_author(author)),
                    "raw_label": normalize_empty(label),
                    "comment_text": ctext,
                    "first_seen_at": attach_bangkok_tz(c_first) or datetime.now(BANGKOK_TZ),
                    "last_seen_at": attach_bangkok_tz(c_last) or datetime.now(BANGKOK_TZ),
                }
                if row_dict["depth"] == 0:
                    comments_depth0.append(row_dict)
                else:
                    comments_replies.append(row_dict)
                if ctext:
                    seller_comment_by_text.setdefault(ctext.strip()[:60], ckey)

        # Media assets for this post
        path_to_asset: dict[str, tuple[str, str | None]] = {}
        for img_key, owner, ord_val, norm_path, src_url in images_by_post.get(pid, []):
            if not norm_path:
                continue
            aid = safe_asset_id(img_key)
            if owner == "post":
                owner_kind = "post"
                ckey_fk = None
            else:
                if owner not in valid_ckeys:
                    continue
                owner_kind = "comment"
                ckey_fk = owner
            media_rows.append({
                "asset_id": aid,
                "post_id": pid,
                "comment_key": ckey_fk,
                "owner_kind": owner_kind,
                "ord": ord_val,
                "storage_key": norm_path,
                "source_url": normalize_empty(src_url),
                "width": None,
                "height": None,
            })
            path_to_asset.setdefault(norm_path, (aid, ckey_fk))

        # Listings from rules_extract
        occ_counts: dict[tuple[str, str, str, str, str], int] = {}
        for l in extracted_listings:
            extract_src = l.get("source") or None
            if extract_src not in VALID_EXTRACT_SOURCES:
                extract_src = None
            item_label = normalize_empty(l.get("item_label"))
            price_thb = l.get("price")
            evidence = normalize_empty(l.get("evidence"))
            grid_slot = normalize_empty(l.get("grid"))

            sig = (
                extract_src or "",
                item_label or "",
                "" if price_thb is None else str(price_thb),
                evidence or "",
                grid_slot or "",
            )
            occ_idx = occ_counts.get(sig, 0)
            occ_counts[sig] = occ_idx + 1

            lkey = make_listing_key(pid, extract_src, item_label, price_thb, evidence, grid_slot, occ_idx)

            img_list = [normalize_path(x) for x in (l.get("images") or "").split() if x.strip()]
            primary_asset_id = None
            comment_key_fk = None
            matched_cache = None
            for img_p in img_list:
                if img_p in path_to_asset and primary_asset_id is None:
                    primary_asset_id, comment_key_fk = path_to_asset[img_p]
                if img_p in card_id_cache and matched_cache is None:
                    matched_cache = card_id_cache[img_p]

            if comment_key_fk is None and extract_src in ("seller_comment", "auction_item") and evidence:
                comment_key_fk = seller_comment_by_text.get(evidence[:60])

            card_id = None
            id_method = None
            id_score = None
            id_version = None
            if matched_cache is not None:
                card_id = matched_cache["card_id"]
                id_method = matched_cache["id_method"]
                id_score = matched_cache["id_score"]
                id_version = matched_cache["id_version"]
                if card_id is None:
                    neg_cache_hits += 1

            print_lang = normalize_empty(l.get("language"))
            if print_lang not in VALID_LANGS:
                print_lang = None

            product_type = normalize_empty(l.get("product_type")) or "single_or_unknown"
            if product_type not in VALID_PRODUCT_TYPES:
                product_type = "single_or_unknown"

            price_type = normalize_empty(l.get("price_type")) or "asking"
            if price_type not in VALID_PRICE_TYPES:
                price_type = "asking"

            status = normalize_empty(l.get("status")) or "available"
            if status not in VALID_STATUSES:
                status = "available"

            grading = normalize_empty(l.get("grading")) or "RAW"
            crop_focus = json.dumps(l["m"]) if isinstance(l.get("m"), dict) else None

            listings_rows.append({
                "listing_key": lkey,
                "post_id": pid,
                "comment_key": comment_key_fk if comment_key_fk in valid_ckeys else None,
                "card_id": card_id,
                "primary_asset_id": primary_asset_id,
                "seller_user_id": None,
                "item_label": item_label,
                "raw_name_text": normalize_empty(l.get("name_text")),
                "product_type": product_type,
                "print_lang": print_lang,
                "lang_source": "text" if print_lang else None,
                "grading": grading,
                "card_number_raw": normalize_empty(l.get("card_number")),
                "price_thb": price_thb,
                "price_type": price_type,
                "status": status,
                "buyer_or_bidder_name": normalize_empty(l.get("top_bidder_or_buyer")),
                "n_bids": max(0, int(l.get("n_bids") or 0)),
                "extract_source": extract_src,
                "evidence_text": evidence,
                "grid_slot": grid_slot,
                "crop_focus": crop_focus,
                "id_method": id_method,
                "id_score": id_score,
                "id_version": id_version,
                "is_active": status in ("available", "reserved", "auction_open"),
            })

    fb_comments = comments_depth0 + comments_replies
    return {
        "facebook_groups": list(groups_map.values()),
        "fb_posts": posts_rows,
        "fb_comments": fb_comments,
        "media_assets": media_rows,
        "card_listings": listings_rows,
        "stats": {
            "groups": len(groups_map),
            "posts": len(posts_rows),
            "comments": len(comments_depth0),
            "replies": len(comments_replies),
            "media_assets": len(media_rows),
            "listings": len(listings_rows),
            "identified_listings": sum(1 for x in listings_rows if x["card_id"] is not None),
            "negative_cached_hits": neg_cache_hits,
        },
    }


def write_to_postgres(dataset: dict[str, Any], database_url: str) -> None:
    """Upsert migrated SQLite dataset into PostgreSQL in FK-safe order."""
    from db import pg_connect  # Imported lazily so --dry-run uses stdlib only

    with pg_connect.connect(database_url) as conn:
        with conn.cursor() as cur:
            cur.executemany(
                """
                INSERT INTO facebook_groups (group_id, group_name, group_url, is_active)
                VALUES (%(group_id)s, %(group_name)s, %(group_url)s, %(is_active)s)
                ON CONFLICT (group_id) DO NOTHING
                """,
                dataset["facebook_groups"],
            )

            cur.executemany(
                """
                INSERT INTO fb_posts (
                    post_id, group_id, post_url, post_author, post_text, post_type,
                    price_location, auction_end_at, first_seen_at, last_scraped_at, last_full_at,
                    n_comments, fb_comment_count, feed_comment_count, img_version,
                    images_hidden_count, text_ok, is_unavailable, is_pilot
                ) VALUES (
                    %(post_id)s, %(group_id)s, %(post_url)s, %(post_author)s, %(post_text)s, %(post_type)s,
                    %(price_location)s, %(auction_end_at)s, %(first_seen_at)s, %(last_scraped_at)s, %(last_full_at)s,
                    %(n_comments)s, %(fb_comment_count)s, %(feed_comment_count)s, %(img_version)s,
                    %(images_hidden_count)s, %(text_ok)s, %(is_unavailable)s, %(is_pilot)s
                )
                ON CONFLICT (post_id) DO UPDATE SET
                    post_author = COALESCE(EXCLUDED.post_author, fb_posts.post_author),
                    post_text = EXCLUDED.post_text,
                    post_type = EXCLUDED.post_type,
                    price_location = EXCLUDED.price_location,
                    auction_end_at = EXCLUDED.auction_end_at,
                    last_scraped_at = EXCLUDED.last_scraped_at,
                    last_full_at = EXCLUDED.last_full_at,
                    n_comments = EXCLUDED.n_comments,
                    fb_comment_count = EXCLUDED.fb_comment_count,
                    feed_comment_count = EXCLUDED.feed_comment_count,
                    img_version = EXCLUDED.img_version,
                    images_hidden_count = EXCLUDED.images_hidden_count,
                    text_ok = EXCLUDED.text_ok,
                    is_unavailable = EXCLUDED.is_unavailable,
                    is_pilot = fb_posts.is_pilot OR EXCLUDED.is_pilot
                """,
                dataset["fb_posts"],
            )

            # depth=0 comments precede replies inside dataset['fb_comments']
            cur.executemany(
                """
                INSERT INTO fb_comments (
                    comment_key, post_id, fb_comment_id, parent_comment_key, kind, depth, ord,
                    author, raw_label, comment_text, first_seen_at, last_seen_at
                ) VALUES (
                    %(comment_key)s, %(post_id)s, %(fb_comment_id)s, %(parent_comment_key)s,
                    %(kind)s, %(depth)s, %(ord)s, %(author)s, %(raw_label)s,
                    %(comment_text)s, %(first_seen_at)s, %(last_seen_at)s
                )
                ON CONFLICT (comment_key) DO UPDATE SET
                    parent_comment_key = COALESCE(EXCLUDED.parent_comment_key, fb_comments.parent_comment_key),
                    ord = EXCLUDED.ord,
                    author = COALESCE(EXCLUDED.author, fb_comments.author),
                    comment_text = EXCLUDED.comment_text,
                    last_seen_at = EXCLUDED.last_seen_at
                """,
                dataset["fb_comments"],
            )

            cur.executemany(
                """
                INSERT INTO media_assets (
                    asset_id, post_id, comment_key, owner_kind, ord,
                    storage_key, source_url, width, height
                ) VALUES (
                    %(asset_id)s, %(post_id)s, %(comment_key)s, %(owner_kind)s, %(ord)s,
                    %(storage_key)s, %(source_url)s, %(width)s, %(height)s
                )
                ON CONFLICT (asset_id) DO UPDATE SET
                    storage_key = EXCLUDED.storage_key,
                    source_url = COALESCE(EXCLUDED.source_url, media_assets.source_url)
                """,
                dataset["media_assets"],
            )

            # Ensure card_id references an existing catalog row before inserting
            cur.execute("SELECT card_id FROM cards")
            known_cards = {r[0] for r in cur.fetchall()}
            listings_params = []
            for l in dataset["card_listings"]:
                row = dict(l)
                if row["card_id"] and row["card_id"] not in known_cards:
                    row["card_id"] = None
                listings_params.append(row)

            cur.executemany(
                """
                INSERT INTO card_listings (
                    listing_key, post_id, comment_key, card_id, primary_asset_id, seller_user_id,
                    item_label, raw_name_text, product_type, print_lang, lang_source, grading,
                    card_number_raw, price_thb, price_type, status, buyer_or_bidder_name, n_bids,
                    extract_source, evidence_text, grid_slot, crop_focus,
                    id_method, id_score, id_version, is_active
                ) VALUES (
                    %(listing_key)s, %(post_id)s, %(comment_key)s, %(card_id)s, %(primary_asset_id)s, %(seller_user_id)s,
                    %(item_label)s, %(raw_name_text)s, %(product_type)s, %(print_lang)s, %(lang_source)s, %(grading)s,
                    %(card_number_raw)s, %(price_thb)s, %(price_type)s, %(status)s, %(buyer_or_bidder_name)s, %(n_bids)s,
                    %(extract_source)s, %(evidence_text)s, %(grid_slot)s, %(crop_focus)s::jsonb,
                    %(id_method)s, %(id_score)s, %(id_version)s, %(is_active)s
                )
                ON CONFLICT (listing_key) DO UPDATE SET
                    card_id = COALESCE(EXCLUDED.card_id, card_listings.card_id),
                    price_thb = EXCLUDED.price_thb,
                    status = EXCLUDED.status,
                    buyer_or_bidder_name = EXCLUDED.buyer_or_bidder_name,
                    n_bids = EXCLUDED.n_bids,
                    is_active = EXCLUDED.is_active,
                    updated_at = NOW()
                """,
                listings_params,
            )
        conn.commit()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Migrate data.db + ocr.db into PostgreSQL.")
    parser.add_argument("--dry-run", action="store_true", help="Extract and validate offline without PostgreSQL.")
    parser.add_argument("--data-db", default=str(BASE_DIR / "data.db"), help="Path to SQLite data.db.")
    parser.add_argument("--ocr-db", default=str(BASE_DIR / "ocr.db"), help="Path to optional SQLite ocr.db.")
    parser.add_argument("--database-url", default=os.environ.get("DATABASE_URL", ""), help="PostgreSQL connection URI.")
    args = parser.parse_args(argv)

    data_path = Path(args.data_db)
    if not data_path.exists():
        print(f"Error: data.db not found at {data_path}", file=sys.stderr)
        return 2

    ocr_path = Path(args.ocr_db)
    data_con = sqlite3.connect(str(data_path))
    ocr_con = sqlite3.connect(str(ocr_path)) if ocr_path.exists() else None
    try:
        dataset = extract_sqlite_dataset(data_con, ocr_con)
    finally:
        data_con.close()
        if ocr_con is not None:
            ocr_con.close()

    st = dataset["stats"]
    print(
        f"[migrate_sqlite] groups={st['groups']} posts={st['posts']} comments={st['comments']} "
        f"replies={st['replies']} media_assets={st['media_assets']} listings={st['listings']} "
        f"identified={st['identified_listings']} neg_cached={st['negative_cached_hits']}"
    )
    if args.dry_run:
        print("[migrate_sqlite] --dry-run complete (stdlib only, no DB writes).")
        return 0
    if not args.database_url:
        print("Error: --database-url or DATABASE_URL is required unless --dry-run is set.", file=sys.stderr)
        return 2
    write_to_postgres(dataset, args.database_url)
    print("[migrate_sqlite] PostgreSQL migration committed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
