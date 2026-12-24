# -*- coding: utf-8 -*-
"""
Facebook Group scraper (posts + ALL comments/replies) using YOUR logged-in account.

Commands (run from this folder):
  python fb_scraper.py login            -> opens a browser, log in to Facebook yourself once
  python fb_scraper.py post <URL>       -> scrape a single post (test)
  python fb_scraper.py run              -> one pass over the groups in config.json
  python fb_scraper.py loop             -> run every `interval_minutes` (Ctrl+C to stop)
  python fb_scraper.py pilot 200        -> fully scrape the newest 200 posts (with images) for the AI test
  python fb_scraper.py export           -> write CSV files into ./output

Data is kept in data.db (SQLite). Login is kept in ./fb_profile (never share this folder).
"""
import asyncio
import csv
import hashlib
import json
import random
import re
import sqlite3
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

BASE = Path(__file__).resolve().parent
CONFIG_PATH = BASE / "config.json"
DB_PATH = BASE / "data.db"
PROFILE_DIR = BASE / "fb_profile"
OUT_DIR = BASE / "output"

DEFAULT_CONFIG = {
    "groups": ["https://www.facebook.com/groups/299453794859662"],
    "max_new_posts_per_run": 30,
    "feed_scroll_rounds": 15,
    "rescrape_posts_younger_than_hours": 48,
    "max_rescrapes_per_run": 30,
    "interval_minutes": 10,
    "delay_between_posts_sec": [0.5, 2],
    "max_posts_per_run": 60,
    "parallel_tabs": 8,
    "block_video_and_fonts": True,
    "stop_after_unchanged_posts": 15,
    "headless": False,
    "full_size_images": True,
    "max_images_per_post": 30,
    "max_comment_images_per_post": 400,
    "max_comments_per_post": 300,
    "recheck_recent_hours": 48,
    "recheck_every_minutes": 60,
    "max_rechecks_per_run": 20,
    "skip_post_ids": [],
}

# ---------------------------------------------------------------- labels (EN + TH UI)
# Facebook appends an invisible \ufeff to these labels, so no "$" anchor at the end
SORT_LABELS = re.compile(
    r"^\s*(Most relevant|Newest|All comments|(ความ)?เกี่ยวข้องมากที่สุด|ใหม่ที่สุด|ล่าสุด|ความคิดเห็นทั้งหมด)[\s\ufeff\u200b]*$"
)
ALL_COMMENTS = re.compile(r"^\s*(All comments|ความคิดเห็นทั้งหมด)[\s\ufeff\u200b]*$")
# buttons that load more comments / replies / full text
EXPAND_RE = (
    r"^(View more comments|View previous comments|View all \d+ repl(y|ies)|"
    r"View \d+ more repl(y|ies)|View \d+ repl(y|ies)|View 1 reply|See more|"
    r"ดูความคิดเห็นเพิ่มเติม|ดูความคิดเห็นก่อนหน้า|ดูการตอบกลับทั้งหมด.*|"
    r"ดูการตอบกลับอีก.*|ดูการตอบกลับ \d+ รายการ|ดูเพิ่มเติม)$"
)
COMMENT_LABEL = r"^(Comment by |ความคิดเห็นโดย|ความคิดเห็นจาก)"
REPLY_LABEL = r"^(Reply by |ตอบกลับโดย|การตอบกลับโดย|การตอบกลับจาก)"

# ---------------------------------------------------------------- JS run inside the page
JS_CONTAINER = """
() => {
  // The post often opens in a dialog; prefer the dialog that holds comments.
  const ds = [...document.querySelectorAll('div[role="dialog"]')]
      .filter(d => d.querySelector('div[role="article"], [data-ad-rendering-role="story_message"], [data-ad-rendering-role="title"]'));
  return ds.length ? 'dialog' : 'main';
}
"""

JS_EXPAND = """
([reSrc, doScroll]) => {
  const re = new RegExp(reSrc, 'i');
  const ds = [...document.querySelectorAll('div[role="dialog"]')]
      .filter(d => d.querySelector('div[role="article"], [data-ad-rendering-role="story_message"], [data-ad-rendering-role="title"]'));
  const root = ds.length ? ds[ds.length - 1] : document;
  const btns = [...root.querySelectorAll('div[role="button"], span[role="button"]')]
      .filter(e => re.test((e.innerText || '').trim()));
  btns.forEach(b => { try { b.click(); } catch (e) {} });
  if (doScroll) {
    // comments load by infinite scroll (10 at a time): scroll the post's scroll box to the bottom
    const sc = [...root.querySelectorAll('div')].filter(d => d.scrollHeight > d.clientHeight + 50
        && /auto|scroll/.test(getComputedStyle(d).overflowY));
    sc.forEach(d => d.scrollTop = d.scrollHeight);
    if (!ds.length) window.scrollTo(0, document.body.scrollHeight);
  }
  const count = root.querySelectorAll('div[role="article"][aria-label]').length;
  // Facebook's own total, e.g. aria-label "Comment on X's post, 172 comments"
  let target = null;
  for (const e of root.querySelectorAll('[aria-label]')) {
    const m = (e.getAttribute('aria-label') || '').match(/,\\s*([\\d,.]+)\\s*(K)?\\s*(comments?|ความคิดเห็น)\\s*$/i);
    if (m) { target = Math.round(parseFloat(m[1].replace(/,/g, '')) * (m[2] ? 1000 : 1)); break; }
  }
  return { clicked: btns.length, count, target };
}
"""

