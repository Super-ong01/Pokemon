# -*- coding: utf-8 -*-
"""
AI price extraction for the scraped Facebook posts (Claude API).

  python extract.py pilot        -> extract the pilot posts (newest 200 scraped with `fb_scraper.py pilot`)
  python extract.py post <id>    -> extract one post (prints the result)
  python extract.py report       -> rebuild output/listings.csv + output/pilot_report.txt

API key: put it in a file named  api_key.txt  in this folder (one line), or set ANTHROPIC_API_KEY.
Step 1 (cheap, text only)  : classify each post (sale / auction / wanted / other ...).
Step 2 (vision)            : read post text + all comments + images -> one row per card.
"""
import asyncio
import base64
import csv
import io
import json
import os
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent
DB_PATH = BASE / "data.db"
OUT_DIR = BASE / "output"
CONFIG_PATH = BASE / "config.json"

DEFAULTS = {
    "classify_model": "claude-haiku-5-5",
    "extract_model": "claude-sonnet-5-5",
    # USD per million tokens (input, output) - check https://platform.claude.com/docs/en/about-claude/pricing
    "prices_per_mtok": {"claude-haiku-5-5": [0.10, 0.50], "claude-sonnet-5-5": [2.0, 10.0]},
    "max_images_for_ai": 20,
    "image_max_side": 1024,
    "parallel_requests": 4,
    "max_comment_lines": 400,
}

EXTRACT_TYPES = {"sale", "auction", "sale_and_auction", "wanted", "trade"}


def log(msg):
    print(f"[{datetime.now():%H:%M:%S}] {msg}", flush=True)


def load_cfg():
    cfg = dict(DEFAULTS)
    if CONFIG_PATH.exists():
        cfg.update(json.loads(CONFIG_PATH.read_text(encoding="utf-8")))
    return cfg


def api_key():
    f = BASE / "api_key.txt"
    if f.exists() and f.read_text(encoding="utf-8").strip():
        return f.read_text(encoding="utf-8").strip()
    return os.environ.get("ANTHROPIC_API_KEY", "")


def db():
    con = sqlite3.connect(DB_PATH)
    con.executescript(
        """
        CREATE TABLE IF NOT EXISTS ai_posts(
            post_id TEXT PRIMARY KEY, post_type TEXT, has_price INTEGER, reason TEXT,
            n_comments_at INTEGER, n_images_sent INTEGER, auction_end TEXT, notes TEXT,
            classify_cost REAL, extract_cost REAL, in_tok INTEGER, out_tok INTEGER, extracted_at TEXT);
        CREATE TABLE IF NOT EXISTS listings(
            post_id TEXT, idx INTEGER, item_label TEXT, card_name TEXT, pokemon TEXT, set_name TEXT,
            set_code TEXT, card_number TEXT, language TEXT, rarity TEXT, variant TEXT,
            grading_company TEXT, grade TEXT, condition TEXT, quantity INTEGER, is_bundle INTEGER,
            price REAL, currency TEXT, price_type TEXT, status TEXT, buyer_or_top_bidder TEXT,
            price_source TEXT, evidence TEXT, image_refs TEXT, image_paths TEXT, confidence REAL,
            extracted_at TEXT, PRIMARY KEY(post_id, idx));
        """
    )
    return con


