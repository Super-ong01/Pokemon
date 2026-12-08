# -*- coding: utf-8 -*-
"""
Price reader WITHOUT AI (no API key, no token cost).

  python rules_extract.py            -> read all scraped posts, write output/rule_listings.csv + rule_report.txt
  python rules_extract.py <post_id>  -> show what was found for one post

What it understands:
  - prices written in the post text ("690.-", "45,000 บาท", "20k", "3,500 / 2,500", "Vาย 350")
  - sellers who post one comment per card with a price + photo ("2,500 บาท" + image)
  - auctions: per-item ("รายการที่ 1", "1.เปิด 1800") or the whole post; bids in replies; end time
  - F-claims (reserved) and seller confirmations (sold), "ขายแล้ว/SOLD"
  - wanted posts ("รับ PSA10 งบ 6,000")
What it cannot do: identify the card from a photo, or read prices written on photos
(those posts are counted in the report as "price in image").
"""
import csv
import json
import re
import sqlite3
import sys
from datetime import datetime, timedelta
from pathlib import Path

BASE = Path(__file__).resolve().parent
DB_PATH = BASE / "data.db"
OUT_DIR = BASE / "output"

# ------------------------------------------------------------------ normalisation
# sellers replace Thai letters with Latin look-alikes to dodge Facebook filters
FIXES = [
    (r"[UV]าย", "ขาย"), (r"[sS][าๅ]ค[าๅ]", "ราคา"), (r"ร[าๅ]ค[ๅ]", "ราคา"), (r"sาย", "ราย"),
    (r"ส่J", "ส่ง"), (r"\bF\b", "F"),
]


def norm(t):
    t = t or ""
    lines = [ln for ln in re.split(r"\n| \| ", t)]
    if lines and lines[0].strip() in ("Claude",):
        lines = lines[1:]
    t = "\n".join(lines)
    if re.match(r"^Photos from .+'s post", t):
        t = ""
    for a, b in FIXES:
        t = re.sub(a, b, t)
    if "\n" not in t and len(t) > 80:
        # text saved without line breaks (older scraper, background tab): split after prices and before [headings]
        t = re.sub(r"(\.-|฿|บาท|THB)(?=\s*[^\s\d,.)\-])", r"\1\n", t)
        t = re.sub(r"(?<=\S)\s*(\[[^\]]{1,20}\])\s*", r"\n\1\n", t)
    # "1500/1500/100/90/290/300" is a list of prices, not a card number -> "1500 / 1500 / 100 / ..."
    t = re.sub(r"(?<![\d/])\d[\d,]*(?:/\d[\d,]*){2,}(?![\d/])", lambda m: " / ".join(m.group(0).split("/")), t)
    # "1300/400" with a 4-digit number is two prices too (card numbers are at most 3 digits each side)
    t = re.sub(r"(?<![\d/])(\d{4,}[\d,]*)/(\d[\d,]*)(?![\d/])|(?<![\d/])(\d[\d,]*)/(\d{4,}[\d,]*)(?![\d/])",
               lambda m: " / ".join(x for x in m.groups() if x), t)
    return t.replace("​", "").replace("﻿", "")


# ------------------------------------------------------------------ price tokens
# grading companies and labels: "PSA 10", "CGC Pristine 10", "AP Pristine 10", "SQC 10", "BGS Black Label 10"
GRADERS = r"PSA|BGS|CGC|CCIC|ARS|TAG|ACE|SQC|AP|PCA|BRG|GEM|SGC|HGA|AGS"
GRADE_PAT = (r"(?i:\b(?:" + GRADERS + r"))(?:\s+(?i:Pristine|Gem\s*Mint|Black\s*Label|Perfect|Mint))?\s*\d+(?:\.\d)?"
             r"|(?i:Pristine|Gem\s*Mint|Black\s*Label)\s*\d+(?:\.\d)?|เกรด\s*\d+")
