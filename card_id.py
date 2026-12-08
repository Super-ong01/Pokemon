# -*- coding: utf-8 -*-
"""
Which exact card is this? (set + card number), so the price comparison groups only identical cards.

  1. card number read on the photo or written by the seller ("109/128", "SV8a 120") -> look it up in card_db.json
  2. otherwise compare the photo with the official image of every print of that Pokemon
     (ORB image features + geometric check, OpenCV; free and offline after the first download)

card_db.json : every Japanese + English card (set, number, rarity, image) from tcgdex / pokemon-tcg-data
card_refs/   : official card images, downloaded once when first needed (about 20-40 KB each)
Results are cached in ocr.db (table card_ids), so each price is identified only once.

  python card_id.py test <post_id>   -> show what was identified for one post
"""
import json
import re
import sqlite3
import sys
import threading
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

BASE = Path(__file__).resolve().parent
DB_FILE = BASE / "card_db.json"
REFS = BASE / "card_refs"
OCR_DB = BASE / "ocr.db"
VERSION = 1           # bump to redo all identifications
MIN_INLIERS = 40      # image match must have at least this many matching points (checked by eye: below 40 most were wrong) ...
MARGIN = 1.35         # ... and beat the second best print by this factor
MAX_CANDIDATES = 160

_DB = None


def db():
    global _DB
    if _DB is None:
        raw = json.load(open(DB_FILE, encoding="utf-8"))
        cols = raw["cols"]
        cards = [dict(zip(cols, r)) for r in raw["cards"]]
        by_dex = {}
        for c in cards:
            c["n"] = num_int(c["num"])
            for d in c["dex"] or []:
                by_dex.setdefault((c["lang"], d), []).append(c)
        _DB = {"cards": cards, "by_dex": by_dex, "by_id": {c["id"]: c for c in cards}}
    return _DB


def num_int(s):
    m = re.match(r"\D*0*(\d+)", str(s or ""))
    return int(m.group(1)) if m else None


def parse_num(s):
    """'070/088' -> (70, 88); 'SV-P 120' -> (120, None); '173' -> (173, None)."""
    s = str(s or "")
    m = re.search(r"(\d{1,3})\s*/\s*(\d{2,3})", s)
    if m:
        return int(m.group(1)), int(m.group(2))
    m = re.search(r"(?<![\d/])(\d{1,3})(?![\d/])", s)
    return (int(m.group(1)), None) if m else (None, None)


SUFFIXES = ("VSTAR", "VMAX", "V-UNION", "GX", "EX", "V", "BREAK")


def suffix_of(name):
    m = re.search(r"\b(VSTAR|VMAX|V-UNION|GX|ex|EX|V|BREAK)$", (name or "").strip())
    return m.group(1).upper() if m else ""


def candidates(lang, dex, name_hint=""):
    langs = [lang] if lang in ("JP", "EN") else ["JP", "EN"]
    out = []
    for lg in langs:
        out += db()["by_dex"].get((lg, dex), [])
    sfx = suffix_of(name_hint)
    if sfx:  # "Salamence ex" -> only ex prints (OCR may miss the "ex", so no suffix means no filter)
        keep = [c for c in out if suffix_of(c["name"] or c.get("jname", "")) == sfx
                or (c["lang"] == "JP" and (c.get("jname") or "").upper().endswith(sfx))]
        out = keep or out
    owner = re.match(r"(.+?)['’]s ", name_hint or "")
    if owner:
        keep = [c for c in out if owner.group(1).lower() in (c["name"] or "").lower()]
        out = keep or out
    return out


def by_number(cands, num, total=None, code=""):
    if num is None:
        return []
    out = [c for c in cands if c["n"] == num]
    if total:  # "075/070" must be from a set of 70 cards: a different total is a different card
        out = [c for c in out if c["total"] == total or not c["total"]]
    if code:
        k = re.sub(r"[^a-z0-9]", "", code.lower())
        t = [c for c in out if k and (k == re.sub(r"[^a-z0-9]", "", (c["code"] or "").lower())
                                      or k == c["set"].lower())]
        out = t or out
    return out


