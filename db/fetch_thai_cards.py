# -*- coding: utf-8 -*-
"""
Fetch Thai Pokémon TCG sets & cards into PostgreSQL (or --dry-run offline check).

Sources:
  1. Primary (free keyless JSON): TCGdex v2 TH API (https://api.tcgdex.net/v2/th/sets)
  2. Secondary (HTML): asia.pokemon-card.com/th/card-search/ (--asia-html / --asia-url)

Usage:
  python -X utf8 db/fetch_thai_cards.py --dry-run --limit-sets 2
  python -X utf8 db/fetch_thai_cards.py --sets sv2a --with-details --database-url postgresql://...
  python -X utf8 db/fetch_thai_cards.py --asia-html page.html --asia-set-code SV2a --dry-run
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import unicodedata
from datetime import date
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlparse
from urllib.request import Request, urlopen

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from db.load_catalog import (  # noqa: E402
    CARD_DB_PATH,
    JP_SETS,
    NAMES_CSV_PATH,
    normalize_date,
    normalize_empty,
    normalize_rarity,
    parse_card_number_int,
    parse_species,
)

TCGDEX_TH_BASE = "https://api.tcgdex.net/v2/th"
ASIA_POKEMON_TH_BASE = "https://asia.pokemon-card.com"
USER_AGENT = "PokemonMarketplaceDB/1.0 (+https://api.tcgdex.net)"

JP_SETS_LOWER: dict[str, str] = {k.lower(): v for k, v in JP_SETS.items()}
_IMAGE_EXTENSIONS = (".png", ".webp", ".jpg", ".jpeg", ".gif")
_CARD_NUM_RE = re.compile(r"\b(\d{1,4}\s*/\s*\d{1,4}|[A-Za-z]{0,4}\d{1,4}[A-Za-z]?)\b")
_DETAIL_ID_RE = re.compile(r"/card-search/detail/(\d+)")


def http_get_text(url: str, timeout: float = 20.0) -> str:
    """Perform a polite HTTP GET request using Python stdlib urllib."""
    req = Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/json, text/html;q=0.9, */*;q=0.8",
        },
    )
    with urlopen(req, timeout=timeout) as resp:
        charset = resp.headers.get_content_charset() or "utf-8"
        return resp.read().decode(charset, errors="replace")


def http_get_json(url: str, timeout: float = 20.0) -> Any:
    """Fetch and decode JSON from a URL."""
    return json.loads(http_get_text(url, timeout=timeout))


def safe_normalize_date(val: Any) -> date | None:
    """Parse YYYY-MM-DD or YYYY/MM/DD dates; return None for empty or malformed values."""
    s = normalize_empty(val)
    if not s:
        return None
    try:
        return normalize_date(s)
    except ValueError:
        return None


def normalize_tcgdex_image_url(url: str | None) -> str | None:
    """Append /high.webp when a TCGdex image URL lacks an image file extension."""
    clean = normalize_empty(url)
    if not clean:
        return None
    path = urlparse(clean).path.lower().rstrip("/")
    if path.endswith(_IMAGE_EXTENSIONS):
        return clean
    return clean.rstrip("/") + "/high.webp"


def validate_card_id(card_id: str) -> str:
    """Ensure card_id fits VARCHAR(40) constraint."""
    clean = card_id.strip()
    if not clean or len(clean) > 40:
        raise ValueError(f"Invalid card_id length ({len(clean)}): {clean!r}")
    return clean


def resolve_set_name_en(set_code: str, fallback: str | None = None) -> str | None:
    """Lookup English set name via case-insensitive JP_SETS map."""
    if not set_code:
        return fallback
    return JP_SETS_LOWER.get(set_code.strip().lower(), fallback)


def _extract_total_cards(card_count: Any) -> int | None:
    """Return official or total card count when > 0, else None."""
    if not isinstance(card_count, dict):
        return None
    for key in ("official", "total"):
        raw = card_count.get(key)
        if raw is None or raw == "":
            continue
        try:
            val = int(raw)
        except (TypeError, ValueError):
            continue
        if val > 0:
            return val
    return None


def build_th_species_matcher(names_csv_path: Path = NAMES_CSV_PATH) -> dict[str, Any]:
    """Build longest-first Thai alias index and dexId lookup from pokemon_names.csv."""
    species_rows, alias_rows = parse_species(names_csv_path)
    by_dex = {
        s["dex_number"]: s["species_code"]
        for s in species_rows
        if s["dex_number"] is not None
    }
    alias_to_codes: dict[str, list[str]] = {}
    for al in alias_rows:
        if al["lang"] != "TH":
            continue
        alias = al["alias_name"]
        codes = alias_to_codes.setdefault(alias, [])
        if al["species_code"] not in codes:
            codes.append(al["species_code"])

    sorted_aliases = sorted(alias_to_codes.keys(), key=lambda a: (-len(a), a))
    return {
        "by_dex": by_dex,
        "alias_to_codes": alias_to_codes,
        "sorted_aliases": sorted_aliases,
    }


def match_th_species(
    name_th: str | None,
    matcher: dict[str, Any],
    dex_ids: list[int] | None = None,
) -> list[str]:
    """
    Match Thai card name against Thai species aliases using longest-first
    span-overlap guard, optionally combined with dexId values.
    """
    matched: list[str] = []
    by_dex: dict[int, str] = matcher.get("by_dex", {})
    for d in dex_ids or []:
        try:
            sc = by_dex.get(int(d))
        except (TypeError, ValueError):
            sc = None
        if sc and sc not in matched:
            matched.append(sc)

    text = normalize_empty(name_th)
    if not text:
        return matched

    n = len(text)
    used = [False] * n
    alias_to_codes: dict[str, list[str]] = matcher.get("alias_to_codes", {})
    for alias in matcher.get("sorted_aliases", ()):
        alen = len(alias)
        if alen > n:
            continue
        pos = 0
        while True:
            idx = text.find(alias, pos)
            if idx == -1:
                break
            end = idx + alen
            # Guard against overlapping shorter aliases and splitting Thai combining marks
            trailing_combining = end < n and unicodedata.category(text[end]) == "Mn"
            if not any(used[idx:end]) and not trailing_combining:
                for i in range(idx, end):
                    used[i] = True
                for code in alias_to_codes.get(alias, ()):
                    if code not in matched:
                        matched.append(code)
            pos = idx + 1

    return matched


def build_jp_lookup_from_card_db(
    card_db_path: Path = CARD_DB_PATH,
) -> dict[tuple[str, int], tuple[str, str | None, str | None]]:
    """Build (LOWER(set_code), card_number_int) -> (card_id, name_en, name_ja) from card_db.json."""
    if not card_db_path.exists():
        return {}
    raw = json.loads(card_db_path.read_text(encoding="utf-8"))
    cols = raw["cols"]
    i_id = cols.index("id")
    i_lang = cols.index("lang")
    i_set = cols.index("set")
    i_num = cols.index("num")
    i_name = cols.index("name")
    i_jname = cols.index("jname")

    lookup: dict[tuple[str, int], tuple[str, str | None, str | None]] = {}
    for rec in raw["cards"]:
        if (rec[i_lang] or "").strip() != "JP":
            continue
        sc = (rec[i_set] or "").strip().lower()
        num_int = parse_card_number_int(rec[i_num])
        if not sc or num_int is None:
            continue
        key = (sc, num_int)
        if key not in lookup:
            lookup[key] = (
                rec[i_id].strip(),
                normalize_empty(rec[i_name]),
                normalize_empty(rec[i_jname]),
            )
    return lookup


def link_canonical_jp_card(
    set_code: str,
    card_number_int: int | None,
    jp_lookup: dict[tuple[str, int], tuple[str, str | None, str | None]],
) -> tuple[str | None, str | None, str | None]:
    """Resolve (canonical_card_id, name_en, name_ja) from JP lookup."""
    if not set_code or card_number_int is None:
        return None, None, None
    hit = jp_lookup.get((set_code.strip().lower(), card_number_int))
    return hit if hit else (None, None, None)


def normalize_tcgdex_th_set(
    set_payload: dict[str, Any],
    jp_lookup: dict[tuple[str, int], tuple[str, str | None, str | None]],
    matcher: dict[str, Any],
    card_details_by_id: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Normalize a TCGdex TH set payload and its cards into schema-aligned rows."""
    set_code = normalize_empty(set_payload.get("id"))
    if not set_code:
        raise ValueError("TCGdex set payload missing 'id'")

    set_name = normalize_empty(set_payload.get("name")) or set_code
    abbr_raw = set_payload.get("abbreviation")
    if isinstance(abbr_raw, dict):
        set_abbr = normalize_empty(abbr_raw.get("official"))
    else:
        set_abbr = normalize_empty(abbr_raw)

    set_row = {
        "lang": "TH",
        "set_code": set_code,
        "set_name": set_name,
        "set_name_en": resolve_set_name_en(set_code),
        "set_abbreviation": set_abbr,
        "total_cards": _extract_total_cards(set_payload.get("cardCount")),
        "release_date": safe_normalize_date(set_payload.get("releaseDate")),
        "source": "tcgdex_th",
    }

    details_map = card_details_by_id or {}
    cards_rows: list[dict[str, Any]] = []
    card_species_rows: list[tuple[str, str]] = []
    seen_cs: set[tuple[str, str]] = set()

    for raw_card in set_payload.get("cards") or []:
        raw_id = normalize_empty(raw_card.get("id"))
        local_id = normalize_empty(raw_card.get("localId"))
        name_th = normalize_empty(raw_card.get("name"))
        if not raw_id or not local_id or not name_th:
            continue

        try:
            card_id = validate_card_id(f"th:{raw_id}")
        except ValueError as exc:
            print(f"[fetch_thai_cards] Warning: skipping card ({exc})", file=sys.stderr)
            continue

        detail = details_map.get(raw_id) or {}
        card_num_int = parse_card_number_int(local_id)
        canonical_id, name_en, name_ja = link_canonical_jp_card(
            set_code, card_num_int, jp_lookup
        )
        image_url = normalize_tcgdex_image_url(detail.get("image") or raw_card.get("image"))
        rarity = normalize_rarity(detail.get("rarity") or raw_card.get("rarity"))
        dex_ids = detail.get("dexId") or raw_card.get("dexId") or []

        cards_rows.append({
            "card_id": card_id,
            "lang": "TH",
            "set_code": set_code,
            "card_number": local_id,
            "card_number_int": card_num_int,
            "name_en": name_en,
            "name_ja": name_ja,
            "name_th": name_th,
            "rarity": rarity,
            "image_url": image_url,
            "canonical_card_id": canonical_id,
        })

        for sc in match_th_species(name_th, matcher, dex_ids=dex_ids):
            pair = (card_id, sc)
            if pair not in seen_cs:
                seen_cs.add(pair)
                card_species_rows.append(pair)

    return {
        "card_set": set_row,
        "cards": cards_rows,
        "card_species": card_species_rows,
    }