SHIP_WORDS = r"(?:ค่าส่ง|ค่าจัดส่ง|จัดส่ง|(?<!พร้อม)(?<!ร่วม)(?<!รวม)ส่ง|ems|EMS|Ems|แมส|เดินทาง|ห่างไกล|ทางไกล|พื้นที่พิเศษ|kerry|flash)"
NOT_PRICE = [
    SHIP_WORDS + r"\s*(?:เหมา\s*|เหมาๆ\s*|ทุกรายการ\s*|ตลอดสายย?\s*|บ้านละ\s*|ทุกบ้าน\s*)?[:+]?\s*\d[\d,]*\s*(?:บาท|฿|-|\.-)?",
    r"\+\s*\d+",                                         # "+20" surcharge
    r"(?<![\d/])\d{1,3}/\d{1,3}(?![\d,/])",              # card number 201/165 (no spaces)
    GRADE_PAT,
    r"[Pp][Oo][Pp]\s*\d+",
    r"\b(?:19[5-9]\d|20[0-3]\d|25[4-9]\d)\b",             # years (also Thai Buddhist years 25xx)
    r"\d+\s*(?:ปี|th|st|nd|rd)\b",
    r"[Vv]ol\.?\s*\d+",
    r"\d+\s*(?:ใบ|ซอง|กล่อง|box|Box|BOX|packs?|Pack|sets?|Set|ชุด|ea|pcs|ชิ้น|อัน|รายการ|คน|วัน|ชม\.?|นาที|%|เปอร์)",
    r"(?<![A-Za-z])[xX×]\s*\d+", r"มี\s*\d+", r"เลข\s*\d+", r"\d+\s*-\s*\d+\s*-\s*\d+",
    r"\b\d{1,2}[:.]\d{2}(?:[:;.]\d{2})?\s*(?:น\.?|นาฬิกา)?",  # times
    r"\b\d{1,2}\s*/\s*\d{1,2}\s*/\s*\d{2,4}\b",           # dates "24 / 11 / 2569"
    r"\b\d{1,2}/\d{1,2}(?:/\d{2,4})?\b",                 # dates
    r"\d+\s*(?:น\.|นาฬิกา|โมง|ทุ่ม)", r"ตี\s*\d",
    r"\b[A-Za-z]{1,4}\d+[A-Za-z]*\b",                    # set codes sv2a, m1l, ma7
    r"(?:Gen|gen|GEN)\s*\d+", r"\b151\b",
    r"(?:ลำดับ|รายการที่|รายการ|ข้อ|No\.?|#)\s*\d+",
]
NOT_PRICE_RE = re.compile("|".join(f"(?:{p})" for p in NOT_PRICE))
PRICE_RE = re.compile(
    r"(?<![\d.,])(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)\s*"
    r"(k|K|พัน|หมื่น|แสน)?\s*(฿|บาท|THB|thb|\.-|-(?!\d)|บ\.)?"
)


def find_prices(text, allow_bare=True, min_value=10):
    """Return [(value, strong)] found in text. strong = has a currency/thousand marker."""
    t = NOT_PRICE_RE.sub(" ", text or "")
    out = []
    for m in PRICE_RE.finditer(t):
        num, mult, cur = m.group(1), m.group(2), m.group(3)
        v = float(num.replace(",", ""))
        if mult:
            v *= {"k": 1e3, "K": 1e3, "พัน": 1e3, "หมื่น": 1e4, "แสน": 1e5}[mult]
        if cur == "-" and re.search(r"\s-", m.group(0)):
            cur = None  # "10 - 13,500": a separator, not "13,500-"
        strong = bool(mult or cur or "," in num)
        if v < min_value or v > 5_000_000:
            continue
        if not strong and not allow_bare:
            continue
        out.append((int(v) if v == int(v) else v, strong))
    return out


def has_word(text, pattern):
    return re.search(pattern, text or "", re.I) is not None


# ------------------------------------------------------------------ classification
P_AUCTION = r"ประมูล|ปะมง|ประมง|บิด|บิท|ราคาเปิด|เปิด\s*\d|ปิด\s*(?:วันนี้|คืนนี้|เวลา|\d)|ปิดประมูล|ไม่ต่อเวลา"
P_WANTED = r"(?:^|\s|\n)(?:รับซื้อ|รับ\s*(?:psa|PSA|การ์ด|ซื้อ|เหมา)|หา\s*(?:เหมา|ใบ|การ์ด|ซื้อ)|ตั้งรับ|WTB|wtb)|งบ\s*\d|หาใบ"
P_FSALE = r"คน\s*F|การ\s*F|ปักรอ|เริ่ม\s*\d+\s*บาท|ลำดับการ\s*F"
P_SALE = r"ขาย|ปล่อย|WTS|wts|พร้อมส่ง|ราคา|฿|บาท|\.-|ส่งฟรี|ทักสอบถาม|สนใจ|เหมา|ลดราคา"
P_PRICECHECK = r"ราคาเป็นยังไง|ราคาเท่าไหร่|เท่าไหร่|ประเมินราคา|สอบถามราคา|ราคาตลาด|ประมาณกี่บาท"
P_RULES = r"กฎ(?:กลุ่ม|ของกลุ่ม)?|การเข้าเป็นสมาชิก|ขอเสียงจากทุกท่าน|โพสนี้สำหรับ|ประกาศจากแอดมิน"
P_SPAM = r"hiring|vacanc|job|apply|recruit|oracle|webinar|download|research|UN |NGO"
P_IN_IMAGE = r"ราคา\s*(?:ใน|ตาม|อยู่ใน|บน)\s*(?:รูป|ภาพ)|ราคาตามรูป|ราคาในรูป"
P_IN_COMMENT = r"(?:ใน|ใต้)\s*(?:คอม|เม้น|เมนต์|เม้นท์|เมน|โพส)|พาราในเม้น|รายละเอียด.*(?:คอม|เม้น|เมนต์)"
P_PRIVATE = r"\b(?:ib|IB|Ib|inbox|Inbox)\b|ทักแชท|ทักมา|ทักสอบถาม"
P_SOLD = r"ขายแล้ว|sold|SOLD|Sold|ปิดการขาย|ได้เจ้าของแล้ว|หมดแล้ว"
P_F = r"^\s*(?:[Ff]|เอฟ|F\s*ครับ|F\s*ค่ะ|f\s*ครับ|f\s*ค่ะ|ff|FF|F1|f1)\s*$|(?:^|\s)[Ff](?:\s|$)"
P_CONFIRM = r"ขอบคุณ|ได้เลย|ได้ครับ|ได้ค่ะ|โอน|สรุปยอด|ยืนยัน|รับทราบ|ok|OK|โอเค"