# English names of Japanese sets (for display and to find "151", "Shiny Treasure" ... in what sellers write)
JP_SETS = {
    "SV1S": "Scarlet ex", "SV1V": "Violet ex", "SV1a": "Triplet Beat", "SV2P": "Snow Hazard", "SV2D": "Clay Burst",
    "SV2a": "Pokemon Card 151", "SV3": "Ruler of the Black Flame", "SV3a": "Raging Surf", "SV4K": "Ancient Roar",
    "SV4M": "Future Flash", "SV4a": "Shiny Treasure ex", "SV5K": "Wild Force", "SV5M": "Cyber Judge",
    "SV5a": "Crimson Haze", "SV6": "Mask of Change", "SV6a": "Night Wanderer", "SV7": "Stellar Miracle",
    "SV7a": "Paradise Dragona", "SV8": "Super Electric Breaker", "SV8a": "Terastal Festival ex",
    "SV9": "Battle Partners", "SV9a": "Heat Wave Arena", "SV10": "Glory of Team Rocket", "SV11B": "Black Bolt",
    "SV11W": "White Flare", "SV-P": "SV Promo", "M1L": "Mega Brave", "M1S": "Mega Symphonia", "M2": "Inferno X",
    "M2a": "Mega Dream ex", "M3": "Munikis Zero", "M4": "Ninja Spinner", "M5": "Abyss Eye", "M6": "Storm Emeralda",
    "M6a": "30th Celebration", "M-P": "Mega Promo", "S1W": "Sword", "S1H": "Shield", "S1a": "VMAX Rising",
    "S2": "Rebellion Crash", "S2a": "Explosive Walker", "S3": "Infinity Zone", "S3a": "Legendary Heartbeat",
    "S4": "Amazing Volt Tackle", "S4a": "Shiny Star V", "S5I": "Single Strike Master", "S5R": "Rapid Strike Master",
    "S5a": "Matchless Fighters", "S6H": "Silver Lance", "S6K": "Jet Black Spirit", "S6a": "Eevee Heroes",
    "S7D": "Skyscraping Perfection", "S7R": "Blue Sky Stream", "S8": "Fusion Arts", "S8a": "25th Anniversary Collection",
    "S8b": "VMAX Climax", "S9": "Star Birth", "S9a": "Battle Region", "S10D": "Time Gazer", "S10P": "Space Juggler",
    "S10a": "Dark Phantasma", "S10b": "Pokemon GO", "S11": "Lost Abyss", "S11a": "Incandescent Arcana",
    "S12": "Paradigm Trigger", "S12a": "VSTAR Universe", "S-P": "Sword & Shield Promo",
    "SM9": "Tag Bolt", "SM9a": "Night Unison", "SM9b": "Full Metal Wall", "SM10": "Double Blaze",
    "SM10a": "GG End", "SM10b": "Sky Legend", "SM11": "Miracle Twin", "SM11a": "Remix Bout", "SM11b": "Dream League",
    "SM12": "Alter Genesis", "SM12a": "Tag Team GX All Stars", "SM8b": "GX Ultra Shiny", "SM-P": "Sun & Moon Promo",
    "CP6": "20th Anniversary", "XY-P": "XY Promo",
}
SET_ALIASES = {"151": "SV2a", "shiny treasure": "SV4a", "terastal festival": "SV8a", "terastal fest": "SV8a",
               "vstar universe": "S12a", "universe": "S12a", "eevee heroes": "S6a", "vmax climax": "S8b",
               "25th": "S8a", "shiny star": "S4a", "star birth": "S9", "tag bolt": "SM9", "dream league": "SM11b",
               "tag all stars": "SM12a", "night wanderer": "SV6a", "paradise dragona": "SV7a",
               "super electric breaker": "SV8", "battle partners": "SV9", "glory of team rocket": "SV10",
               "mega dream": "M2a", "inferno x": "M2", "munikis zero": "M3", "ninja spinner": "M4",
               "mega brave": "M1L", "mega symphonia": "M1S", "crimson haze": "SV5a", "raging surf": "SV3a",
               "triplet beat": "SV1a", "black bolt": "SV11B", "white flare": "SV11W", "lost abyss": "S11",
               "incandescent arcana": "S11a", "paradigm trigger": "S12", "dark phantasma": "S10a",
               "blue sky stream": "S7R", "fusion arts": "S8", "battle region": "S9a", "time gazer": "S10D",
               "space juggler": "S10P", "mask of change": "SV6", "stellar miracle": "SV7", "heat wave arena": "SV9a",
               "storm emeralda": "M6", "abyss eye": "M5", "night unison": "SM9a", "double blaze": "SM10",
               "gx ultra shiny": "SM8b", "ultra shiny": "SM8b", "miracle twin": "SM11", "alter genesis": "SM12"}
