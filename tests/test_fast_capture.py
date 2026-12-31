"""Bounded visual checks must keep two exposures, matching controls and a fresh return."""

import threading
import unittest
from pathlib import Path
from unittest.mock import Mock

from PIL import Image
from test_discovery import fresh, home
from test_screen_reader import FusedLab, search
from test_sensing import live_driver

import screenreader
import sensing


class StripBorders(unittest.TestCase):
    def pair(self, overflow=1, shift=0, alias="水温", repeat=False):
        page = fresh(["水温", "流量趋势"])
        page[2]["b"][2] = 179

        def scan(im):
            short = dict(text=alias, confidence=0.9, bounds=[2, 1, 169 + overflow, 48 + shift])
            long = dict(text="流量趋势", confidence=0.9, bounds=[0, 76, 352, 120])
            return [short, long] + ([short] if repeat else [])

        return screenreader.Reader(scan).enrich(
            page, ["水温", "流量趋势"], None, Image.new("RGB", (620, 1250)), confirm=True
        )

    def test_only_synthetic_background_may_absorb_rounding_at_right(self):
        for offset in (0, 1, 2):
            with self.subTest(offset=offset):
                rows, stats = self.pair(offset)
                self.assertEqual(stats["confirmed"], 2)
                self.assertEqual(rows[2]["_pixels"].name, "水温")
        for args in [dict(overflow=8), dict(shift=30), dict(alias="水深"), dict(repeat=True)]:
            with self.subTest(args=args):
                rows, _ = self.pair(**args)
                self.assertNotIn("_pixels", rows[2])

    def test_no_relaxation_for_unlabelled_action(self):
        page = fresh(["无障碍信息", ""])
        page[3]["b"][2] = 179

        def scan(im):
            return [dict(text="位置指南", confidence=0.95, bounds=[2, 76, 170, 120])]

        rows, stats = screenreader.Reader(scan).enrich(
            page, ["无障碍信息", "位置指南"], None, Image.new("RGB", (620, 1250)), confirm=True
        )
        self.assertNotIn("_pixels", rows[3])
        self.assertFalse(stats["matched"])


class BoundChecks(unittest.TestCase):
    def lab(self):
        return FusedLab(
            {"home": home(["导览指南"]), "page": fresh(["通行情况"])},
            {("home", "导览指南"): "page"},
            ["通行情况"] * 2,
        )

    def test_one_post_frame_can_be_next_precondition_not_an_extra_sample(self):
        d = self.lab()
        _, v, r = search(d, ["通行情况"], strict=True)
        self.assertEqual(v["status"], "pass", r)
        self.assertEqual((d.captures, len(r["samples"]), len(r["screens"])), (2, 2, 2))
        # The initial page passed by the caller has no freshness proof in this lab.
        # Read it again once, then enter, check twice and observe the return.
        self.assertEqual(r["reads"], 6, r)
        self.assertEqual(r["shared_reads"], 3)
        fresh_lab = self.lab()
        fresh_lab.fresh_page = Mock(return_value=True)
        _, fresh_result, fresh_record = search(fresh_lab, ["通行情况"], strict=True)
        self.assertEqual(fresh_result["status"], "pass")
        self.assertEqual(fresh_record["reads"], 5)
        self.assertEqual(fresh_lab.captures, 2)
        self.assertEqual(d.actions, ["导览指南", "返回"])

    def test_second_exposure_is_bound_to_live_controls(self):
        d = self.lab()
        snap = d.thumb_screen

        def changed():
            im = snap()
            if d.captures == 2:
                d.pages["page"][2]["b"][0] += 20
            return im

        d.thumb_screen = changed
        _, v, r = search(d, ["通行情况"], strict=True)
        self.assertEqual(v["status"], "review")
        self.assertNotEqual(len(r["samples"]), 2)

    def test_a_lost_window_stops_before_second_capture(self):
        d = self.lab()
        old = d.thumb_screen

        def lose_focus():
            f = old()
            d.focus = "其他应用"
            return f

        d.thumb_screen = lose_focus
        _, v, r = search(d, ["通行情况"], strict=True)
        self.assertEqual(v["status"], "review")
        self.assertEqual(d.captures, 1)
        self.assertEqual(d.actions, ["导览指南"])
        self.assertFalse(r["restored"])


class Pipeline(unittest.TestCase):
    def install(self):
        d = live_driver()
        d.link.remote = "/data/local/tmp/mock_3f1"
        events = []

        def shell(*args):
            if args[0] == "snapshot_display":
                events.append("expose")
                return "success"
            self.assertIn("mock_3f1.jpeg", args[0])
            events.append("erase")
            return "cleaned"

        def transfer(*args):
            self.assertEqual(args[:2], ("file", "recv"))
            events.append("transfer")
            Image.new("RGB", (20, 30)).save(Path(args[-1]))

        d.shell = shell
        d.call = transfer
        return d, events

    def test_layout_and_local_ocr_overlap_only_after_the_exposure(self):
        d, events = self.install()
        started, ok = threading.Event(), threading.Event()
        owner = threading.get_ident()

        def scan(image):
            self.assertNotEqual(threading.get_ident(), owner)
            self.assertEqual(events[:2], ["expose", "transfer"])
            started.set()
            self.assertTrue(ok.wait(2))
            return image.size

        def verify():
            self.assertEqual(threading.get_ident(), owner)
            self.assertTrue(started.wait(2))
            ok.set()
            return "owner checked"

        self.assertEqual(d.checked_capture(scan, verify), ((20, 30), "owner checked"))
        self.assertEqual(events, ["expose", "transfer", "erase"])
        self.assertFalse(d.link.used_preview)

    def test_errors_are_not_retried_as_fresh_user_actions(self):
        for failing in ("verify", "scan"):
            d, events = self.install()
            stop = Mock(side_effect=InterruptedError("stop"))
            with self.assertRaises(InterruptedError):
                d.checked_capture(
                    stop if failing == "scan" else Mock(), stop if failing == "verify" else Mock()
                )
            self.assertEqual(events.count("expose"), 1)
            self.assertEqual(events.count("erase"), 1)
            self.assertFalse(d.link.used_preview)

    def test_adaptive_settle_is_bounded_and_only_uses_local_durations(self):
        d = live_driver()
        for durations in ([], [float("inf")], ["error"], [True], [0.03]):
            d.link.stats = {"captureLayout": durations}
            self.assertEqual(sensing.settle(d.link, "tap"), 0)
        d.link.stats = {"captureLayout": [0.4, 0.35, 0.42]}
        self.assertLess(0, sensing.settle(d.link, "paste"))
        self.assertLess(sensing.settle(d.link, "paste"), 0.15)
        self.assertLessEqual(sensing.settle(d.link, "back"), 0.75)
        self.assertLessEqual(sensing.settle(d.link, "tap"), 0.75)
        self.assertLess(sensing.settle(d.link, "paste"), sensing.settle(d.link, "tap"))
        self.assertEqual(sensing.settle(d.link, "unknown"), 0)