def classify(text, n_comments):
    t = text or ""
    if not t.strip():
        return "unknown"
    if has_word(t[:200], P_RULES):
        return "admin_or_rules"
    if has_word(t, P_SPAM) and not has_word(t, P_SALE + "|" + P_AUCTION):
        return "unrelated"
    if has_word(t, P_AUCTION):
        return "auction"
    if has_word(t, P_WANTED) and not has_word(t, r"ขาย|ปล่อย|WTS|พร้อมส่ง"):
        return "wanted"
    if has_word(t, P_FSALE):
        return "f_sale"
    if has_word(t, P_SALE) or find_prices(t, allow_bare=False):
        return "sale"
    if has_word(t, P_PRICECHECK):
        return "price_check"
    return "other"


# ------------------------------------------------------------------ card attributes from text
def attrs(text):
    t = text or ""
    lang, first = "", None
    for code, pat in (("JP", r"\bJP\b|jp\b|Japan|ญี่ปุ่น|เจแปน"), ("EN", r"\bEN\b|\bEng\b|English|ENG|eng\b|อังกฤษ"),
                      ("TH", r"\bTH\b|ภาษาไทย|การ์ดไทย|ชุดไทย|เวอร์ชั่นไทย|\d+\s*ปีไทย|ไทย\s*$"), ("CN", r"จีน|Chinese|\bCN\b|\bSC\b|\bTC\b"),
                      ("KR", r"เกาหลี|Korean|\bKR\b")):
        m = re.search(pat, t)
        if m and (first is None or m.start() < first):  # the language mentioned first wins
            lang, first = code, m.start()
    g = re.search(r"\b(" + GRADERS + r")(?:\s+(?:Pristine|Gem\s*Mint|Black\s*Label|Perfect))?\s*(\d+(?:\.\d)?)",
                  t, re.I)
    num = re.search(r"(?<![\d/])(\d{1,3}/\d{1,3})(?![\d/])", t)
    sealed = re.search(r"box|bundle|etb|booster|pack|ซอง|กล่อง|ซีล|case|เคส|deck|ชุดพรีเมียม|collection", t, re.I)
    return {
        "language": lang,
        "grading": f"{g.group(1).upper()} {g.group(2)}" if g else "",
        "card_number": num.group(1).replace(" ", "") if num else "",
        "product_type": "sealed" if sealed else ("graded" if g else "single_or_unknown"),
    }


NAME_STRIP_RE = re.compile(NOT_PRICE[0] + r"|\+\s*\d+")
GENERIC = r"^(?:บิดใต้รูปนี้|บิดใต้รูป|เปิด|เริ่ม|ลงครบ|ปักรอ)$"
NAME_PRICE_RE = re.compile(
    r"(?<![\d/])(\d{1,3}(?:,\d{3})+|\d{2,7})(?:\.\d+)?\s*(?:k|K|พัน)?\s*(?:฿|บาท|THB|\.-|บ\.)?(?!\d)(?!/\d)"
    r"(?=\s*$|\s*[|/(\[]|\s+(?:บาท|฿|ส่ง|รวม|ร่วม|มี|ต่อ|/))")