class _AsiaThHtmlParser(HTMLParser):
    """Stdlib HTML parser for asia.pokemon-card.com/th/card-search/ markup."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.items: list[dict[str, Any]] = []
        self.page_title: str = ""
        self._in_title_tag = False
        self._title_buf: list[str] = []

        self._cur_item: dict[str, Any] | None = None
        self._item_depth = 0
        self._item_tag: str | None = None
        self._capture_role: str | None = None
        self._role_depth = 0

    @staticmethod
    def _attr_dict(attrs: list[tuple[str, str | None]]) -> dict[str, str]:
        return {k.lower(): (v or "") for k, v in attrs}

    def _start_item(self, tag: str, href: str = "", title: str = "") -> None:
        self._cur_item = {
            "href": href,
            "title": title,
            "name_parts": [],
            "number_parts": [],
            "all_parts": [],
            "img_url": "",
            "img_alt": "",
        }
        self._item_tag = tag
        self._item_depth = 1

    def _finish_item(self) -> None:
        if self._cur_item is not None:
            self.items.append(self._cur_item)
        self._cur_item = None
        self._item_tag = None
        self._item_depth = 0
        self._capture_role = None
        self._role_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        ad = self._attr_dict(attrs)
        cls = ad.get("class", "").lower()

        if t in ("h1", "title") and self._cur_item is None and not self.page_title:
            self._in_title_tag = True
            self._title_buf = []

        if self._cur_item is None:
            href = ad.get("href", "")
            is_card_container = (
                (t in ("li", "article", "div") and any(k in cls for k in ("card", "item")))
                or (t == "a" and "/card-search/detail/" in href)
            )
            if is_card_container:
                self._start_item(t, href=href, title=ad.get("title", ""))
                return
        else:
            if t == self._item_tag:
                self._item_depth += 1

            if t == "a" and not self._cur_item["href"] and ad.get("href"):
                self._cur_item["href"] = ad["href"]
            if t == "a" and not self._cur_item["title"] and ad.get("title"):
                self._cur_item["title"] = ad["title"]

            if t == "img":
                src = ad.get("data-src") or ad.get("data-original") or ad.get("src") or ""
                if src and not self._cur_item["img_url"]:
                    self._cur_item["img_url"] = src
                if ad.get("alt") and not self._cur_item["img_alt"]:
                    self._cur_item["img_alt"] = ad["alt"]

            if self._capture_role is not None:
                self._role_depth += 1
            elif any(k in cls for k in ("number", "num", "collector")):
                self._capture_role = "number"
                self._role_depth = 1
            elif any(k in cls for k in ("name", "title")):
                self._capture_role = "name"
                self._role_depth = 1

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if self._in_title_tag and t in ("h1", "title"):
            self._in_title_tag = False
            candidate = normalize_empty(" ".join(self._title_buf))
            if candidate and not self.page_title:
                self.page_title = candidate

        if self._cur_item is not None:
            if self._capture_role is not None:
                self._role_depth -= 1
                if self._role_depth <= 0:
                    self._capture_role = None
                    self._role_depth = 0

            if t == self._item_tag:
                self._item_depth -= 1
                if self._item_depth <= 0:
                    self._finish_item()

    def handle_data(self, data: str) -> None:
        if self._in_title_tag:
            self._title_buf.append(data)
        if self._cur_item is not None:
            txt = data.strip()
            if not txt:
                return
            self._cur_item["all_parts"].append(txt)
            if self._capture_role == "name":
                self._cur_item["name_parts"].append(txt)
            elif self._capture_role == "number":
                self._cur_item["number_parts"].append(txt)


def parse_asia_th_html(
    html: str,
    set_code: str,
    set_name: str = "",
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """
    Parse asia.pokemon-card.com/th/card-search/ HTML into (set_row, card_rows).

    Each card dict contains at least:
      card_id, card_number, card_number_int, name_th, image_url, set_code, lang
    """
    clean_set_code = normalize_empty(set_code)
    if not clean_set_code:
        raise ValueError("set_code is required for parse_asia_th_html")

    parser = _AsiaThHtmlParser()
    parser.feed(html or "")
    parser.close()

    resolved_set_name = (
        normalize_empty(set_name)
        or normalize_empty(parser.page_title)
        or clean_set_code
    )

    card_rows: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    inferred_total: int | None = None

    for item in parser.items:
        href = item["href"]
        if not href and not item["img_url"] and not item["name_parts"]:
            continue

        detail_match = _DETAIL_ID_RE.search(href)
        detail_id = detail_match.group(1) if detail_match else ""

        num_text = normalize_empty(" ".join(item["number_parts"]))
        if not num_text:
            joined = " ".join(item["all_parts"])
            m = _CARD_NUM_RE.search(joined)
            num_text = m.group(1) if m else detail_id

        name_th = (
            normalize_empty(" ".join(item["name_parts"]))
            or normalize_empty(item["img_alt"])
            or normalize_empty(item["title"])
        )
        if not name_th or not num_text:
            continue

        clean_num = re.sub(r"\s+", "", num_text)
        if "/" in clean_num:
            local_part, total_part = clean_num.split("/", 1)
            if total_part.isdigit() and int(total_part) > 0 and inferred_total is None:
                inferred_total = int(total_part)
        else:
            local_part = clean_num

        raw_cid = f"th:{clean_set_code}-{local_part or detail_id}"
        if len(raw_cid) > 40:
            raw_cid = raw_cid[:40]
        if raw_cid in seen_ids:
            continue
        seen_ids.add(raw_cid)

        raw_img = normalize_empty(item["img_url"])
        image_url = (
            urljoin(ASIA_POKEMON_TH_BASE, raw_img)
            if raw_img and raw_img.startswith("/")
            else raw_img
        )

        card_rows.append({
            "card_id": raw_cid,
            "lang": "TH",
            "set_code": clean_set_code,
            "card_number": clean_num,
            "card_number_int": parse_card_number_int(clean_num),
            "name_en": None,
            "name_ja": None,
            "name_th": name_th,
            "rarity": None,
            "image_url": image_url,
            "canonical_card_id": None,
        })

    set_row = {
        "lang": "TH",
        "set_code": clean_set_code,
        "set_name": resolved_set_name,
        "set_name_en": resolve_set_name_en(clean_set_code),
        "set_abbreviation": clean_set_code.upper(),
        "total_cards": inferred_total,
        "release_date": None,
        "source": "asia_pokemon_th",
    }
    return set_row, card_rows


def enrich_asia_cards(
    set_row: dict[str, Any],
    card_rows: list[dict[str, Any]],
    jp_lookup: dict[tuple[str, int], tuple[str, str | None, str | None]],
    matcher: dict[str, Any],
) -> dict[str, Any]:
    """Attach JP canonical links and Thai species matches to parsed Asia TH cards."""
    card_species_rows: list[tuple[str, str]] = []
    seen_cs: set[tuple[str, str]] = set()
    for card in card_rows:
        canonical_id, name_en, name_ja = link_canonical_jp_card(
            card["set_code"], card["card_number_int"], jp_lookup
        )
        card["canonical_card_id"] = canonical_id
        card["name_en"] = name_en
        card["name_ja"] = name_ja
        for sc in match_th_species(card["name_th"], matcher):
            pair = (card["card_id"], sc)
            if pair not in seen_cs:
                seen_cs.add(pair)
                card_species_rows.append(pair)

    return {
        "card_set": set_row,
        "cards": card_rows,
        "card_species": card_species_rows,
    }


def fetch_tcgdex_th_catalog(
    sets_filter: list[str] | None = None,
    all_sets: bool = False,
    limit_sets: int = 5,
    with_details: bool = False,
    delay: float = 0.15,
    jp_lookup: dict[tuple[str, int], tuple[str, str | None, str | None]] | None = None,
    matcher: dict[str, Any] | None = None,
    get_json: Any = None,
) -> dict[str, Any]:
    """Fetch Thai sets & cards from TCGdex v2 TH API and normalize them."""
    getter = get_json or http_get_json
    resolved_matcher = matcher if matcher is not None else build_th_species_matcher()
    resolved_jp = jp_lookup if jp_lookup is not None else {}

    if sets_filter:
        target_set_ids = [s.strip() for s in sets_filter if s.strip()]
    else:
        sets_list = getter(f"{TCGDEX_TH_BASE}/sets") or []
        all_ids = [s["id"] for s in sets_list if isinstance(s, dict) and s.get("id")]
        target_set_ids = all_ids if all_sets else all_ids[: max(0, limit_sets)]

    card_sets_rows: list[dict[str, Any]] = []
    cards_rows: list[dict[str, Any]] = []
    card_species_rows: list[tuple[str, str]] = []
    seen_cs: set[tuple[str, str]] = set()

    for idx, sid in enumerate(target_set_ids):
        if idx > 0 and delay > 0:
            time.sleep(delay)
        try:
            set_payload = getter(f"{TCGDEX_TH_BASE}/sets/{sid}")
        except (HTTPError, URLError, ValueError) as exc:
            print(f"[fetch_thai_cards] Warning: failed to fetch set {sid}: {exc}", file=sys.stderr)
            continue

        details_by_id: dict[str, dict[str, Any]] = {}
        if with_details:
            for c in set_payload.get("cards") or []:
                raw_id = normalize_empty(c.get("id"))
                if not raw_id:
                    continue
                if delay > 0:
                    time.sleep(delay)
                try:
                    details_by_id[raw_id] = getter(f"{TCGDEX_TH_BASE}/cards/{raw_id}")
                except (HTTPError, URLError, ValueError) as exc:
                    print(
                        f"[fetch_thai_cards] Warning: failed card detail {raw_id}: {exc}",
                        file=sys.stderr,
                    )

        norm = normalize_tcgdex_th_set(
            set_payload,
            jp_lookup=resolved_jp,
            matcher=resolved_matcher,
            card_details_by_id=details_by_id,
        )
        card_sets_rows.append(norm["card_set"])
        cards_rows.extend(norm["cards"])
        for pair in norm["card_species"]:
            if pair not in seen_cs:
                seen_cs.add(pair)
                card_species_rows.append(pair)

    return {
        "card_sets": card_sets_rows,
        "cards": cards_rows,
        "card_species": card_species_rows,
    }


def load_jp_lookup_from_postgres(
    database_url: str,
) -> dict[tuple[str, int], tuple[str, str | None, str | None]]:
    """Query existing JP cards from PostgreSQL for FK-safe canonical_card_id linking."""
    from db import pg_connect  # Lazy import so offline/--dry-run stays stdlib-only

    lookup: dict[tuple[str, int], tuple[str, str | None, str | None]] = {}
    with pg_connect.connect(database_url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT c.card_id, LOWER(cs.set_code), c.card_number_int, c.name_en, c.name_ja
                FROM cards c
                JOIN card_sets cs ON cs.set_id = c.set_id
                WHERE cs.lang = 'JP' AND c.card_number_int IS NOT NULL
                ORDER BY c.card_id
                """
            )
            for card_id, set_code_low, num_int, name_en, name_ja in cur.fetchall():
                key = (set_code_low, num_int)
                if key not in lookup:
                    lookup[key] = (card_id, name_en, name_ja)
    return lookup