# ------------------------------------------------------------------ prompts
SYSTEM = """You extract card listings from posts in a Thai Facebook group where people buy, sell,
auction and trade Pokémon cards. Posts are informal Thai/English. You get the post text, every
comment and reply (with who wrote it and whether that person is the SELLER = post author), and photos.

Domain knowledge:
- Prices can be in the post text, written on photos, or in comments (often the seller comments a price
  under each card photo). "690.-" = 690 THB. "1.5k"/"1.5พัน" = 1500. "ส่งฟรี" = free shipping.
  "ค่าส่ง 50" / "ส่ง 50" / "ห่างไกล +20" are SHIPPING fees, never the card price.
- "F" from a buyer = first-come claim -> status reserved (sold if the seller confirms, e.g. "ได้ครับ",
  "โอนได้เลย", "ขอบคุณครับ", or marks it sold/"ขายแล้ว"/"SOLD"/"ปิด").
- Auctions: "เปิด 50" = opening price, "บิด" = bid, "ปิด 20:30" = end time, "ไม่ต่อเวลา" = no extension.
  Bids are numbers in replies (often prefixed by the seller's name because they reply to him).
  Ignore bids that are not higher than the previous one or are posted after the end time.
  If the auction end time has passed (compare with CURRENT TIME) -> status auction_closed and
  price_type final_bid = highest valid bid; otherwise auction_open with current_bid.
- "ib"/"inbox"/"สอบถาม" with no number = price not public -> price null, price_source none.
- "ราคาตามรูป" = price is written on the photo(s).
- "รับซื้อ" = WANTED (buyer looking for cards) -> price_type buy_offer.
- "เทรด" = trade. Graded: PSA/BGS/CGC/ARS + grade number. Raw/ดิบ = ungraded.
- Card language: JP (Japanese text), TH (Thai text), EN, CN, KR. Read set code + number from the photo
  when visible (e.g. "SV2a 201/165", "048/054"). Do not guess numbers you cannot read.
- One row per card (or per lot if one price covers several cards: is_bundle=true, quantity=N).
- Never invent prices. Use confidence 0-1 honestly (low when the card or price is unclear).
- Write card_name in English when you recognise the card (e.g. "Pikachu ex SAR"), else as written."""

CLASSIFY_TOOL = {
    "name": "classify_post",
    "description": "Classify a Facebook group post.",
    "input_schema": {
        "type": "object",
        "properties": {
            "post_type": {"type": "string", "enum": ["sale", "auction", "sale_and_auction", "wanted", "trade",
                                                      "price_check", "discussion", "rules_or_admin", "spam_or_unrelated"]},
            "has_price": {"type": "boolean", "description": "any price/bid/offer appears in text or likely in photos"},
            "reason": {"type": "string"},
        },
        "required": ["post_type", "has_price", "reason"],
    },
}

LISTING_PROPS = {
    "item_label": {"type": "string", "description": "how the post names it, e.g. 'รายการที่ 3' or ''"},
    "card_name": {"type": "string"},
    "pokemon": {"type": "string"},
    "set_name": {"type": "string"},
    "set_code": {"type": "string"},
    "card_number": {"type": "string", "description": "e.g. '201/165' or '' if not readable"},
    "language": {"type": "string", "enum": ["JP", "TH", "EN", "CN", "KR", "other", "unknown"]},
    "rarity": {"type": "string"},
    "variant": {"type": "string", "description": "holo, reverse, promo, 1st edition... or ''"},
    "grading_company": {"type": "string", "description": "PSA/BGS/CGC/ARS or '' if raw"},
    "grade": {"type": "string"},
    "condition": {"type": "string", "description": "mint / near mint / damaged (ตำหนิ) ... or ''"},
    "quantity": {"type": "integer"},
    "is_bundle": {"type": "boolean"},
    "price": {"type": ["number", "null"]},
    "currency": {"type": "string"},
    "price_type": {"type": "string", "enum": ["asking", "current_bid", "final_bid", "opening_bid",
                                              "buy_offer", "trade_value", "unknown"]},
    "status": {"type": "string", "enum": ["available", "reserved", "sold", "auction_open", "auction_closed",
                                          "wanted", "unknown"]},
    "buyer_or_top_bidder": {"type": "string"},
    "price_source": {"type": "string", "enum": ["post_text", "image", "seller_comment", "buyer_comment", "none"]},
    "evidence": {"type": "string", "description": "short quote showing where the price/status came from"},
    "image_refs": {"type": "array", "items": {"type": "integer"}},
    "confidence": {"type": "number"},
}