def clean_name(s):
    """Card/product name from a line: keep set names and card numbers, drop prices, shipping, filler."""
    s = NAME_STRIP_RE.sub(" ", s or "")
    s = NAME_PRICE_RE.sub(" ", s)
    s = re.sub(r"(?:ราคา|เปิด|เริ่ม)\s*\d[\d,]*", " ", s)
    s = re.sub(r"(?<![\d/])\d{1,3}(?:,\d{3})+(?:\.\d+)?(?:\.-)?(?![\d/])", " ", s)  # 29,900.-
    s = re.sub(r"ราคา|บาท|฿|THB|\.-|ส่งฟรี|ร่วมส่ง|รวมส่ง|\b(?:EMS|Ems|ems)\b|แมส\S*|นัดรับ.*|ต้นทาง.*|"
               r"รูปเพิ่มเติม\S*|ใต้โพส\S*|มีใบเสร็จ.*|ขาย|ปล่อย|WTS|พร้อมส่ง|ขออนุญาต\S*|แอดมิน\S*|ครับ|ค่ะ|คะ|นะ", " ", s)
    s = re.sub(r"[|:•*\-–—=]+|(?<!\d)/|/(?!\d)", " ", s)
    s = re.sub(r"^\s*\d+\s*[.)]\s*", "", s)
    s = re.sub(r"ต่อ\s*(?:ชุด|ใบ|กล่อง|ซอง)", " ", s)
    s = re.sub(r"\s+", " ", s).strip(" .,[]()")[:120]
    if s.count("(") > s.count(")"):
        s += ")"
    return "" if re.match(GENERIC, s) else s


# ------------------------------------------------------------------ auction end time
THAI_HOUR = r"(\d{1,2})\s*ทุ่ม\s*(ครึ่ง)?"


def auction_end(text, base_date):
    t = text or ""
    m = re.search(r"ปิด[^\n]{0,20}?(\d{1,2})/(\d{1,2})/(\d{2,4})[^\n\d]{0,12}(\d{1,2})[:.](\d{2})", t)
    if m:
        d, mo, y, hh, mm = map(int, m.groups())
        y = y if y > 999 else (y + 2500 - 543 if y > 50 else 2000 + y)
        if y > 2400:
            y -= 543
        try:
            return datetime(y, mo, d, hh % 24, mm)
        except ValueError:
            return None
    m = re.search(r"ปิด[^\n]{0,25}?(\d{1,2})[:.](\d{2})", t)
    if m:
        hh, mm = int(m.group(1)), int(m.group(2))
        if hh < 24 and mm < 60:
            return datetime.combine(base_date, datetime.min.time()) + timedelta(hours=hh, minutes=mm)
    m = re.search(r"ปิด[^\n]{0,25}?" + THAI_HOUR, t)
    if m:
        h = 18 + int(m.group(1))
        return datetime.combine(base_date, datetime.min.time()) + timedelta(hours=h % 24, minutes=30 if m.group(2) else 0)
    return None


# ------------------------------------------------------------------ comments helpers
TIME_TAIL = re.compile(
    r"\s+(?:about\s+)?(?:(?:a\s+few|an?|\d+)\s+\w+\s+ago|yesterday|just\s+now|\d+\s*(?:นาที|ชั่วโมง|วัน|สัปดาห์|เดือน|ปี)\S*.*"
    r"|เมื่อสักครู่|เมื่อวาน.*|ประมาณ.*)$|\s+about$",
    re.I,
)


def clean_author(a):
    """Older scraper versions left time words on names ('Ton Tan about', 'X a year ago')."""
    return TIME_TAIL.sub("", a or "").strip()


def load_post(con, pid):
    p = con.execute("SELECT post_id, post_author, post_text, url, first_seen, last_scraped FROM posts WHERE post_id=?",
                    (pid,)).fetchone()
    latest = con.execute("SELECT MAX(last_seen) FROM comments WHERE post_id=?", (pid,)).fetchone()[0]
    rows = con.execute("SELECT ckey, kind, depth, author, text, images FROM comments WHERE post_id=? AND last_seen=? "
                       "ORDER BY ord", (pid, latest)).fetchall() if latest else []
    threads, cur = [], None
    for ckey, kind, depth, author, text, images in rows:
        try:
            imgs = json.loads(images or "[]")
        except Exception:
            imgs = []
        item = {"ckey": ckey, "author": clean_author(author), "text": (text or "").strip(), "images": imgs,
                "depth": depth}
        if kind == "comment":
            cur = dict(item, replies=[])
            threads.append(cur)
        elif cur is not None:
            cur["replies"].append(item)
    local = {}
    try:
        for owner, path in con.execute("SELECT owner, path FROM images WHERE post_id=? AND url NOT LIKE '%/hads-ak%'",
                                       (pid,)):
            local.setdefault(owner, []).append(path)
    except sqlite3.OperationalError:
        pass
    return p, threads, latest, local