RARITY_WORDS = {"SAR": ["special illustration"], "AR": ["illustration rare"], "SR": ["ultra rare", "super rare"],
                "UR": ["hyper rare", "secret rare", "rare secret", "rare rainbow"], "HR": ["hyper rare"],
                "RR": ["double rare"], "RRR": ["triple rare"], "CHR": ["character rare"],
                "CSR": ["character super rare"], "SSR": ["shiny ultra rare", "shiny super rare"],
                "S": ["shiny rare", "rare shiny"], "ACE": ["ace spec"], "MUR": ["mega hyper rare"],
                "PROMO": ["promo"]}


def sets_in_text(t, lang):
    """Set codes a seller wrote: 'sv2a', 'SV8a', '151', 'Shiny Treasure', 'S12a' ..."""
    t = t or ""
    found = []
    codes = {c["set"].lower(): c["set"] for c in db()["cards"] if c["lang"] in ((lang,) if lang else ("JP", "EN"))}
    for m in re.finditer(r"(?i)\b(sv\d{1,2}[a-z]?|s\d{1,2}[a-z]?|sm\d{1,2}[a-z]?|m\d[a-z]?|cp\d|xy\d{1,2}|[a-z]{2,4}\d{1,2}(pt5)?)\b", t):
        k = m.group(1).lower()
        if k in codes:
            found.append(codes[k])
    low = t.lower()
    for name, code in sorted(SET_ALIASES.items(), key=lambda x: -len(x[0])):
        if re.search(r"(?<![a-z0-9])" + re.escape(name) + r"(?![a-z0-9])", low):
            found.append(code)
    return list(dict.fromkeys(found))


def rarity_in_text(t):
    m = re.search(r"(?<![A-Za-z])(SAR|AR|SR|UR|HR|RRR|RR|CHR|CSR|SSR|ACE|MUR|PROMO)(?![A-Za-z])", t or "", re.I)
    return m.group(1).upper() if m else ""


def by_set(cands, sets, rarity=""):
    out = [c for c in cands if c["set"] in sets] if sets else []
    if out and rarity:
        words = RARITY_WORDS.get(rarity, [])
        r = [c for c in out if any(w in (c["rarity"] or "").lower() for w in words)]
        out = r or out
    return out


def set_label(c):
    if c["lang"] == "JP":
        return JP_SETS.get(c["set"], c["setname"]) + f" ({c['set']})"
    return c["setname"] + (f" ({c['code']})" if c.get("code") else "")


# ------------------------------------------------------------------ official images
_lock = threading.Lock()
UA = {"User-Agent": "Mozilla/5.0 (pokemon-card-price-compare; personal use)"}


def ref_path(c, ext=None):
    stem = re.sub(r"[^A-Za-z0-9._-]", "_", c["id"])
    if ext:
        return REFS / (stem + ext)
    for e in (".png", ".webp", ".jpg"):
        if (REFS / (stem + e)).exists():
            return REFS / (stem + e)
    return REFS / (stem + ".png")


def fetch(url, timeout=30):
    return urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout).read()


def ref_image(c):
    """Path of the official image (downloaded once), or None if there is none."""
    p = ref_path(c)
    miss = ref_path(c, ".none")
    if p.exists():
        return p
    if miss.exists():
        return None
    REFS.mkdir(exist_ok=True)
    try:
        url = c["img"]
        if not url and c["lang"] == "JP":  # tcgdex: ask the card's image address first
            info = json.loads(fetch(f"https://api.tcgdex.net/v2/ja/cards/{c['set']}-{c['num']}"))
            url = (info.get("image") + "/low.webp") if info.get("image") else ""
        if not url:
            miss.write_text("no image")
            return None
        p = ref_path(c, ".webp" if url.endswith(".webp") else ".jpg" if url.endswith(".jpg") else ".png")
        p.write_bytes(fetch(url))
        return p
    except Exception as e:
        if "404" in str(e):
            miss.write_text("not found")
        return None


# ------------------------------------------------------------------ image matching
_FEAT = {}


def _cv():
    import cv2
    return cv2


def feats(key, img, n):
    if key in _FEAT:
        return _FEAT[key]
    cv2 = _cv()
    orb = cv2.ORB_create(n)
    k, d = orb.detectAndCompute(img, None)
    _FEAT[key] = (k, d)
    return k, d


