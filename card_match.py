# -*- coding: utf-8 -*-
"""
Match prices written in a post to the cards inside a group photo, using the text that OCR reads
on the photo (slab labels like "CHARIZARD-HOLO", card numbers like "003/025") and the card names
written in the post (English, Japanese or Thai, e.g. "ลิซาร์ดอน" = Charizard).

  python card_match.py ocr        -> read text on the photos (free, offline OCR; cached in ocr.db)
  python card_match.py test <id>  -> show what matched for one post

Used by make_viewer.py. Add Thai nicknames in pokemon_names.csv (column th, separate with |).
"""
import csv
import functools
import json
import re
import sqlite3
import sys
from difflib import SequenceMatcher
from pathlib import Path

BASE = Path(__file__).resolve().parent
OCR_DB = BASE / "ocr.db"
NAMES_CSV = BASE / "pokemon_names.csv"

# words that describe a card version - shared words between post and photo add to the score
DESCRIPTORS = ["ex", "gx", "vmax", "vstar", "v", "holo", "reverse", "sar", "sr", "ar", "chr", "csr", "ur", "hr",
               "rainbow", "gold", "tag", "team", "rocket", "rocket's", "star", "birth", "universe", "anniversary",
               "25th", "promo", "shiny", "full", "art", "secret", "special", "first", "edition", "1st", "base",
               "mega", "m", "lv", "prime", "legend", "radiant", "dark", "light", "alolan", "galarian", "hisuian"]
THAI_DESC = {"ร็อกเกต": "rocket", "ทอง": "gold", "โฮโล": "holo", "25 ปี": "25th", "25ปี": "25th"}


# ------------------------------------------------------------------ names
_NAMES = None


def names():
    """[(name_lower, species_en)] for en / ja / roma / th, longest first."""
    global _NAMES
    if _NAMES is None:
        out = []
        # Japanese romanised names that are ordinary English words on boxes/labels
        stop = {"booster", "showers", "thunders", "nyarth", "pin", "ball", "mega", "box", "lucky", "kai", "mei",
                "rosa", "max", "lily", "star", "rocket",
                # short official Thai names that are also ordinary Thai words (year, sleep, ghost ...)
                "ปี", "สลีป", "โกส", "บูล", "แครบ", "ยาดง", "เคซี", "มูมา"}
        if NAMES_CSV.exists():
            for r in csv.DictReader(open(NAMES_CSV, encoding="utf-8-sig")):
                en = r["en"]
                for col in ("en", "ja", "roma", "th"):
                    for n in (r.get(col) or "").split("|"):
                        n = n.strip()
                        if n.lower() in stop:
                            continue
                        if len(n) >= 3 or (col in ("ja", "th") and len(n) >= 2):
                            out.append((n.lower(), en))
        out.sort(key=lambda x: -len(x[0]))
        _NAMES = out
    return _NAMES


def species_in(text):
    """Species (English) mentioned in a post line, in any language.
    Longer names win ('มิวทู' is Mewtwo, not Mew); one alias may name several cards ('3 เกลอ')."""
    t = (text or "").lower()
    found, taken = [], []  # taken = (start, end, name) spans already used by a longer name
    for n, en in names():
        if n not in t:  # fast skip (the regex below only adds word boundaries)
            continue
        if len(n) <= 3 and re.match(r"[a-z]", n):
            spans = [m.span() for m in re.finditer(r"(?<![a-z])" + re.escape(n) + r"(?![a-z])", t)]
        else:
            spans = [m.span() for m in re.finditer(re.escape(n), t)]
        ok = [sp for sp in spans if not any(a <= sp[0] and sp[1] <= b and nm != n for a, b, nm in taken)]
        if ok:
            if en not in found:
                found.append(en)
            taken += [(a, b, n) for a, b in ok]
    return found


def norm_ocr(s):
    return re.sub(r"[^a-z0-9/]", "", (s or "").lower())


_LATIN = None


def latin_names():
    global _LATIN
    if _LATIN is None:
        _LATIN = [(re.sub(r"[^a-z]", "", n), en) for n, en in names() if re.fullmatch(r"[a-z\-' .]+", n) and len(n) >= 4]
        _LATIN = [(k, en) for k, en in _LATIN if len(k) >= 4]
    return _LATIN


@functools.lru_cache(maxsize=50000)
def _species_on_photo(t):
    found = []
    for k, en in latin_names():
        if k in t:
            found.append(en)
            continue
        if len(k) >= 6:  # tolerate misread letters at the edges ("ARIZARD-HOLO" = Charizard)
            m = SequenceMatcher(None, k, t).find_longest_match(0, len(k), 0, len(t))
            if m.size >= len(k) - (2 if len(k) >= 8 else 1):
                found.append(en)
    return tuple(dict.fromkeys(found))