def strip_mention(text, names):
    for n in names:
        if n:
            text = text.replace(n, " ")
    return text


def img_list(c, local):
    if c["ckey"] in local:
        return list(local[c["ckey"]])
    return [i["src"] if isinstance(i, dict) else i for i in c["images"]]


def thread_images(th, seller, local):
    out = list(img_list(th, local))  # copy - never modify the shared list
    for r in th["replies"]:
        if r["author"] == seller:
            out += img_list(r, local)
    return list(dict.fromkeys(out))  # no duplicates, keep order (front first)


def bids_in(replies, seller, names, opening=0):
    bids = []
    for r in replies:
        if r["author"] == seller:
            continue
        ps = [v for v, _ in find_prices(strip_mention(r["text"], names), allow_bare=True)]
        if ps:
            v = max(ps)
            if v >= opening:
                bids.append((v, r["author"], r["text"]))
    return bids


def f_status(th, seller, names):
    """available / reserved (someone F'd) / sold (seller confirmed or said sold)."""
    claimer = ""
    for r in th["replies"]:
        txt = strip_mention(r["text"], names).strip()
        if r["author"] != seller and re.search(P_F, txt):
            claimer = claimer or r["author"]
        if r["author"] == seller and has_word(r["text"], P_SOLD):
            return "sold", claimer
        if r["author"] == seller and claimer and (claimer in r["text"] or has_word(r["text"], P_CONFIRM)):
            return "sold", claimer
    if has_word(th["text"], P_SOLD):
        return "sold", claimer
    return ("reserved", claimer) if claimer else ("available", "")