EXTRACT_TOOL = {
    "name": "record_listings",
    "description": "Record every card listing found in the post.",
    "input_schema": {
        "type": "object",
        "properties": {
            "post_type": CLASSIFY_TOOL["input_schema"]["properties"]["post_type"],
            "auction_end": {"type": "string", "description": "end time as written, or ''"},
            "notes": {"type": "string"},
            "listings": {"type": "array", "items": {"type": "object", "properties": LISTING_PROPS,
                                                    "required": ["card_name", "price", "price_type", "status",
                                                                 "price_source", "confidence"]}},
        },
        "required": ["post_type", "listings"],
    },
}


# ------------------------------------------------------------------ building the post bundle
def post_bundle(con, post_id, cfg):
    p = con.execute("SELECT post_author, post_text, first_seen, last_scraped, url, images_hidden FROM posts "
                    "WHERE post_id=?", (post_id,)).fetchone()
    if not p:
        return None
    seller, text, first_seen, last_scraped, url, hidden = p
    # only comments seen in the latest full scrape (order, threading and relative times all come from it)
    latest = con.execute("SELECT MAX(last_seen) FROM comments WHERE post_id=?", (post_id,)).fetchone()[0]
    comments = con.execute("SELECT ckey, kind, depth, parent_top, ord, author, label, text FROM comments "
                           "WHERE post_id=? AND last_seen=? ORDER BY ord", (post_id, latest)).fetchall()
    if latest:
        last_scraped = latest
    imgs = con.execute("SELECT owner, path FROM images WHERE post_id=? ORDER BY owner='post' DESC, rowid",
                       (post_id,)).fetchall()
    # number images; post images first, then comment images in comment order
    order = {c[0]: c[4] for c in comments}
    imgs = sorted(imgs, key=lambda r: (r[0] != "post", order.get(r[0], 0)))[: cfg["max_images_for_ai"]]
    img_no = {}
    for n, (owner, path) in enumerate(imgs, 1):
        img_no.setdefault(owner, []).append(n)

    lines = []
    top_i = 0
    for ckey, kind, depth, parent, ordn, author, label, ctext in comments[: cfg["max_comment_lines"]]:
        if kind == "comment":
            top_i += 1
            tag = f"C{top_i}"
        else:  # replies always follow their top-level comment on the page
            tag = f"  ↳ reply to C{top_i}" + (" (nested)" if depth == 2 else "")
        when = label.split(" ")[-3:] if label else []
        who = f"{author}{' (SELLER)' if author == seller else ''}"
        pics = f" [IMG {', '.join(map(str, img_no[ckey]))}]" if ckey in img_no else ""
        lines.append(f"{tag} | {who} | {' '.join(when)} | {(ctext or '').strip()[:300]}{pics}")
    head = (
        f"CURRENT TIME (when scraped): {last_scraped}\n"
        f"POST URL: {url}\n"
        f"SELLER / POST AUTHOR: {seller}\n"
        f"POST IMAGES: {', '.join(map(str, img_no.get('post', []))) or 'none'}"
        f"{f' (+{hidden} more photos not shown)' if hidden and len(img_no.get('post', [])) <= 5 else ''}\n\n"
        f"POST TEXT:\n{(text or '').strip()}\n\n"
        f"COMMENTS ({len(comments)}; times are relative to CURRENT TIME):\n" + "\n".join(lines)
    )
    return head, imgs


def encode_image(path, max_side):
    from PIL import Image
    im = Image.open(BASE / path)
    im = im.convert("RGB")
    im.thumbnail((max_side, max_side))
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=85)
    return base64.b64encode(buf.getvalue()).decode()


def cost(cfg, model, usage):
    pin, pout = cfg["prices_per_mtok"].get(model, [0, 0])
    return (usage.input_tokens * pin + usage.output_tokens * pout) / 1e6


# ------------------------------------------------------------------ AI calls
async def classify(client, cfg, head):
    short = head[:6000]
    r = await client.messages.create(
        model=cfg["classify_model"], max_tokens=300, system=SYSTEM,
        tools=[CLASSIFY_TOOL], tool_choice={"type": "tool", "name": "classify_post"},
        messages=[{"role": "user", "content": short}],
    )
    out = next(b.input for b in r.content if b.type == "tool_use")
    return out, cost(cfg, cfg["classify_model"], r.usage)