def species_on_photo(text):
    """Species read on a photo label (OCR text is noisy: 'ARIZARD-HOLO', 'amRockief'sMewtwoex')."""
    return list(_species_on_photo(norm_ocr(text)))


def grader_of(text):
    t = norm_ocr(text)
    if "certifiedguaranty" in t or "cgc" in t:
        return "CGC"
    if "gemmt" in t or "psa" in t or "mintg" in t:
        return "PSA"
    if "beckett" in t or "bgs" in t:
        return "BGS"
    return ""


def descriptors(text):
    t = (text or "").lower()
    for th, en in THAI_DESC.items():
        if th in t:
            t += " " + en
    words = set(re.findall(r"[a-z0-9']+", t))
    return {d for d in DESCRIPTORS if d in words or (len(d) >= 4 and d in t)}


GENERIC = {"booster", "boosters", "box", "boxes", "pack", "packs", "bundle", "full", "half", "collection", "special",
           "premium", "elite", "trainer", "japanese", "english", "pokemon", "card", "cards", "game", "holo", "promo",
           "sealed", "case", "set", "sets", "includes", "the", "and", "with", "edition", "anniversary", "gem", "mint"}


def keywords(text):
    """Distinctive English words (set / product names like 'Surging Sparks', 'Prismatic Evolutions')."""
    ws = re.findall(r"[a-z]{5,}", (text or "").lower())
    return {w for w in ws if w not in GENERIC}


def card_numbers(text):
    return set(re.findall(r"(?<!\d)(\d{1,3})\s*/\s*(\d{2,3})(?!\d)", text or ""))


# ------------------------------------------------------------------ OCR
MODELS = BASE / "models" / "ppocrv5"   # PP-OCRv5 reads English + Japanese (Apache-2.0, from OnnxOCR)


def ocr_table():
    return "ocr5" if (MODELS / "rec.onnx").exists() else "ocr"


def ocr_db():
    con = sqlite3.connect(OCR_DB)
    con.execute("CREATE TABLE IF NOT EXISTS ocr(path TEXT PRIMARY KEY, w INTEGER, h INTEGER, boxes TEXT)")
    con.execute("CREATE TABLE IF NOT EXISTS ocr5(path TEXT PRIMARY KEY, w INTEGER, h INTEGER, boxes TEXT)")
    return con


def ocr_engine():
    from rapidocr_onnxruntime import RapidOCR
    if ocr_table() == "ocr5":
        try:
            return RapidOCR(det_model_path=str(MODELS / "det.onnx"), rec_model_path=str(MODELS / "rec.onnx"),
                            rec_keys_path=str(MODELS / "dict.txt"))
        except TypeError:
            pass
    return RapidOCR()


def run_ocr(paths):
    """OCR photos that are not cached yet. Returns how many were read."""
    from PIL import Image
    con = ocr_db()
    tbl = ocr_table()
    done = {r[0] for r in con.execute(f"SELECT path FROM {tbl}")}
    todo = list(dict.fromkeys(p for p in paths if p not in done and (BASE / p).exists()))
    if not todo:
        return 0
    print(f"  reading text on {len(todo)} new photos (first time is slow, about 1 sec per photo)")
    engine = ocr_engine()
    for i, p in enumerate(todo, 1):
        try:
            w, h = Image.open(BASE / p).size
            res, _ = engine(str(BASE / p))
        except Exception as e:
            print(f"  ! {p}: {e}")
            continue
        boxes = []
        for box, txt, conf in res or []:
            if float(conf) < 0.5:
                continue
            xs, ys = [b[0] for b in box], [b[1] for b in box]
            boxes.append([round(min(xs)), round(min(ys)), round(max(xs)), round(max(ys)), txt, round(float(conf), 2)])
        con.execute(f"INSERT OR REPLACE INTO {tbl} VALUES(?,?,?,?)", (p, w, h, json.dumps(boxes, ensure_ascii=False)))
        if i % 50 == 0:
            con.commit()
            print(f"  OCR {i}/{len(todo)}")
    con.commit()
    return len(todo)


# Thai cards: PP-OCRv5 Thai model (downloaded once, ~8 MB, from RapidOCR's model page on ModelScope)
TH_DIR = BASE / "models" / "ppocrv5_th"
TH_URL = "https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.4.0/"
TH_FILES = {"rec.onnx": TH_URL + "onnx/PP-OCRv5/rec/th_PP-OCRv5_rec_mobile_infer.onnx",
            "dict.txt": TH_URL + "paddle/PP-OCRv5/rec/th_PP-OCRv5_rec_mobile_infer/ppocrv5_th_dict.txt"}
TH_SHA = "de541dd83161c241ff426f7ecfd602a0ba77d686cf3ab9a6c255ea82fd08006e"


