# -*- coding: utf-8 -*-
"""
Card name in Thai + English for each price, read from the photo itself.

How it works (free, offline, no AI):
  1. OCR every listing photo with PP-OCRv5 (models/ppocrv5, reads English + Japanese; cached in ocr.db).
  2. Find the card name line on the photo (short line with a Pokemon name, e.g. "ポワルン たいようのすがた",
     "Lillie's Ribombee", "ピカチュウex") and the card number ("045/078", "109/S-P").
  3. Translate with the official names:
       - pokemon_names.csv  : official Thai name of every Pokemon (first name in the th column) + EN/JA
       - card_names_th.json : official Thai names of Japanese cards (from the Thai card database, tcgdex)
  4. If the photo has no readable name (Thai cards, back of card, far away), use the name written in the post.

  python card_names.py test <post_id>   -> show what was read for each photo of one post
"""
import csv
import functools
import json
import re
import sys
import unicodedata
from pathlib import Path

BASE = Path(__file__).resolve().parent
NAMES_CSV = BASE / "pokemon_names.csv"
CARDS_TH = BASE / "card_names_th.json"

SUFFIXES = ["VSTAR", "VMAX", "V-UNION", "BREAK", "GX", "EX", "ex", "V"]
# trainers whose name is part of a card name: Lillie's Clefairy ex = リーリエのピッピex
OWNERS = [  # ja, en, th
    ("リーリエ", "Lillie", "ลิลลี่"), ("ナンジャモ", "Iono", "นันจาโม"), ("マリィ", "Marnie", "มารี"),
    ("エリカ", "Erika", "เอริกะ"), ("カスミ", "Misty", "คาสึมิ"), ("シロナ", "Cynthia", "ชิโรนะ"),
    ("ロケット団", "Team Rocket", "แก๊งร็อคเก็ต"), ("N", "N", "N"), ("ヒビキ", "Ethan", "ฮิบิกิ"),
    ("ペパー", "Arven", "เปปเปอร์"), ("ダイゴ", "Steven", "ไดโกะ"), ("ホップ", "Hop", "ฮ็อป"),
    ("タケシ", "Brock", "ทาเคชิ"), ("ナツメ", "Sabrina", "นัตสึเมะ"), ("サカキ", "Giovanni", "ซาคากิ"),
    ("カツラ", "Blaine", "คัตสึระ"), ("キョウ", "Koga", "เคียว"), ("マチス", "Lt. Surge", "มาจิส"),
    ("アオキ", "Larry", "อาโอคิ"), ("ネモ", "Nemona", "เนโมะ"), ("ボタン", "Penny", "โบตัน"),
    ("ブルー", "Blue", "บลู"), ("レッド", "Red", "เรด"), ("グリーン", "Green", "กรีน"),
    ("ポピー", "Poppy", "ป็อปปี้"), ("ハッサク", "Hassel", "ฮัสซาคุ"), ("ライム", "Tulip", "ไลม์"),
]
FORMS = {  # Japanese form words -> (en, th)
    "たいようのすがた": ("Sunny Form", "ร่างดวงอาทิตย์"), "あまみずのすがた": ("Rainy Form", "ร่างน้ำฝน"),
    "ゆきぐものすがた": ("Snowy Form", "ร่างเมฆหิมะ"), "アローラ": ("Alolan", "อาโลลา"), "ガラル": ("Galarian", "กาลาร์"),
    "ヒスイ": ("Hisuian", "ฮิซุย"), "パルデア": ("Paldean", "พัลเดีย"), "テラスタル": ("Tera", "เทราสทัล"),
    "ひかる": ("Shining", "ส่องแสง"), "わるい": ("Dark", "ดาร์ก"), "やさしい": ("Light", "ไลท์"), "かがやく": ("Radiant", "เปล่งประกาย"), "メガ": ("Mega", "เมก้า"),
}
EN_FORMS = ["Alolan", "Galarian", "Hisuian", "Paldean", "Radiant", "Mega", "Dark", "Light", "Shining"]


