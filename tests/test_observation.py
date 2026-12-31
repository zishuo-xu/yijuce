"""Delayed accessibility windows are not a reason to send twice."""

import unittest
from unittest.mock import patch

from PIL import Image
from test_agent import answer, node

import device


def current():
    return [
        node(bundleName=device.APP),
        node("id_text_input", "Q"),
        node("KeyBoard_arrow_up_circle"),
        node("send_hot_area"),
    ]


class Observing(device.Driver):
    def __init__(self, observations):
        self.observations = iter(observations)
        self.log = lambda _: None
        self.check = lambda: None
        self.reads = 0
        self.taps = []

    def page(self):
        self.reads += 1
        return next(self.observations, [])

    def tap(self, button):
        self.taps.append(button["id"])

    def screen(self):
        return Image.new("RGB", (500, 500), "green")


class ObserveTests(unittest.TestCase):
    def test_temporary_missing_window_never_repeats_send(self):
        text = current() + answer()
        d = Observing([[], [node(bundleName="system.overlay")], text, text])
        with patch("device.time.sleep"):
            try:
                _, result, _, _ = d.send(current(), "Q", "text")
            except RuntimeError:
                self.fail("temporary overlay should only retry observing")
        self.assertEqual(result, "The answer is 42")
        self.assertEqual(d.taps, ["send_hot_area"])

    def test_temporary_overlay_during_frame_does_not_leak_another_app(self):
        page = current() + [
            node("human_text_card.build.text-uuid", "Q"),
            {**node("ImageKnifePro_151", ty="Image"), "b": [0, 0, 240, 240]},
            node("", "实际消耗2积分"),
        ]
        d = Observing([page, [node(bundleName="another.app")], [], page, page])
        with patch("device.time.sleep"):
            try:
                _, result, _, cost = d.send(current(), "Q", "image")
            except RuntimeError:
                self.fail("should wait for same-window verified capture")
        self.assertEqual(result.size, (240, 240))
        self.assertEqual(cost, "实际消耗2积分")
        self.assertEqual(d.taps, ["send_hot_area"])

    def test_leave_window_gives_up_without_redirecting_or_second_tap(self):
        d = Observing([[node(bundleName="other.app")]] * 40)
        with (
            patch("device.time.sleep"),
            patch("device.time.monotonic", side_effect=range(120)),
            self.assertRaises(RuntimeError),
        ):
            d.send(current(), "Q", "text")
        self.assertLess(d.reads, 12)
        self.assertEqual(d.taps, ["send_hot_area"])

    def test_wait_out_partial_image_animation(self):
        def ready(width):
            return current() + [
                node("human_text_card.build.text-uuid", "Q"),
                {**node("ImageKnifePro_151", ty="Image"), "b": [0, 0, width, 480]},
                node("", "实际消耗2积分"),
            ]

        d = Observing([ready(202), ready(202), ready(480), ready(480), ready(480)])
        d.expected_aspect = 1.0
        with patch("device.time.sleep"):
            _, im, _, _ = d.send(current(), "Q", "image")
        self.assertEqual(im.size, (480, 480))
        self.assertEqual(d.taps, ["send_hot_area"])

    def test_incomplete_at_viewport_does_not_pass_as_result(self):
        d = Observing([])
        self.assertTrue(hasattr(d, "frame_clipped"))
        page = current() + [{**node("chat_page.chat_view"), "b": [0, 0, 500, 420]}]
        self.assertTrue(d.frame_clipped(page, [10, 180, 370, 420]))
        self.assertFalse(d.frame_clipped(page, [10, 30, 370, 394]))


class FocusTests(unittest.TestCase):
    def field(self, text="", focused="false"):
        return [node("id_text_input", text, focused=focused, bundleName=device.APP)]

    def test_reacquire_only_fresh_empty_composer_after_a_missed_focus(self):
        clean = self.field()
        d = Observing([clean, clean, self.field(focused="true")])
        d.focused_app = lambda: "小艺"
        with (
            patch("device.time.monotonic", side_effect=[0, 0.4, 0.92, 1.1, 1.5]),
            patch("device.time.sleep"),
        ):
            page = d.acquire_composer(clean, False)
        self.assertEqual(page[0]["focused"], "true")
        self.assertEqual(d.taps, ["id_text_input", "id_text_input"])

    def test_never_refocus_an_occupied_unknown_or_ambiguous_composer(self):
        clean = self.field()
        for current, name in [
            (self.field("user draft"), "小艺"),
            (clean, "其他应用"),
            (clean + clean, "小艺"),
            (clean + [node("summary_cell_image")], "小艺"),
            (clean + [node("send_hot_area")], "小艺"),
        ]:
            d = Observing([current] * 10)
            d.focused_app = lambda: name
            with (
                patch("device.time.monotonic", side_effect=range(15)),
                patch("device.time.sleep"),
                self.assertRaises(RuntimeError),
            ):
                d.acquire_composer(clean, False)
            self.assertLessEqual(len(d.taps), 1)