JS_EXTRACT = """
([cRe, rRe]) => {
  const isC = new RegExp(cRe), isR = new RegExp(rRe);
  const ds = [...document.querySelectorAll('div[role="dialog"]')]
      .filter(d => d.querySelector('div[role="article"], [data-ad-rendering-role="story_message"], [data-ad-rendering-role="title"]'));
  const root = ds.length ? ds[ds.length - 1] : document;

  // post header info
  // innerText loses line breaks in background tabs (not rendered) -> rebuild them from the DOM
  const txt = el => { if (!el) return ''; const c = el.cloneNode(true);
    c.querySelectorAll('br').forEach(b => b.replaceWith('\\n'));
    c.querySelectorAll('div, p, li').forEach(d => d.append('\\n'));
    return c.textContent.replace(/[ \\t]+\\n/g, '\\n').replace(/\\n{2,}/g, '\\n').trim(); };
  const pick = sel => txt(root.querySelector(sel));
  const postText = pick('[data-ad-rendering-role="story_message"]')
      || [pick('[data-ad-rendering-role="title"]'), pick('[data-ad-rendering-role="description"]')]
           .filter(Boolean).join('\\n')
      || pick('[data-ad-preview="message"], [data-ad-comet-preview="message"]');
  const authLink = [...root.querySelectorAll('a[href*="/user/"]')]
      .find(a => !a.closest('div[role="article"]') && a.innerText.trim());
  const postAuthor = authLink ? authLink.innerText.trim() : '';
  const bigImg = i => {
    if (!i.src || !i.src.includes('scontent') || i.src.includes('/hads-ak')) return false;  // hads-ak = Facebook's own backgrounds
    const w = i.naturalWidth || i.width || parseInt(i.getAttribute('width') || '0');
    if (w) return w >= 120;
    return !/[ps]\\d{2,3}x\\d{2,3}/.test(i.src);  // not loaded yet: skip only obvious thumbnails
  };
  const imgObj = i => { const a = i.closest('a[href*="photo"]'); return { src: i.src, href: a ? a.href : '' }; };
  const seenSrc = new Set();
  const postImages = [...root.querySelectorAll('img')]
      .filter(i => !i.closest('div[role="article"][aria-label]') && bigImg(i))
      .filter(i => !seenSrc.has(i.src) && seenSrc.add(i.src)).map(imgObj);
  const moreTxt = [...root.querySelectorAll('div, span')].filter(e => !e.closest('div[role="article"][aria-label]'))
      .map(e => (e.innerText || '').trim())
      .find(t => /^\\+\\d+$/.test(t));
  const postImagesHidden = moreTxt ? parseInt(moreTxt.slice(1)) : 0;
  if (!postImages.length) {
    // photo not loaded yet (background tab): its link to the photo viewer is enough to fetch it
    const link = [...root.querySelectorAll('a[href*="/photo"]')]
        .find(a => !a.closest('div[role="article"][aria-label]') && /set=(gm|pcb|a)\\./.test(a.href));
    if (link) postImages.push({ src: '', href: link.href });
  }

  let parentIdx = null, topCount = 0;
  const rows = [];
  const arts = [...root.querySelectorAll('div[role="article"][aria-label]')];
  for (const a of arts) {
    const label = a.getAttribute('aria-label') || '';
    const top = isC.test(label), rep = isR.test(label);
    if (!top && !rep) continue;
    const blocks = [...a.querySelectorAll('div[dir="auto"]')].map(e => txt(e)).filter(Boolean);
    const text = [...new Set(blocks)].join(' / ');
    let cid = '';
    for (const l of a.querySelectorAll('a[href*="comment_id"]')) {
      const u = new URL(l.href, location.href);
      cid = u.searchParams.get('reply_comment_id') || u.searchParams.get('comment_id') || '';
      if (cid) break;
    }
    const author = (a.querySelector('a[role="link"] span, span a span') || {}).innerText || '';
    const imgs = [...a.querySelectorAll('img')].filter(bigImg).map(imgObj);
    if (top) { topCount++; parentIdx = topCount; }
    rows.push({
      order: rows.length + 1,
      kind: top ? 'comment' : 'reply',
      depth: top ? 0 : (/'s reply|การตอบกลับของ/i.test(label) ? 2 : 1),
      parent_order_top: top ? null : parentIdx,
      comment_id: cid,
      author: author.trim(),
      label,
      text,
      images: imgs.slice(0, 4),
    });
  }
  return { postText, postAuthor, postImages, postImagesHidden, rows };
}
"""

JS_FEED_LINKS = """
([gid]) => {
  const out = new Set();
  for (const a of document.querySelectorAll('a[href*="/groups/"]')) {
    const m = a.href.match(/\\/groups\\/([^/]+)\\/(?:posts|permalink)\\/(\\d+)/);
    if (m) out.add(m[2]);
  }
  return [...out];
}
"""


# ---------------------------------------------------------------- helpers
def log(msg):
    print(f"[{datetime.now():%H:%M:%S}] {msg}", flush=True)


def load_config():
    if not CONFIG_PATH.exists():
        CONFIG_PATH.write_text(json.dumps(DEFAULT_CONFIG, ensure_ascii=False, indent=2), encoding="utf-8")
    cfg = dict(DEFAULT_CONFIG)
    cfg.update(json.loads(CONFIG_PATH.read_text(encoding="utf-8")))
    return cfg


def db(path=None):
    con = sqlite3.connect(path or DB_PATH)
    con.executescript(
        """
        CREATE TABLE IF NOT EXISTS posts(
            post_id TEXT PRIMARY KEY, group_id TEXT, url TEXT, post_author TEXT,
            post_text TEXT, first_seen TEXT, last_scraped TEXT, n_comments INTEGER);
        CREATE TABLE IF NOT EXISTS comments(
            ckey TEXT PRIMARY KEY, post_id TEXT, comment_id TEXT, kind TEXT, depth INTEGER,
            parent_top INTEGER, ord INTEGER, author TEXT, label TEXT, text TEXT,
            images TEXT, first_seen TEXT, last_seen TEXT);
        CREATE INDEX IF NOT EXISTS ix_c_post ON comments(post_id);
        """
    )
    cols = {r[1] for r in con.execute("PRAGMA table_info(posts)")}
    for col, typ in (("fb_count", "INTEGER"), ("img_done", "INTEGER"), ("images_hidden", "INTEGER"),
                     ("feed_count", "INTEGER"), ("unavailable", "INTEGER"), ("last_full", "TEXT")):
        if col not in cols:
            con.execute(f"ALTER TABLE posts ADD COLUMN {col} {typ}")
    con.execute("""CREATE TABLE IF NOT EXISTS images(
        img_key TEXT PRIMARY KEY, post_id TEXT, owner TEXT, ord INTEGER, path TEXT, url TEXT)""")
    con.execute("CREATE INDEX IF NOT EXISTS ix_i_post ON images(post_id)")
    con.execute("UPDATE posts SET img_done=4 WHERE img_done=3 AND post_id IN (SELECT post_id FROM images)")
    # v5: a Facebook icon (hads-ak) was once saved as the post photo, so the real photo was never fetched.
    # Remove those and re-read only posts without a real post photo; the others are fine as they are.
    con.execute("DELETE FROM images WHERE url LIKE '%/hads-ak%'")
    con.execute("""UPDATE posts SET img_done=5 WHERE img_done=4 AND post_id IN
                   (SELECT post_id FROM images WHERE owner='post')""")
    cols = {r[1] for r in con.execute("PRAGMA table_info(posts)")}
    if "text_ok" not in cols:  # posts scraped in background tabs lost their line breaks -> read them again
        con.execute("ALTER TABLE posts ADD COLUMN text_ok INTEGER")
        con.execute("UPDATE posts SET img_done=0 WHERE length(post_text) > 60 AND instr(post_text, char(10)) = 0")
    con.commit()
    return con


