# -*- coding: utf-8 -*-
"""
Load Pokémon TCG catalog data into PostgreSQL (or run offline --dry-run validation).

Reads:
  - card_db.json        (34,579 cards across JP & EN sets)
  - pokemon_names.csv   (1,025 Pokémon species + 11 trainers t1..t11)
  - card_names_th.json  (1,140 JP -> TH official card names)

Usage:
  python -X utf8 db/load_catalog.py --dry-run
  python -X utf8 db/load_catalog.py --database-url postgresql://... --limit 500
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
import unicodedata
from datetime import date
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from card_id import JP_SETS  # noqa: E402

CARD_DB_PATH = BASE_DIR / "card_db.json"
NAMES_CSV_PATH = BASE_DIR / "pokemon_names.csv"
CARDS_TH_PATH = BASE_DIR / "card_names_th.json"

# Mirror kana() normalization from card_names.py (kept inline so ETL stays self-contained)
_KANA_FIX = str.maketrans("ァィゥェォッャュョヮヵヶ二口力工夕卜八", "アイウエオツヤユヨワカケニロカエタトハ")

_KEEP_UPPER_TOKENS = {"ACE", "SPEC", "VMAX", "VSTAR", "GX", "EX", "BREAK", "LV.X", "LEGEND", "RGB"}
_KEEP_EXACT_TOKENS = {"ex"}
_SOURCE_HOST_MAP = {
    "images.pokemontcg.io": "pokemontcg.io",
    "images.scrydex.com": "scrydex",
}


def kana(text: str | None) -> str:
    """Normalize Japanese text to dakuten-free katakana for fallback matching."""
    s = unicodedata.normalize("NFKD", text or "")
    s = "".join(chr(ord(c) + 0x60) if "ぁ" <= c <= "ゖ" else c for c in s)
    s = s.translate(_KANA_FIX)
    s = re.sub(r"[\u3099\u309a\u309b\u309c\s\u30fb\uff65.]", "", s)
    return s.replace("ヴ", "ウ")


def normalize_empty(val: str | None) -> str | None:
    """Convert empty/whitespace-only strings to None (SQL NULL)."""
    if val is None:
        return None
    s = str(val).strip()
    return s if s else None


def normalize_date(val: str | None) -> date | None:
    """Parse YYYY-MM-DD or YYYY/MM/DD dates; return None for empty strings."""
    s = normalize_empty(val)
    if not s:
        return None
    return date.fromisoformat(s.replace("/", "-"))


def normalize_rarity(val: str | None) -> str | None:
    """Normalize rarity strings: empty or 'None' -> None, and consistent Title Case."""
    s = normalize_empty(val)
    if not s or s.lower() == "none":
        return None
    if "_" in s:
        s = s.replace("_", " ")
        tokens = []
        for tok in s.split():
            up = tok.upper()
            if up in _KEEP_UPPER_TOKENS:
                tokens.append(up)
            else:
                tokens.append(tok.capitalize())
        return " ".join(tokens)

    tokens = []
    for tok in s.split():
        if tok in _KEEP_EXACT_TOKENS:
            tokens.append(tok)
        elif tok.upper() in _KEEP_UPPER_TOKENS and tok.isupper():
            tokens.append(tok.upper())
        elif tok.isupper() and len(tok) <= 5:
            tokens.append(tok)
        else:
            tokens.append(tok[0].upper() + tok[1:])
    return " ".join(tokens)


def parse_card_number_int(num: str | None) -> int | None:
    """Extract leading integer from card numbers like '201', '096', 'SV-P 120'."""
    m = re.match(r"\D*0*(\d+)", str(num or ""))
    return int(m.group(1)) if m else None


def derive_set_source(lang: str, img_urls: list[str]) -> str:
    """Derive card_sets.source from the image URL host (or 'tcgdex' for JP sets without URLs)."""
    for url in img_urls:
        if url:
            host = (urlparse(url).hostname or "").lower()
            if host in _SOURCE_HOST_MAP:
                return _SOURCE_HOST_MAP[host]
            if host:
                return host
    return "tcgdex" if lang == "JP" else "unknown"


def load_th_name_maps(path: Path = CARDS_TH_PATH) -> tuple[dict[str, str], dict[str, str]]:
    """Return (exact_map, kana_map) from card_names_th.json with '[ซัพพอร์ต]' stripped."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    exact_map: dict[str, str] = {}
    kana_map: dict[str, str] = {}
    for jp_name, th_name in raw.items():
        clean_th = re.sub(r"\s*\[ซัพพอร์ต\]\s*", "", th_name or "").strip()
        if not clean_th:
            continue
        exact_map[jp_name.strip()] = clean_th
        k = kana(jp_name)
        if k and k not in kana_map:
            kana_map[k] = clean_th
    return exact_map, kana_map