def load_gray(path, max_side):
    cv2 = _cv()
    import numpy as np
    data = np.fromfile(str(path), dtype=np.uint8)
    img = cv2.imdecode(data, cv2.IMREAD_GRAYSCALE)
    if img is None:  # webp etc. through Pillow
        from PIL import Image
        img = np.array(Image.open(path).convert("L"))
    h, w = img.shape[:2]
    s = max_side / max(h, w)
    return cv2.resize(img, (max(1, int(w * s)), max(1, int(h * s))))


def query_image(path, focus=None):
    """The listing's photo; cropped around its card when the price belongs to one card of a group photo."""
    img = load_gray(BASE / path, 1400)
    if focus:
        h, w = img.shape[:2]
        if focus.get("cols"):
            cw, ch = w / focus["cols"], h / focus["rows"]
            x0, y0 = int(focus["col"] * cw), int(focus["row"] * ch)
            img = img[max(0, y0 - 10):int(y0 + ch + 10), max(0, x0 - 10):int(x0 + cw + 10)]
        else:
            cx, cy = focus["x"] * w, focus["y"] * h
            img = img[int(max(0, cy - h * .2)):int(min(h, cy + h * .45)), int(max(0, cx - w * .25)):int(min(w, cx + w * .25))]
    return img


def match_score(qkey, qimg, c):
    cv2 = _cv()
    import numpy as np
    p = ref_image(c)
    if not p:
        return -1
    try:
        rk, rd = feats("ref:" + c["id"], load_gray(p, 700), 900)
    except Exception:
        return -1
    qk, qd = feats(qkey, qimg, 5000)
    if rd is None or qd is None or len(rk) < 10:
        return 0
    m = cv2.BFMatcher(cv2.NORM_HAMMING).knnMatch(rd, qd, k=2)
    good = [a for a, b in (x for x in m if len(x) == 2) if a.distance < 0.8 * b.distance]
    if len(good) < 8:
        return len(good) // 2
    src = np.float32([rk[g.queryIdx].pt for g in good])
    dst = np.float32([qk[g.trainIdx].pt for g in good])
    H, mask = cv2.findHomography(src, dst, cv2.RANSAC, 8.0)
    return int(mask.sum()) if mask is not None else 0


def best_by_image(path, focus, cands):
    try:
        qimg = query_image(path, focus)
    except Exception:
        return None, 0, 0
    qkey = f"q:{path}:{json.dumps(focus, sort_keys=True) if focus else ''}"
    # newest sets first (what people sell most), at most MAX_CANDIDATES prints
    cands = sorted(cands, key=lambda c: c.get("date") or "", reverse=True)[:MAX_CANDIDATES]
    with ThreadPoolExecutor(8) as ex:  # download the official images in parallel
        list(ex.map(ref_image, cands))
    scored = sorted(((match_score(qkey, qimg, c), c) for c in cands), key=lambda x: -x[0])
    scored = [s for s in scored if s[0] >= 0]
    if not scored:
        return None, 0, 0
    best, second = scored[0][0], (scored[1][0] if len(scored) > 1 else 0)
    # same artwork printed twice (e.g. normal + reverse holo, or a reprint) -> both score high: keep the first
    return scored[0][1], best, second


# ------------------------------------------------------------------ cache + main entry
def cache():
    con = sqlite3.connect(OCR_DB)
    con.execute("CREATE TABLE IF NOT EXISTS card_ids(k TEXT PRIMARY KEY, card TEXT, how TEXT, score INTEGER, v INTEGER)")
    return con


