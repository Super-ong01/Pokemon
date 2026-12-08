# -*- coding: utf-8 -*-
"""
Build viewer.html - a local web page to browse the scraped posts, comments, photos and the
prices found by rules_extract.py. Open it in any browser (photos are loaded from ./images).

  python make_viewer.py
"""
import json
import re
import sqlite3
from datetime import datetime
from pathlib import Path

import rules_extract as rx

BASE = Path(__file__).resolve().parent


def build(identify_minutes=3):
    """identify_minutes: time allowed for matching photos with official card images (new prices only;
    the rest continues on the next run). 0 = only use what was identified before + card numbers."""
    con = sqlite3.connect(rx.DB_PATH)
    pilot = set()
    try:
        pilot = {r[0] for r in con.execute("SELECT post_id FROM pilot")}
    except sqlite3.OperationalError:
        pass
    posts, listings = [], []
    rx._ensure_cols(con)
    keep = {r[0] for r in con.execute(rx.POSTS_SQL)}
    pcols = {r[1] for r in con.execute("PRAGMA table_info(posts)")}
    lf = "COALESCE(last_full, last_scraped)" if "last_full" in pcols else "last_scraped"
    rows = [r for r in con.execute("SELECT post_id, post_author, post_text, url, first_seen, " + lf + ", n_comments, "
                                   "fb_count FROM posts ORDER BY post_id DESC") if r[0] in keep]
    for pid, author, text, url, first_seen, last_scraped, n_comments, fb_count in rows:
        meta, ls = rx.extract_post(con, pid)
        if meta is None:
            continue
        _, threads, latest, local = rx.load_post(con, pid)
        fix = lambda p: p.replace("\\", "/")
        comments = []
        for t in threads:
            comments.append({"a": t["author"], "t": t["text"], "s": t["author"] == author, "d": 0,
                             "i": [fix(p) for p in rx.img_list(t, local)]})
            for r in t["replies"]:
                comments.append({"a": r["author"], "t": r["text"], "s": r["author"] == author, "d": r["depth"] or 1,
                                 "i": [fix(p) for p in rx.img_list(r, local)]})
        post_imgs = [fix(p) for p in local.get("post", [])]
        all_imgs = post_imgs + [p for c in comments if c["s"] for p in c["i"]]
        posts.append({
            "id": pid, "url": url, "author": author, "text": rx.norm(text), "type": meta["post_type"],
            "where": meta.get("price_location", ""), "end": (meta.get("auction_end") or "")[:19],
            "n": n_comments or 0, "fb": fb_count, "seen": (first_seen or "")[:16].replace("T", " "),
            "upd": (last_scraped or "")[:19],
            "imgs": post_imgs, "allimgs": all_imgs[:40], "comments": comments, "pilot": pid in pilot,
            "nl": len(ls),
        })
        for i, l in enumerate(ls):
            # keep the order (front photo in the price comment first, back photo in the reply after);
            # photos not saved locally yet are shown from Facebook's link (expires after a few days)
            imgs = [fix(p) if not p.startswith("http") else p for p in (l["images"] or "").split()]
            listings.append({
                "pid": pid, "i": i, "label": l["item_label"], "name": l["name_text"], "price": l["price"],
                "ptype": l["price_type"], "status": l["status"], "who": l["top_bidder_or_buyer"],
                "bids": l["n_bids"], "src": l["source"], "ev": l["evidence"], "img": imgs[:6],
                "lang": l["language"], "grade": l["grading"], "num": l["card_number"],
                "prod": l["product_type"], "type": l["post_type"], "seller": l["seller"], "url": l["post_url"],
                "grid": l.get("grid", ""),
            })
    from datetime import timezone, timedelta
    # "5. 70/180 / 120/140": prices in the order of the cards in the photo (left->right, top->bottom)
    for l in listings:
        if l.get("grid") and l["img"] and not l["img"][0].startswith("http"):
            k, n = map(int, l["grid"].split("/"))
            try:
                from PIL import Image
                w, h = Image.open(BASE / l["img"][0]).size
            except Exception:
                w, h = 3, 4
            land = w >= h
            layout = {2: (2, 1) if land else (1, 2), 3: (3, 1) if land else (1, 3), 4: (2, 2),
                      6: (3, 2) if land else (2, 3), 8: (4, 2) if land else (2, 4), 9: (3, 3),
                      12: (4, 3) if land else (3, 4)}.get(n)
            if layout:
                cols, rows = layout
                col, row = (k - 1) % cols, (k - 1) // cols
                l["m"] = {"img": l["img"][0], "x": round((col + .5) / cols, 3), "y": round((row + .5) / rows, 3),
                          "t": f"ใบที่ {k} จาก {n} ในรูป (เรียงซ้าย→ขวา บน→ล่าง)",
                          "cols": cols, "rows": rows, "col": col, "row": row}

    # match prices written in the post to cards in group photos (OCR text on the photo, see card_match.py)
    try:
        import card_match as cm
        ocr = cm.load_ocr()
    except Exception:
        ocr = {}
    n_matched = 0
    if ocr:
        by_post = {}
        for gi, l in enumerate(listings):
            by_post.setdefault(l["pid"], []).append((gi, l))
        for p in posts:
            ls = [(gi, l) for gi, l in by_post.get(p["id"], []) if l["src"] == "post_text"]
            if len(ls) < 2 or not p["imgs"]:
                continue
            m = cm.match_post([{"key": gi, "name": l["name"], "evidence": l["ev"]} for gi, l in ls], p["imgs"], ocr)
            for gi, hit in m.items():
                listings[gi]["m"] = {"img": hit["img"], "x": hit["x"], "y": hit["y"], "t": hit["text"]}
                n_matched += 1
    print(f"matched {n_matched} prices to cards in group photos")

    # card name in Thai + English, read from each price's own photo (card_names.py)
    n_named = {"photo": 0, "text": 0}
    try:
        import card_names as cnm
        from collections import Counter
        ocr_th = cm.load_ocr_th()
        shared = Counter(l["img"][0] for l in listings if l["img"])
        for l in listings:
            focus = (l["m"]["img"], l["m"]["x"], l["m"]["y"]) if l.get("m") else None
            # a photo used by several prices is a group photo; boxes/packs/lots are not one card
            own = [] if (l["img"] and shared[l["img"][0]] > 2) or l["prod"] in ("sealed", "lot") else l["img"][:3]
            n = cnm.name_for_listing(own, ocr, cm.species_in(l["name"] or ""), focus, ocr_th, l["name"] or "",
                                     single_price=bool(own) and shared[l["img"][0]] == 1 and not cm.species_in(l["name"] or ""))
            if not n and l["name"]:
                # no Pokemon name found, but the seller wrote an English name (box / set / product / promo)
                en = re.sub(r"[\u0e00-\u0e7f]+", " ", l["name"].split("\n")[0])
                en = re.sub(r"(฿|บาท|\b\d[\d,.]*\s*(k|K)?\s*$)", " ", en)
                en = re.sub(r"\s+", " ", re.sub(r"^[\W_]+|[\W_]+$", "", en.strip())).strip(" -:·(")
                if en.count("(") > en.count(")"):
                    en = en.rsplit("(", 1)[0].strip()
                if len(re.findall(r"[A-Za-z]", en)) >= 4:
                    n = {"th": "", "en": en[:45], "src": "text"}
            if n:
                l["cn"] = {"th": n["th"], "en": n["en"], "src": n["src"], "num": n.get("num", ""), "dex": n.get("dex"),
                           "code": n.get("code", ""), "nophoto": bool(n.get("photo_mismatch"))}
                n_named[n["src"]] += 1
        # card language (TH / JP / EN / CN / KR) from the print on the card; else what the seller wrote
        ptext = {p["id"]: p["text"] for p in posts}
        post_langs = {}

        def cell_boxes(m, w, h, boxes):
            """OCR boxes inside one card of a group photo (grid cell, or around the matched name)."""
            if m.get("cols"):
                cw, ch = w / m["cols"], h / m["rows"]
                x0, y0, x1, y1 = m["col"] * cw, m["row"] * ch, (m["col"] + 1) * cw, (m["row"] + 1) * ch
            else:
                cx, cy = m["x"] * w, m["y"] * h
                x0, y0, x1, y1 = cx - w * .25, cy - h * .2, cx + w * .25, cy + h * .45
            return [b for b in boxes if x0 <= (b[0] + b[2]) / 2 <= x1 and y0 <= (b[1] + b[3]) / 2 <= y1]

        def one_lang(t):
            """Language of a whole post, only if the post names just one ("JP ,EN" names two -> unknown)."""
            found = {code for code, pat in (("JP", r"\bJP\b|ญี่ปุ่น|Japan"), ("EN", r"\bEN\b|\bEng|English|อังกฤษ"),
                                            ("TH", r"การ์ดไทย|ภาษาไทย|ชุดไทย"), ("CN", r"จีน|Chinese|\bCN\b"),
                                            ("KR", r"เกาหลี|Korean|\bKR\b")) if re.search(pat, t or "", re.I)}
            return found.pop() if len(found) == 1 else ""
        n_lang = Counter()
        for l in listings:
            m = l.get("m")
            # one card of a group photo: read only the text inside that card (photos can mix JP and EN cards)
            imgs = [m["img"]] if m else [p for p in l["img"][:3] if not p.startswith("http")]
            best = ("", False)
            for ph in imgs:
                if ph in ocr:
                    w, h, bx = ocr[ph]
                    tb = ocr_th.get(ph, (0, 0, []))[2]
                    if m and w and h:
                        bx, tb = cell_boxes(m, w, h, bx), cell_boxes(m, w, h, tb)
                    r = cnm.photo_lang(bx, tb)
                    if r[1]:
                        best = r
                        break
                    if r[0] and not best[0]:
                        best = r
            # language written for this item only (not the post header "การ์ด JP ,EN" that covers everything)
            item_lang = rx.attrs((l["name"] or "") + "\n" + (l["ev"] or ""))["language"]
            post_lang = post_langs.setdefault(l["pid"], one_lang(ptext.get(l["pid"], "")))
            group = (l["img"] and shared[l["img"][0]] > 2) or l["prod"] in ("sealed", "lot")
            if group and item_lang and not best[1]:
                l["lg"], l["lgs"] = item_lang, "text"
            elif best[1]:  # the print on the card is the most reliable
                l["lg"], l["lgs"] = best[0], "photo"
            elif item_lang or post_lang:
                l["lg"], l["lgs"] = item_lang or post_lang, "text"
            elif best[0]:
                l["lg"], l["lgs"] = best[0], "guess"
            else:
                l["lg"], l["lgs"] = "", ""
            n_lang[l["lg"] or "?"] += 1
        print("card language:", dict(n_lang))

        # exact card (set + number): card number lookup, else photo vs official card images (card_id.py)
        try:
            import time
            import card_id
            t_end = time.time() + identify_minutes * 60
            con_id = card_id.cache()
            n_id = Counter()
            todo = [l for l in listings if l.get("cn") and l["cn"].get("dex")]
            print(f"identifying {len(todo)} cards (set + number); new ones are compared with the official card images"
                  f" for up to {identify_minutes:g} min, the rest continue next time ...", flush=True)
            for i, l in enumerate(todo, 1):
                if i % 25 == 0:
                    left = max(0, int(t_end - time.time()))
                    print(f"  {i}/{len(todo)} checked, {sum(n_id.values())} identified"
                          + (f" ({left // 60} min {left % 60} s left for photo matching)" if left else ""), flush=True)
                l["shared_photo"] = bool(l["img"] and shared[l["img"][0]] > 2 and not l.get("m"))
                r = card_id.identify(l, l["lg"], can_download=time.time() < t_end, con=con_id)
                l.pop("shared_photo", None)
                if r:
                    info = card_id.card_info(r["id"])
                    if info:
                        l["card"] = dict(info, how=r["how"], score=r["score"])
                        if l["lg"] == "TH" and info["lang"] != "TH":
                            # Thai print of the same card (no Thai card list): same picture, but its own market
                            l["card"]["print"] = "TH"
                        else:
                            l["lg"], l["lgs"] = info["lang"], "card"  # the identified card says which language
                        n_id[r["how"]] += 1
            print(f"exact card: {n_id['number']} by card number, {n_id['image']} by photo")
        except Exception as e:
            print("  ! exact card:", type(e).__name__, e)
    except Exception as e:
        print("  ! card names:", e)
    print(f"card names: {n_named['photo']} read from the photo, {n_named['text']} from the post text")
    from datetime import timezone, timedelta
    # every name of each Pokemon (EN / JA / romaji / Thai nicknames) so the search finds "ด้อน" = Charizard
    alias = {}
    try:
        import csv
        dexes = {l["cn"]["dex"] for l in listings if l.get("cn") and l["cn"].get("dex")}
        for r in csv.DictReader(open(BASE / "pokemon_names.csv", encoding="utf-8-sig")):
            if r["id"].isdigit() and int(r["id"]) in dexes:
                alias[int(r["id"])] = " ".join([r["en"], r["ja"], r["roma"], r["th"].replace("|", " ")]).lower()
    except Exception as e:
        print("  ! names:", e)
    data = {"generated": datetime.now(timezone(timedelta(hours=7))).strftime("%Y-%m-%d %H:%M"), "posts": posts,
            "listings": listings, "alias": alias}
    js = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    html = TEMPLATE.replace("/*DATA*/null", js)
    out = BASE / "viewer.html"
    out.write_text(html, encoding="utf-8")
    print(f"viewer.html: {len(posts)} posts, {len(listings)} price rows")
    return out