def thai_model():
    """Path of the Thai model folder, downloading it the first time. None if it can't be had."""
    import hashlib
    import urllib.request
    TH_DIR.mkdir(parents=True, exist_ok=True)
    for name, url in TH_FILES.items():
        f = TH_DIR / name
        if f.exists() and f.stat().st_size > 1000:
            continue
        try:
            print(f"  downloading Thai OCR model: {name}")
            data = urllib.request.urlopen(url, timeout=120).read()
            if name == "rec.onnx" and hashlib.sha256(data).hexdigest() != TH_SHA:
                print("  ! Thai model download did not match its checksum - skipped")
                return None
            f.write_bytes(data)
        except Exception as e:
            print(f"  ! could not download Thai OCR model ({type(e).__name__}) - Thai cards are named from the post text")
            return None
    return TH_DIR


def run_ocr_th(paths):
    """Read photos again with the Thai model (only photos where no English/Japanese card name was found)."""
    from PIL import Image
    import card_names as cn
    con = ocr_db()
    con.execute("CREATE TABLE IF NOT EXISTS ocr_th(path TEXT PRIMARY KEY, w INTEGER, h INTEGER, boxes TEXT)")
    done = {r[0] for r in con.execute("SELECT path FROM ocr_th")}
    first = dict(con.execute("SELECT path, boxes FROM ocr5").fetchall())
    todo = []
    for p in dict.fromkeys(paths):
        if p in done or p not in first or not (BASE / p).exists():
            continue
        boxes = json.loads(first[p])
        if not cn.read_photo(boxes) and re.search("[\u0e00-\u0e7f]", " ".join(b[4] for b in boxes)) is None \
                and len(boxes) >= 3:
            todo.append(p)  # text on the photo but no name read: may be a Thai card
    if not todo:
        return 0
    d = thai_model()
    if not d:
        return 0
    from rapidocr_onnxruntime import RapidOCR
    engine = RapidOCR(det_model_path=str(MODELS / "det.onnx"), rec_model_path=str(d / "rec.onnx"),
                      rec_keys_path=str(d / "dict.txt"))
    print(f"  reading {len(todo)} photos with the Thai model")
    for i, p in enumerate(todo, 1):
        try:
            w, h = Image.open(BASE / p).size
            res, _ = engine(str(BASE / p))
        except Exception as e:
            print(f"  ! {p}: {e}")
            continue
        boxes = []
        for box, txt, conf in res or []:
            if float(conf) < 0.5:
                continue
            xs, ys = [b[0] for b in box], [b[1] for b in box]
            boxes.append([round(min(xs)), round(min(ys)), round(max(xs)), round(max(ys)), txt, round(float(conf), 2)])
        con.execute("INSERT OR REPLACE INTO ocr_th VALUES(?,?,?,?)", (p, w, h, json.dumps(boxes, ensure_ascii=False)))
        if i % 50 == 0:
            con.commit()
            print(f"  Thai OCR {i}/{len(todo)}")
    con.commit()
    return len(todo)


def load_ocr_th():
    if not OCR_DB.exists():
        return {}
    con = ocr_db()
    con.execute("CREATE TABLE IF NOT EXISTS ocr_th(path TEXT PRIMARY KEY, w INTEGER, h INTEGER, boxes TEXT)")
    return {p: (w, h, json.loads(b)) for p, w, h, b in con.execute("SELECT path, w, h, boxes FROM ocr_th")}


def load_ocr():
    if not OCR_DB.exists():
        return {}
    con = ocr_db()
    out = {p: (w, h, json.loads(b)) for p, w, h, b in con.execute("SELECT path, w, h, boxes FROM ocr")}
    out.update({p: (w, h, json.loads(b)) for p, w, h, b in con.execute("SELECT path, w, h, boxes FROM ocr5")})
    return out


def clusters(boxes):
    """Group text lines that belong to the same label (lines close together vertically, overlapping horizontally)."""
    n = len(boxes)
    parent = list(range(n))

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    for i in range(n):
        for j in range(i + 1, n):
            a, b = boxes[i], boxes[j]
            lh = max(a[3] - a[1], b[3] - b[1], 8)
            vgap = max(0, max(a[1], b[1]) - min(a[3], b[3]))
            hgap = max(0, max(a[0], b[0]) - min(a[2], b[2]))
            if vgap < 1.6 * lh and hgap < 1.5 * lh:
                parent[find(i)] = find(j)
    groups = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(boxes[i])
    out = []
    for g in groups.values():
        g.sort(key=lambda b: (b[1], b[0]))
        out.append({"x0": min(b[0] for b in g), "y0": min(b[1] for b in g), "x1": max(b[2] for b in g),
                    "y1": max(b[3] for b in g), "text": " ".join(b[4] for b in g)})
    return out


