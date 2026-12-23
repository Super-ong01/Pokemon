# -*- coding: utf-8 -*-
import sys
import unittest
from datetime import datetime, timedelta
from unittest.mock import patch

import fb_scraper
import rules_extract

NOW = datetime(2026, 12, 23, 18, 0, 0)
GID = "299453794859662"


class RecheckPriorityTests(unittest.TestCase):
    def setUp(self):
        self.con = fb_scraper.db(":memory:")
        self.cfg = {
            "recheck_recent_hours": 48,
            "recheck_every_minutes": 60,
            "max_rechecks_per_run": 20,
            "skip_post_ids": [],
        }

    def tearDown(self):
        self.con.close()

    def _iso(self, dt):
        return dt.isoformat(timespec="seconds") if isinstance(dt, datetime) else dt

    def _add_post(
        self,
        pid,
        post_text,
        first_seen,
        last_scraped=None,
        last_full=None,
        post_author="SellerA",
        group_id=GID,
        unavailable=0,
    ):
        self.con.execute(
            """
            INSERT INTO posts(
                post_id, group_id, url, post_author, post_text,
                first_seen, last_scraped, n_comments, unavailable, last_full
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                pid,
                group_id,
                f"https://www.facebook.com/groups/{group_id}/posts/{pid}/",
                post_author,
                post_text,
                self._iso(first_seen),
                self._iso(last_scraped),
                0,
                unavailable,
                self._iso(last_full),
            ),
        )
        self.con.commit()

    def _add_comment(
        self,
        pid,
        ckey,
        ord_num,
        author,
        text,
        last_seen,
        kind="comment",
        depth=0,
        images="[]",
    ):
        ls = self._iso(last_seen)
        self.con.execute(
            """
            INSERT INTO comments(
                ckey, post_id, comment_id, kind, depth, parent_top,
                ord, author, label, text, images, first_seen, last_seen
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                ckey,
                pid,
                ckey,
                kind,
                depth,
                1 if kind == "reply" else None,
                ord_num,
                author,
                "",
                text,
                images,
                ls,
                ls,
            ),
        )
        self.con.commit()

    def test_01_available_beats_older_sold(self):
        self._add_post(
            "p_sold",
            "ขายการ์ด\nCharizard 2,000 บาท ขายแล้ว",
            NOW - timedelta(hours=10),
            last_scraped=NOW - timedelta(hours=5),
            last_full=NOW - timedelta(hours=5),
        )
        self._add_post(
            "p_avail",
            "ขายการ์ด\nPikachu 1,500 บาท",
            NOW - timedelta(hours=4),
            last_scraped=NOW - timedelta(hours=2),
            last_full=NOW - timedelta(hours=2),
        )

        _, sold_ls = rules_extract.extract_post(self.con, "p_sold")
        _, avail_ls = rules_extract.extract_post(self.con, "p_avail")
        self.assertEqual([x["status"] for x in sold_ls], ["sold"])
        self.assertEqual([x["status"] for x in avail_ls], ["available"])

        auctions, recent = fb_scraper.due_rechecks(self.con, GID, self.cfg, now=NOW)
        self.assertEqual(auctions, [])
        self.assertEqual(recent, ["p_avail", "p_sold"])

    def test_02_auction_open_beats_older_sold_and_auction_closed(self):
        self._add_post(
            "p_sold",
            "ขายการ์ด\nCharizard 2,000 บาท ขายแล้ว",
            NOW - timedelta(hours=12),
            last_scraped=NOW - timedelta(hours=6),
            last_full=NOW - timedelta(hours=6),
        )
        self._add_post(
            "p_auc_closed",
            "ประมูล Mewtwo เปิด 500 ปิดวันนี้ 14:00",
            NOW - timedelta(hours=8),
            last_scraped=NOW.replace(hour=15, minute=0),
            last_full=NOW.replace(hour=15, minute=0),
        )
        self._add_post(
            "p_auc_open",
            "ประมูล Pikachu เปิด 500 ปิดวันนี้ 22:00",
            NOW - timedelta(hours=5),
            last_scraped=NOW.replace(hour=16, minute=0),
            last_full=NOW.replace(hour=16, minute=0),
        )

        _, closed_ls = rules_extract.extract_post(self.con, "p_auc_closed")
        _, open_ls = rules_extract.extract_post(self.con, "p_auc_open")
        self.assertEqual([x["status"] for x in closed_ls], ["auction_closed"])
        self.assertEqual([x["status"] for x in open_ls], ["auction_open"])

        auctions, recent = fb_scraper.due_rechecks(self.con, GID, self.cfg, now=NOW)
        self.assertNotIn("p_auc_open", auctions)
        self.assertEqual(auctions, [])
        self.assertEqual(recent[0], "p_auc_open")
        self.assertEqual(set(recent[1:]), {"p_sold", "p_auc_closed"})

    def test_03_mixed_available_and_sold_is_tier_0(self):
        self._add_post(
            "p_uncertain",
            "ปล่อยการ์ดตามภาพ ราคาในรูปครับ",
            NOW - timedelta(hours=10),
            last_scraped=NOW - timedelta(hours=5),
            last_full=NOW - timedelta(hours=5),
        )
        self._add_post(
            "p_mixed",
            "ขายการ์ด\nPikachu 1,000 บาท\nCharizard 2,000 บาท ขายแล้ว",
            NOW - timedelta(hours=3),
            last_scraped=NOW - timedelta(hours=2),
            last_full=NOW - timedelta(hours=2),
        )

        _, mixed_ls = rules_extract.extract_post(self.con, "p_mixed")
        self.assertEqual({x["status"] for x in mixed_ls}, {"available", "sold"})
        self.assertEqual(
            fb_scraper._recheck_priority(self.con, "p_mixed", rules_extract, now=NOW),
            0,
        )

        _, recent = fb_scraper.due_rechecks(self.con, GID, self.cfg, now=NOW)
        self.assertEqual(recent, ["p_mixed", "p_uncertain"])

    def test_04_all_sold_and_auction_closed_are_tier_2_oldest_first(self):
        self._add_post(
            "p_sold_older",
            "ขายการ์ด\nBulbasaur 500 บาท ขายแล้ว",
            NOW - timedelta(hours=10),
            last_scraped=NOW - timedelta(hours=4),
            last_full=NOW - timedelta(hours=4),
        )
        self._add_post(
            "p_auc_closed_newer",
            "ประมูล Gengar เปิด 500 ปิดวันนี้ 14:00",
            NOW - timedelta(hours=8),
            last_scraped=NOW.replace(hour=15, minute=0),
            last_full=NOW.replace(hour=15, minute=0),
        )
        self._add_post(
            "p_sold_newest",
            "ขายการ์ด\nSquirtle 600 บาท ขายแล้ว",
            NOW - timedelta(hours=4),
            last_scraped=NOW - timedelta(hours=2),
            last_full=NOW - timedelta(hours=2),
        )

        self.assertEqual(fb_scraper._recheck_priority(self.con, "p_sold_older", rules_extract, now=NOW), 2)
        self.assertEqual(fb_scraper._recheck_priority(self.con, "p_auc_closed_newer", rules_extract, now=NOW), 2)
        self.assertEqual(fb_scraper._recheck_priority(self.con, "p_sold_newest", rules_extract, now=NOW), 2)

        _, recent = fb_scraper.due_rechecks(self.con, GID, self.cfg, now=NOW)
        self.assertEqual(recent, ["p_sold_older", "p_auc_closed_newer", "p_sold_newest"])

    def test_05_stale_comment_last_seen_on_ended_rechecked_auction_is_tier_2(self):
        end_dt = NOW.replace(hour=14, minute=0)
        self._add_post(
            "p_stale_auc",
            "ประมูล Lugia เปิด 1000 ปิดวันนี้ 14:00",
            NOW.replace(hour=10, minute=0),
            last_scraped=NOW.replace(hour=15, minute=0),
            last_full=NOW.replace(hour=15, minute=0),
        )
        self._add_comment(
            "p_stale_auc",
            "c1",
            1,
            "Bidder1",
            "1200",
            last_seen=NOW.replace(hour=13, minute=30),
        )
        # rules_extract sees comment timestamp < end so it reports auction_open,
        # while _recheck_priority uses now > auction_end_dt to demote it to tier 2.
        _, ls = rules_extract.extract_post(self.con, "p_stale_auc")
        self.assertEqual([x["status"] for x in ls], ["auction_open"])

        self._add_post(
            "p_uncertain",
            "ปล่อยการ์ดตามภาพ ราคาในรูปครับ",
            NOW - timedelta(hours=3),
            last_scraped=NOW - timedelta(hours=2),
            last_full=NOW - timedelta(hours=2),
        )

        tier = fb_scraper._recheck_priority(
            self.con, "p_stale_auc", rules_extract, now=NOW, auction_end_dt=end_dt
        )
        self.assertEqual(tier, 2)

        auctions, recent = fb_scraper.due_rechecks(self.con, GID, self.cfg, now=NOW)
        self.assertEqual(auctions, [])
        self.assertEqual(recent, ["p_uncertain", "p_stale_auc"])

    def test_06_reserved_is_tier_1(self):
        self._add_post(
            "p_sold",
            "ขายการ์ด\nCharizard 2,000 บาท ขายแล้ว",
            NOW - timedelta(hours=12),
            last_scraped=NOW - timedelta(hours=6),
            last_full=NOW - timedelta(hours=6),
        )
        self._add_post(
            "p_reserved",
            "ขายการ์ดตามคอมเมนต์ครับ",
            NOW - timedelta(hours=6),
            last_scraped=NOW - timedelta(hours=3),
            last_full=NOW - timedelta(hours=3),
            post_author="SellerA",
        )
        self._add_comment(
            "p_reserved",
            "c1",
            1,
            "SellerA",
            "Umbreon 1,500 บาท",
            last_seen=NOW - timedelta(hours=3),
            kind="comment",
            depth=0,
            images='["img1.jpg"]',
        )
        self._add_comment(
            "p_reserved",
            "c2",
            2,
            "BuyerB",
            "F",
            last_seen=NOW - timedelta(hours=3),
            kind="reply",
            depth=1,
        )
        self._add_post(
            "p_avail",
            "ขายการ์ด\nEevee 800 บาท",
            NOW - timedelta(hours=3),
            last_scraped=NOW - timedelta(hours=2),
            last_full=NOW - timedelta(hours=2),
        )

        _, res_ls = rules_extract.extract_post(self.con, "p_reserved")
        self.assertEqual([x["status"] for x in res_ls], ["reserved"])
        self.assertEqual(fb_scraper._recheck_priority(self.con, "p_reserved", rules_extract, now=NOW), 1)

        _, recent = fb_scraper.due_rechecks(self.con, GID, self.cfg, now=NOW)
        self.assertEqual(recent, ["p_avail", "p_reserved", "p_sold"])

    def test_07_price_in_image_empty_listings_is_tier_1(self):
        self._add_post(
            "p_sold",
            "ขายการ์ด\nCharizard 2,000 บาท ขายแล้ว",
            NOW - timedelta(hours=10),
            last_scraped=NOW - timedelta(hours=5),
            last_full=NOW - timedelta(hours=5),
        )
        self._add_post(
            "p_img",
            "ปล่อยการ์ดตามภาพ ราคาในรูปครับ",
            NOW - timedelta(hours=5),
            last_scraped=NOW - timedelta(hours=3),
            last_full=NOW - timedelta(hours=3),
        )
        self._add_post(
            "p_avail",
            "ขายการ์ด\nPikachu 900 บาท",
            NOW - timedelta(hours=3),
            last_scraped=NOW - timedelta(hours=2),
            last_full=NOW - timedelta(hours=2),
        )

        meta, img_ls = rules_extract.extract_post(self.con, "p_img")
        self.assertEqual(meta["post_type"], "sale")
        self.assertEqual(img_ls, [])
        self.assertEqual(fb_scraper._recheck_priority(self.con, "p_img", rules_extract, now=NOW), 1)

        _, recent = fb_scraper.due_rechecks(self.con, GID, self.cfg, now=NOW)
        self.assertEqual(recent, ["p_avail", "p_img", "p_sold"])

    def test_08_low_priority_post_types_are_tier_2(self):
        self._add_post(
            "p_admin",
            "ประกาศจากแอดมิน กฎกลุ่มซื้อขายการ์ด",
            NOW - timedelta(hours=10),
            last_scraped=NOW - timedelta(hours=6),
            last_full=NOW - timedelta(hours=6),
        )
        self._add_post(
            "p_unrel",
            "We are hiring developers apply today",
            NOW - timedelta(hours=9),
            last_scraped=NOW - timedelta(hours=5),
            last_full=NOW - timedelta(hours=5),
        )
        self._add_post(
            "p_pc",
            "ใบนี้เท่าไหร่ครับ",
            NOW - timedelta(hours=8),
            last_scraped=NOW - timedelta(hours=4),
            last_full=NOW - timedelta(hours=4),
        )
        self._add_post(
            "p_want",
            "รับซื้อ Charizard PSA 10 งบ 5,000",
            NOW - timedelta(hours=7),
            last_scraped=NOW - timedelta(hours=3),
            last_full=NOW - timedelta(hours=3),
        )
        self._add_post(
            "p_uncertain",
            "ปล่อยการ์ดตามภาพ ราคาในรูปครับ",
            NOW - timedelta(hours=5),
            last_scraped=NOW - timedelta(hours=2),
            last_full=NOW - timedelta(hours=2),
        )
        self._add_post(
            "p_avail",
            "ขายการ์ด\nGengar 1,200 บาท",
            NOW - timedelta(hours=4),
            last_scraped=NOW - timedelta(hours=2),
            last_full=NOW - timedelta(hours=2),
        )

        for pid, expected_type in (
            ("p_admin", "admin_or_rules"),
            ("p_unrel", "unrelated"),
            ("p_pc", "price_check"),
            ("p_want", "wanted"),
        ):
            meta, _ = rules_extract.extract_post(self.con, pid)
            self.assertEqual(meta["post_type"], expected_type)
            self.assertEqual(fb_scraper._recheck_priority(self.con, pid, rules_extract, now=NOW), 2)

        _, recent = fb_scraper.due_rechecks(self.con, GID, self.cfg, now=NOW)
        self.assertEqual(recent, ["p_avail", "p_uncertain", "p_admin", "p_unrel", "p_pc", "p_want"])

    def test_09_skip_arg_and_skip_post_ids_exclude_from_auctions_and_recent(self):
        self._add_post(
            "1001",
            "ประมูล Charizard เปิด 500 ปิดวันนี้ 16:00",
            NOW - timedelta(hours=6),
            last_scraped=NOW.replace(hour=15, minute=0),
            last_full=NOW.replace(hour=15, minute=0),
        )
        self._add_post(
            "1002",
            "ประมูล Pikachu เปิด 500 ปิดวันนี้ 16:00",
            NOW - timedelta(hours=6),
            last_scraped=NOW.replace(hour=15, minute=0),
            last_full=NOW.replace(hour=15, minute=0),
        )
        self._add_post(
            "1003",
            "ขายการ์ด\nMew 1,000 บาท",
            NOW - timedelta(hours=4),
            last_scraped=NOW - timedelta(hours=2),
            last_full=NOW - timedelta(hours=2),
        )
        self._add_post(
            "1004",
            "ขายการ์ด\nLugia 2,000 บาท",
            NOW - timedelta(hours=4),
            last_scraped=NOW - timedelta(hours=2),
            last_full=NOW - timedelta(hours=2),
        )
        self._add_post(
            "1005",
            "ขายการ์ด\nEevee 500 บาท",
            NOW - timedelta(hours=4),
            last_scraped=NOW - timedelta(hours=2),
            last_full=NOW - timedelta(hours=2),
        )

        cfg = dict(self.cfg, skip_post_ids=[1002, "1004"])
        auctions, recent = fb_scraper.due_rechecks(self.con, GID, cfg, skip={"1001", "1003"}, now=NOW)
        self.assertEqual(auctions, [])
        self.assertEqual(recent, ["1005"])

    def test_10_ended_auction_in_auctions_and_not_in_recent(self):
        self._add_post(
            "p_ended",
            "ประมูล Rayquaza เปิด 500 ปิดวันนี้ 16:00",
            NOW.replace(hour=10, minute=0),
            last_scraped=NOW.replace(hour=15, minute=0),
            last_full=NOW.replace(hour=15, minute=0),
        )
        self._add_post(
            "p_avail",
            "ขายการ์ด\nPikachu 800 บาท",
            NOW - timedelta(hours=4),
            last_scraped=NOW - timedelta(hours=2),
            last_full=NOW - timedelta(hours=2),
        )

        auctions, recent = fb_scraper.due_rechecks(self.con, GID, self.cfg, now=NOW)
        self.assertEqual(auctions, ["p_ended"])
        self.assertNotIn("p_ended", recent)
        self.assertEqual(recent, ["p_avail"])

    def test_11_recent_hours_every_minutes_and_last_full_override(self):
        # 49h old -> excluded
        self._add_post(
            "p_49h",
            "ขายการ์ด\nA 500 บาท",
            NOW - timedelta(hours=49),
            last_scraped=NOW - timedelta(hours=2),
            last_full=NOW - timedelta(hours=2),
        )
        # 48h old -> included
        self._add_post(
            "p_48h",
            "ขายการ์ด\nB 500 บาท",
            NOW - timedelta(hours=48),
            last_scraped=NOW - timedelta(hours=2),
            last_full=NOW - timedelta(hours=2),
        )
        # exactly 60m since last_full -> excluded (must be > 60m)
        self._add_post(
            "p_60m",
            "ขายการ์ด\nC 500 บาท",
            NOW - timedelta(hours=5),
            last_scraped=NOW - timedelta(minutes=60),
            last_full=NOW - timedelta(minutes=60),
        )
        # 61m since last_full -> included
        self._add_post(
            "p_61m",
            "ขายการ์ด\nD 500 บาท",
            NOW - timedelta(hours=5),
            last_scraped=NOW - timedelta(minutes=61),
            last_full=NOW - timedelta(minutes=61),
        )
        # last_full recent (10m) overrides stale last_scraped (5h) -> excluded
        self._add_post(
            "p_override",
            "ขายการ์ด\nE 500 บาท",
            NOW - timedelta(hours=10),
            last_scraped=NOW - timedelta(hours=5),
            last_full=NOW - timedelta(minutes=10),
        )

        _, recent = fb_scraper.due_rechecks(self.con, GID, self.cfg, now=NOW)
        self.assertEqual(recent, ["p_48h", "p_61m"])

    def test_12_max_rechecks_per_run_cap_applied_after_sorting(self):
        self._add_post(
            "p_t2",
            "ขายการ์ด\nA 500 บาท ขายแล้ว",
            NOW - timedelta(hours=10),
            last_scraped=NOW - timedelta(hours=8),
            last_full=NOW - timedelta(hours=8),
        )
        self._add_post(
            "p_t1",
            "ปล่อยการ์ดตามภาพ ราคาในรูปครับ",
            NOW - timedelta(hours=8),
            last_scraped=NOW - timedelta(hours=6),
            last_full=NOW - timedelta(hours=6),
        )
        self._add_post(
            "p_t0_a",
            "ขายการ์ด\nB 700 บาท",
            NOW - timedelta(hours=4),
            last_scraped=NOW - timedelta(hours=3),
            last_full=NOW - timedelta(hours=3),
        )
        self._add_post(
            "p_t0_b",
            "ขายการ์ด\nC 900 บาท",
            NOW - timedelta(hours=3),
            last_scraped=NOW - timedelta(hours=2),
            last_full=NOW - timedelta(hours=2),
        )

        _, r2 = fb_scraper.due_rechecks(self.con, GID, dict(self.cfg, max_rechecks_per_run=2), now=NOW)
        self.assertEqual(r2, ["p_t0_a", "p_t0_b"])

        _, r3 = fb_scraper.due_rechecks(self.con, GID, dict(self.cfg, max_rechecks_per_run=3), now=NOW)
        self.assertEqual(r3, ["p_t0_a", "p_t0_b", "p_t1"])

        _, r0 = fb_scraper.due_rechecks(self.con, GID, dict(self.cfg, max_rechecks_per_run=0), now=NOW)
        self.assertEqual(r0, [])

    def test_13_oldest_lf_first_and_pid_tiebreaker(self):
        t_older = NOW - timedelta(hours=4)
        t_same = NOW - timedelta(hours=2)
        self._add_post("p_200", "ขายการ์ด\nA 500 บาท", NOW - timedelta(hours=5), t_same, t_same)
        self._add_post("p_100", "ขายการ์ด\nB 500 บาท", NOW - timedelta(hours=5), t_same, t_same)
        self._add_post("p_300", "ขายการ์ด\nC 500 บาท", NOW - timedelta(hours=6), t_older, t_older)

        _, recent = fb_scraper.due_rechecks(self.con, GID, self.cfg, now=NOW)
        self.assertEqual(recent, ["p_300", "p_100", "p_200"])

    def test_14_missing_and_null_timestamps(self):
        self._add_post("p_fs_none", "ขายการ์ด\nA 500 บาท", None, NOW - timedelta(hours=2), NOW - timedelta(hours=2))
        self._add_post("p_fs_bad", "ขายการ์ด\nB 500 บาท", "not-a-date", NOW - timedelta(hours=2), NOW - timedelta(hours=2))
        self._add_post(
            "p_lf_none_valid_ls",
            "ขายการ์ด\nC 500 บาท",
            NOW - timedelta(hours=4),
            NOW - timedelta(hours=2),
            None,
        )
        self._add_post(
            "p_both_none",
            "ขายการ์ด\nD 500 บาท",
            NOW - timedelta(hours=4),
            None,
            None,
        )

        # extract_post raises TypeError on None timestamps; _recheck_priority must fall back to tier 1
        self.assertEqual(fb_scraper._recheck_priority(self.con, "p_both_none", rules_extract, now=NOW), 1)
        self.assertEqual(fb_scraper._recheck_priority(self.con, "p_lf_none_valid_ls", rules_extract, now=NOW), 0)

        auctions, recent = fb_scraper.due_rechecks(self.con, GID, self.cfg, now=NOW)
        self.assertEqual(auctions, [])
        self.assertEqual(recent, ["p_lf_none_valid_ls", "p_both_none"])

    def test_15_rules_extract_import_failure_and_per_post_exception(self):
        self._add_post(
            "p_avail_newer",
            "ขายการ์ด\nA 500 บาท",
            NOW - timedelta(hours=4),
            NOW - timedelta(hours=2),
            NOW - timedelta(hours=2),
        )
        self._add_post(
            "p_sold_older",
            "ขายการ์ด\nB 500 บาท ขายแล้ว",
            NOW - timedelta(hours=6),
            NOW - timedelta(hours=4),
            NOW - timedelta(hours=4),
        )
        self._add_post(
            "p_ended_auc",
            "ประมูล Charizard เปิด 500 ปิดวันนี้ 16:00",
            NOW.replace(hour=10, minute=0),
            NOW.replace(hour=15, minute=0),
            NOW.replace(hour=15, minute=0),
        )

        with patch.dict(sys.modules, {"rules_extract": None}):
            auctions, recent = fb_scraper.due_rechecks(self.con, GID, self.cfg, now=NOW)
        self.assertEqual(auctions, [])
        # When rules_extract cannot be imported, all posts fall back to tier 1 and sort by (lf, pid)
        self.assertEqual(recent, ["p_sold_older", "p_ended_auc", "p_avail_newer"])

        real_extract = rules_extract.extract_post

        def flaky_extract(con, pid):
            if pid == "p_sold_older":
                raise RuntimeError("boom")
            return real_extract(con, pid)

        with patch.object(rules_extract, "extract_post", side_effect=flaky_extract):
            auctions2, recent2 = fb_scraper.due_rechecks(self.con, GID, self.cfg, now=NOW)
        self.assertEqual(auctions2, ["p_ended_auc"])
        # p_avail_newer is tier 0; p_sold_older errored -> tier 1 fallback
        self.assertEqual(recent2, ["p_avail_newer", "p_sold_older"])

    def test_16_unavailable_and_other_group_filtering(self):
        self._add_post(
            "p_unavail_rec",
            "ขายการ์ด\nA 500 บาท",
            NOW - timedelta(hours=4),
            NOW - timedelta(hours=2),
            NOW - timedelta(hours=2),
            unavailable=1,
        )
        self._add_post(
            "p_unavail_auc",
            "ประมูล Charizard เปิด 500 ปิดวันนี้ 16:00",
            NOW.replace(hour=10, minute=0),
            NOW.replace(hour=15, minute=0),
            NOW.replace(hour=15, minute=0),
            unavailable=1,
        )
        self._add_post(
            "p_other_gid",
            "ขายการ์ด\nB 500 บาท",
            NOW - timedelta(hours=4),
            NOW - timedelta(hours=2),
            NOW - timedelta(hours=2),
            group_id="999999",
        )
        self._add_post(
            "p_zero",
            "ขายการ์ด\nC 500 บาท",
            NOW - timedelta(hours=4),
            NOW - timedelta(hours=3),
            NOW - timedelta(hours=3),
            unavailable=0,
        )
        self._add_post(
            "p_null",
            "ขายการ์ด\nD 500 บาท",
            NOW - timedelta(hours=4),
            NOW - timedelta(hours=2),
            NOW - timedelta(hours=2),
            unavailable=None,
        )

        auctions, recent = fb_scraper.due_rechecks(self.con, GID, self.cfg, now=NOW)
        self.assertEqual(auctions, [])
        self.assertEqual(recent, ["p_zero", "p_null"])


if __name__ == "__main__":
    unittest.main()