# ------------------------------------------------------------------ extraction per post
def extract_post(con, pid):
    p, threads, latest, local = load_post(con, pid)
    if not p:
        return None, []
    _, seller, raw_text, url, first_seen, last_scraped = p
    text = norm(raw_text)
    now = datetime.fromisoformat(latest or last_scraped)
    ptype = classify(text, len(threads))
    names = [seller] + [t["author"] for t in threads]
    where = ("image" if has_word(text, P_IN_IMAGE) else "comments" if has_word(text, P_IN_COMMENT)
             else "private" if has_word(text, P_PRIVATE) else "")
    post_imgs = local.get("post", [])
    listings = []

    def add(**kw):
        base = {"post_id": pid, "post_url": url, "seller": seller, "item_label": "", "name_text": "",
                "price": None, "price_type": "", "status": "", "top_bidder_or_buyer": "", "n_bids": 0,
                "source": "", "evidence": "", "images": "", "language": "", "grading": "", "card_number": "",
                "product_type": "", "post_type": ptype, "grid": ""}
        base.update(kw)
        own_text = base["name_text"] + " " + base["evidence"]
        own, whole = attrs(own_text), attrs(text)
        # the post's grade only applies when the post names one grade for everything, and never to a "raw" card
        grades = set(re.findall(r"\b(?:" + GRADERS + r")(?:\s+\w+)?\s*\d+(?:\.\d)?", text, re.I))
        raw = re.search(r"(?<![a-z])raw(?![a-z])|ไม่เกรด|ไม่ได้เกรด|ดิบ|ยังไม่เกรด|ungraded", own_text, re.I)
        if raw or len(grades) > 1:
            whole["grading"] = ""
            if raw:
                own["grading"] = ""
        for k in ("language", "grading", "card_number", "product_type"):
            if not base[k]:
                base[k] = own[k] or (whole[k] if k != "card_number" else "")
        if base["product_type"] == "single_or_unknown" and whole["product_type"] == "sealed" and not own["grading"]:
            base["product_type"] = "sealed?"
        if re.search(r"ยกล็อต|ยกล๊อต|ยกชุด|เหมา|ทั้งหมด|\blot\b", base["name_text"], re.I):
            base["product_type"], base["grading"] = "lot", own["grading"]
        listings.append(base)

    seller_threads = [t for t in threads if t["author"] == seller]
    if ptype in ("unknown", "other") and any(find_prices(t["text"]) and thread_images(t, seller, local)
                                             for t in seller_threads):
        ptype = "sale"  # photo-only post, seller lists prices in the comments

    # ---- auctions
    if ptype == "auction":
        end = auction_end(text, datetime.fromisoformat(first_seen).date())
        closed = bool(end and now > end)
        item_threads = [t for t in seller_threads
                        if re.search(r"รายการที่\s*\d+|^\s*\d+\s*[.)]|เปิด\s*\d|บิดใต้", t["text"])]
        open_m = re.search(r"(?:ราคาเปิด|เปิดรายการละ|เปิดราคา|เปิด|เริ่ม)\s*(?:ที่|รายการละ|ละ|ราคา|ต้น)?\s*"
                           r"(\d[\d,]*)(?!\d|\s*(?:รายการ|ใบ|ชิ้น))", text)
        opening_all = int(open_m.group(1).replace(",", "")) if open_m else 0
        if item_threads:
            for t in item_threads:
                lab = re.search(r"(รายการที่\s*\d+|^\s*\d+)", t["text"])
                om = re.search(r"เปิด\D{0,6}(\d[\d,]*)", t["text"])
                opening = int(om.group(1).replace(",", "")) if om else opening_all
                bids = bids_in(t["replies"], seller, names, opening)
                top = max(bids, key=lambda b: b[0]) if bids else None
                add(item_label=(lab.group(1).strip() if lab else ""), name_text=clean_name(t["text"]),
                    price=top[0] if top else opening or None,
                    price_type=("final_bid" if closed else "current_bid") if top else "opening_bid",
                    status="auction_closed" if closed else "auction_open",
                    top_bidder_or_buyer=top[1] if top else "", n_bids=len(bids), source="auction_item",
                    evidence=top[2] if top else t["text"][:60], images=" ".join(thread_images(t, seller, local)))
        else:
            # whole post is one auction; bids are top-level comments from others
            bids = []
            for t in threads:
                if t["author"] != seller:
                    ps = [v for v, _ in find_prices(strip_mention(t["text"], names))]
                    if ps and max(ps) >= opening_all:
                        bids.append((max(ps), t["author"], t["text"]))
                bids += bids_in(t["replies"], seller, names, opening_all)
            top = max(bids, key=lambda b: b[0]) if bids else None
            add(name_text=clean_name(text.split("\n")[0]), price=top[0] if top else opening_all or None,
                price_type=("final_bid" if closed else "current_bid") if top else "opening_bid",
                status="auction_closed" if closed else "auction_open", top_bidder_or_buyer=top[1] if top else "",
                n_bids=len(bids), source="post_auction", evidence=top[2] if top else "",
                images=" ".join(post_imgs + [i for t in seller_threads for i in thread_images(t, seller, local)]))
        return {"post_type": ptype, "price_location": where or "comments", "auction_end": str(end or "")}, listings

    # ---- wanted
    if ptype == "wanted":
        ps = find_prices(text, allow_bare=False) or find_prices(re.sub(r".*งบ", "", text, flags=re.S))
        add(name_text=clean_name(text.split("\n")[0]), price=max(v for v, _ in ps) if ps else None,
            price_type="buy_offer", status="wanted", source="post_text", evidence=text[:80],
            images=" ".join(post_imgs))
        return {"post_type": ptype, "price_location": "post_text" if ps else where}, listings

    if ptype not in ("sale", "f_sale"):
        return {"post_type": ptype, "price_location": where}, []

    # ---- one photo of several cards + their prices in order: "5. 70/180 / 120/140" (left->right, top->bottom)
    grid_done = set()
    for t in seller_threads:
        imgs = thread_images(t, seller, local)
        m = re.match(r"^\s*(\d{1,3})\s*[.)]\s*(.+)$", (t["text"] or "").replace("\n", " / "))
        if not (m and imgs):
            continue
        rest = m.group(2)
        nums = re.findall(r"\d[\d,]*(?:\.\d+)?", rest)
        leftover = re.sub(r"[\d,./\s฿\-]|บาท", "", rest)
        if len(nums) >= 2 and len(leftover) <= 3 and "/" in rest:
            vals = [float(x.replace(",", "")) for x in nums]
            status, buyer = f_status(t, seller, names)
            for k, v in enumerate(vals, 1):
                add(item_label=f"{m.group(1)}-{k}", name_text="", price=int(v) if v == int(v) else v,
                    price_type="asking", status=status, top_bidder_or_buyer=buyer, source="seller_comment",
                    evidence=f"{t['text'][:50]} (ใบที่ {k}/{len(vals)} ในรูป)", images=" ".join(imgs),
                    grid=f"{k}/{len(vals)}")
            grid_done.add(t["ckey"])

    # ---- seller lists one card per comment ("2,500 บาท" + photo)
    for t in seller_threads:
        if t["ckey"] in grid_done:
            continue
        ps = find_prices(t["text"], allow_bare=True)
        imgs = thread_images(t, seller, local)
        bare_only = re.fullmatch(r"\s*\d[\d,]*\s*(?:บาท|฿|\.-)?\s*.*", t["text"] or "")
        if ps and (imgs or bare_only) and len(t["text"]) < 80:
            status, buyer = f_status(t, seller, names)
            add(name_text=clean_name(t["text"]), price=max(v for v, _ in ps), price_type="asking",
                status=status, top_bidder_or_buyer=buyer, source="seller_comment", evidence=t["text"][:60],
                images=" ".join(imgs))

    # ---- prices in the post text
    if not any(l["source"] == "seller_comment" for l in listings):
        lines = [ln.strip() for ln in text.split("\n") if ln.strip()]
        name_buf = ""
        title = next((clean_name(ln) for ln in lines if len(clean_name(ln)) >= 3), "")
        n_price_lines = sum(1 for ln in lines if find_prices(ln, allow_bare=False)
                            and not has_word(ln, r"มัดจำ|deposit|ผ่อน|ค่าส่ง|ค่าจัดส่ง"))
        for ln in lines:
            if re.search(r"^(?:\+|ค่าส่ง|ส่ง|EMS|ems|แมส|นัดรับ|ต้นทาง|สอบถาม|สนใจ|ทัก|ib|IB|มีหน้าร้าน)", ln) \
                    or has_word(ln, r"มัดจำ|deposit|ผ่อน|ค่าส่ง|ค่าจัดส่ง|^วันที่|^วัน\S*ที่\s*\d"):
                continue
            ps = find_prices(ln, allow_bare=False)
            if not ps:
                bare = find_prices(ln, allow_bare=True)
                # a short line that is basically just numbers ("100 100 450 1000", "1300 / 800")
                if bare and len(re.sub(r"[\d,\s/|.-]", "", ln)) <= 3:
                    ps = bare
                elif bare and has_word(ln, r"ขาย|ราคา|ละ\s*\d|ต่อ|ร่วมส่ง|รวมส่ง|ส่งฟรี"):
                    ps = bare
                elif bare and re.search(r"[A-Za-zก-๙]{3,}.*[\s:=\-–]\s*\d[\d,]*\s*$", ln):
                    ps = bare[-1:]  # "Silver Tempest - 550"
            if not ps:
                if len(clean_name(ln)) >= 3:
                    name_buf = clean_name(ln)
                continue
            st = "sold" if has_word(ln, P_SOLD) else "available"
            disc = re.search(r"(?:ลดเหลือ|เหลือ|ลดราคาเหลือ)\s*(\d[\d,]*)", ln)
            if disc:  # "5,500 THB (ลดเหลือ 5,200)" -> one item at the reduced price
                ps = [(int(disc.group(1).replace(",", "")), True)]
            segs = [sg for sg in re.split(r"\s+/\s+|\s*/\s*(?=\D)", ln) if sg.strip()]
            seg_ps = [find_prices(sg, allow_bare=True) for sg in segs]
            if len(ps) > 1 and len(segs) == len(ps) and all(len(x) == 1 for x in seg_ps) \
                    and any(clean_name(sg) for sg in segs):
                # "เกงก้า 20k / เอเลี่ยนดำ 6,900 / เอเลี่ยนเงิน 7,900" -> name per segment
                for sg, sp in zip(segs, seg_ps):
                    add(name_text=clean_name(sg), price=sp[0][0], price_type="asking", status=st,
                        source="post_text", evidence=sg[:80], images=" ".join(post_imgs))
                continue
            nm = clean_name(ln)
            only_attr = re.fullmatch(r"(?:ภาษา\S*|JP|EN|Eng|TH|CN|NM|Mint|mint|Box|Case|ชุด|ใบ|\s)*", nm or "")
            if len(nm) < 6 or only_attr:  # "Box: 3,800 THB" under a product title line
                ctx = name_buf if (name_buf and n_price_lines != 1) else title
                if ctx and ctx != nm:
                    nm = (ctx + " " + nm).strip()
            ptype_ln = "starting_price" if has_word(ln, r"เริ่ม") else "asking"
            for v, _ in ps:
                add(name_text=nm, price=v, price_type=ptype_ln, status=st,
                    source="post_text", evidence=ln[:80], images=" ".join(post_imgs))
            if len(ps) > 1:  # "3,500 / 2,500 / 2,500" -> separate cards, names only in photos
                for i, l in enumerate(listings[-len(ps):], 1):
                    l["item_label"] = f"#{i}"
    loc = ("comments" if any(l["source"] == "seller_comment" for l in listings)
           else "post_text" if listings else where or ("image?" if post_imgs else "none"))
    return {"post_type": ptype, "price_location": loc}, listings