# ------------------------------------------------------------------ matching
def match_post(listings, photos, ocr):
    """listings: [{'key','name','evidence'}]; photos: [path]; ocr: load_ocr().
    Returns {listing_key: {'img': path, 'x': 0-1, 'y': 0-1, 'score': n, 'text': label}}."""
    cands = []
    for p in photos:
        if p not in ocr:
            continue
        w, h, boxes = ocr[p]
        for c in clusters(boxes):
            c["species"] = species_on_photo(c["text"])
            c["desc"] = descriptors(c["text"])
            c["nums"] = card_numbers(c["text"].replace("[", " ").replace("]", " "))
            c["kw"] = norm_ocr(c["text"])
            if c["species"] or c["nums"] or len(c["kw"]) >= 8:
                c["img"], c["w"], c["h"] = p, w, h
                cands.append(c)
    pairs = []
    for L in listings:
        txt = f"{L.get('name', '')} {L.get('evidence', '')}"
        sp, de, nu = set(species_in(txt)), descriptors(txt), card_numbers(txt)
        kw = keywords(txt)
        g = re.search(r"\b(PSA|BGS|CGC|SQC|AP|ARS|CCIC|TAG|PCA|BRG|SGC)\b", txt, re.I)
        lgrader = g.group(1).upper() if g else ""
        if not (sp or nu or kw):
            continue
        for ci, c in enumerate(cands):
            score = 0
            if sp & set(c["species"]):
                score += 5
            if nu & c["nums"]:
                score += 6
            hits = [w for w in kw if w in c["kw"]]
            score += 3 * len(hits)  # e.g. "surging" + "sparks" on a booster box
            if score == 0:
                continue
            score += len(de & c["desc"])
            score -= 0.1 * (len(sp) - 1)  # a line naming one card is more specific than "3 เกลอ" (three cards)
            cg = grader_of(c["text"])
            if lgrader and cg and lgrader != cg:  # post says SQC 10 but the label is a PSA/CGC slab
                score -= 3
            if score >= 4.5:
                pairs.append((score, L["key"], ci))
    pairs.sort(key=lambda x: -x[0])
    used_l, used_c, out = set(), set(), {}
    for score, key, ci in pairs:
        if key in used_l or ci in used_c:
            continue
        used_l.add(key)
        used_c.add(ci)
        c = cands[ci]
        out[key] = {"img": c["img"], "x": round((c["x0"] + c["x1"]) / 2 / c["w"], 3),
                    "y": round((c["y0"] + c["y1"]) / 2 / c["h"], 3), "score": round(score, 1), "text": c["text"][:80]}
    return out


# ------------------------------------------------------------------ command line
def photos_to_read(con):
    """Post photos of posts that list several prices (those need matching),
    and the first photos of every price (to read the card name, see card_names.py)."""
    import rules_extract as rx
    rx._ensure_cols(con)
    out = []
    for (pid,) in con.execute(rx.POSTS_SQL):
        meta, ls = rx.extract_post(con, pid)
        for l in ls:
            out += [p.replace("\\", "/") for p in (l["images"] or "").split() if not p.startswith("http")][:3]
        if sum(1 for l in ls if l["source"] in ("post_text",)) >= 2:
            out += [p.replace("\\", "/") for (p,) in con.execute(
                "SELECT path FROM images WHERE post_id=? AND owner='post' AND url NOT LIKE '%/hads-ak%'", (pid,))]
    return out


def main():
    import rules_extract as rx
    if len(sys.argv) > 1 and sys.argv[1] == "ocr":
        con = sqlite3.connect(rx.DB_PATH)
        ps = photos_to_read(con)
        print(f"{len(ps)} photos from posts with several prices")
        n = run_ocr(ps)
        print(f"read {n} new photos (others were cached)")
        if ocr_table() == "ocr5":
            n = run_ocr_th(ps)
            print(f"read {n} photos with the Thai model")
    elif len(sys.argv) > 2 and sys.argv[1] == "test":
        con = sqlite3.connect(rx.DB_PATH)
        rx._ensure_cols(con)
        pid = sys.argv[2]
        meta, ls = rx.extract_post(con, pid)
        photos = [p.replace("\\", "/") for (p,) in con.execute(
            "SELECT path FROM images WHERE post_id=? AND owner='post'", (pid,))]
        run_ocr(photos)
        o = load_ocr()
        for p in photos:
            if p in o:
                print(p, [c["text"] for c in clusters(o[p][2])])
        keyed = [{"key": i, "name": l["name_text"], "evidence": l["evidence"]} for i, l in enumerate(ls)]
        m = match_post(keyed, photos, o)
        for i, l in enumerate(ls):
            print(f"  {l['name_text'][:40]:40s} {l['price']!s:>8}  ->  {m.get(i)}")
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