def group_id_from_url(url):
    m = re.search(r"/groups/([^/?#]+)", url)
    return m.group(1) if m else url


TIME_TAIL = re.compile(
    r"\s+(?:about\s+)?(?:(?:a\s+few|an?|\d+)\s+\w+\s+ago|yesterday|just\s+now|\d+\s*(?:นาที|ชั่วโมง|วัน|สัปดาห์|เดือน|ปี)\S*.*"
    r"|เมื่อสักครู่|เมื่อวาน.*|ประมาณ.*)$|\s+about$",
    re.I,
)


def _same_person(a, b):
    norm = lambda x: re.sub(r"\s+", " ", TIME_TAIL.sub("", (x or "").strip())).strip().lower()
    return bool(a) and norm(a) == norm(b)


def author_from_label(label):
    m = re.match(r"^(?:Comment by|Reply by|ความคิดเห็นโดย|ความคิดเห็นจาก|ตอบกลับโดย|การตอบกลับโดย|การตอบกลับจาก)\s*(.+)$", label)
    if not m:
        return ""
    name = m.group(1)
    name = re.split(r" to [^ ].*'s (?:comment|reply)| ถึง ", name)[0]
    return TIME_TAIL.sub("", name).strip()


IMG_DIR = BASE / "images"
IMG_VERSION = 5  # bump to make every post check its photos again (5 = posts whose photo was missed are re-read)
_IMG_FAIL = {"n": 0}


JS_BIGGEST_IMG = """
() => {
  const imgs = [...document.querySelectorAll('img')].filter(i => i.src.includes('scontent') && i.naturalWidth > 0);
  imgs.sort((a, b) => b.naturalWidth - a.naturalWidth);
  return imgs.length ? imgs[0].src : '';
}
"""
_viewer = {}  # one photo-viewer tab per worker tab


def _fbid(url):
    m = re.search(r"[?&]fbid=(\d+)", url or "")
    return m.group(1) if m else ""


async def viewer_images(page, href, max_n):
    """Open Facebook's photo viewer and return full-size image URLs [(fbid, src)].
    With max_n > 1 it clicks 'Next photo' to also collect photos hidden behind '+N'."""
    if id(page) not in _viewer or _viewer[id(page)].is_closed():
        _viewer[id(page)] = await page.context.new_page()
    vp = _viewer[id(page)]
    out, seen = [], set()
    try:
        await vp.goto(href, wait_until="domcontentloaded", timeout=30000)
        await asyncio.sleep(1.5)
        for _ in range(max_n):
            fb = _fbid(vp.url)
            if fb in seen:
                break
            seen.add(fb)
            src = ""
            for _ in range(10):
                src = await vp.evaluate(JS_BIGGEST_IMG)
                if src:
                    break
                await asyncio.sleep(0.5)
            if src:
                out.append((fb, src))
            if max_n == 1:
                break
            nxt = vp.locator('[aria-label="Next photo"], [aria-label="รูปภาพถัดไป"], [aria-label="รูปถัดไป"]')
            if await nxt.count() == 0:
                break
            await nxt.first.click()
            await asyncio.sleep(1.2)
    except Exception as e:
        log(f"    viewer failed: {type(e).__name__}")
    return out


async def download_images(page, con, post_id, owner, imgs, hidden=0, full_size=True, cap=30):
    """Save images locally (Facebook image links expire after a few days).
    imgs = [{src, href}] as found on the page; owner = 'post' or the comment key."""
    items = []  # (fbid_or_src, url)
    if full_size and imgs and imgs[0].get("href"):
        if owner == "post":
            items = await viewer_images(page, imgs[0]["href"], min(cap, len(imgs) + (hidden or 0)))
        else:
            for im in imgs[:cap]:
                items += await viewer_images(page, im["href"], 1) if im.get("href") else []
    if not items:  # fall back to the thumbnails shown on the page
        items = [(_fbid(im.get("href")) or im["src"].split("?")[0], im["src"]) for im in imgs[:cap]]
    saved = 0
    _IMG_FAIL["n"] += max(0, (1 if imgs else 0) - len(items))  # photos on the page but no URL found
    items = [(ident, url) for ident, url in items if url and "/hads-ak" not in url]
    for i, (ident, url) in enumerate(items):
        key = hashlib.md5(f"{post_id}|{ident}".encode()).hexdigest()
        if con.execute("SELECT 1 FROM images WHERE img_key=?", (key,)).fetchone():
            continue
        folder = IMG_DIR / post_id
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{key[:12]}.jpg"
        try:
            resp = await page.request.get(url, timeout=30000)
            if not resp.ok:
                _IMG_FAIL["n"] += 1
                continue
            path.write_bytes(await resp.body())
        except Exception:
            _IMG_FAIL["n"] += 1
            continue
        con.execute("INSERT OR IGNORE INTO images VALUES(?,?,?,?,?,?)",
                    (key, post_id, owner, i, str(path.relative_to(BASE)), url))
        saved += 1
    return saved


async def human_pause(a=1.5, b=3.5):
    await asyncio.sleep(random.uniform(a, b))