# small kana -> big (OCR mixes them up) and kanji that look like katakana (二 ニ, 口 ロ, 力 カ ...)
KANA_FIX = str.maketrans("ァィゥェォッャュョヮヵヶ二口力工夕卜八", "アイウエオツヤユヨワカケニロカエタトハ")


def kana(s):
    """Normalise Japanese OCR text: hiragana -> katakana, drop the ゛゜ marks that OCR often confuses (ボ/ポ)."""
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(chr(ord(c) + 0x60) if "ぁ" <= c <= "ゖ" else c for c in s)
    s = s.translate(KANA_FIX)
    s = re.sub(r"[\u3099\u309a\u309b\u309c\s\u30fb\uff65.]", "", s)
    return s.replace("ヴ", "ウ")


def thai(s):
    """Thai OCR text for matching: only Thai letters, no tone marks / spaces (OCR often drops them)."""
    s = re.sub("[\u0e47-\u0e4e\u0e31\u0e34-\u0e3a]", "", s or "")
    return re.sub("[^\u0e01-\u0e46]", "", s)


def latin(s):
    return re.sub(r"[^a-z]", "", (s or "").lower())


_SP = None


def species():
    """[(id, en, ja, th, kana(ja), latin(en), [thai names])]"""
    global _SP
    if _SP is None:
        out = []
        for r in csv.DictReader(open(NAMES_CSV, encoding="utf-8-sig")):
            if not r["id"].isdigit():
                continue
            ths = [x.strip() for x in (r.get("th") or "").split("|") if x.strip()]
            th = ths[0] if ths else ""
            out.append((int(r["id"]), r["en"], r["ja"], th, kana(r["ja"]), latin(r["en"]),
                        [thai(x) for x in ths if len(thai(x)) >= 3]))
        _SP = out
    return _SP


_CARDS = None


def cards_th():
    global _CARDS
    if _CARDS is None:
        try:
            raw = json.load(open(CARDS_TH, encoding="utf-8"))
        except Exception:
            raw = {}
        _CARDS = {kana(k): v for k, v in raw.items()}
    return _CARDS


def sp_by_en(en):
    for s in species():
        if s[1].lower() == (en or "").lower():
            return s
    return None


def make_name(sp, suffix="", owner=None, form=None, ja_full=None):
    """{"th","en","ja"} for a species + ex/V + trainer owner + form."""
    _, en, ja, th = sp[:4]
    sfx = (" " + suffix) if suffix else ""
    en_n, th_n, ja_n = en + sfx, th + sfx, ja + (suffix or "")
    if form:
        f_en, f_th = form
        if f_en.endswith("Form"):
            en_n, th_n = f"{en} ({f_en}){sfx}", f"{th} {f_th}{sfx}"
        else:
            en_n = f"{f_en} {en}{sfx}"
            th_n = f"เมก้า{th}{sfx}" if f_en == "Mega" else f"{th}{sfx} ({f_th})"
    if owner:
        o_ja, o_en, o_th = owner
        en_n, th_n, ja_n = f"{o_en}'s {en_n}", f"{th_n} ของ{o_th}", f"{o_ja}の{ja_n}"
    if ja_full:
        exact = cards_th().get(kana(ja_full))
        if exact:
            th_n, ja_n = re.sub(r"(?<=[\u0e00-\u0e7f])(ex|EX|GX|VMAX|VSTAR|V)$", r" \1", exact), ja_full
    return {"th": th_n, "en": en_n, "ja": ja_n, "dex": sp[0]}


NUM_RE = re.compile(r"(?<!\d)(\d{3})\s*/\s*(\d{2,3}|S[-.:]?P|SV[-.:]?P|SM[-.:]?P|S[-.:]?P)(?![\d])", re.I)


_IDX = None