# ------------------------------------------------------------------ run + report
# skip posts that could not be viewed (deleted/hidden) - they have no author, text, comments or photos
POSTS_SQL = """SELECT post_id FROM posts p WHERE {gone} NOT (
    COALESCE(post_author,'')='' AND COALESCE(post_text,'')='' AND COALESCE(n_comments,0)=0
    AND NOT EXISTS (SELECT 1 FROM images i WHERE i.post_id=p.post_id)) ORDER BY post_id DESC"""


def _ensure_cols(con):
    """Read-only friendly: works on databases from older scraper versions without changing them."""
    global POSTS_SQL
    cols = {r[1] for r in con.execute("PRAGMA table_info(posts)")}
    tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    sql = POSTS_SQL.replace("{gone}", "COALESCE(unavailable,0)=0 AND" if "unavailable" in cols else "")
    if "images" not in tables:
        sql = sql.replace("AND NOT EXISTS (SELECT 1 FROM images i WHERE i.post_id=p.post_id)", "")
    POSTS_SQL = sql


FIELDS = ["post_id", "item_label", "name_text", "product_type", "language", "grading", "card_number", "price",
          "price_type", "status", "top_bidder_or_buyer", "n_bids", "source", "evidence", "images", "post_type",
          "seller", "post_url"]