async def extract(client, cfg, head, imgs):
    content = [{"type": "text", "text": head}]
    for n, (owner, path) in enumerate(imgs, 1):
        try:
            data = encode_image(path, cfg["image_max_side"])
        except Exception:
            continue
        where = "post" if owner == "post" else "a comment (see [IMG n] tags above)"
        content.append({"type": "text", "text": f"IMG {n} (from {where}):"})
        content.append({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": data}})
    content.append({"type": "text", "text": "Record every card listing in this post with record_listings."})
    r = await client.messages.create(
        model=cfg["extract_model"], max_tokens=8000, system=SYSTEM,
        tools=[EXTRACT_TOOL], tool_choice={"type": "tool", "name": "record_listings"},
        messages=[{"role": "user", "content": content}],
    )
    out = next(b.input for b in r.content if b.type == "tool_use")
    return out, cost(cfg, cfg["extract_model"], r.usage), r.usage


async def process_post(client, cfg, con, post_id, sem):
    async with sem:
        b = post_bundle(con, post_id, cfg)
        if not b:
            return
        head, imgs = b
        now = datetime.now().isoformat(timespec="seconds")
        n_comments = con.execute("SELECT n_comments FROM posts WHERE post_id=?", (post_id,)).fetchone()[0]
        try:
            c, c_cost = await classify(client, cfg, head)
        except Exception as e:
            log(f"  ! {post_id} classify failed: {type(e).__name__}: {e}")
            return
        if c["post_type"] not in EXTRACT_TYPES:
            con.execute("INSERT OR REPLACE INTO ai_posts VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (post_id, c["post_type"], int(c["has_price"]), c["reason"], n_comments, 0, "", "",
                         c_cost, 0, 0, 0, now))
            con.commit()
            log(f"  {post_id}: {c['post_type']} - skipped")
            return
        try:
            x, x_cost, usage = await extract(client, cfg, head, imgs)
        except Exception as e:
            log(f"  ! {post_id} extract failed: {type(e).__name__}: {e}")
            return
        con.execute("DELETE FROM listings WHERE post_id=?", (post_id,))
        for i, L in enumerate(x.get("listings", [])):
            refs = [r for r in L.get("image_refs", []) if 1 <= r <= len(imgs)]
            con.execute(
                "INSERT INTO listings VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (post_id, i, L.get("item_label", ""), L.get("card_name", ""), L.get("pokemon", ""),
                 L.get("set_name", ""), L.get("set_code", ""), L.get("card_number", ""), L.get("language", ""),
                 L.get("rarity", ""), L.get("variant", ""), L.get("grading_company", ""), L.get("grade", ""),
                 L.get("condition", ""), L.get("quantity", 1), int(bool(L.get("is_bundle"))), L.get("price"),
                 L.get("currency", "THB") or "THB", L.get("price_type", ""), L.get("status", ""),
                 L.get("buyer_or_top_bidder", ""), L.get("price_source", ""), L.get("evidence", ""),
                 json.dumps(refs), json.dumps([imgs[r - 1][1] for r in refs]), L.get("confidence"), now))
        con.execute("INSERT OR REPLACE INTO ai_posts VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (post_id, x.get("post_type", c["post_type"]), int(c["has_price"]), c["reason"], n_comments,
                     len(imgs), x.get("auction_end", ""), x.get("notes", ""), c_cost, x_cost,
                     usage.input_tokens, usage.output_tokens, now))
        con.commit()
        log(f"  {post_id}: {x.get('post_type')} -> {len(x.get('listings', []))} cards, "
            f"{len(imgs)} images, ${c_cost + x_cost:.4f}")


async def run(post_ids):
    import anthropic
    key = api_key()
    if not key:
        print("ไม่พบ API key: สร้างไฟล์ api_key.txt ในโฟลเดอร์นี้ แล้ววาง key ลงไป (บรรทัดเดียว)")
        return
    cfg = load_cfg()
    con = db()
    done = {r[0] for r in con.execute("SELECT post_id FROM ai_posts")}
    todo = [p for p in post_ids if p not in done]
    log(f"{len(todo)} posts to process ({len(post_ids) - len(todo)} already done)")
    client = anthropic.AsyncAnthropic(api_key=key, max_retries=4)
    sem = asyncio.Semaphore(cfg["parallel_requests"])
    await asyncio.gather(*(process_post(client, cfg, con, p, sem) for p in todo))
    report(con)