def fuzzy_name(t, tk, tl):
    """OCR misread a letter or two ('Mimllkyu', 'カゲボウ', 'グザグマ'): closest official name, strict cutoff."""
    global _IDX
    from difflib import get_close_matches
    if _IDX is None:
        _IDX = ({sp[4]: sp for sp in species() if len(sp[4]) >= 4}, {sp[5]: sp for sp in species() if len(sp[5]) >= 5},
                {n: sp for sp in species() for n in sp[6] if len(n) >= 4})
    ja, en, th = _IDX
    tt = thai(t)
    if len(tt) >= 4:
        hit = get_close_matches(tt, th.keys(), n=1, cutoff=0.8)
        if hit:
            return th[hit[0]], hit[0], "fuzzy-th"
    # Japanese: the katakana run at the start of the line is the name
    for k in re.findall(r"[\u30a0-\u30ffー]{4,}", tk):
        for cand in (k, k[:-1], k[:-2]):
            hit = get_close_matches(cand, ja.keys(), n=1, cutoff=0.8)
            if hit:
                return ja[hit[0]], hit[0], "fuzzy-ja"
    for w in re.findall(r"[A-Za-z]{5,}", t):
        w = w.lower()
        hit = get_close_matches(w, en.keys(), n=1, cutoff=0.82)
        if not hit and len(w) > 7:  # glued to a word before it: 'meMimllkyu'
            for cut in (1, 2, 3):
                hit = get_close_matches(w[cut:], en.keys(), n=1, cutoff=0.82)
                if hit:
                    break
        if hit:
            return en[hit[0]], hit[0], "fuzzy"
    return None


@functools.lru_cache(maxsize=200000)
def read_name_line(text):
    """If an OCR line looks like a card name line, return (species, suffix, owner, form, ja_text)."""
    t = (text or "").strip()
    if not t or len(t) > 40 or re.search(r"\b(BOX|ETB|PACK|BOOSTER|COLLECTION|TIN)\b|ボックス|BOX", t, re.I):
        return None
    tk, tl, tt = kana(t), latin(t), thai(t)
    best = None
    for sp in species():
        _, en, ja, th, kj, le, tns = sp
        for tn in tns:  # Thai card: "พิคาชู ex"
            if tn in tt and len(tt) <= len(tn) + 10 and (best is None or len(tn) > len(best[1])):
                best = (sp, tn, "th")
        if len(kj) >= 2 and kj in tk:
            # long lines (rules text, attack text) only count when the name is most of the line
            if len(kj) <= 2 and len(tk) > len(kj) + 4:
                continue
            if len(tk) > len(kj) + 14:
                continue
            if best is None or len(kj) > len(best[1]):
                best = (sp, kj, "ja")
        elif len(le) >= 4 and le in tl:
            if len(tl) > len(le) + 14:
                continue
            if best is None or len(le) > len(best[1]):
                best = (sp, le, "en")
        elif 3 <= len(le) < 4 and (tl == le or re.fullmatch(le + r"(ex|v|vmax|vstar|gx)", tl)):
            best = best or (sp, le, "en")
    if not best:
        best = fuzzy_name(t, tk, tl)
    if not best:
        return None
    sp, key, lang = best
    # what follows the name: ex / V / VMAX ...
    fuzzy = lang.startswith("fuzzy")
    if lang == "fuzzy":
        lang, after, before = "en", "", ""
    elif lang == "fuzzy-ja":
        lang, after, before = "ja", "", ""
    elif lang in ("th", "fuzzy-th"):
        lang, before = "th", ""
        after = re.sub(r"[\u0e00-\u0e7f]", "", t)
    elif lang == "ja" and key not in tk:
        after, before = "", ""
    elif lang == "ja":
        after = tk.split(key, 1)[1]
        before = tk.split(key, 1)[0]
    else:
        m = re.search(re.escape(sp[1]).replace(r"\ ", r"\s*"), t, re.I)
        after = t[m.end():] if m else ""
        before = t[:m.start()] if m else ""
    if (lang == "ja" and (after.startswith("カラ") or before.endswith("シンカ") and after.startswith("カ"))) or \
            (lang == "en" and re.search(r"(?i)(evolves|from|onto|put)\s*$", before)):
        return None  # "カブトから進化" / "Evolves from Kabuto": the card it evolves from, not this card
    suffix = ""
    if re.match(r"\s*(L?[Vv]\s*\.\s*\d|LV\s*\d|LV\.?X)", after):  # "Pikachu Lv.13" / "v.13" = level, not a V card
        after = ""
    a = re.sub(r"[\s\-_.]", "", after)
    mega_xy = ""
    if re.match(r"[XY](?![a-z])|[XY](?=ex|EX)", a) and (before.endswith("メカ") or latin(before).endswith("mega")):
        mega_xy, a = a[0], a[1:]
    for s in SUFFIXES:
        if a.upper().startswith(s.upper().replace("-", "")):
            suffix = s if s != "EX" or a.startswith("EX") else "ex"
            break
    if suffix == "EX" and not after.strip().startswith("EX"):
        suffix = "ex"
    owner = None
    for o in OWNERS:
        if lang == "ja" and before.endswith(kana(o[0]) + "ノ"):
            owner = o
        elif lang == "en" and latin(o[1]) and latin(before).endswith(latin(o[1]) + "s") and len(latin(o[1])) > 1:
            owner = o
        elif lang == "en" and o[1] == "N" and re.search(r"(^|\s)N['’`]?s\s*$", before):
            owner = o
    form = None
    for k, v in FORMS.items():
        if k == "メガ":
            if lang == "ja" and before.endswith(kana(k)):
                form = v
        elif kana(k) in tk:
            form = v
    for f in EN_FORMS:
        if lang == "en" and latin(before).endswith(f.lower()):
            form = (f, dict((e, th) for e, th in FORMS.values()).get(f, f))
    if mega_xy:
        suffix = (mega_xy + " " + suffix).strip()
    return sp, suffix, owner, form, (t if lang == "ja" and not fuzzy else None), fuzzy