def upsert_thai_catalog_to_postgres(
    catalog: dict[str, Any],
    database_url: str,
) -> dict[str, int]:
    """Idempotently upsert TH card_sets, cards, and card_species into PostgreSQL."""
    from db import pg_connect  # Lazy import so offline/--dry-run stays stdlib-only

    with pg_connect.connect(database_url) as conn:
        with conn.cursor() as cur:
            if catalog["card_sets"]:
                cur.executemany(
                    """
                    INSERT INTO card_sets (
                        lang, set_code, set_name, set_name_en,
                        set_abbreviation, total_cards, release_date, source
                    ) VALUES (
                        %(lang)s, %(set_code)s, %(set_name)s, %(set_name_en)s,
                        %(set_abbreviation)s, %(total_cards)s, %(release_date)s, %(source)s
                    )
                    ON CONFLICT (lang, set_code) DO UPDATE SET
                        set_name = EXCLUDED.set_name,
                        set_name_en = COALESCE(EXCLUDED.set_name_en, card_sets.set_name_en),
                        set_abbreviation = COALESCE(EXCLUDED.set_abbreviation, card_sets.set_abbreviation),
                        total_cards = COALESCE(EXCLUDED.total_cards, card_sets.total_cards),
                        release_date = COALESCE(EXCLUDED.release_date, card_sets.release_date),
                        source = COALESCE(EXCLUDED.source, card_sets.source)
                    """,
                    catalog["card_sets"],
                )

            cur.execute("SELECT lang, set_code, set_id FROM card_sets WHERE lang = 'TH'")
            set_id_map = {(lang, code): sid for lang, code, sid in cur.fetchall()}

            card_params = [
                {
                    "card_id": c["card_id"],
                    "set_id": set_id_map[(c["lang"], c["set_code"])],
                    "card_number": c["card_number"],
                    "card_number_int": c["card_number_int"],
                    "name_en": c["name_en"],
                    "name_ja": c["name_ja"],
                    "name_th": c["name_th"],
                    "rarity": c["rarity"],
                    "image_url": c["image_url"],
                    "canonical_card_id": c["canonical_card_id"],
                }
                for c in catalog["cards"]
                if (c["lang"], c["set_code"]) in set_id_map
            ]
            if card_params:
                cur.executemany(
                    """
                    INSERT INTO cards (
                        card_id, set_id, card_number, card_number_int,
                        name_en, name_ja, name_th, rarity, image_url, canonical_card_id
                    ) VALUES (
                        %(card_id)s, %(set_id)s, %(card_number)s, %(card_number_int)s,
                        %(name_en)s, %(name_ja)s, %(name_th)s, %(rarity)s, %(image_url)s, %(canonical_card_id)s
                    )
                    ON CONFLICT (card_id) DO UPDATE SET
                        set_id = EXCLUDED.set_id,
                        card_number = EXCLUDED.card_number,
                        card_number_int = EXCLUDED.card_number_int,
                        name_en = COALESCE(EXCLUDED.name_en, cards.name_en),
                        name_ja = COALESCE(EXCLUDED.name_ja, cards.name_ja),
                        name_th = COALESCE(EXCLUDED.name_th, cards.name_th),
                        rarity = COALESCE(EXCLUDED.rarity, cards.rarity),
                        image_url = COALESCE(EXCLUDED.image_url, cards.image_url),
                        canonical_card_id = COALESCE(EXCLUDED.canonical_card_id, cards.canonical_card_id)
                    """,
                    card_params,
                )

            cur.execute("SELECT species_code FROM pokemon_species")
            valid_species = {row[0] for row in cur.fetchall()}
            cs_params = [
                (cid, sc)
                for cid, sc in catalog["card_species"]
                if sc in valid_species
            ]
            if cs_params:
                cur.executemany(
                    """
                    INSERT INTO card_species (card_id, species_code)
                    VALUES (%s, %s)
                    ON CONFLICT (card_id, species_code) DO NOTHING
                    """,
                    cs_params,
                )
        conn.commit()

    return {
        "card_sets": len(catalog["card_sets"]),
        "cards": len(card_params),
        "card_species": len(cs_params),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Fetch Thai Pokémon TCG catalog into PostgreSQL.")
    parser.add_argument("--sets", default="", help="Comma-separated TCGdex TH set IDs (e.g. sv2a,sv3).")
    parser.add_argument("--all-sets", action="store_true", help="Fetch all TH sets from TCGdex.")
    parser.add_argument("--limit-sets", type=int, default=5, help="Max sets when neither --sets nor --all-sets.")
    parser.add_argument("--with-details", action="store_true", help="Fetch per-card rarity & dexId from TCGdex.")
    parser.add_argument("--asia-html", default="", help="Local HTML file from asia.pokemon-card.com/th.")
    parser.add_argument("--asia-set-code", default="", help="Set code for --asia-html or --asia-url.")
    parser.add_argument("--asia-url", default="", help="Polite URL fetch for asia.pokemon-card.com/th.")
    parser.add_argument("--delay", type=float, default=0.15, help="Delay in seconds between HTTP requests.")
    parser.add_argument("--dry-run", action="store_true", help="Fetch & normalize without writing to PostgreSQL.")
    parser.add_argument("--database-url", default=os.environ.get("DATABASE_URL", ""), help="PostgreSQL DSN.")
    args = parser.parse_args(argv)

    if not args.dry_run and not args.database_url:
        print("Error: --database-url or DATABASE_URL is required unless --dry-run is set.", file=sys.stderr)
        return 2

    matcher = build_th_species_matcher()
    if args.database_url and not args.dry_run:
        jp_lookup = load_jp_lookup_from_postgres(args.database_url)
    else:
        jp_lookup = build_jp_lookup_from_card_db()

    if args.asia_html or args.asia_url:
        if not args.asia_set_code:
            print("Error: --asia-set-code is required with --asia-html or --asia-url.", file=sys.stderr)
            return 2
        html_text = (
            Path(args.asia_html).read_text(encoding="utf-8", errors="replace")
            if args.asia_html
            else http_get_text(args.asia_url)
        )
        set_row, card_rows = parse_asia_th_html(html_text, set_code=args.asia_set_code)
        enriched = enrich_asia_cards(set_row, card_rows, jp_lookup=jp_lookup, matcher=matcher)
        catalog = {
            "card_sets": [enriched["card_set"]],
            "cards": enriched["cards"],
            "card_species": enriched["card_species"],
        }
    else:
        sets_filter = [s.strip() for s in args.sets.split(",") if s.strip()] if args.sets else None
        catalog = fetch_tcgdex_th_catalog(
            sets_filter=sets_filter,
            all_sets=args.all_sets,
            limit_sets=args.limit_sets,
            with_details=args.with_details,
            delay=args.delay,
            jp_lookup=jp_lookup,
            matcher=matcher,
        )

    linked_count = sum(1 for c in catalog["cards"] if c.get("canonical_card_id"))
    print(
        f"[fetch_thai_cards] sets={len(catalog['card_sets'])} cards={len(catalog['cards'])} "
        f"canonical_linked={linked_count} card_species={len(catalog['card_species'])}"
    )
    if args.dry_run:
        print("[fetch_thai_cards] --dry-run complete (no DB writes).")
        return 0

    counts = upsert_thai_catalog_to_postgres(catalog, args.database_url)
    print(
        f"[fetch_thai_cards] PostgreSQL upserted: sets={counts['card_sets']} "
        f"cards={counts['cards']} card_species={counts['card_species']}."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