def lookup_th_name(
    name_ja: str | None,
    exact_map: dict[str, str],
    kana_map: dict[str, str],
) -> str | None:
    """Resolve Thai card name from JP name: exact match first, then kana() fallback."""
    if not name_ja:
        return None
    if name_ja in exact_map:
        return exact_map[name_ja]
    return kana_map.get(kana(name_ja))


def parse_species(path: Path = NAMES_CSV_PATH) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Parse pokemon_names.csv into pokemon_species and species_aliases rows."""
    species_rows: list[dict[str, Any]] = []
    alias_rows: list[dict[str, Any]] = []
    seen_aliases: set[tuple[str, str, str]] = set()

    with path.open("r", encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            raw_id = (row.get("id") or "").strip()
            if not raw_id:
                continue
            if raw_id.isdigit():
                dex_num = int(raw_id)
                species_code = f"p{dex_num:04d}"
                entity_kind = "pokemon"
            elif re.fullmatch(r"t\d+", raw_id):
                dex_num = None
                species_code = raw_id
                entity_kind = "trainer"
            else:
                continue

            name_en = normalize_empty(row.get("en"))
            name_ja = normalize_empty(row.get("ja"))
            name_roma = normalize_empty(row.get("roma"))
            if not name_en:
                continue

            species_rows.append({
                "species_code": species_code,
                "dex_number": dex_num,
                "entity_kind": entity_kind,
                "name_en": name_en,
                "name_ja": name_ja,
                "name_romaji": name_roma,
            })

            def add_alias(lang: str, alias: str | None, is_official: bool) -> None:
                clean = normalize_empty(alias)
                if not clean:
                    return
                key = (species_code, lang, clean)
                if key in seen_aliases:
                    return
                seen_aliases.add(key)
                alias_rows.append({
                    "species_code": species_code,
                    "lang": lang,
                    "alias_name": clean,
                    "is_official": is_official,
                })

            add_alias("EN", name_en, True)
            add_alias("JP", name_ja, True)
            add_alias("RM", name_roma, True)

            th_parts = [p.strip() for p in (row.get("th") or "").split("|") if p.strip()]
            for idx, th_alias in enumerate(th_parts):
                add_alias("TH", th_alias, idx == 0)

    return species_rows, alias_rows


def _build_species_matchers(species_rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Precompile JP and EN matchers for backfilling card_species when card.dex is empty."""
    by_dex = {s["dex_number"]: s["species_code"] for s in species_rows if s["dex_number"] is not None}

    # Sort longest-first so compound names (e.g. パモット) match before prefixes (パモ)
    ja_pokemon = sorted(
        [(s["species_code"], s["name_ja"]) for s in species_rows if s["entity_kind"] == "pokemon" and s["name_ja"]],
        key=lambda x: -len(x[1]),
    )
    ja_trainers = sorted(
        [(s["species_code"], s["name_ja"]) for s in species_rows if s["entity_kind"] == "trainer" and s["name_ja"]],
        key=lambda x: -len(x[1]),
    )
    en_all = sorted(
        [(s["species_code"], s["name_en"]) for s in species_rows if s["name_en"]],
        key=lambda x: -len(x[1]),
    )

    # Katakana boundary prevents 2-char names (e.g. ピィ, パモ, カイ) from matching inside longer words
    ja_poke_patterns = [
        (code, ja, re.compile(r"(?<![ァ-ヶー])" + re.escape(ja) + r"(?![ァ-ヶー])"))
        for code, ja in ja_pokemon
    ]
    ja_trainer_patterns = [
        (code, ja, re.compile(r"(?:^|(?<![ァ-ヶー]))" + re.escape(ja) + r"(?:$|の|(?![ァ-ヶー]))"))
        for code, ja in ja_trainers
    ]
    en_patterns = [
        (code, re.compile(r"(?<![A-Za-z])" + re.escape(en) + r"(?:['’]s|(?![A-Za-z]))", re.I))
        for code, en in en_all
    ]
    return {
        "by_dex": by_dex,
        "ja_poke_patterns": ja_poke_patterns,
        "ja_trainer_patterns": ja_trainer_patterns,
        "en_patterns": en_patterns,
    }