# ------------------------------------------------------------------ outputs
def report(con=None):
    con = con or db()
    OUT_DIR.mkdir(exist_ok=True)
    cur = con.execute(
        """SELECT l.*, p.url AS post_url, p.post_author AS seller, ap.post_type
           FROM listings l JOIN posts p USING(post_id) LEFT JOIN ai_posts ap USING(post_id)
           ORDER BY l.post_id DESC, l.idx""")
    cols = [c[0] for c in cur.description]
    rows = [dict(zip(cols, r)) for r in cur]
    with open(OUT_DIR / "listings.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        w.writerows(rows)

    a = con.execute("SELECT COUNT(*), SUM(classify_cost), SUM(extract_cost), SUM(n_images_sent) FROM ai_posts").fetchone()
    types = con.execute("SELECT post_type, COUNT(*) FROM ai_posts GROUP BY 1 ORDER BY 2 DESC").fetchall()
    ext = con.execute("SELECT COUNT(*), AVG(classify_cost+extract_cost) FROM ai_posts WHERE extract_cost>0").fetchone()
    lst = con.execute("SELECT COUNT(*), SUM(price IS NOT NULL), AVG(confidence) FROM listings").fetchone()
    status = con.execute("SELECT status, COUNT(*) FROM listings GROUP BY 1 ORDER BY 2 DESC").fetchall()
    src = con.execute("SELECT price_source, COUNT(*) FROM listings GROUP BY 1 ORDER BY 2 DESC").fetchall()
    lowc = con.execute("SELECT COUNT(*) FROM listings WHERE confidence < 0.6").fetchone()[0]
    total = (a[1] or 0) + (a[2] or 0)
    n = a[0] or 0
    txt = [
        f"PILOT REPORT  {datetime.now():%Y-%m-%d %H:%M}",
        f"posts processed: {n}",
        "post types: " + ", ".join(f"{t}={c}" for t, c in types),
        f"posts sent to full extraction: {ext[0]}  (images sent: {a[3] or 0})",
        f"cards found: {lst[0]}   with a price: {lst[1] or 0}   avg confidence: {(lst[2] or 0):.2f}"
        f"   low confidence (<0.6): {lowc}",
        "status: " + ", ".join(f"{t}={c}" for t, c in status),
        "price found in: " + ", ".join(f"{t}={c}" for t, c in src),
        "",
        f"COST total: ${total:.3f}",
        f"  per post (all posts): ${total / n:.4f}" if n else "",
        f"  per extracted post:   ${(ext[1] or 0):.4f}",
        f"  estimate for 100,000 posts at this mix: ${total / n * 100000:,.0f}"
        f"  (Batch API would be about half)" if n else "",
    ]
    (OUT_DIR / "pilot_report.txt").write_text("\n".join(txt), encoding="utf-8")
    print("\n".join(txt))


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return
    cmd = sys.argv[1]
    con = db()
    if cmd == "pilot":
        try:
            ids = [r[0] for r in con.execute("SELECT post_id FROM pilot")]
        except sqlite3.OperationalError:
            ids = []
        if not ids:
            ids = [r[0] for r in con.execute("SELECT post_id FROM posts ORDER BY post_id DESC LIMIT 200")]
        asyncio.run(run(ids))
    elif cmd == "post" and len(sys.argv) > 2:
        con.execute("DELETE FROM ai_posts WHERE post_id=?", (sys.argv[2],))
        con.commit()
        asyncio.run(run([sys.argv[2]]))
        for r in con.execute("SELECT item_label, card_name, card_number, language, grade, price, price_type, "
                             "status, price_source, confidence FROM listings WHERE post_id=?", (sys.argv[2],)):
            print(r)
    elif cmd == "report":
        report(con)
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