# ---------------------------------------------------------------- browser actions
async def open_browser(pw, headless):
    ctx = await pw.chromium.launch_persistent_context(
        str(PROFILE_DIR),
        headless=headless,
        viewport={"width": 1280, "height": 900},
        locale="th-TH",
    )
    # don't download videos/audio/fonts - not needed and they slow every page down
    async def _block(route):
        if route.request.resource_type in ("media", "font"):
            await route.abort()
        else:
            await route.continue_()
    if load_config().get("block_video_and_fonts", True):
        await ctx.route("**/*", _block)
    page = ctx.pages[0] if ctx.pages else await ctx.new_page()
    return ctx, page


async def is_logged_in(page):
    await page.goto("https://www.facebook.com/", wait_until="domcontentloaded")
    await asyncio.sleep(4)
    return await page.locator('input[name="pass"]').count() == 0


JS_SCROLL_STEP = """
() => {
  // scroll the post (dialog or page) down one screen; returns true when at the bottom
  const ds = [...document.querySelectorAll('div[role="dialog"]')]
      .filter(d => d.querySelector('div[role="article"], [data-ad-rendering-role="story_message"], [data-ad-rendering-role="title"]'));
  const root = ds.length ? ds[ds.length - 1] : document;
  const sc = [...root.querySelectorAll('div')].filter(d => d.scrollHeight > d.clientHeight + 50
      && /auto|scroll/.test(getComputedStyle(d).overflowY));
  let bottom = true;
  for (const d of sc) { d.scrollTop += d.clientHeight * 0.9; if (d.scrollTop + d.clientHeight < d.scrollHeight - 5) bottom = false; }
  if (!ds.length) { window.scrollBy(0, innerHeight * 0.9); if (innerHeight + scrollY < document.body.scrollHeight - 5) bottom = false; }
  return bottom;
}
"""


async def scroll_through(page, max_steps=12):
    """Facebook only loads photos when they come into view - scroll the whole post once."""
    for _ in range(max_steps):
        try:
            if await page.evaluate(JS_SCROLL_STEP):
                break
        except Exception:
            break
        await asyncio.sleep(0.4)
    await asyncio.sleep(0.8)


async def set_all_comments(page):
    """Switch comment sort to 'All comments'. Returns True if it looks switched."""
    for _ in range(2):
        try:
            cands = page.get_by_text(SORT_LABELS).filter(visible=True)
            if await cands.count() == 0:
                return False
            btn = cands.first
            if ALL_COMMENTS.match((await btn.inner_text()).strip()):
                return True
            await btn.scroll_into_view_if_needed(timeout=5000)
            await btn.click(timeout=5000)
            await asyncio.sleep(1)
            opt = page.get_by_role("menuitem").filter(has_text=ALL_COMMENTS).filter(visible=True)
            if await opt.count() == 0:
                opt = page.get_by_text(ALL_COMMENTS).filter(visible=True)
            await opt.first.click(timeout=5000)
            await asyncio.sleep(2)
            return True
        except Exception as e:  # UI changed / not found
            log(f"  sort switch retry ({type(e).__name__})")
            await asyncio.sleep(2)
    return False


async def expand_everything(page, max_rounds=800, max_comments=None):
    """Click every 'view more / replies' button and scroll until nothing new loads.
    Returns (button clicks, comments loaded, Facebook's total or None)."""
    stall, nogrow, last, clicks, target = 0, 0, -1, 0, None
    for i in range(max_rounds):
        if i and i % 20 == 0:
            log(f"    ...loading comments {max(last, 0)}{f'/{target}' if target else ''}")
        if max_comments and last >= max_comments:
            break
        r = await page.evaluate(JS_EXPAND, [EXPAND_RE, True])
        clicks += r["clicked"]
        target = r["target"] or target
        if r["clicked"] == 0 and r["count"] == last:
            stall += 1
        else:
            stall = 0
        # buttons that are clicked but load nothing (or Facebook throttling) - give up after ~20 s
        nogrow = nogrow + 1 if r["count"] == last else 0
        if nogrow >= 10:
            log(f"    comments stopped loading at {r['count']}{f'/{target}' if target else ''} - moving on")
            break
        last = r["count"]
        if target is not None and last >= target and r["clicked"] == 0:
            break
        if stall >= 3:  # ~6 s with nothing new
            break
        await asyncio.sleep(2.0)
    return clicks, max(last, 0), target