_PHOTO_CACHE = {}


def read_photo(boxes, w=0, h=0):
    """Cached: the same photo is looked at for every price that uses it."""
    k = (id(boxes), w, h)
    if k not in _PHOTO_CACHE or _PHOTO_CACHE[k][0] is not boxes:
        _PHOTO_CACHE[k] = (boxes, _read_photo(boxes, w, h))
    return [dict(c) for c in _PHOTO_CACHE[k][1]]


def _read_photo(boxes, w=0, h=0):
    """Cards named on one photo: [{"th","en","ja","dex","num","y"}]. boxes = [x0,y0,x1,y1,text,conf]."""
    found = {}
    nums = []
    for b in sorted(boxes, key=lambda b: (b[1], b[0])):
        x0, y0, x1, y1, txt = b[0], b[1], b[2], b[3], b[4]
        sm = re.fullmatch(r"\W*(\d{1,2})\s*/\s*(\d{2,3})\W*", txt.strip())
        if sm and int(sm.group(1)) <= int(sm.group(2)) + 30:
            nums.append((sm.group(1) + "/" + sm.group(2), x0, y0))
        for m in NUM_RE.finditer(txt):
            if m.group(2).isdigit() and int(m.group(1)) > int(m.group(2)) + 130:
                continue  # misread
            nums.append((m.group(1) + "/" + m.group(2).upper().replace(".", "-").replace(":", "-"), x0, y0))
        r = read_name_line(txt)
        if not r:
            continue
        sp, suffix, owner, form, ja_full, fuzzy = r
        key = (sp[0], suffix, owner and owner[1])
        nm = make_name(sp, suffix, owner, form, ja_full)
        nm["_f"] = fuzzy
        nm["x"], nm["y"] = round((x0 + x1) / 2), round((y0 + y1) / 2)
        if key not in found or found[key]["_f"] and not fuzzy or (y1 - y0) > found[key].get("_h", 0):
            nm["_h"] = y1 - y0
            found[key] = nm
    out = list(found.values())
    # the name line has the HP next to it ("HP70", "70"); 'evolves from Alcremie' and attack text do not
    def has_hp(c):
        return any(re.fullmatch(r"\W*(HP|H|m|M|w)?\s*\d{2,3}\W*[\dA-Za-z℃*%]?", b[4].strip()) and
                   abs((b[1] + b[3]) / 2 - c["y"]) < max(c["_h"], 8) * 1.2 and b[0] > c["x"] for b in boxes)
    # a name guessed from a misread word only counts on a real card name line (HP next to it)
    out = [c for c in out if not c["_f"] or has_hp(c)]
    if len(out) > 1:
        withhp = [c for c in out if has_hp(c)]
        if withhp:
            out = withhp
    # names on the same card (same column, close together): the card name is the top one
    if len(out) > 1 and w and h:
        out.sort(key=lambda c: (not has_hp(c), c["y"]))
        keep = []
        for c in out:
            if not any(abs(c["x"] - k["x"]) < w * 0.15 and abs(c["y"] - k["y"]) < h * 0.3 for k in keep):
                keep.append(c)
        out = keep
    # a species written once inside another card's text is not a second card: keep names in big letters
    if len(out) > 1:
        hmax = max(c["_h"] for c in out)
        out = [c for c in out if c["_h"] >= hmax * 0.6]
    if len(out) == 1 and len(nums) == 1:
        out[0]["num"] = nums[0][0]
    elif out and nums and w:
        # several cards: the number printed at the bottom of each card, same column, below its name
        for num, nx, ny in nums:
            col = [c for c in out if abs(c["x"] - nx) < w * 0.3 and ny > c["y"]]
            if col:
                c = min(col, key=lambda c: (ny - c["y"]) + abs(c["x"] - nx))
                c.setdefault("num", num)
    # set code printed next to the number ("30C EN 109/128", "SV8a 120/106")
    for c in out:
        if c.get("num"):
            for b in boxes:
                m = re.search(r"\b(\d{2}C|[A-Z]{3}|SV\d{1,2}[a-z]?|S\d{1,2}[a-z]?|M\d[a-z]?|SM\d{1,2}[a-z]?)\s*(EN)?\b", b[4])
                if m and c["num"].split("/")[0] in "".join(x[4] for x in boxes if abs(x[1] - b[1]) < 30) and m.group(1) not in ("HP", "ILL"):
                    c["code"] = m.group(1)
                    break
    for c in out:
        c["hp"] = has_hp(c)
        c.pop("_h", None)
        c.pop("_f", None)
    return out