def _match_species_from_names(
    name_en: str | None,
    name_ja: str | None,
    matchers: dict[str, Any],
) -> list[str]:
    """Infer species_code(s) from card EN/JA names when dex=[] in card_db.json."""
    matched: list[str] = []
    if name_ja:
        for code, _, pat in matchers["ja_trainer_patterns"]:
            if pat.search(name_ja) and code not in matched:
                matched.append(code)
        ja_candidates = [name_ja]
        stripped_ja = re.sub(r"^(?:メガ|アローラ|ガラル|ヒスイ|パルデア)\s*", "", name_ja)
        if stripped_ja != name_ja:
            ja_candidates.append(stripped_ja)
        for cand in ja_candidates:
            for code, ja, pat in matchers["ja_poke_patterns"]:
                if ja in cand and pat.search(cand) and code not in matched:
                    matched.append(code)
    if not matched and name_en:
        for code, pat in matchers["en_patterns"]:
            if pat.search(name_en) and code not in matched:
                matched.append(code)
    return matched


def parse_catalog(
    card_db_path: Path = CARD_DB_PATH,
    names_csv_path: Path = NAMES_CSV_PATH,
    cards_th_path: Path = CARDS_TH_PATH,
    limit: int | None = None,
) -> dict[str, Any]:
    """Parse all catalog sources into normalized row lists ready for PostgreSQL or validation."""
    species_rows, alias_rows = parse_species(names_csv_path)
    exact_th, kana_th = load_th_name_maps(cards_th_path)
    matchers = _build_species_matchers(species_rows)

    raw = json.loads(card_db_path.read_text(encoding="utf-8"))
    cols = raw["cols"]
    raw_cards = raw["cards"][:limit] if limit is not None else raw["cards"]

    sets_by_key: dict[tuple[str, str], dict[str, Any]] = {}
    set_imgs: dict[tuple[str, str], list[str]] = {}
    cards_rows: list[dict[str, Any]] = []
    card_species_rows: list[tuple[str, str]] = []
    seen_cs: set[tuple[str, str]] = set()
    backfilled_cards = 0

    for rec in raw_cards:
        c = dict(zip(cols, rec))
        lang = c["lang"].strip()
        set_code = c["set"].strip()
        set_key = (lang, set_code)

        if set_key not in sets_by_key:
            total_raw = c.get("total")
            total_cards = int(total_raw) if total_raw and int(total_raw) > 0 else None
            set_name = normalize_empty(c.get("setname")) or set_code
            set_name_en = JP_SETS.get(set_code) if lang == "JP" else set_name
            sets_by_key[set_key] = {
                "lang": lang,
                "set_code": set_code,
                "set_name": set_name,
                "set_name_en": set_name_en,
                "set_abbreviation": normalize_empty(c.get("code")),
                "total_cards": total_cards,
                "release_date": normalize_date(c.get("date")),
                "source": None,
            }
            set_imgs[set_key] = []

        img_url = normalize_empty(c.get("img"))
        if img_url:
            set_imgs[set_key].append(img_url)

        name_en = normalize_empty(c.get("name"))
        name_ja = normalize_empty(c.get("jname"))
        name_th = lookup_th_name(name_ja, exact_th, kana_th)
        rarity = normalize_rarity(c.get("rarity"))
        card_id = c["id"].strip()
        card_num = str(c["num"]).strip()

        cards_rows.append({
            "card_id": card_id,
            "lang": lang,
            "set_code": set_code,
            "card_number": card_num,
            "card_number_int": parse_card_number_int(card_num),
            "name_en": name_en,
            "name_ja": name_ja,
            "name_th": name_th,
            "rarity": rarity,
            "image_url": img_url,
            "canonical_card_id": None,
        })

        dex_list = c.get("dex") or []
        linked_codes: list[str] = []
        for d in dex_list:
            sc = matchers["by_dex"].get(int(d))
            if sc and sc not in linked_codes:
                linked_codes.append(sc)
        if not linked_codes:
            linked_codes = _match_species_from_names(name_en, name_ja, matchers)
            if linked_codes:
                backfilled_cards += 1

        for sc in linked_codes:
            pair = (card_id, sc)
            if pair not in seen_cs:
                seen_cs.add(pair)
                card_species_rows.append(pair)

    for set_key, srow in sets_by_key.items():
        srow["source"] = derive_set_source(set_key[0], set_imgs[set_key])

    return {
        "card_sets": list(sets_by_key.values()),
        "cards": cards_rows,
        "pokemon_species": species_rows,
        "species_aliases": alias_rows,
        "card_species": card_species_rows,
        "stats": {
            "sets": len(sets_by_key),
            "cards": len(cards_rows),
            "species": len(species_rows),
            "trainers": sum(1 for s in species_rows if s["entity_kind"] == "trainer"),
            "aliases": len(alias_rows),
            "card_species": len(card_species_rows),
            "backfilled_cards": backfilled_cards,
            "cards_with_th_name": sum(1 for x in cards_rows if x["name_th"] is not None),
        },
    }