def identify(l, lang, can_download=True, con=None):
    """l = listing dict from make_viewer (needs cn.dex). Returns {"id","how","score"} or None."""
    cn = l.get("cn") or {}
    dex = cn.get("dex")
    if not dex or (cn.get("en") or "").startswith("Set "):
        return None
    cands = candidates(lang, dex, cn.get("en", ""))
    if not cands:
        return None
    num, total = parse_num(cn.get("num") or "")
    if num is None:
        num, total = parse_num(l.get("num") or "")
    if num is None:  # "Pikachu 173": a 3-digit number written right after the name
        m = re.search(r"(?i)[a-z\u0e00-\u0e7f\u30a0-\u30ff)]\s*#?\s*(\d{3})(?![\d,.]|\s*(บาท|฿|k\b))", l.get("name") or "")
        if m and m.group(1) not in SET_ALIASES:  # "151" is the set name, not a card number
            num, total = int(m.group(1)), None
    code = cn.get("code", "")
    hit = by_number(cands, num, total, code)
    text = (l.get("name") or "") + " " + (l.get("ev") or "")
    sets = sets_in_text(text, lang if lang in ("JP", "EN") else "")
    if len(hit) > 1 and sets:
        hit = [c for c in hit if c["set"] in sets] or hit
    if len(hit) == 1:
        return {"id": hit[0]["id"], "how": "number", "score": 100}
    if not hit and sets:  # "Mew ex sv2a SAR": set + rarity written by the seller
        hs = by_set(cands, sets, rarity_in_text(text))
        if len(hs) == 1:
            return {"id": hs[0]["id"], "how": "set", "score": 90}
        hit = hs
    img = (l.get("m") or {}).get("img") or (l["img"][0] if l.get("img") else "")
    if not img or img.startswith("http") or not (BASE / img).exists() or l.get("shared_photo") or cn.get("nophoto"):
        return None
    focus = l.get("m")
    pool = hit or cands
    key = f"{img}|{json.dumps(focus, sort_keys=True) if focus else ''}|{lang}|{dex}|{cn.get('en','')}|{num}"
    con = con or cache()
    row = con.execute("SELECT card, how, score, v FROM card_ids WHERE k=?", (key,)).fetchone()
    if row and row[3] == VERSION:
        return {"id": row[0], "how": row[1], "score": row[2]} if row[0] and row[2] >= MIN_INLIERS else None
    if not can_download:
        return None
    try:
        _cv()
    except ImportError:
        return None
    c, best, second = best_by_image(img, focus, pool)
    ok = c is not None and best >= MIN_INLIERS and best >= second * MARGIN
    if not ok and suffix_of(cn.get("en", "")) and not hit:
        # the name read on the photo may carry a wrong "V"/"ex": try every print of this Pokemon
        allc = candidates(lang, dex, "")
        if len(allc) > len(pool):
            c2, b2, s2 = best_by_image(img, focus, allc)
            if c2 is not None and b2 >= MIN_INLIERS and b2 >= s2 * MARGIN:
                c, best, second, ok = c2, b2, s2, True
    with _lock:
        con.execute("INSERT OR REPLACE INTO card_ids VALUES(?,?,?,?,?)",
                    (key, c["id"] if ok else "", "image" if ok else "", best, VERSION))
        con.commit()
    return {"id": c["id"], "how": "image", "score": best} if ok else None


def card_info(cid):
    c = db()["by_id"].get(cid)
    if not c:
        return None
    return {"id": c["id"], "lang": c["lang"], "set": c["set"], "setname": set_label(c), "num": c["num"],
            "total": c["total"], "rarity": c["rarity"], "name": c["name"] or c.get("jname", ""),
            "jname": c.get("jname", ""), "img": c["img"] or (f"card_refs/{ref_path(c).name}" if ref_path(c).exists() else "")}


def main():
    if len(sys.argv) > 2 and sys.argv[1] == "test":
        import make_viewer  # noqa: F401  (same listing data as the web page)
        import rules_extract as rx
        import card_match as cm
        import card_names as cn
        con = sqlite3.connect(rx.DB_PATH)
        rx._ensure_cols(con)
        meta, ls = rx.extract_post(con, sys.argv[2])
        ocr = cm.load_ocr()
        for x in ls:
            imgs = [p.replace("\\", "/") for p in (x["images"] or "").split()][:3]
            n = cn.name_for_listing(imgs, ocr, cm.species_in(x["name_text"] or ""), text=x["name_text"] or "")
            if not n or not n.get("dex"):
                print(x["price"], "- no Pokemon name"); continue
            l = {"cn": {"dex": n["dex"], "en": n["en"], "num": n.get("num", ""), "code": n.get("code", "")},
                 "img": imgs, "num": x["card_number"]}
            cands = candidates("", n["dex"], n["en"])
            print(x["price"], n["en"], "| number:", n.get("num") or x["card_number"], "|", len(cands), "prints")
            if imgs and (BASE / imgs[0]).exists():
                c, best, second = best_by_image(imgs[0], None, cands)
                print("    best photo match:", c and (c["id"], c["setname"], c["num"]), "points", best, "2nd", second)
            print("    =>", identify(l, ""))
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