async def scrape_post(page, con, post_url, group_id="", feed_count=None, force=False):
    m = re.search(r"/(?:posts|permalink)/(\d+)", post_url)
    await page.goto(post_url, wait_until="domcontentloaded")
    try:  # wait until the post is rendered instead of a fixed pause
        await page.wait_for_selector('[data-ad-rendering-role="story_message"], [data-ad-rendering-role="title"], '
                                     'div[role="dialog"] div[role="article"]', timeout=10000)
    except Exception:
        pass
    await asyncio.sleep(1.0)
    await scroll_through(page)
    if not m:  # share links redirect to the permalink
        m = re.search(r"/(?:posts|permalink)/(\d+)", page.url)
    post_id = m.group(1) if m else hashlib.md5(post_url.encode()).hexdigest()[:16]
    if not group_id:
        group_id = group_id_from_url(page.url)
    body_start = await page.evaluate("() => (document.body.innerText || '').slice(0, 400)")
    if re.search(r"content isn't available|เนื้อหานี้ไม่พร้อมใช้งาน|ไม่พร้อมใช้งานในขณะนี้", body_start):
        now = datetime.now().isoformat(timespec="seconds")
        con.execute("""INSERT INTO posts(post_id, group_id, url, first_seen, last_scraped, n_comments, unavailable)
                       VALUES(?,?,?,?,?,0,1) ON CONFLICT(post_id) DO UPDATE SET unavailable=1, last_scraped=excluded.last_scraped""",
                    (post_id, group_id, post_url, now, now))
        con.commit()
        log(f"  post {post_id}: not available (deleted or hidden) - skipped")
        return post_id, 0

    cfg = load_config()
    if post_id in {str(x) for x in cfg.get("skip_post_ids", [])}:
        log(f"  post {post_id}: in skip_post_ids - skipped")
        return post_id, 0
    # quick check: if Facebook's comment total is unchanged since last time, skip this post
    pre = await page.evaluate(JS_EXPAND, [r"(?!)", False])  # never-matching: read only, click nothing
    row = con.execute("SELECT fb_count, n_comments, img_done FROM posts WHERE post_id=?", (post_id,)).fetchone()
    pre_total = pre["target"] if pre["target"] is not None else 0  # no counter shown = no comments
    if not force and row and row[0] is not None and (row[2] or 0) >= IMG_VERSION and pre_total == row[0]:
        con.execute("UPDATE posts SET last_scraped=?, feed_count=COALESCE(?, feed_count) WHERE post_id=?",
                    (datetime.now().isoformat(timespec="seconds"), feed_count, post_id))
        con.commit()
        log(f"  post {post_id}: unchanged ({row[0]} comments) - skipped")
        return post_id, row[0]

    switched = await set_all_comments(page) if (pre["target"] or 0) > 0 else False
    cap = cfg.get("max_comments_per_post") or None
    capped = bool(cap and (pre["target"] or 0) > cap)
    if capped:
        log(f"  post {post_id}: {pre['target']} comments - reading only the first {cap} (max_comments_per_post)")
    if (pre["target"] or 0) == 0:
        clicks, loaded, target = 0, 0, pre["target"]  # no comments: nothing to sort or expand
    else:
        clicks, loaded, target = await expand_everything(page, max_comments=cap)
    data = await page.evaluate(JS_EXTRACT, [COMMENT_LABEL, REPLY_LABEL])
    rows = data["rows"]

    now = datetime.now().isoformat(timespec="seconds")
    post_author = ""
    for r in rows:
        r["author"] = author_from_label(r["label"]) or r["author"]
    owner_votes = {}
    for r in rows:
        if r["kind"] == "comment":
            owner_votes[r["author"]] = owner_votes.get(r["author"], 0) + 1
    post_author = (data.get("postAuthor") or "").strip()
    if not post_author and owner_votes:
        post_author = max(owner_votes, key=owner_votes.get)

    con.execute(
        """INSERT INTO posts(post_id, group_id, url, post_author, post_text, first_seen, last_scraped, n_comments)
           VALUES(?,?,?,?,?,?,?,?)
           ON CONFLICT(post_id) DO UPDATE SET post_text=excluded.post_text, post_author=excluded.post_author,
             last_scraped=excluded.last_scraped, n_comments=excluded.n_comments""",
        (post_id, group_id, page.url.split("?")[0], post_author, data["postText"], now, now, len(rows)),
    )
    # remember Facebook's total only when we actually got everything (so incomplete posts get retried)
    fb_total = target if target is not None else pre["target"]
    if fb_total is None and not rows:
        fb_total = 0
    complete = fb_total is not None and (len(rows) >= fb_total or capped)
    # Facebook's counter includes comments it hides (spam-filtered, deleted, blocked users).
    # If a retry gets exactly the same number as last time, accept it instead of retrying forever.
    accepted = (not complete and fb_total is not None and row is not None
                and row[1] is not None and row[1] == len(rows) and row[0] is None)
    con.execute("UPDATE posts SET last_full=? WHERE post_id=?", (now, post_id))
    con.execute("UPDATE posts SET fb_count=?, feed_count=? WHERE post_id=?",
                (fb_total if (complete or accepted) else None,
                 feed_count if feed_count is not None else fb_total, post_id))
    for r in rows:
        key = r["comment_id"] or hashlib.md5(
            f'{post_id}|{r["kind"]}|{r["parent_order_top"]}|{r["author"]}|{r["text"]}'.encode()
        ).hexdigest()
        con.execute(
            """INSERT INTO comments(ckey, post_id, comment_id, kind, depth, parent_top, ord, author, label, text,
                   images, first_seen, last_seen)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(ckey) DO UPDATE SET text=excluded.text, ord=excluded.ord, last_seen=excluded.last_seen,
                   kind=excluded.kind, depth=excluded.depth, parent_top=excluded.parent_top,
                   label=excluded.label, author=excluded.author""",
            (key, post_id, r["comment_id"], r["kind"], r["depth"], r["parent_order_top"], r["order"],
             r["author"], r["label"], r["text"], json.dumps(r["images"]), now, now),
        )
    full, cap = cfg.get("full_size_images", True), cfg.get("max_images_per_post", 30)
    have = {r[0] for r in con.execute("SELECT owner FROM images WHERE post_id=? AND url NOT LIKE '%/hads-ak%'",
                                      (post_id,))}
    n_img = 0
    fail_before = _IMG_FAIL["n"]
    if "post" not in have:
        n_img += await download_images(page, con, post_id, "post", data.get("postImages", []),
                                       data.get("postImagesHidden", 0), full, cap)
    for r in rows:
        # only the seller's photos matter for prices (buyers' photos in "how much is this?" threads do not)
        if r["images"] and _same_person(r["author"], post_author):
            key = r["comment_id"] or hashlib.md5(
                f'{post_id}|{r["kind"]}|{r["parent_order_top"]}|{r["author"]}|{r["text"]}'.encode()
            ).hexdigest()
            if key not in have and n_img < cfg.get("max_comment_images_per_post", 400):
                n_img += await download_images(page, con, post_id, key, r["images"], 0, full, cap)
    img_failed = _IMG_FAIL["n"] - fail_before
    # only mark the photos as done when nothing failed, so a slow/throttled run gets retried next time
    con.execute("UPDATE posts SET img_done=?, images_hidden=? WHERE post_id=?",
                (IMG_VERSION if not img_failed else 0, data.get("postImagesHidden", 0), post_id))
    if img_failed:
        log(f"    {img_failed} photo(s) could not be downloaded - will retry next run")
    con.commit()
    total_txt = f"/{fb_total}" if fb_total is not None else ""
    if fb_total is None or complete:
        flag = ""
    elif accepted:
        flag = f"  (same as last run: {fb_total - len(rows)} hidden by Facebook, accepted)"
    else:
        flag = "  <-- INCOMPLETE, will retry next run"
    log(f"  post {post_id}: {len(rows)}{total_txt} comments, {n_img} new images "
        f"(sort=All:{switched}, clicks={clicks}){flag}")
    return post_id, len(rows)


FEED_COUNT_RE = re.compile(
    r'"comment_rendering_instance":\{"comments":\{"total_count":(\d+)\}\},"url":"([^"]+)"')
# only ids of real feed stories ("story":{"id":..,"post_id":..}); other "post_id" fields on the page
# (e.g. the comment-box plugin) point to posts that are not viewable
FEED_PID_RE = re.compile(r'"story":\{"id":"[^"]+","post_id":"(\d+)"')