def run():
    con = sqlite3.connect(DB_PATH)
    _ensure_cols(con)
    OUT_DIR.mkdir(exist_ok=True)
    posts = [r[0] for r in con.execute(POSTS_SQL)]
    all_l, meta = [], {}
    for pid in posts:
        m, ls = extract_post(con, pid)
        if m:
            meta[pid] = m
            all_l += ls
    with open(OUT_DIR / "rule_listings.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS, extrasaction="ignore")
        w.writeheader()
        w.writerows(all_l)

    from collections import Counter
    types = Counter(m["post_type"] for m in meta.values())
    selling = [p for p, m in meta.items() if m["post_type"] in ("sale", "f_sale", "auction", "wanted")]
    with_price = {l["post_id"] for l in all_l if l["price"] is not None}
    loc = Counter(meta[p]["price_location"] for p in selling)
    no_price = [p for p in selling if p not in with_price]
    no_price_loc = Counter(meta[p]["price_location"] or "unknown" for p in no_price)
    ident = sum(1 for l in all_l if l["card_number"] or len(l["name_text"]) >= 6)
    status = Counter(l["status"] for l in all_l)
    src = Counter(l["source"] for l in all_l)
    rep = [
        f"RULE-BASED REPORT (no AI)  {datetime.now():%Y-%m-%d %H:%M}",
        f"posts read: {len(meta)}",
        "post types: " + ", ".join(f"{k}={v}" for k, v in types.most_common()),
        f"buy/sell/auction/wanted posts: {len(selling)}",
        f"  with at least one price found: {len(set(selling) & with_price)} "
        f"({100 * len(set(selling) & with_price) / max(1, len(selling)):.0f}%)",
        f"  no price found: {len(no_price)}  -> where the post says the price is: "
        + ", ".join(f"{k}={v}" for k, v in no_price_loc.most_common()),
        f"photo-only posts with no text and no priced comments: {types.get('unknown', 0)} "
        f"(price/card only in the photos -> needs OCR or AI)",
        f"listings (rows): {len(all_l)}   by source: " + ", ".join(f"{k}={v}" for k, v in src.most_common()),
        "status: " + ", ".join(f"{k}={v}" for k, v in status.most_common()),
        f"listings with some card identity in text (name >= 6 chars or card number): {ident} "
        f"({100 * ident / max(1, len(all_l)):.0f}%)  -> the rest are identifiable only from the photo",
        "",
        "posts with no price found (check these):",
    ] + [f"  {p}  [{meta[p]['post_type']}/{meta[p]['price_location'] or '?'}]" for p in no_price[:40]]
    (OUT_DIR / "rule_report.txt").write_text("\n".join(rep), encoding="utf-8")
    print("\n".join(rep[:10]))
    print(f"\n-> {OUT_DIR / 'rule_listings.csv'}")


def show(pid):
    con = sqlite3.connect(DB_PATH)
    m, ls = extract_post(con, pid)
    print(m)
    for l in ls:
        print({k: l[k] for k in ("item_label", "name_text", "price", "price_type", "status", "top_bidder_or_buyer",
                                 "n_bids", "source", "language", "grading", "card_number", "product_type")})


if __name__ == "__main__":
    if len(sys.argv) > 1:
        show(sys.argv[1])
    else:
        run()