TEMPLATE = r"""<!DOCTYPE html>
<html lang="th"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Pokemon Card Thailand – ข้อมูลที่ดึงมา</title>
<style>
:root{--bg:#f6f5f2;--card:#fff;--ink:#1d1d1f;--mute:#6b6b70;--line:#e6e4df;--acc:#d9480f;--ok:#2b8a3e;--warn:#e67700;--blue:#1c64c8;--chip:#f1efea}
*{box-sizing:border-box}body{margin:0;font-family:"Sarabun","Noto Sans Thai","Segoe UI",system-ui,sans-serif;background:var(--bg);color:var(--ink);font-size:14px}
header{position:sticky;top:0;z-index:5;background:#1d1d1f;color:#fff;padding:12px 20px;display:flex;gap:18px;align-items:center;flex-wrap:wrap}
header h1{font-size:17px;margin:0;font-weight:700}header .sub{color:#aaa;font-size:12px}
.stats{display:flex;gap:16px;margin-left:auto;flex-wrap:wrap}.stat b{display:block;font-size:18px}.stat span{font-size:11px;color:#bbb}
nav{display:flex;gap:6px;padding:12px 20px 0}nav button{border:0;background:transparent;padding:9px 14px;font:inherit;font-weight:600;color:var(--mute);border-bottom:3px solid transparent;cursor:pointer}
nav button.on{color:var(--ink);border-color:var(--acc)}
.bar{display:flex;gap:8px;flex-wrap:wrap;padding:12px 20px;align-items:center;border-bottom:1px solid var(--line)}
.bar input,.bar select{font:inherit;padding:7px 9px;border:1px solid var(--line);border-radius:7px;background:#fff}
.bar input[type=search]{min-width:240px}.bar .cnt{margin-left:auto;color:var(--mute)}
main{padding:16px 20px 60px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(210px,1fr));gap:14px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;overflow:hidden;cursor:pointer;display:flex;flex-direction:column;transition:box-shadow .15s}
.card:hover{box-shadow:0 4px 16px rgba(0,0,0,.08)}
.thumb{aspect-ratio:3/4;background:#ecebe7 center/cover no-repeat;position:relative}
.thumb .noimg{position:absolute;inset:0;display:grid;place-items:center;color:#aaa;font-size:12px}
.thumb .more{position:absolute;right:6px;bottom:6px;background:rgba(0,0,0,.6);color:#fff;font-size:11px;padding:2px 6px;border-radius:9px}
.body{padding:10px 11px 12px;display:flex;flex-direction:column;gap:6px;flex:1}
.price{font-size:20px;font-weight:800;letter-spacing:-.3px}.price small{font-size:12px;font-weight:600;color:var(--mute);margin-left:4px}
.name{font-weight:600;line-height:1.3;min-height:1.3em;word-break:break-word}.name.empty{color:#aaa;font-weight:400;font-style:italic}
.meta{color:var(--mute);font-size:12px}
.chips{display:flex;flex-wrap:wrap;gap:4px}.chip{background:var(--chip);border-radius:20px;padding:2px 8px;font-size:11px;font-weight:600;color:#444}
.st-available{background:#e6f4ea;color:var(--ok)}.st-sold{background:#fde8e8;color:#c92a2a}.st-reserved{background:#fff3db;color:var(--warn)}
.st-auction_open{background:#e7f0fd;color:var(--blue)}.st-auction_closed{background:#ececf4;color:#5f3dc4}.st-wanted{background:#f3e8fd;color:#862e9c}
.list{display:flex;flex-direction:column;gap:12px;max-width:980px}
.post{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:13px 15px;cursor:pointer;display:flex;gap:14px}
.post .pthumbs{display:grid;grid-template-columns:repeat(2,64px);gap:4px;flex:none}.post .pthumbs div{width:64px;height:64px;background:#ecebe7 center/cover;border-radius:6px}
.post .ptext{white-space:pre-wrap;line-height:1.45;max-height:4.4em;overflow:hidden;margin:6px 0}
.post .head{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.modal{position:fixed;inset:0;background:rgba(20,20,22,.55);display:none;z-index:10;overflow:auto;padding:30px 12px}
.modal.on{display:block}.sheet{background:#fff;max-width:1000px;margin:0 auto;border-radius:12px;padding:20px 22px;position:relative}
.close{position:absolute;right:14px;top:10px;font-size:26px;border:0;background:0;cursor:pointer;color:#888}
.gallery{display:flex;gap:6px;flex-wrap:wrap;margin:10px 0}.gallery img{height:130px;border-radius:6px;cursor:zoom-in;border:1px solid var(--line)}
table{border-collapse:collapse;width:100%;font-size:13px;margin:8px 0 14px}th,td{border-bottom:1px solid var(--line);padding:6px 8px;text-align:left;vertical-align:top}th{color:var(--mute);font-weight:600;font-size:12px}
.cm{padding:6px 10px;border-left:3px solid var(--line);margin:4px 0;background:#fafaf8;border-radius:0 6px 6px 0}
.cm.seller{border-color:var(--acc);background:#fff6f1}.cm .who{font-weight:700;font-size:12px}.cm .who em{font-style:normal;color:var(--acc);font-weight:600;margin-left:4px}
.cm img{height:70px;border-radius:5px;margin:4px 4px 0 0;cursor:zoom-in}
.cn{margin:2px 0 4px;line-height:1.25}.cn b{display:block;font-size:15px}.cn span{font-size:12px;color:var(--mute)}
.cm.d1{margin-left:26px}.cm.d2{margin-left:52px}
.kinds{display:flex;gap:8px;padding:12px 20px 0;flex-wrap:wrap}
.kinds button{border:1px solid var(--line);background:#fff;border-radius:22px;padding:7px 14px;font:inherit;font-weight:700;cursor:pointer;color:#444}
.langs{padding-top:8px}.langs button{font-weight:600;padding:5px 12px;font-size:13px}.langs b{font-size:12px;color:var(--mute);align-self:center;margin-right:2px}
.chip.lg{background:#e7f0ff;color:#1c4fa0}
.kinds button span{font-weight:600;color:var(--mute);margin-left:6px;font-size:12px}
.kinds button.on{background:var(--ink);color:#fff;border-color:var(--ink)}.kinds button.on span{color:#ccc}
.k-sale{background:#e6f4ea;color:var(--ok)}.k-auction{background:#e7f0fd;color:var(--blue)}.k-wanted{background:#f3e8fd;color:#862e9c}.k-other{background:var(--chip);color:#555}
.grps{display:grid;grid-template-columns:repeat(auto-fill,minmax(210px,1fr));gap:12px}
.grp{background:#fff;border:1px solid var(--line);border-radius:10px;overflow:hidden;cursor:pointer}.grp:hover{box-shadow:0 4px 14px rgba(0,0,0,.1)}
.grp .im{height:250px;background:#eee;overflow:hidden}.grp .im img{width:100%;height:100%;object-fit:cover}
.grp .tb{padding:10px 12px}.grp .best{font-size:22px;font-weight:800;color:var(--ok)}.grp .best small{font-size:12px;color:var(--mute);font-weight:600;margin-left:4px}
.setl{font-size:13px;font-weight:700;color:#1c4fa0;margin:-2px 0 2px}.setl.un{color:var(--warn)}
.grp .nm{font-weight:700;font-size:15px;margin:2px 0 4px}.grp .none{font-size:15px;color:var(--mute);font-weight:700}
.crow{display:grid;grid-template-columns:90px 1fr auto;gap:12px;align-items:center;border-bottom:1px solid var(--line);padding:10px 0}
.crow .th{width:90px;height:120px;border-radius:6px;overflow:hidden;background:#eee}.crow .th img{width:100%;height:100%;object-fit:cover}
.crow .p{font-size:20px;font-weight:800;text-align:right}.crow.cheap .p{color:var(--ok)}
.tiles{display:grid;grid-template-columns:repeat(auto-fill,minmax(190px,1fr));gap:12px}
.tile{background:#fff;border:1px solid var(--line);border-radius:10px;overflow:hidden;cursor:zoom-in;display:flex;flex-direction:column}
.tile:hover{box-shadow:0 4px 16px rgba(0,0,0,.08)}
.tile .im{aspect-ratio:3/4;background:#ecebe7;overflow:hidden}
.tag{position:absolute;transform:translate(-50%,-100%);background:var(--acc);color:#fff;font-weight:800;font-size:13px;padding:3px 8px;border-radius:12px;white-space:nowrap;box-shadow:0 2px 6px rgba(0,0,0,.4);pointer-events:none}
.tag.me{background:#1c64c8;font-size:15px;outline:3px solid #fff}.tile .im img{width:100%;height:100%;object-fit:cover;display:block}
.tile .tb{padding:8px 10px 10px;display:flex;flex-direction:column;gap:4px}
.tile .pr{font-size:19px;font-weight:800}.tile .pr small{font-size:11px;color:var(--mute);font-weight:600;margin-left:4px}
.tv .pr small{font-size:13px;color:var(--mute);font-weight:600;margin-left:6px}
.noprice{color:#aaa;font-size:14px;font-weight:600}.note{font-size:11px;color:var(--warn)}
.tv{position:fixed;inset:0;background:rgba(15,15,17,.92);display:none;z-index:15}.tv.on{display:flex}
.tv .big{flex:1;position:relative;min-width:0;min-height:50vh}
.tv .big img{position:absolute;left:20px;top:20px;width:calc(100% - 40px);height:calc(100% - 40px);object-fit:contain}
.tv .side{width:340px;background:#fff;padding:20px;overflow:auto;position:relative}
.tv .nav{position:absolute;top:50%;transform:translateY(-50%);font-size:40px;color:#fff;background:rgba(255,255,255,.12);border:0;width:52px;height:80px;cursor:pointer;border-radius:8px}
.tv .prev{left:10px}.tv .next{right:350px}
.tv .side .pl div{display:flex;justify-content:space-between;gap:8px;border-bottom:1px solid var(--line);padding:6px 0}
.btn{display:inline-block;background:var(--ink);color:#fff;border:0;padding:8px 12px;border-radius:7px;font:inherit;cursor:pointer;margin-top:10px}
@media(max-width:800px){.tv{flex-direction:column}.tv .side{width:auto;max-height:45vh}.tv .next{right:10px}}
.lb{position:fixed;inset:0;background:rgba(0,0,0,.9);display:none;z-index:20;place-items:center;cursor:zoom-out}.lb.on{display:grid}.lb img{width:96vw;height:94vh;object-fit:contain}
a{color:var(--blue)}h2{font-size:16px;margin:16px 0 6px}.ptext-full{white-space:pre-wrap;line-height:1.55;background:#fafaf8;padding:10px 12px;border-radius:8px}
.empty-state{color:var(--mute);padding:40px;text-align:center}
</style></head><body>
<header><div><h1>Pokemon Card Thailand – ข้อมูลที่ดึงมา</h1><div class="sub" id="gen"></div></div><div class="stats" id="stats"></div></header>
<nav><button data-tab="compare" class="on">เทียบราคา</button><button data-tab="tiles">รูป + ราคา</button><button data-tab="listings">ราคาที่อ่านได้</button><button data-tab="posts">โพสต์ทั้งหมด</button></nav>
<div class="kinds" id="kinds"></div>
<div class="kinds langs" id="langs"></div>
<div class="bar" id="bar"></div>
<main id="main"></main>
<div class="modal" id="modal"><div class="sheet" id="sheet"></div></div>
<div class="lb" id="lb"><img id="lbimg" alt=""></div>
<div class="tv" id="tv"><button class="nav prev" onclick="tvGo(-1)">‹</button><div class="big" onclick="tvClose()" style="position:relative"><img id="tvimg" alt="" onload="drawTags()">
<div id="tvhint" style="display:none;position:absolute;bottom:14px;left:50%;transform:translateX(-50%);background:rgba(0,0,0,.7);color:#fff;font-size:12px;padding:5px 10px;border-radius:12px">รูปนี้ยังเป็นรูปเล็กจาก Facebook – รัน 6_pilot_scrape_200.bat เพื่อเก็บรูปเต็ม</div></div>
<button class="nav next" onclick="tvGo(1)">›</button><div class="side" id="tvside"></div></div>
<script>
const D=/*DATA*/null;
const $=s=>document.querySelector(s), esc=s=>String(s??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const P=Object.fromEntries(D.posts.map(p=>[p.id,p]));
const TH={available:'ขายอยู่',reserved:'จองแล้ว (F)',sold:'ขายแล้ว',auction_open:'กำลังประมูล',auction_closed:'ปิดประมูล',wanted:'รับซื้อ',
 asking:'ราคาตั้ง',current_bid:'บิดปัจจุบัน',final_bid:'บิดสุดท้าย',opening_bid:'ราคาเปิด',buy_offer:'งบรับซื้อ',starting_price:'เริ่มต้น',
 sale:'ขาย',f_sale:'ขายแบบ F',auction:'ประมูล',wanted_t:'รับซื้อ',price_check:'ถามราคา',other:'อื่นๆ',unknown:'รูปล้วน',admin_or_rules:'แอดมิน/กฎ',unrelated:'ไม่เกี่ยว',
 post_text:'ในโพสต์',seller_comment:'comment ผู้ขาย',auction_item:'รายการประมูล',post_auction:'ประมูลทั้งโพสต์',
 sealed:'ของซีล','sealed?':'ของซีล?',lot:'ยกล็อต/เหมา',graded:'การ์ดเกรด',single_or_unknown:'การ์ด/ไม่ระบุ'};
const t=k=>TH[k]||k||'';
const fmt=n=>n==null?'—':Number(n).toLocaleString('th-TH');
let tab='compare';
const F={q:'',status:'',type:'',prod:'',min:'',max:'',img:false,sort:'new',group:true,priced:true,kind:'',lang:'',grade:'',avail:false,exact:false,set:''};
const LGN={TH:'ไทย',JP:'ญี่ปุ่น',EN:'อังกฤษ',CN:'จีน',KR:'เกาหลี'};
const LGS={card:'จากการ์ดที่ระบุได้ (ชุด+เลขการ์ด)',photo:'ดูจากตัวการ์ดในรูป',text:'จากที่คนขายเขียน',guess:'เดาจากรูป (ตัวหนังสือบนการ์ดอ่านไม่ออก)'};
function tileLang(x){ const l=x.prices.find(l=>l.lg); return l?l.lg:''; }
function langOK(lg){ return !F.lang||(F.lang=='?'?!lg:lg==F.lang); }
function langChip(l){ return l&&l.lg?`<span class="chip lg" title="${esc(LGS[l.lgs]||'')}">${LGN[l.lg]||l.lg}${l.lgs=='guess'?'?':''}</span>`:''; }
const KIND=t=>t=='sale'||t=='f_sale'?'sale':t=='auction'?'auction':t=='wanted'?'wanted':'other';
const KNAME={sale:'ขาย',auction:'ประมูล',wanted:'รับซื้อ',other:'อื่นๆ'};
function ago(iso){ if(!iso) return ''; const d=new Date(iso.replace(' ','T')); if(isNaN(d)) return '';
 const m=Math.round((Date.now()-d)/60000); if(m<2) return 'เมื่อสักครู่'; if(m<60) return m+' นาทีที่แล้ว';
 const h=Math.round(m/60); if(h<48) return h+' ชม.ที่แล้ว'; return Math.round(h/24)+' วันที่แล้ว'; }
// auctions whose end time has passed are closed even if the last read was before the end
for(const l of D.listings){ const p=P[l.pid]; if(l.status=='auction_open'&&p&&p.end&&new Date(p.end.replace(' ','T'))<Date.now()){
 l.status='auction_closed'; if(l.ptype=='current_bid') l.ptype='final_bid'; } }
function genText(){ $('#gen').textContent='ข้อมูลล่าสุด '+D.generated+' ('+ago(D.generated)+') · หน้าเว็บรีเฟรชเองเมื่อมีข้อมูลใหม่ · ราคาอ่านด้วยกฎ Python (ไม่ใช้ AI)'; }
genText(); setInterval(genText,60000);
const priced=D.listings.filter(l=>l.price!=null);
$('#stats').innerHTML=[['โพสต์',D.posts.length],['comment',D.posts.reduce((a,p)=>a+p.comments.length,0)],['รายการราคา',priced.length],
 ['ขายแล้ว/จอง',D.listings.filter(l=>l.status=='sold'||l.status=='reserved').length],['ประมูลอยู่',D.listings.filter(l=>l.status=='auction_open').length]]
 .map(([k,v])=>`<div class="stat"><b>${fmt(v)}</b><span>${k}</span></div>`).join('');
// one tile per item: all photos of the same card (front/back) together with its price(s)
const TILES=[];
(function(){
 const by={}; D.listings.forEach(l=>(by[l.pid]=by[l.pid]||[]).push(l));
 for(const p of D.posts){
  const ls=by[p.id]||[], used=new Set();
  const grid=ls.filter(l=>l.m&&l.src!='post_text');
  grid.forEach(l=>TILES.push({imgs:[l.m.img,...l.img.filter(i=>i!=l.m.img)],pid:p.id,prices:[l],how:'grid',focus:l.m}));
  grid.forEach(l=>l.img.forEach(i=>used.add(i)));
  for(const l of ls) if(l.src!='post_text'&&l.img.length&&!l.m){
   const ims=l.img.filter(im=>!used.has(im)); ims.forEach(im=>used.add(im));
   if(ims.length) TILES.push({imgs:ims,pid:p.id,prices:[l],how:'own'});
  }
  let txt=ls.filter(l=>l.src=='post_text'||!l.img.length); const pim=p.allimgs.filter(i=>!used.has(i));
  // prices matched to a card inside a group photo (by the name read on the photo)
  txt.filter(l=>l.m).forEach(l=>TILES.push({imgs:[l.m.img],pid:p.id,prices:[l],how:'ocr',focus:l.m}));
  txt=txt.filter(l=>!l.m);
  if(!txt.length&&ls.some(l=>l.m)) continue;  // every price was matched to its card
  if(!pim.length){ if(txt.length) TILES.push({imgs:[],pid:p.id,prices:txt,how:txt.length>1?'list':'one'}); continue; }
  if(pim.length>1&&pim.length==txt.length) pim.forEach((im,i)=>TILES.push({imgs:[im],pid:p.id,prices:[txt[i]],how:'order'}));
  else TILES.push({imgs:pim,pid:p.id,prices:txt,how:txt.length>1?'list':(txt.length?'one':'none')});
 }
})();
function opts(vals,cur,all){return `<option value="">${all}</option>`+vals.map(v=>`<option value="${esc(v)}" ${v==cur?'selected':''}>${esc(t(v))}</option>`).join('')}
function uniq(a){return [...new Set(a.filter(Boolean))]}
function bar(){
 if(tab=='compare'){
  $('#bar').innerHTML=`<input type="search" id="q" placeholder="พิมพ์ชื่อการ์ด เช่น Charizard, ลิซาร์ดอน, ด้อน, リザードン" value="${esc(F.q)}" style="min-width:320px">
  <select id="grade"><option value="">ทุกแบบ</option><option value="raw">การ์ดไม่เกรด</option><option value="graded">การ์ดเกรด (PSA/BGS…)</option></select>
  <select id="set" style="max-width:260px">${setOpts()}</select>
  <select id="sort"><option value="pop">มีคนขายเยอะสุดก่อน</option><option value="pa">ถูกสุดก่อน</option><option value="pd">แพงสุดก่อน</option></select>
  <label><input type="checkbox" id="avail" ${F.avail?'checked':''}> เฉพาะที่ยังขายอยู่</label>
  <label title="ซ่อนการ์ดที่ระบบยังไม่รู้ว่าเป็นชุดไหน เลขอะไร"><input type="checkbox" id="exact" ${F.exact?'checked':''}> เฉพาะที่รู้ชุด+เลขการ์ดแน่นอน</label><span class="cnt" id="cnt"></span>`;
  $('#exact').onchange=e=>{F.exact=e.target.checked; render()};
  $('#sort').value=['pop','pa','pd'].includes(F.sort)?F.sort:'pop'; $('#grade').value=F.grade||'';
  ['q','sort','grade','set'].forEach(id=>{const e=$('#'+id); e.oninput=()=>{F[id]=e.value; render()}});
  $('#avail').onchange=e=>{F.avail=e.target.checked; render()};
  return;
 }
 if(tab=='tiles'){
  const st=uniq(D.listings.map(x=>x.status)), ty=uniq(D.posts.map(x=>x.type));
  $('#bar').innerHTML=`<input type="search" id="q" placeholder="ค้นหาชื่อการ์ด ข้อความ หรือชื่อคนขาย" value="${esc(F.q)}">
  <select id="status">${opts(st,F.status,'ทุกสถานะ')}</select><select id="type">${opts(ty,F.type,'ทุกประเภทโพสต์')}</select>
  <input id="min" type="number" placeholder="ราคาต่ำสุด" style="width:110px" value="${F.min}"><input id="max" type="number" placeholder="ราคาสูงสุด" style="width:110px" value="${F.max}">
  <label><input type="checkbox" id="priced" ${F.priced?'checked':''}> เฉพาะรายการที่มีราคา</label>
  <select id="sort"><option value="new">ใหม่สุดก่อน</option><option value="pa">ราคาต่ำ→สูง</option><option value="pd">ราคาสูง→ต่ำ</option></select>
  <span class="cnt" id="cnt"></span>`;
  $('#sort').value=F.sort;
  ['q','status','type','min','max','sort'].forEach(id=>{const e=$('#'+id); e.oninput=()=>{F[id]=e.value; render()}});
  $('#priced').onchange=e=>{F.priced=e.target.checked; render()};
  return;
 }
 const L=tab=='listings', src=L?D.listings:D.posts;
 $('#bar').innerHTML=`<input type="search" id="q" placeholder="ค้นหาชื่อการ์ด ข้อความ หรือชื่อคนขาย" value="${esc(F.q)}">
 ${L?`<select id="status">${opts(uniq(src.map(x=>x.status)),F.status,'ทุกสถานะ')}</select>`:''}
 <select id="type">${opts(uniq(src.map(x=>x.type)),F.type,'ทุกประเภทโพสต์')}</select>
 ${L?`<select id="prod">${opts(uniq(src.map(x=>x.prod)),F.prod,'ทุกชนิดสินค้า')}</select>
 <input id="min" type="number" placeholder="ราคาต่ำสุด" style="width:110px" value="${F.min}"><input id="max" type="number" placeholder="ราคาสูงสุด" style="width:110px" value="${F.max}">`:''}
 <label><input type="checkbox" id="img" ${F.img?'checked':''}> มีรูป</label>
 ${L?`<label title="หลายราคาที่ใช้รูปรวมรูปเดียวกันในโพสต์เดียว"><input type="checkbox" id="group" ${F.group?'checked':''}> รวมรายการที่ใช้รูปเดียวกัน</label>`:''}
 <select id="sort"><option value="new">ใหม่สุดก่อน</option>${L?'<option value="pa">ราคาต่ำ→สูง</option><option value="pd">ราคาสูง→ต่ำ</option>':'<option value="cm">comment มากสุด</option>'}</select>
 <span class="cnt" id="cnt"></span>`;
 $('#sort').value=F.sort;
 ['q','status','type','prod','min','max','sort'].forEach(id=>{const e=$('#'+id); if(e) e.oninput=()=>{F[id]=e.value; render()}});
 $('#img').onchange=e=>{F.img=e.target.checked; render()};
 if($('#group')) $('#group').onchange=e=>{F.group=e.target.checked; render()};
}
function match(s){return !F.q||s.toLowerCase().includes(F.q.toLowerCase())}
function kinds(){
 if(tab=='compare'){ $('#kinds').innerHTML=''; buildGroups();
  const gs=GROUPS.filter(g=>gradeOK(g)), lc={}; gs.forEach(g=>lc[g.lg||'?']=(lc[g.lg||'?']||0)+1);
  $('#langs').innerHTML='<b>ภาษาการ์ด</b>'+[['','ทุกภาษา',gs.length],...['TH','JP','EN','CN','KR'].filter(k=>lc[k]).map(k=>[k,LGN[k],lc[k]]),...(lc['?']?[['?','ไม่ทราบ',lc['?']]]:[])]
   .map(([k,n,c])=>`<button data-l="${k}" class="${F.lang==k?'on':''}">${n}<span>${fmt(c)}</span></button>`).join('');
  $('#langs').querySelectorAll('button').forEach(b=>b.onclick=()=>{F.lang=b.dataset.l; render()}); return; }
 const items=tab=='tiles'?TILES.filter(x=>!F.priced||tilePrices(x).length).map(x=>P[x.pid].type):tab=='listings'?D.listings.map(l=>l.type):D.posts.map(p=>p.type);
 const c={sale:0,auction:0,wanted:0,other:0}; items.forEach(t=>c[KIND(t)]++);
 $('#kinds').innerHTML=`<button data-k="" class="${F.kind==''?'on':''}">ทั้งหมด<span>${fmt(items.length)}</span></button>`+
  ['sale','auction','wanted','other'].map(k=>`<button data-k="${k}" class="${F.kind==k?'on':''}">${KNAME[k]}<span>${fmt(c[k])}</span></button>`).join('');
 $('#kinds').querySelectorAll('button').forEach(b=>b.onclick=()=>{F.kind=b.dataset.k; render()});
 if(tab=='posts'){ $('#langs').innerHTML=''; return; }
 const lgs=tab=='tiles'?TILES.filter(x=>(!F.priced||tilePrices(x).length)&&(!F.kind||KIND(P[x.pid].type)==F.kind)).map(tileLang)
   :D.listings.filter(l=>!F.kind||KIND(l.type)==F.kind).map(l=>l.lg||'');
 const lc={}; lgs.forEach(g=>lc[g||'?']=(lc[g||'?']||0)+1);
 $('#langs').innerHTML='<b>ภาษาการ์ด</b>'+[['','ทุกภาษา',lgs.length],...['TH','JP','EN','CN','KR'].filter(k=>lc[k]).map(k=>[k,LGN[k],lc[k]]),...(lc['?']?[['?','ไม่ทราบ',lc['?']]]:[])]
   .map(([k,n,c])=>`<button data-l="${k}" class="${F.lang==k?'on':''}">${n}<span>${fmt(c)}</span></button>`).join('');
 $('#langs').querySelectorAll('button').forEach(b=>b.onclick=()=>{F.lang=b.dataset.l; render()});
}
let SHOWN=[];
function tilePrices(x){return x.prices.filter(l=>l.price!=null)}
function render(){
 const m=$('#main'); kinds();
 if(tab=='compare'){
  const q=F.q.trim().toLowerCase();
  let a=GROUPS.filter(g=>gradeOK(g)&&setOK(g)&&langOK(g.lg)&&(!F.avail||g.min!=null)&&(!q||g.name.toLowerCase().includes(q)||(D.alias[g.dex]||'').includes(q)));
  const srt=['pop','pa','pd'].includes(F.sort)?F.sort:'pop';
  if(srt=='pop') a.sort((x,y)=>(!!x.unsure-!!y.unsure)||y.items.length-x.items.length||(x.min??1e12)-(y.min??1e12));
  else if(srt=='pa') a.sort((x,y)=>(x.min??1e12)-(y.min??1e12)); else a.sort((x,y)=>(y.min??-1)-(x.min??-1));
  SHOWG=a; $('#cnt').textContent=fmt(a.length)+' การ์ด · '+fmt(a.reduce((n,g)=>n+g.items.length,0))+' ประกาศ';
  m.innerHTML=a.length?`<div class="meta" style="margin-bottom:10px">รวมประกาศของการ์ดชื่อเดียวกัน ภาษาเดียวกัน และเกรดเดียวกันไว้ด้วยกัน · ราคาถูกสุด = ราคาตั้งขายที่ยังขายอยู่ (ไม่นับบิดประมูล) · กดที่การ์ดเพื่อดูทุกประกาศเรียงจากถูกไปแพง</div><div class="grps">${a.slice(0,1500).map(grp).join('')}</div>`
   :'<div class="empty-state">ไม่พบการ์ดนี้ ลองพิมพ์ชื่ออื่น หรือดูแท็บ "รูป + ราคา"</div>';
  m.querySelectorAll('.grp').forEach(c=>c.onclick=()=>openGroup(+c.dataset.i));
  return;
 }
 if(tab=='tiles'){
  let a=TILES.filter(x=>{const pr=tilePrices(x), p=P[x.pid];
   if(F.priced&&!pr.length) return false;
   if(F.kind&&KIND(p.type)!=F.kind) return false;
   if(!langOK(tileLang(x))) return false;
   if(F.status&&!x.prices.some(l=>l.status==F.status)) return false;
   if(F.type&&p.type!=F.type) return false;
   if(F.min!==''&&!pr.some(l=>l.price>=+F.min)) return false;
   if(F.max!==''&&!pr.some(l=>l.price<=+F.max)) return false;
   return match([p.text,p.author,...x.prices.map(l=>[l.name,l.ev,l.label,l.num,l.grade,l.cn?l.cn.th+' '+l.cn.en+' '+l.cn.num:''].join(' '))].join(' '));});
  const lo=x=>{const pr=tilePrices(x);return pr.length?Math.min(...pr.map(l=>l.price)):null};
  if(F.sort=='pa')a.sort((x,y)=>(lo(x)??1e12)-(lo(y)??1e12)); else if(F.sort=='pd')a.sort((x,y)=>(lo(y)??-1)-(lo(x)??-1));
  SHOWN=a; $('#cnt').textContent=fmt(a.length)+' รายการ ('+fmt(a.reduce((n,x)=>n+x.imgs.length,0))+' รูป)';
  m.innerHTML=a.length?`<div class="tiles">${a.slice(0,2000).map(tile).join('')}</div>`:'<div class="empty-state">ไม่มีรูปตามตัวกรอง</div>';
  m.querySelectorAll('.tile').forEach(c=>c.onclick=()=>tvOpen(+c.dataset.i));
  return;
 }
 if(tab=='listings'){
  let a=D.listings.filter(l=>(!F.kind||KIND(l.type)==F.kind)&&langOK(l.lg||'')&&(!F.status||l.status==F.status)&&(!F.type||l.type==F.type)&&(!F.prod||l.prod==F.prod)
   &&(F.min===''||(l.price!=null&&l.price>=+F.min))&&(F.max===''||(l.price!=null&&l.price<=+F.max))&&(!F.img||l.img.length)
   &&match([l.name,l.ev,l.seller,l.label,l.num,l.grade,P[l.pid]?.text,l.cn?l.cn.th+' '+l.cn.en:''].join(' ')));
  if(F.sort=='pa')a.sort((x,y)=>(x.price??1e12)-(y.price??1e12)); else if(F.sort=='pd')a.sort((x,y)=>(y.price??-1)-(x.price??-1));
  $('#cnt').textContent=fmt(a.length)+' รายการ';
  let cards=a;
  if(F.group){ // several prices from one post that share the same photo(s) -> one card
   const seen={}; cards=[];
   for(const l of a){const k=l.pid+'|'+(l.img[0]||'')+'|'+l.src;
    if(l.src=='post_text'||!l.img.length){ if(seen[k]){seen[k].items.push(l);continue} const g={...l,items:[l]}; seen[k]=g; cards.push(g);} else cards.push({...l,items:[l]});}
  }
  m.innerHTML=cards.length?`<div class="grid">${cards.slice(0,1500).map(card).join('')}</div>`:'<div class="empty-state">ไม่มีรายการตามตัวกรอง</div>';
  m.querySelectorAll('.card').forEach(c=>c.onclick=()=>openPost(c.dataset.pid));
 }else{
  let a=D.posts.filter(p=>(!F.kind||KIND(p.type)==F.kind)&&(!F.type||p.type==F.type)&&(!F.img||p.allimgs.length)&&match([p.text,p.author,...p.comments.map(c=>c.t)].join(' ')));
  if(F.sort=='cm')a.sort((x,y)=>y.n-x.n);
  $('#cnt').textContent=fmt(a.length)+' โพสต์';
  m.innerHTML=`<div class="list">${a.map(postRow).join('')}</div>`;
  m.querySelectorAll('.post').forEach(c=>c.onclick=()=>openPost(c.dataset.pid));
 }
}
function priceHTML(x){
 const pr=tilePrices(x);
 if(!pr.length) return '<span class="noprice">ไม่มีราคา</span>';
 if(pr.length==1) return '฿'+fmt(pr[0].price)+`<small>${esc(t(pr[0].ptype))}</small>`;
 const v=pr.map(l=>l.price); return '฿'+fmt(Math.min(...v))+' – '+fmt(Math.max(...v))+`<small>${pr.length} ราคา</small>`;
}
// ---------- เทียบราคา: same card name + language + grade = one group
const AVAIL=new Set(['available']), SOLD=new Set(['sold','reserved','auction_closed']);
let GROUPS=[], SHOWG=[];
function setOpts(){
 buildGroups(); const c={}; let un=0;
 GROUPS.forEach(g=>{ if(g.card) c[g.card.setname]=(c[g.card.setname]||0)+g.items.length; else un+=g.items.length; });
 return `<option value="">ทุกชุดการ์ด</option>`+Object.entries(c).sort((a,b)=>b[1]-a[1]).map(([k,n])=>`<option value="${esc(k)}" ${F.set==k?'selected':''}>${esc(k)} (${n})</option>`).join('')
  +`<option value="?" ${F.set=='?'?'selected':''}>ยังไม่รู้ชุด (${un})</option>`;
}
function setOK(g){ return !F.set||(F.set=='?'?!g.card:g.card&&g.card.setname==F.set); }
function gradeOK(g){ return !F.grade||(F.grade=='raw'?!g.grade:!!g.grade); }
// which print of the card: card number ("070/088") if known, else set code + rarity written by the seller
function variant(l){
 const n=(l.cn&&l.cn.num)||l.num||'', m=n.match(/^0*(\d+)\s*\/\s*0*(\d+|[A-Z-]+P)$/i);
 if(m) return m[1]+'/'+m[2].toUpperCase();
 const tx=(l.name||'')+' '+(l.ev||'');
 const set=(tx.match(/\b(sv\d{1,2}[a-z]?|s\d{1,2}[a-z]?|sm\d{1,2}[a-z]?|m\d[a-z]?|xy\d{1,2}|cp\d|bw\d{1,2})\b/i)||[])[1]||'';
 const rar=(tx.match(/\b(SAR|SSR|CSR|CHR|AR|SR|UR|HR|RR|ACE|PROMO|25th|30th)\b/i)||[])[1]||'';
 return [set.toUpperCase(),rar.toUpperCase()].filter(Boolean).join(' ');
}
function buildGroups(){
 const g={};
 for(const l of D.listings){
  if(!l.cn||!l.cn.dex||/^Set \d/.test(l.cn.en)||l.price==null||KIND(l.type)=='wanted') continue;
  const grade=(l.grade||'').toUpperCase(), c=l.card;
  if(c){ const k='card|'+c.id+'|'+(c.print||'')+'|'+grade;  // exact card: same set + same number (+ Thai print)
   (g[k]=g[k]||{name:c.name||l.cn.en,dex:l.cn.dex,lg:c.print||c.lang,grade,v:c.setname+' '+c.num+(c.total?'/'+c.total:''),card:c,items:[]}).items.push(l); continue; }
  if(F.exact) continue;
  const v=variant(l), k=l.cn.en.toLowerCase()+'|'+(l.lg||'')+'|'+grade+'|'+v;
  (g[k]=g[k]||{name:l.cn.en,dex:l.cn.dex,lg:l.lg||'',grade,v,items:[],unsure:true}).items.push(l);
 }
 const rank=l=>AVAIL.has(l.status)&&KIND(l.type)!='auction'?0:l.status=='auction_open'?1:2;
 GROUPS=Object.values(g).map(x=>{
  const buy=x.items.filter(l=>rank(l)==0), auc=x.items.filter(l=>rank(l)==1), sold=x.items.filter(l=>SOLD.has(l.status));
  x.items.sort((a,b)=>rank(a)-rank(b)||a.price-b.price);
  x.min=buy.length?Math.min(...buy.map(l=>l.price)):null; x.nbuy=buy.length; x.nauc=auc.length;
  x.bid=auc.length?Math.max(...auc.map(l=>l.price)):null; x.sold=sold.length?sold.map(l=>l.price):[];
  x.best=x.items[0]; return x;});
 // groups of the same name: how many prints there are, so the card says "มีหลายแบบ"
 const cnt={}; GROUPS.forEach(x=>{const k=x.name+'|'+x.lg+'|'+x.grade; cnt[k]=(cnt[k]||0)+1});
 GROUPS.forEach(x=>x.nv=cnt[x.name+'|'+x.lg+'|'+x.grade]);
}
function picHTML(l){
 const m=l.m, src=m?m.img:l.img[0];
 if(!src){ const p=P[l.pid], im=(p&&p.allimgs||[])[0];
  if(im) return `<img src="${esc(im)}" loading="lazy" title="รูปจากโพสต์ (ราคานี้ไม่ได้ผูกกับรูปไหนโดยตรง)">`;
  return `<div style="height:100%;display:grid;place-items:center;color:#888;font-size:12px;padding:8px;text-align:center;line-height:1.4">โพสต์นี้ไม่มีรูป<br>(คนขายพิมพ์รายการเป็นข้อความ)<br><i style="color:#aaa">${esc((l.name||'').slice(0,40))}</i></div>`; }
 if(m&&m.cols) return `<div style="width:100%;height:100%;background:url('${esc(src)}') no-repeat;background-size:${m.cols*100}% auto;background-position:${m.cols>1?m.col/(m.cols-1)*100:50}% ${m.rows>1?m.row/(m.rows-1)*100:50}%"></div>`;
 if(m) return `<img src="${esc(src)}" loading="lazy" style="object-position:${m.x*100}% ${m.y*100}%;transform:scale(2.2);transform-origin:${m.x*100}% ${Math.min(m.y*100+12,100)}%">`;
 return `<img src="${esc(src)}" loading="lazy">`;
}
function grp(g,i){
 return `<div class="grp" data-i="${i}"><div class="im" style="position:relative">${g.card&&g.card.img&&!g.grade?`<img src="${esc(g.card.img)}" loading="lazy" style="object-fit:contain;background:#f4f3ef">`:picHTML(g.best)}${g.card&&g.card.img&&g.grade?`<img src="${esc(g.card.img)}" loading="lazy" title="รูปต้นฉบับ" style="position:absolute;right:6px;bottom:6px;width:56px;height:auto;border-radius:4px;box-shadow:0 1px 6px rgba(0,0,0,.4);background:#fff">`:''}${g.unsure?'<span class="more" style="background:#e67700">ยังไม่รู้ว่าใบไหนแน่</span>':''}</div><div class="tb">
 ${g.min!=null?`<div class="best">฿${fmt(g.min)}<small>ถูกสุดตอนนี้</small></div>`:`<div class="none">ไม่มีราคาตั้งขายอยู่</div>`}
 <div class="nm">${esc(g.name)}</div>${g.card?`<div class="setl">${g.card.print=='TH'?'ฉบับภาษาไทย · ลายเดียวกับ ':''}ชุด ${esc(g.card.setname)}</div><div class="meta" style="color:var(--ink)">เลข <b>${esc(g.card.num)}${g.card.total?'/'+g.card.total:''}</b>${g.card.rarity?' · '+esc(g.card.rarity):''}</div>`:`<div class="setl un">ยังไม่รู้ชุด${g.v?' · '+esc(g.v):''}</div>`}
 <div class="chips">${g.lg?`<span class="chip lg">${LGN[g.lg]||g.lg}</span>`:''}${g.grade?`<span class="chip">${esc(g.grade)}</span>`:'<span class="chip">ไม่เกรด</span>'}</div>
 <div class="meta">${g.nbuy?`ขายอยู่ ${g.nbuy} ประกาศ`:''}${g.nbuy&&g.nbuy>1?` (฿${fmt(g.min)}–฿${fmt(Math.max(...g.items.filter(l=>AVAIL.has(l.status)&&KIND(l.type)!='auction').map(l=>l.price)))})`:''}${g.nauc?`${g.nbuy?' · ':''}ประมูลอยู่ ${g.nauc} (บิด ฿${fmt(g.bid)})`:''}${g.sold.length?`<br>ขาย/ปิดไปแล้ว ${g.sold.length} ครั้ง: ฿${g.sold.slice(0,3).map(fmt).join(', ฿')}`:''}</div>
 </div></div>`;
}
function openGroup(i){
 const g=SHOWG[i];
 $('#sheet').innerHTML=`<button class="close" onclick="closeM()">×</button>
 <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap"><b style="font-size:20px">${esc(g.name)}</b>${g.lg?`<span class="chip lg">${LGN[g.lg]||g.lg}</span>`:''}<span class="chip">${g.grade?esc(g.grade):'ไม่เกรด'}</span>${g.v?`<span class="chip" style="background:#fff3bf">${esc(g.v)}</span>`:''}</div>
 ${g.card?`<div style="display:flex;gap:14px;align-items:center;margin:8px 0">${g.card.img?`<img src="${esc(g.card.img)}" style="height:150px;border-radius:6px">`:''}<div>ชุด <b>${esc(g.card.setname)}</b><br>เลขการ์ด <b>${esc(g.card.num)}${g.card.total?'/'+g.card.total:''}</b>${g.card.rarity?' · '+esc(g.card.rarity):''}${g.card.jname?'<br>'+esc(g.card.jname):''}<div class="meta">รูปต้นฉบับจากฐานข้อมูลการ์ด · ทุกประกาศด้านล่างคือการ์ดใบนี้</div></div></div>`
   :`<div class="note">ระบบยังไม่รู้ว่าเป็นชุดไหน/เลขอะไร — ประกาศในกลุ่มนี้อาจเป็นคนละแบบ ดูรูปเทียบเอง</div>`}
 <div class="meta" style="margin:6px 0 10px">เรียง: ขายอยู่ (ถูก→แพง) · ประมูลอยู่ · ขายไปแล้ว</div>
 ${g.items.map((l,j)=>{const p=P[l.pid]; return `<div class="crow ${j==0&&g.min!=null&&l.price==g.min?'cheap':''}"><div class="th" onclick="lb('${esc(l.m?l.m.img:l.img[0]||'')}')">${picHTML(l)}</div>
  <div><span class="chip st-${l.status}">${esc(t(l.status))}</span> <span class="meta">${esc(t(l.ptype))}${l.bids?' · '+l.bids+' บิด':''}${l.cn.num?' · เลขการ์ด '+esc(l.cn.num):''}${l.num&&!l.cn.num?' · '+esc(l.num):''}</span>
  <div style="margin:4px 0">${esc((l.name||'').slice(0,80))}</div><div class="meta">${esc(p.author||'')} · อัปเดต ${ago(p.upd)}</div>
  <div style="margin-top:4px"><a href="#" onclick="closeM();openPost('${l.pid}');return false">ดูโพสต์ + comment</a> · <a href="${esc(p.url)}" target="_blank" rel="noopener">เปิดใน Facebook ↗</a></div></div>
  <div class="p">฿${fmt(l.price)}</div></div>`}).join('')}`;
 $('#modal').classList.add('on'); $('#modal').scrollTop=0;
}
function tileCN(x){ const c=x.prices.map(l=>l.cn).filter(Boolean); if(!c.length) return null;
 const u=[...new Map(c.map(n=>[n.en,n])).values()]; return u.length==1?u[0]:null; }
function cnHTML(x){ const c=tileCN(x); if(!c) return '';
 const cd=x.prices.find(l=>l.card); if(cd) return `<div class="cn"><b>${esc(cd.card.name||c.en)}</b><span>ชุด ${esc(cd.card.setname)} · ${esc(cd.card.num)}${cd.card.total?'/'+cd.card.total:''}</span></div>`;
 return `<div class="cn" title="${c.src=='photo'?'อ่านชื่อจากรูปการ์ด':'จากชื่อที่เขียนในโพสต์'}"><b>${esc(c.en)}</b>${c.num||c.src=='text'?`<span>${c.num?esc(c.num):''}${c.num&&c.src=='text'?' · ':''}${c.src=='text'?'จากข้อความ':''}</span>`:''}</div>`; }
function tile(x,i){
 const p=P[x.pid], one=x.prices.length==1?x.prices[0]:null, st=x.prices[0]?.status;
 const lab=one&&one.label?(/^\d+$/.test(one.label)?'รายการ '+one.label:/^\d+-\d+$/.test(one.label)?'รูปที่ '+one.label.replace('-',' · ใบที่ '):one.label):'';
 const nm=one?[lab,one.name].filter(Boolean).join(' · '):'';
 return `<div class="tile" data-i="${i}"><div class="im" style="position:relative">${x.focus&&x.focus.cols?`<div style="width:100%;height:100%;background:url('${esc(x.imgs[0])}') no-repeat;background-size:${x.focus.cols*100}% auto;background-position:${x.focus.cols>1?x.focus.col/(x.focus.cols-1)*100:50}% ${x.focus.rows>1?x.focus.row/(x.focus.rows-1)*100:50}%"></div>`:x.focus?`<img src="${esc(x.imgs[0])}" loading="lazy" alt="" style="object-position:${x.focus.x*100}% ${x.focus.y*100}%;transform:scale(2.2);transform-origin:${x.focus.x*100}% ${Math.min(x.focus.y*100+12,100)}%">`:x.imgs.length?`<img src="${esc(x.imgs[0])}" loading="lazy" alt="">`:`<div style="height:100%;display:grid;place-items:center;color:#999;font-size:13px;padding:12px;text-align:center">ไม่มีรูป<br>${esc((p.text||'').slice(0,80))}</div>`}${x.imgs.length>1?`<span class="more">${x.imgs.length} รูป</span>`:''}</div><div class="tb">
 <div class="pr">${priceHTML(x)}</div>${cnHTML(x)}${nm?`<div class="name" style="font-size:13px">${esc(nm)}</div>`:''}
 <div class="chips"><span class="chip k-${KIND(p.type)}">${KNAME[KIND(p.type)]}</span>${st&&st!='wanted'?`<span class="chip st-${st}">${esc(t(st))}</span>`:''}${one&&one.grade?`<span class="chip">${esc(one.grade)}</span>`:''}${langChip(x.prices.find(l=>l.lg))}</div>
 ${x.how=='list'?'<div class="note">รูปรวม: ราคาไม่ได้ระบุว่าใบไหน</div>':x.how=='order'?'<div class="note">จับคู่รูปกับราคาตามลำดับในโพสต์</div>':x.how=='ocr'?'<div class="note" style="color:var(--blue)">จับคู่จากชื่อการ์ดในรูป</div>':x.how=='grid'?`<div class="note" style="color:var(--blue)">${esc(x.focus.t)}</div>`:''}
 <div class="meta">${esc(p.author||'')} · <span title="อ่านโพสต์นี้ล่าสุด">อัปเดต ${ago(p.upd)}</span></div></div></div>`;
}
let TVI=0;
function tvOpen(i){TVI=i; tvShow(); $('#tv').classList.add('on')}
function tvClose(){$('#tv').classList.remove('on')}
function tvGo(d){if(!SHOWN.length)return; TVI=(TVI+d+SHOWN.length)%SHOWN.length; tvShow()}
function drawTags(){
 document.querySelectorAll('#tv .tag').forEach(e=>e.remove());
 const x=SHOWN[TVI], im=$('#tvimg'); if(!x||!im.naturalWidth) return;
 const src=decodeURI(im.getAttribute('src')||'');
 const tags=D.listings.filter(l=>l.pid==x.pid&&l.m&&l.m.img==src); if(!tags.length) return;
 const box=im.getBoundingClientRect(), par=im.parentElement.getBoundingClientRect();
 const sc=Math.min(box.width/im.naturalWidth, box.height/im.naturalHeight);
 const w=im.naturalWidth*sc, h=im.naturalHeight*sc, ox=box.left-par.left+(box.width-w)/2, oy=box.top-par.top+(box.height-h)/2;
 for(const l of tags){const d=document.createElement('div'); d.className='tag'+(x.prices.includes(l)?' me':'');
  d.textContent='฿'+fmt(l.price)+(l.name?' · '+l.name.slice(0,24):''); d.style.left=(ox+l.m.x*w)+'px'; d.style.top=(oy+l.m.y*h)+'px';
  im.parentElement.appendChild(d);}
}
window.addEventListener('resize',drawTags);
function tvPic(k){const x=SHOWN[TVI]; $('#tvimg').src=x.imgs[k]||''; $('#tvhint').style.display=(x.imgs[k]||'').startsWith('http')?'':'none';
 document.querySelectorAll('.strip img').forEach((e,j)=>e.style.outline=j==k?'3px solid var(--acc)':'none')}
function tvShow(){
 const x=SHOWN[TVI], p=P[x.pid], pr=x.prices;
 $('#tvimg').src=x.imgs[0]||''; $('#tvimg').style.display=x.imgs.length?'':'none'; $('#tvhint').style.display=(x.imgs[0]||'').startsWith('http')?'':'none';
 $('#tvside').innerHTML=`<div style="display:flex;justify-content:space-between;align-items:center"><b>${esc(p.author||'')}</b><span class="meta">${TVI+1} / ${SHOWN.length}</span></div>
 <div class="meta">ข้อมูลโพสต์นี้อัปเดต ${ago(p.upd)}${p.end?` · ปิดประมูล ${esc(p.end.slice(0,16))}`:''}</div>
 <div class="pr" style="font-size:26px;font-weight:800;margin:10px 0 4px">${priceHTML(x)}</div>
 ${x.imgs.length>1?`<div class="strip" style="display:flex;gap:6px;flex-wrap:wrap;margin:8px 0">${x.imgs.map((im,k)=>`<img src="${esc(im)}" onclick="tvPic(${k})" style="height:64px;border-radius:5px;cursor:pointer;${k==0?'outline:3px solid var(--acc)':''}">`).join('')}</div>`:''}
 ${x.how=='ocr'?`<div class="note" style="color:var(--blue)">จับคู่จากชื่อที่อ่านได้ในรูป: "${esc(x.focus.t)}"</div>`:x.how=='grid'?`<div class="note" style="color:var(--blue)">${esc(x.focus.t)}</div>`:''}${x.how=='list'?'<div class="note">รูปรวมหลายใบ – ราคาในโพสต์ไม่ได้ระบุว่าใบไหน</div>':x.how=='order'?'<div class="note">จับคู่รูปกับราคาตามลำดับในโพสต์ (อาจไม่ตรง 100%)</div>':''}
 ${pr.length?`<div class="pl" style="margin-top:10px">${pr.map(l=>`<div><span>${l.cn?`<b>${esc(l.cn.en)}</b><br>`:''}${esc(l.label?(/^\d+-\d+$/.test(l.label)?'รูปที่ '+l.label.replace('-',' · ใบที่ '):l.label)+' · ':'')}${esc(l.name||'')}<br><span class="chip st-${l.status}">${esc(t(l.status))}</span> <span class="meta">${esc(t(l.ptype))}${l.who?' · '+esc(l.who):''}${l.bids?' · '+l.bids+' บิด':''}</span></span><b>${l.price!=null?'฿'+fmt(l.price):'—'}</b></div>`).join('')}</div>`:'<div class="meta">ไม่พบราคาสำหรับรูปนี้</div>'}
 <h2>ข้อความโพสต์</h2><div class="ptext-full" style="max-height:220px;overflow:auto">${esc(p.text)||'<i>(ไม่มีข้อความ)</i>'}</div>
 <button class="btn" onclick="tvClose();openPost('${x.pid}')">ดูโพสต์เต็ม + comment</button>
 <div style="margin-top:8px"><a href="${esc(p.url)}" target="_blank" rel="noopener">เปิดใน Facebook ↗</a></div>
 <div class="meta" style="margin-top:12px">← → รายการก่อนหน้า/ถัดไป · คลิกรูปเล็กเพื่อดูรูปอื่นของใบนี้ · Esc ปิด</div>`;
}
function card(l){
 const img=l.img[0];
 if(l.items&&l.items.length>1){
  const ps=l.items.map(x=>x.price).filter(x=>x!=null), lo=Math.min(...ps), hi=Math.max(...ps);
  const same=new Set(l.items.map(x=>x.name)).size==1;
  return `<div class="card" data-pid="${l.pid}"><div class="thumb" style="${img?`background-image:url('${esc(img)}')`:''}">${img?'':'<div class="noimg">ไม่มีรูป</div>'}${l.img.length>1?`<span class="more">${l.img.length} รูป</span>`:''}</div>
  <div class="body"><div class="price">${lo==hi?'฿'+fmt(lo):'฿'+fmt(lo)+' – '+fmt(hi)}<small>${l.items.length} รายการ</small></div>
  <div class="meta" style="color:var(--ink)">${l.items.slice(0,8).map(x=>`${esc(x.label||'')} ${esc(same?'':x.name)} <b>฿${fmt(x.price)}</b>`).join('<br>')}${l.items.length>8?`<br>… อีก ${l.items.length-8} รายการ`:''}</div>
  ${same?`<div class="name">${esc(l.items[0].name||'')}</div>`:''}
  <div class="chips"><span class="chip st-${l.status}">${esc(t(l.status))}</span>${langChip(l)}<span class="chip">${esc(t(l.prod))}</span></div>
  <div class="meta">${esc(l.seller)} · ราคาจาก: ${esc(t(l.src))}${same?' (รูปรวม ไม่รู้ว่าราคาไหนใบไหน)':''}</div></div></div>`;
 }
 return `<div class="card" data-pid="${l.pid}"><div class="thumb" style="${img?`background-image:url('${esc(img)}')`:''}">${img?'':'<div class="noimg">ไม่มีรูป</div>'}${l.img.length>1?`<span class="more">${l.img.length} รูป</span>`:''}</div>
 <div class="body"><div class="price">${l.price!=null?'฿'+fmt(l.price):'—'}<small>${esc(t(l.ptype))}</small></div>
 ${l.cn?`<div class="cn"><b>${esc(l.cn.en)}</b></div>`:''}<div class="name ${l.name?'':'empty'}">${esc(l.label?l.label+' · ':'')}${esc(l.name||(l.cn?'':'ไม่ระบุชื่อ (ดูจากรูป)'))}</div>
 <div class="chips"><span class="chip st-${l.status}">${esc(t(l.status))}</span>${l.grade?`<span class="chip">${esc(l.grade)}</span>`:''}${langChip(l)}${l.num?`<span class="chip">${esc(l.num)}</span>`:''}<span class="chip">${esc(t(l.prod))}</span></div>
 <div class="meta">${esc(l.seller)}${l.who?` · ${l.status.startsWith('auction')?'บิดสูงสุด':'ผู้ซื้อ'}: ${esc(l.who)}`:''}${l.bids?` · ${l.bids} บิด`:''}</div>
 <div class="meta">ราคาจาก: ${esc(t(l.src))}</div></div></div>`;
}
function postRow(p){
 return `<div class="post" data-pid="${p.id}"><div class="pthumbs">${p.allimgs.slice(0,4).map(i=>`<div style="background-image:url('${esc(i)}')"></div>`).join('')}</div>
 <div style="flex:1;min-width:0"><div class="head"><b>${esc(p.author)}</b><span class="chip">${esc(t(p.type))}</span>${p.nl?`<span class="chip st-available">${p.nl} ราคา</span>`:''}<span class="meta">${p.n} comment · ${p.allimgs.length} รูป · ดึงเมื่อ ${esc(p.seen)}</span></div>
 <div class="ptext">${esc(p.text)||'<i style="color:#aaa">(ไม่มีข้อความ – มีแต่รูป)</i>'}</div></div></div>`;
}
function openPost(pid){
 const p=P[pid], ls=D.listings.filter(l=>l.pid==pid);
 $('#sheet').innerHTML=`<button class="close" onclick="closeM()">×</button>
 <div class="head" style="display:flex;gap:8px;align-items:center;flex-wrap:wrap"><b style="font-size:16px">${esc(p.author)}</b><span class="chip">${esc(t(p.type))}</span>
 ${p.end?`<span class="chip">ปิดประมูล ${esc(p.end.slice(0,16))}</span>`:''}<span class="meta">อัปเดต ${ago(p.upd)}</span><a href="${esc(p.url)}" target="_blank" rel="noopener">เปิดใน Facebook ↗</a></div>
 <div class="ptext-full" style="margin-top:10px">${esc(p.text)||'<i>(ไม่มีข้อความ)</i>'}</div>
 ${p.allimgs.length?`<div class="gallery">${p.allimgs.map(i=>`<img src="${esc(i)}" loading="lazy" onclick="lb(this.src)">`).join('')}</div>`:''}
 <h2>ราคาที่อ่านได้ (${ls.length})</h2>${ls.length?`<table><tr><th>รายการ</th><th>ชื่อ</th><th>ราคา</th><th>ประเภท</th><th>สถานะ</th><th>ผู้ซื้อ/บิดสูงสุด</th><th>หลักฐาน</th></tr>
 ${ls.map(l=>`<tr><td>${esc(l.label)}</td><td>${esc(l.name)}</td><td><b>${l.price!=null?'฿'+fmt(l.price):'—'}</b></td><td>${esc(t(l.ptype))}</td><td><span class="chip st-${l.status}">${esc(t(l.status))}</span></td><td>${esc(l.who)}${l.bids?` (${l.bids} บิด)`:''}</td><td class="meta">${esc(l.ev)}</td></tr>`).join('')}</table>`:'<div class="meta">ไม่พบราคาในข้อความ (อาจอยู่ในรูป หรือให้ทักแชท)</div>'}
 <h2>Comment (${p.comments.length}${p.fb!=null&&p.fb!=p.comments.length?` จาก ${p.fb} ที่ Facebook แสดง`:''})</h2>
 ${p.comments.map(c=>`<div class="cm d${Math.min(c.d,2)} ${c.s?'seller':''}"><div class="who">${esc(c.a)}${c.s?'<em>ผู้ขาย</em>':''}</div>${esc(c.t)}${c.i.length?`<div>${c.i.map(i=>`<img src="${esc(i)}" loading="lazy" onclick="lb(this.src)">`).join('')}</div>`:''}</div>`).join('')||'<div class="meta">ไม่มี comment</div>'}`;
 $('#modal').classList.add('on'); $('#modal').scrollTop=0;
}
function closeM(){$('#modal').classList.remove('on')}
function lb(src){$('#lbimg').src=src; $('#lb').classList.add('on')}
$('#lb').onclick=()=>$('#lb').classList.remove('on');
$('#modal').onclick=e=>{if(e.target.id=='modal')closeM()};
document.onkeydown=e=>{
 if($('#tv').classList.contains('on')){ if(e.key=='ArrowDown'||e.key=='ArrowUp'){const x=SHOWN[TVI]; const cur=x.imgs.indexOf(decodeURI(new URL($('#tvimg').src).pathname).split('/Pokemon_card/').pop()); tvPic(((cur<0?0:cur)+(e.key=='ArrowDown'?1:-1)+x.imgs.length)%x.imgs.length); e.preventDefault(); return;}
  if(e.key=='ArrowRight')tvGo(1); else if(e.key=='ArrowLeft')tvGo(-1); else if(e.key=='Escape')tvClose(); return; }
 if(e.key=='Escape'){ $('#lb').classList.contains('on')?$('#lb').classList.remove('on'):closeM()}};
document.querySelectorAll('nav button').forEach(b=>b.onclick=()=>{document.querySelectorAll('nav button').forEach(x=>x.classList.remove('on'));b.classList.add('on');tab=b.dataset.tab;F.sort='new';F.type='';bar();render()});
// keep filters/tab/scroll across the automatic reloads
const LOADED=Date.now(); let lastAct=Date.now();
['mousemove','keydown','scroll','click','touchstart'].forEach(e=>addEventListener(e,()=>lastAct=Date.now(),{passive:true}));
try{ const st=JSON.parse(sessionStorage.getItem('pv_state')||'null'); if(st){ Object.assign(F,st.F); tab=st.tab;
 document.querySelectorAll('nav button').forEach(b=>b.classList.toggle('on',b.dataset.tab==tab)); } }catch(e){}
bar();render();
try{ const st=JSON.parse(sessionStorage.getItem('pv_state')||'null'); if(st) setTimeout(()=>scrollTo(0,st.y),50); sessionStorage.removeItem('pv_state'); }catch(e){}
setInterval(()=>{ // reload every 3 min to pick up new data, but never while you are looking at something
 if(Date.now()-LOADED>180000&&Date.now()-lastAct>30000&&!$('#tv').classList.contains('on')&&!$('#modal').classList.contains('on')&&!$('#lb').classList.contains('on')){
  try{ sessionStorage.setItem('pv_state',JSON.stringify({F,tab,y:scrollY})); }catch(e){} location.reload(); } },15000);
</script></body></html>"""

if __name__ == "__main__":
    import sys
    build(float(sys.argv[1]) if len(sys.argv) > 1 else 3)