async def collect_feed(page, group_url, rounds, want=0, sort="CHRONOLOGICAL", known=None, stop_unchanged=0):
    """Scroll the group feed and return [(post_id, comment_count or None)] in feed order.
    Facebook sends each post's comment count with the feed, so changes can be detected
    without opening the posts. With sort=RECENT_ACTIVITY, posts with new comments come first;
    scrolling stops after `stop_unchanged` posts in a row that are already known and unchanged."""
    gid = group_id_from_url(group_url)
    order, counts = [], {}

    def parse(body):
        for m in FEED_COUNT_RE.finditer(body):
            pm = re.search(r"/(?:posts|permalink)/(\d+)", m.group(2).replace("\\/", "/"))
            if pm:
                counts[pm.group(1)] = int(m.group(1))
                if pm.group(1) not in order:
                    order.append(pm.group(1))
        for m in FEED_PID_RE.finditer(body):
            if m.group(1) not in order:
                order.append(m.group(1))

    async def on_response(resp):
        if "/api/graphql" not in resp.url:
            return
        try:
            parse(await resp.text())
        except Exception:
            return

    def unchanged_tail():
        if not (known and stop_unchanged) or len(order) < stop_unchanged:
            return False
        tail = order[-stop_unchanged:]
        return all(p in known and counts.get(p) is not None and counts[p] == known[p] for p in tail)

    page.on("response", on_response)
    try:
        await page.goto(f"https://www.facebook.com/groups/{gid}/?sorting_setting={sort}",
                        wait_until="domcontentloaded")
        await asyncio.sleep(4)
        parse(await page.evaluate("() => [...document.querySelectorAll('script')].map(s => s.textContent).join(' ')"))
        log(f"  scrolling the group feed ({sort}) to find posts...")
        for i in range(rounds):
            for pid in await page.evaluate(JS_FEED_LINKS, [gid]):
                if pid not in order:
                    order.append(pid)
            if i and i % 10 == 0:
                log(f"    ...{len(order)} posts found so far")
            if (want and len(order) >= want) or unchanged_tail():
                break
            await page.mouse.wheel(0, 3000)
            await human_pause(1.5, 3)
        await asyncio.sleep(1.5)
    finally:
        page.remove_listener("response", on_response)
    log(f"  feed {gid} ({sort}): {len(order)} posts, {len(counts)} with comment counts")
    return gid, [(p, counts.get(p)) for p in order]


# ---------------------------------------------------------------- re-checks
def _dt(s):
    try:
        return datetime.fromisoformat(s) if s else None
    except ValueError:
        return None


def auction_ends(con, gid=None):
    """{post_id: end datetime} for auction posts whose end time is written in the post."""
    try:
        import rules_extract as rx
    except Exception:
        return {}
    out = {}
    q = "SELECT post_id, post_text, first_seen FROM posts WHERE COALESCE(unavailable,0)=0"
    for pid, text, fs in con.execute(q + (" AND group_id=?" if gid else ""), (gid,) if gid else ()):
        t = rx.norm(text)
        if not t or rx.classify(t, 0) != "auction":
            continue
        fsd = _dt(fs)
        end = rx.auction_end(t, fsd.date()) if fsd else None
        if end:
            out[pid] = end
    return out


ACTIVE_RECHECK_STATUSES = frozenset({"available", "auction_open"})
CLOSED_RECHECK_STATUSES = frozenset({"sold", "auction_closed"})
LOW_PRIORITY_POST_TYPES = frozenset({"admin_or_rules", "unrelated", "price_check", "wanted"})
_UNSET = object()


def _recheck_priority(con, pid, rx=_UNSET, now=None, auction_end_dt=None):
    """Return recheck tier for a post: 0=active, 1=uncertain/pending/fallback, 2=closed/noise."""
    if rx is _UNSET:
        try:
            import rules_extract as rx
        except Exception:
            return 1
    if rx is None:
        return 1
    try:
        meta, listings = rx.extract_post(con, pid)
    except Exception:
        return 1
    statuses = [
        "auction_closed"
        if (item.get("status") == "auction_open" and auction_end_dt and now and now > auction_end_dt)
        else item.get("status")
        for item in (listings or [])
    ]
    if any(s in ACTIVE_RECHECK_STATUSES for s in statuses):
        return 0
    if statuses and all(s in CLOSED_RECHECK_STATUSES for s in statuses):
        return 2
    if (meta or {}).get("post_type") in LOW_PRIORITY_POST_TYPES:
        return 2
    return 1


def due_rechecks(con, gid, cfg, skip=(), now=None):
    """Posts to open again even if their comment count did not change:
    - auctions whose end time just passed (to save the final bid)
    - recent posts not fully read for a while (sellers edit prices / write 'ขายแล้ว' without new comments)"""
    now = now or datetime.now()
    skip_ids = {str(x) for x in skip} | {str(x) for x in cfg.get("skip_post_ids", [])}
    last = {pid: _dt(lf) or _dt(ls) for pid, lf, ls in
            con.execute("SELECT post_id, last_full, last_scraped FROM posts WHERE group_id=?", (gid,))}
    ends = auction_ends(con, gid)
    auctions = []
    for pid, end in ends.items():
        lf = last.get(pid)
        if pid not in skip_ids and now >= end + timedelta(minutes=1) and now - end < timedelta(days=2) \
                and (lf is None or lf < end + timedelta(minutes=1)):
            auctions.append(pid)
    auctions_set = set(auctions)
    hours = cfg.get("recheck_recent_hours", 48)
    every = cfg.get("recheck_every_minutes", 60)
    candidates = []
    for pid, fs in con.execute("SELECT post_id, first_seen FROM posts WHERE group_id=? AND COALESCE(unavailable,0)=0",
                               (gid,)):
        fsd, lf = _dt(fs), last.get(pid)
        if pid in skip_ids or pid in auctions_set or not fsd or now - fsd > timedelta(hours=hours):
            continue
        if lf is None or now - lf > timedelta(minutes=every):
            candidates.append((pid, lf))
    try:
        import rules_extract as rx
    except Exception:
        rx = None
    recent = [
        (_recheck_priority(con, pid, rx, now=now, auction_end_dt=ends.get(pid)), lf or datetime.min, pid)
        for pid, lf in candidates
    ]
    recent.sort()
    return auctions, [pid for _, _, pid in recent[: cfg.get("max_rechecks_per_run", 20)]]