def name_from_text(sp, text):
    """Species named in the post + the version written next to it: 'มิวทู VSTAR ทอง' -> Mewtwo VSTAR."""
    t = text or ""
    suffix = ""
    m = re.search(r"(?<![A-Za-z])(VSTAR|VMAX|V-UNION|GX|EX|ex|Ex|V)(?![A-Za-z])", t)
    if m:
        suffix = "ex" if m.group(1) == "Ex" else m.group(1)
        # "EX" in capitals is the old (2012-2016) card type; today's cards are "ex"
        if suffix == "EX" and not re.search(r"XY|BW|1ed|1st|legendary|cp\d|20(1[0-6])", t, re.I):
            suffix = "ex"
    form = None
    if re.search(r"(?i)\bmega\b|เมก้า|เมกา", t):
        form = ("Mega", "เมก้า")
        xy = re.search(r"(?i)\b(?:mega\s*\w+\s+)([xy])\b", t)
        if xy:
            suffix = (xy.group(1).upper() + " " + suffix).strip()
    for f in ("Alolan", "Galarian", "Hisuian", "Paldean", "Radiant", "Shining", "Dark", "Light"):
        if re.search(r"(?i)\b" + f, t):
            form = (f, f)
    owner = None
    for o in OWNERS:
        if (o[1] != "N" and re.search(r"(?i)\b" + re.escape(o[1]) + r"['’]?s\b", t)) or o[0] + "の" in t \
                or (len(o[2]) > 2 and "ของ" + o[2] in t):
            owner = o
    if re.search(r"(?i)rocket|ร็อกเกต|ร็อคเก็ต|ร๊อคเก็ต", t) and not owner:
        owner = ("ロケット団", "Team Rocket", "แก๊งร็อคเก็ต")
    return make_name(sp, suffix, owner, form)