def load_to_postgres(catalog: dict[str, Any], database_url: str) -> None:
    """Upsert parsed catalog data into PostgreSQL using psycopg."""
    from db import pg_connect  # Imported lazily so --dry-run runs strictly on stdlib

    with pg_connect.connect(database_url) as conn:
        with conn.cursor() as cur:
            # 1. card_sets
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

            cur.execute("SELECT lang, set_code, set_id FROM card_sets")
            set_id_map = {(lang, code): sid for lang, code, sid in cur.fetchall()}

            # 2. cards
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
            ]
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
                    image_url = COALESCE(EXCLUDED.image_url, cards.image_url)
                """,
                card_params,
            )

            # 3. pokemon_species
            cur.executemany(
                """
                INSERT INTO pokemon_species (
                    species_code, dex_number, entity_kind, name_en, name_ja, name_romaji
                ) VALUES (
                    %(species_code)s, %(dex_number)s, %(entity_kind)s,
                    %(name_en)s, %(name_ja)s, %(name_romaji)s
                )
                ON CONFLICT (species_code) DO UPDATE SET
                    name_en = EXCLUDED.name_en,
                    name_ja = EXCLUDED.name_ja,
                    name_romaji = EXCLUDED.name_romaji
                """,
                catalog["pokemon_species"],
            )

            # 4. species_aliases
            cur.executemany(
                """
                INSERT INTO species_aliases (species_code, lang, alias_name, is_official)
                VALUES (%(species_code)s, %(lang)s, %(alias_name)s, %(is_official)s)
                ON CONFLICT (species_code, lang, alias_name) DO NOTHING
                """,
                catalog["species_aliases"],
            )

            # 5. card_species
            cur.executemany(
                """
                INSERT INTO card_species (card_id, species_code)
                VALUES (%s, %s)
                ON CONFLICT (card_id, species_code) DO NOTHING
                """,
                catalog["card_species"],
            )
        conn.commit()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Load Pokémon TCG catalog into PostgreSQL.")
    parser.add_argument("--dry-run", action="store_true", help="Parse and validate offline without PostgreSQL.")
    parser.add_argument("--database-url", default=os.environ.get("DATABASE_URL", ""), help="PostgreSQL connection URI.")
    parser.add_argument("--limit", type=int, default=None, help="Optional cap on cards parsed from card_db.json.")
    args = parser.parse_args(argv)

    catalog = parse_catalog(limit=args.limit)
    st = catalog["stats"]
    print(
        f"[load_catalog] sets={st['sets']} cards={st['cards']} species={st['species']} "
        f"(trainers={st['trainers']}) aliases={st['aliases']} card_species={st['card_species']} "
        f"backfilled={st['backfilled_cards']} th_names={st['cards_with_th_name']}"
    )
    if args.dry_run:
        print("[load_catalog] --dry-run complete (stdlib only, no DB writes).")
        return 0
    if not args.database_url:
        print("Error: --database-url or DATABASE_URL is required unless --dry-run is set.", file=sys.stderr)
        return 2
    load_to_postgres(catalog, args.database_url)
    print("[load_catalog] PostgreSQL load committed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
