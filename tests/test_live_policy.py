import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock, patch

from test_discovery import home, pick
from test_sensing import live_driver

import navigator
import sensing
import surface


class Preparation(unittest.TestCase):
    def test_ready_page_is_only_for_ranking(self):
        d = live_driver()
        d.experience = None
        page = home(["物候指南", "地方目录"])
        d._frame = (page, time.monotonic())
        with ThreadPoolExecutor(max_workers=1) as pool:
            hint = navigator.Ranking(["seek", "春季花期"], pool, pick("物候指南"), navigator.Memory())
            self.assertTrue(d.prime_route(page, hint))
            hint.future.result(timeout=2)
            self.assertTrue(hint.offered)
            self.assertFalse(d.prime_route(page, hint))
            d.link.touch.assert_not_called()

    def test_not_for_partial_edits_hidden_hosts_or_stale_or_disabled_pages(self):
        d = live_driver()
        for fault in ("stale", "focus", "private", "text", "copy", "off"):
            page = home(["物候指南", "地方目录"])
            hint = Mock()
            hint.offered = False
            d.experience = Mock()
            d.experience.snapshot.return_value = {"enabled": fault != "private"}
            d.fast_observe = fault != "off"
            d.navigation_window.return_value = fault != "focus"
            d._frame = (page, time.monotonic() - (1 if fault == "stale" else 0))
            if fault == "text":
                next(n for n in page if n["id"] == "id_text_input")["text"] = "draft"
            with self.subTest(fault=fault):
                self.assertFalse(d.prime_route(list(page) if fault == "copy" else page, hint))
                hint.offer.assert_not_called()

    def test_followup_with_slow_fields_uses_new_full_observation(self):
        d = live_driver()
        d.link.stats = {
            "captureLayout": [0.41, 0.37, 0.34],
            "Driver.findComponents": [0.61, 0.52],
            "Component.getAllProperties": [0.1, 0.14],
        }
        d.page = Mock(return_value=home())
        self.assertEqual(d.next_composer(), d.page.return_value)
        d.page.assert_called_once()
        d.link.act.assert_not_called()

    def test_bounded_transition_scheduling_is_based_on_affordance(self):
        d = live_driver()
        d.link.stats = {"captureLayout": [0.43, 0.55]}
        self.assertLess(sensing.settle(d.link, "overlay"), sensing.settle(d.link, "tap"))
        self.assertGreater(sensing.settle(d.link, "tap"), 0.5)
        self.assertLess(sensing.settle(d.link, "paste"), 0.09)
        self.assertEqual(sensing.settle(d.link, "unknown"), 0)
        self.assertFalse(surface.Choice("任意按钮", "标题栏", {}).overlay)

    def test_overlay_delay_does_not_leak_to_the_next_route(self):
        nav = navigator.Navigator(live_driver(), choose=None)
        nav.targets = ["第二层"]
        nav.inside = None
        nav.screen = False
        view = surface.project(home(), nav.targets)
        from test_discovery import fresh

        page = fresh(["第二层"])
        target = surface.project(page, nav.targets)
        nav.read = Mock(return_value=(page, target))
        nav.sample = Mock(return_value={})
        with patch("navigator.time.sleep"), patch("sensing.settle", return_value=0) as delay:
            nav.transition(view, clicked=surface.Choice("某列", "入口", {}, overlay=True))
            delay.assert_called_once_with(nav.d.link, "overlay")
            nav.transition(view, clicked=surface.Choice("另一列", "入口", {}))
            delay.assert_called_with(nav.d.link, "tap")


class OwnerReceipt(unittest.TestCase):
    def driver(self):
        from types import SimpleNamespace

        import device

        d = live_driver()
        del d.navigation_window
        d.link = SimpleNamespace(
            observation=object(),
            act=lambda *a: "UiWindow#1",
            call=lambda k, *a: device.APP if k == "UiWindow.getBundleName" else True,
        )
        a = home(["天气指南", "线路目录"])
        d._frame = (a, time.monotonic())
        return d, a

    def test_only_one_consumption_for_this_exact_observation(self):
        d, a = self.driver()
        self.assertTrue(d.navigation_window())
        self.assertTrue(d.take_owner(a))
        self.assertFalse(d.take_owner(a))

    def test_irrelevant_late_stale_or_failed_window_not_shareable(self):
        for scenario in ["late", "old", "same", "command", "fresh", "fail"]:
            d, a = self.driver()
            if scenario == "old":
                d._frame = (a, time.monotonic() - 0.1)
            if scenario == "fail":
                d.link.call = lambda *x: False
            self.assertEqual(d.navigation_window(), scenario != "fail")
            if scenario == "command":
                d.link.observation = object()
            if scenario == "fresh":
                d._frame = (a[:], time.monotonic())
            if scenario == "same":
                a = list(a)
            with (
                self.subTest(scenario=scenario),
                patch(
                    "device.time.monotonic",
                    return_value=time.monotonic() + (0.03 if scenario == "late" else 0),
                ),
            ):
                self.assertFalse(d.take_owner(a))

    def test_ownership_is_not_consumable_forever_if_clock_is_reversed(self):
        d, a = self.driver()
        self.assertTrue(d.navigation_window())
        with patch("device.time.monotonic", return_value=time.monotonic() - 3):
            self.assertFalse(d.take_owner(a))


class KeyboardSchedule(unittest.TestCase):
    def test_new_connection_does_not_wait_for_a_slow_first_keyboard_selector(self):
        d = live_driver()
        d.link.stats = {"captureLayout": [0.43]}
        self.assertTrue(sensing.prefer_layout(d.link, after_focus=True))
        self.assertFalse(sensing.prefer_layout(d.link, after_focus=False))
        d.link.stats = {"captureLayout": [0.43, 0.42]}
        d.page = Mock(return_value=home())
        self.assertEqual(d.next_composer(), d.page.return_value)
        d.page.assert_called_once()
        d.link.act.assert_not_called()