def next_auction_end(con):
    """The next auction end time in the future (the loop wakes up right after it)."""
    now = datetime.now()
    ends = [e for e in auction_ends(con).values() if e > now]
    return min(ends) if ends else None


# ---------------------------------------------------------------- commands
async def scrape_many(page, con, gid, pids, counts, cfg, forced=()):
    """Scrape posts with several browser tabs at once (config: parallel_tabs)."""
    n = max(1, int(cfg.get("parallel_tabs", 3)))
    pages = [page] + [await page.context.new_page() for _ in range(min(n, len(pids)) - 1)]
    queue = list(enumerate(pids, 1))
    total = len(pids)

    async def worker(pg, w):
        await asyncio.sleep(w * 2)  # stagger the tabs a little
        while queue:
            i, pid = queue.pop(0)
            log(f"[{i}/{total}]")
            for attempt in (1, 2):
                try:
                    await scrape_post(pg, con, f"https://www.facebook.com/groups/{gid}/posts/{pid}/", gid,
                                      feed_count=counts.get(pid), force=pid in forced)
                    break
                except Exception as e:
                    msg = str(e).split("\n")[0][:160]
                    if attempt == 1 and ("net::" in msg or "Timeout" in msg):
                        log(f"  ! post {pid}: network problem ({msg[:60]}) - retrying in 10 s")
                        await asyncio.sleep(10)
                        continue
                    log(f"  ! post {pid} failed: {type(e).__name__}: {msg}")
                    break
            lo, hi = cfg["delay_between_posts_sec"]
            await asyncio.sleep(random.uniform(lo, hi))

    await asyncio.gather(*(worker(pg, w) for w, pg in enumerate(pages)))
    for pg in pages[1:]:
        await pg.close()


async def cmd_login():
    from playwright.async_api import async_playwright
    async with async_playwright() as pw:
        ctx, page = await open_browser(pw, headless=False)
        await page.goto("https://www.facebook.com/login", wait_until="domcontentloaded")
        print("\n>>> ล็อกอิน Facebook ในหน้าต่างที่เปิดขึ้นมา (รวมถึงยืนยันตัวตนถ้ามี)")
        print(">>> เสร็จแล้วกลับมากด Enter ที่หน้าต่างนี้\n")
        await asyncio.get_event_loop().run_in_executor(None, input)
        ok = await is_logged_in(page)
        print("ล็อกอินสำเร็จ บันทึก session แล้ว" if ok else "ยังไม่พบการล็อกอิน ลองใหม่อีกครั้ง")
        await ctx.close()


async def cmd_post(url):
    from playwright.async_api import async_playwright
    cfg = load_config()
    con = db()
    async with async_playwright() as pw:
        ctx, page = await open_browser(pw, cfg["headless"])
        if not await is_logged_in(page):
            print("ยังไม่ได้ล็อกอิน: รัน  python fb_scraper.py login  ก่อน")
            await ctx.close()
            return
        await scrape_post(page, con, url)
        await ctx.close()
    export(con)