def name_for_listing(img_paths, ocr, text_species=(), focus=None, ocr_th=None, text="", single_price=False):
    """Best name for one price: from its own photos, else from the post text. Returns dict or None.
    focus = (photo, x, y) when the price belongs to one card in a group photo (x, y = 0..1)."""
    if focus and focus[0] in ocr:
        w, h, boxes = ocr[focus[0]]
        cs = read_photo(boxes, w, h)
        if cs and w and h:
            fx, fy = focus[1] * w, focus[2] * h
            c = min(cs, key=lambda c: (c["x"] - fx) ** 2 + (c["y"] - fy) ** 2)
            # the name sits at the top of the card: accept a name within ~1/3 photo width of the card centre
            if abs(c["x"] - fx) < w * 0.25 and -h * 0.3 < c["y"] - fy < h * 0.15:
                return dict(c, src="photo", img=focus[0])
        img_paths = [p for p in img_paths if p != focus[0]]
    seen = {}
    for p in img_paths or []:
        if p not in ocr:
            continue
        w, h, boxes = ocr[p]
        for c in read_photo(boxes, w, h):
            k = (c["en"])
            seen.setdefault(k, dict(c, img=p))
    if not seen and ocr_th:  # Thai card: read with the Thai OCR model
        for p in img_paths or []:
            if p in ocr_th:
                w, h, boxes = ocr_th[p]
                for c in read_photo(boxes, w, h):
                    seen.setdefault(c["en"], dict(c, img=p))
    cards = list(seen.values())
    by_dex = {}
    for c in cards:
        by_dex.setdefault(c["dex"], c)
    text_species = list(dict.fromkeys(text_species or []))
    text_dex = {sp[0] for sp in (sp_by_en(e) for e in text_species) if sp}
    if len(by_dex) == 1 and (not text_dex or set(by_dex) & text_dex):
        c = max(cards, key=lambda c: len(c["en"]))
        return dict(c, src="photo")
    if len(by_dex) == 1 and text_dex:
        # the seller names another Pokemon ("Gardevoir ex ใบ raw" under a Rayquaza photo): the photo is
        # of a different card, so trust the text and don't use the photo
        if len(text_species) == 1:
            sp = sp_by_en(text_species[0])
            return dict(name_from_text(sp, text), src="text", photo_mismatch=True)
        return None
    first = [c for c in cards if img_paths and c["img"] == img_paths[0] and c.get("hp")]
    if len({c["dex"] for c in first}) > 1 and single_price:  # one price for several cards in one photo = a set
        cs = sorted({c["dex"]: c for c in first}.values(), key=lambda c: (c["y"] // 200, c["x"]))
        names = [c["en"] for c in cs]
        en = " + ".join(names) if len(names) <= 4 else ", ".join(names[:3]) + f" +{len(names) - 3}"
        return {"th": " + ".join(c["th"] for c in cs[:4]), "en": f"Set {len(names)}: {en}", "src": "photo",
                "dex": cs[0]["dex"], "img": cs[0]["img"]}
    if by_dex and text_species:  # group photo: keep the card that the text names
        for en in text_species:
            sp = sp_by_en(en)
            if sp and sp[0] in by_dex:
                return dict(by_dex[sp[0]], src="photo")
    if len(text_species) == 1:
        sp = sp_by_en(text_species[0])
        if sp:
            return dict(name_from_text(sp, text), src="text")
    return None


# ------------------------------------------------------------------ card language from the photo
EN_WORDS = set("""weakness resistance retreat ability basic stage evolves evolve pokemon pokémon damage energy attack
opponent opponents active bench benched card cards your this from hand discard coin heads tails flip each turn during
put trainer item supporter stadium rule tool search deck shuffle into more less attached attach does prize prizes
illus illustrator many many draw choose until play once special condition asleep paralyzed poisoned burned confused
heal healed counters counter switch also then when that them their with damage""".split())


def photo_lang(boxes, th_boxes=None):
    """JP / CN / EN / TH / KR read from the text printed on the card (or on the grading label), '' if unsure.
    Returns (lang, sure): sure=False for the weak 'unreadable text = Thai' guess."""
    txt = " ".join(b[4] for b in boxes or [])
    up = txt.upper()
    if "JAPANESE" in up:
        return "JP", True
    if "CHINESE" in up:
        return "CN", True
    if "KOREAN" in up or len(re.findall("[\uac00-\ud7a3]", txt)) >= 3:
        return "KR", True
    kana = len(re.findall("[\u3041-\u30ff]", txt))
    han = len(re.findall("[\u4e00-\u9fff]", txt))
    if kana >= 3:
        return "JP", True
    runs = [r for r in re.findall("[\u4e00-\u9fff]{3,}", txt)]
    if kana <= 1 and (len(runs) >= 2 or any(len(r) >= 6 for r in runs)):
        return "CN", True
    # grading label of an English card: "2021 POKEMON CELEBRATIONS #4 CHARIZARD-HOLO" (Japanese says JAPANESE)
    if re.search(r"\b(19|20)\d\d\s*POK[EÉ]MON", up) and kana == 0:
        return "EN", True
    if th_boxes and len(re.findall("[\u0e01-\u0e4e]", " ".join(b[4] for b in th_boxes))) >= 8:
        return "TH", True
    words = [w.lower() for w in re.findall(r"[A-Za-zé]{3,}", txt)]
    en = sum(1 for w in words if w in EN_WORDS)
    if en >= 2 or (en >= 1 and any(sp[5] in latin(txt) for sp in species() if len(sp[5]) >= 5)):
        return "EN", True
    # lots of text that is neither English nor Japanese/Chinese: the Thai print, misread by the EN/JP model
    junk = [w for w in words if len(w) >= 4 and w not in EN_WORDS]
    if len(junk) >= 5 and en == 0 and kana == 0 and han == 0:
        return "TH", False
    return "", False


def main():
    import sqlite3
    import card_match as cm
    import rules_extract as rx
    if len(sys.argv) > 2 and sys.argv[1] == "test":
        con = sqlite3.connect(rx.DB_PATH)
        rx._ensure_cols(con)
        pid = sys.argv[2]
        meta, ls = rx.extract_post(con, pid)
        paths = []
        for l in ls:
            paths += [p.replace("\\", "/") for p in (l["images"] or "").split() if not p.startswith("http")]
        cm.run_ocr(list(dict.fromkeys(paths)))
        ocr = cm.load_ocr()
        for l in ls:
            imgs = [p.replace("\\", "/") for p in (l["images"] or "").split()]
            n = name_for_listing(imgs, ocr, cm.species_in(l["name_text"] or ""))
            print(l["price"], "|", (l["name_text"] or "")[:40], "=>", n and (n["th"], n["en"], n.get("num"), n["src"]))
            for p in imgs:
                if p in ocr:
                    print("     ", p, [b[4] for b in ocr[p][2]][:12])
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