async def cmd_run(pilot_n=0):
    """pilot_n > 0: make sure the newest pilot_n posts of each group are fully scraped (with images)."""
    from playwright.async_api import async_playwright
    cfg = load_config()
    con = db()
    async with async_playwright() as pw:
        ctx, page = await open_browser(pw, cfg["headless"])
        if not await is_logged_in(page):
            print("ยังไม่ได้ล็อกอิน: รัน  python fb_scraper.py login  ก่อน")
            await ctx.close()
            return
        for g in cfg["groups"]:
            if pilot_n:
                # reuse the post list for an hour, so restarting does not scroll the feed again
                cache = BASE / f"feed_cache_{group_id_from_url(g)}.json"
                if cache.exists() and time.time() - cache.stat().st_mtime < 3600:
                    gid, items = group_id_from_url(g), [tuple(x) for x in json.loads(cache.read_text())]
                    log(f"  using the post list saved {int((time.time() - cache.stat().st_mtime) / 60)} min ago "
                        f"({len(items)} posts)")
                else:
                    gid, items = await collect_feed(page, g, pilot_n // 2 + 20, want=pilot_n + 10)
                    cache.write_text(json.dumps(items))
                feed_counts = dict(items)
                gone = {r[0] for r in con.execute("SELECT post_id FROM posts WHERE unavailable=1")}
                targets = [p for p, _ in items if p not in gone][:pilot_n]
                log(f"pilot: {len(targets)} newest posts (already complete ones are skipped quickly)")
                await scrape_many(page, con, gid, targets, feed_counts, cfg)
                con.execute("CREATE TABLE IF NOT EXISTS pilot(post_id TEXT PRIMARY KEY)")
                con.executemany("INSERT OR IGNORE INTO pilot VALUES(?)", [(p,) for p in targets])
                con.commit()
                continue
            # change detection: the feed carries every post's comment count, so only posts that are
            # new or whose count changed since the last full scrape get opened
            known = {pid: fc for pid, fc in con.execute(
                "SELECT post_id, feed_count FROM posts WHERE feed_count IS NOT NULL AND fb_count IS NOT NULL")}
            gid, items = await collect_feed(page, g, cfg["feed_scroll_rounds"], sort="RECENT_ACTIVITY",
                                            known=known, stop_unchanged=cfg.get("stop_after_unchanged_posts", 15))
            all_known = {r[0] for r in con.execute("SELECT post_id FROM posts")}
            gone = {r[0] for r in con.execute("SELECT post_id FROM posts WHERE unavailable=1")}
            items = [(p, c) for p, c in items if p not in gone]
            new_ids = [p for p, c in items if p not in all_known]
            changed = [p for p, c in items if p in all_known and p not in new_ids
                       and (p not in known or (c is not None and c != known[p]))]
            todo = (new_ids + changed)[: cfg.get("max_posts_per_run", 60)]
            log(f"group {gid}: {len(new_ids)} new posts, {len(changed)} with new comments "
                f"-> opening {len(todo)} (the other {len(items) - len(todo)} are unchanged)")
            counts = dict(items)
            ended, recent = due_rechecks(con, gid, cfg, skip=set(todo))
            if ended or recent:
                log(f"  re-checking {len(ended)} auction(s) that just ended and {len(recent)} recent post(s) "
                    f"not read for {cfg.get('recheck_every_minutes', 60)} min")
            await scrape_many(page, con, gid, todo + ended + recent, counts, cfg, forced=set(ended + recent))
        await ctx.close()
    export(con)


def refresh_viewer():
    """Rebuild viewer.html (and read text on new photos) so the open web page shows the new data."""
    try:
        import card_match
        con = sqlite3.connect(DB_PATH)
        ps = card_match.photos_to_read(con)
        n = card_match.run_ocr(ps)
        if n:
            log(f"  read text on {n} new photo(s)")
        if card_match.ocr_table() == "ocr5":
            card_match.run_ocr_th(ps)
    except Exception as e:
        log(f"  (OCR skipped: {type(e).__name__})")
    try:
        import importlib
        import rules_extract
        import make_viewer
        importlib.reload(rules_extract)
        importlib.reload(make_viewer)
        make_viewer.build()
    except Exception as e:
        log(f"  ! viewer not rebuilt: {type(e).__name__}: {e}")


async def cmd_loop():
    while True:
        cfg = load_config()
        start = time.time()
        try:
            await cmd_run()
        except Exception as e:
            log(f"run failed: {type(e).__name__}: {e}")
        refresh_viewer()
        wait = max(60, cfg["interval_minutes"] * 60 - (time.time() - start))
        nxt = next_auction_end(sqlite3.connect(DB_PATH))
        if nxt:  # wake up ~1 minute after the next auction closes to save the final bid
            until = (nxt - datetime.now()).total_seconds() + 60
            if 0 < until < wait:
                wait = max(60, until)
                log(f"  an auction ends at {nxt:%H:%M} - checking right after it")
        log(f"next run in {wait/60:.1f} min (Ctrl+C to stop)")
        await asyncio.sleep(wait)


# ---------------------------------------------------------------- bids / export
NUM_RE = re.compile(r"(?<![\d.])(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)\s*(k|K|พัน)?")
ITEM_RE = re.compile(r"(?:รายการที่|รายการ|ลำดับที่|ลำดับ|No\.?|#)\s*(\d+)")


def parse_bid(text, owner):
    """Return the bid amount in a reply, or None."""
    t = text or ""
    if owner:
        t = t.replace(owner, " ")
    vals = []
    for m in NUM_RE.finditer(t):
        v = float(m.group(1).replace(",", ""))
        if m.group(2):
            v *= 1000
        vals.append(v)
    if not vals:
        return None
    v = max(vals)
    return int(v) if v >= 1 else None


def build_items(con):
    """One row per auction item (top-level comment by the post owner) with its best bid."""
    items = []
    posts = {r[0]: r for r in con.execute("SELECT post_id, url, post_author, post_text FROM posts")}
    for pid, (_, url, owner, ptext) in posts.items():
        rows = con.execute(
            "SELECT kind, parent_top, author, text, images, ord, last_seen FROM comments WHERE post_id=? ORDER BY ord",
            (pid,),
        ).fetchall()
        tops = {}
        top_i = 0
        for kind, parent, author, text, images, ord_, seen in rows:
            if kind == "comment":
                top_i += 1
                m = ITEM_RE.search(text or "")
                tops[top_i] = {"item": m.group(1) if m else "", "title": text, "author": author,
                               "images": json.loads(images or "[]"), "bids": []}
            else:
                t = tops.get(parent)
                if t is None:
                    continue
                if author == owner:
                    t["images"] += json.loads(images or "[]")
                    continue
                b = parse_bid(text, owner)
                if b is not None:
                    t["bids"].append((b, author, text))
        for t in tops.values():
            if t["author"] != owner or not t["item"]:
                continue
            best = max(t["bids"], key=lambda x: x[0]) if t["bids"] else (None, "", "")
            items.append({
                "post_id": pid, "post_url": url, "seller": owner, "item_no": t["item"],
                "item_title": t["title"], "top_bid": best[0], "top_bidder": best[1],
                "n_bids": len(t["bids"]),
                "image_urls": " ".join(dict.fromkeys(x["src"] if isinstance(x, dict) else x for x in t["images"])),
                "post_text": (ptext or "")[:300],
            })
    items.sort(key=lambda x: (x["post_id"], int(x["item_no"]) if str(x["item_no"]).isdigit() else 0))
    return items


def write_csv(path, rows, fields):
    with open(path, "w", newline="", encoding="utf-8-sig") as f:  # utf-8-sig = Thai opens fine in Excel
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def export(con=None):
    con = con or db()
    OUT_DIR.mkdir(exist_ok=True)
    cur = con.execute("SELECT * FROM posts")
    cols = [c[0] for c in cur.description]
    write_csv(OUT_DIR / "posts.csv", [dict(zip(cols, r)) for r in cur], cols)
    cur = con.execute("SELECT * FROM comments ORDER BY post_id, ord")
    cols = [c[0] for c in cur.description]
    write_csv(OUT_DIR / "comments.csv", [dict(zip(cols, r)) for r in cur], cols)
    items = build_items(con)
    write_csv(OUT_DIR / "auction_items.csv", items,
              ["post_id", "item_no", "top_bid", "top_bidder", "n_bids", "item_title", "seller",
               "post_url", "image_urls", "post_text"])
    log(f"exported -> {OUT_DIR} ({len(items)} auction items)")


# ---------------------------------------------------------------- main
def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return
    cmd = sys.argv[1].lower()
    if cmd == "login":
        asyncio.run(cmd_login())
    elif cmd == "post" and len(sys.argv) > 2:
        asyncio.run(cmd_post(sys.argv[2]))
    elif cmd == "run":
        asyncio.run(cmd_run())
    elif cmd == "pilot":
        asyncio.run(cmd_run(pilot_n=int(sys.argv[2]) if len(sys.argv) > 2 else 200))
    elif cmd == "loop":
        try:
            asyncio.run(cmd_loop())
        except KeyboardInterrupt:
            print("stopped")
    elif cmd == "export":
        export()
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
