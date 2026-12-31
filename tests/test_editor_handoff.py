"""Isolated observations may locate an empty editor. They never authorize a send."""

import time
import unittest
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock, patch

from test_conversation import control
from test_sensing import live_driver
from test_toolbar import clean

import device
import editor
import sensing


def view():
    a = clean()
    device.by(a, "id_text_input")["focused"] = "false"
    return a


class Handoff(unittest.TestCase):
    def setUp(self):
        self.d = live_driver()
        self.d.experience = None
        self.d.link = SimpleNamespace(observation=object())
        self.h = editor.Transfer()

    def capture(self, a=None, last=False):
        a = a if a is not None else view()
        self.d._frame = (a, time.monotonic())
        if not last:
            self.d.link.observation = object()
        self.h.observe(self.d, a)

    def test_two_matching_distinct_frames_release_no_transcript_or_token(self):
        for k in ("an unrelated name", "a different line"):
            a = view() + [control("stream_text_card.build.text", k)]
            self.capture(a)
        page = self.h.take(self.d)
        self.assertEqual([n["id"] for n in page], ["id_text_input", "KeyBoard_plus_circle"])
        self.assertNotIn("unrelated", str(page) + str(vars(self.h)))
        self.assertNotIn("different line", str(page) + str(vars(self.h)))
        self.assertEqual(self.d.chat(initial=page), page)
        self.assertFalse(self.d.fresh_page(page))
        self.d.navigation_window.assert_called_once()
        self.assertIsNone(self.h.take(self.d))

    def test_wrong_epoch_age_window_or_missing_observation_must_refetch(self):
        for fault in (
            "old",
            "future",
            "one",
            "same",
            "serial",
            "new",
            "none",
            "time",
            "off",
            "env",
            "interrupted",
            "provider",
        ):
            with self.subTest(fault=fault):
                self.setUp()
                self.capture()
                if fault != "one":
                    self.capture(last=fault == "same")
                if fault == "old":
                    self.h.at -= 0.120
                if fault == "future":
                    self.h.at += 2
                if fault == "serial":
                    self.d.link.observation = object()
                if fault == "new":
                    self.d.link = SimpleNamespace(observation=self.d.link.observation)
                if fault == "none":
                    self.d.link = None
                if fault == "time":
                    self.d.navigation_window.side_effect = lambda: time.sleep(0.134) or True
                if fault == "off":
                    self.d.fast_observe = False
                if fault == "provider":
                    self.d.experience = Mock()
                    self.d.experience.snapshot.return_value = {"enabled": False}
                if fault == "interrupted":
                    self.h.invalidate()
                with patch.dict(
                    "os.environ", {"XY_DISABLE_EDITOR_TRANSFER": "1" if fault == "env" else "0"}
                ):
                    self.assertIsNone(self.h.take(self.d))
                self.assertIsNone(self.h.take(self.d))

    def test_live_submission_projects_only_after_two_matching_replies(self):
        from test_agent import answer

        sent = view()
        device.by(sent, "id_text_input")["text"] = "Q"
        sent.extend([control("KeyBoard_arrow_up_circle"), control("send_hot_area")])
        replies = iter(["开头", "开头和结尾", "开头和结尾"])

        def read():
            page = view() + answer(text=next(replies))
            self.d._frame = (page, time.monotonic())
            self.d.link.observation = object()
            return page

        self.d.page = Mock(side_effect=read)
        self.d.tap = Mock()
        self.d.next_field = self.h
        with patch("device.time.sleep"):
            _, text, *_ = self.d.send(sent, "Q", "text")
        self.assertEqual(self.d.page.call_count, 3)
        self.d.tap.assert_called_once()
        self.assertEqual(text, "开头和结尾")
        self.assertNotIn(text, str(vars(self.h)))
        other = live_driver()
        other.link = self.d.link
        other.experience = None
        seed = self.h.take(other)
        self.assertIsNotNone(seed)
        self.assertEqual(other.chat(initial=seed), seed)
        other.navigation_window.assert_called_once()

    def test_lost_foreground_aborts_and_cannot_reuse(self):
        self.capture()
        self.capture()
        self.d.navigation_window.return_value = False
        with self.assertRaises(RuntimeError):
            self.h.take(self.d)
        self.assertIsNone(self.h.take(self.d))

    def test_unusable_or_moved_fields_are_not_cached(self):
        for fault in (
            "draft",
            "host",
            "hidden",
            "disabled",
            "overlay",
            "dialog",
            "send",
            "image",
            "lock",
            "partial",
            "loading",
            "ambiguous",
            "hiddenParent",
            "shift",
            "wrongApp",
            "focus",
            "foreign",
            "imposter",
            "bundle",
            "agent",
        ):
            with self.subTest(fault=fault):
                self.setUp()
                a = view()
                self.capture()
                field = device.by(a, "id_text_input")
                plus = device.by(a, "KeyBoard_plus_circle")
                if fault == "draft":
                    field["text"] = "do not share"
                if fault == "host":
                    field["hostWindowId"] = 10
                if fault == "hidden":
                    field["visible"] = "false"
                if fault == "disabled":
                    plus["enabled"] = False
                if fault == "shift":
                    field["b"][1] += 5
                if fault == "partial":
                    a.remove(plus)
                if fault == "ambiguous":
                    a.append(deepcopy(field))
                if fault == "wrongApp":
                    field["owner"] = "somewhere.else"
                if fault == "focus":
                    field["focused"] = "true"
                if fault == "dialog":
                    a.append(control("notice", kind="Dialog"))
                if fault == "hiddenParent":
                    field["_ancestors"] = (("ListItem", "chat_view.build.chat_item_4"),)
                if fault == "foreign":
                    a.append(control("id_text_input", owner="unknown"))
                if fault == "bundle":
                    field["bundleName"] = "other"
                if fault == "agent":
                    a.extend([control("agentName"), control("label", "某智能体")])
                if fault == "imposter":
                    field["type"] = "Image"
                for key, name in (
                    ("overlay", "SideBarView"),
                    ("lock", "ScreenLockRootComponent"),
                    ("send", "send_hot_area"),
                    ("image", "summary_cell_image"),
                    ("loading", "summary_cell_loading_progress"),
                ):
                    if key == fault:
                        a.append(control(name))
                self.capture(a)
                self.capture(deepcopy(a))
                if fault in ("shift", "focus"):
                    # Stable at a new location is valid. A transition on the *last* read is not.
                    self.capture()
                self.assertIsNone(self.h.take(self.d))
                self.d.navigation_window.assert_not_called()

    def test_draft_after_focus_never_reaches_paste(self):
        self.capture()
        self.capture()
        seed = self.h.take(self.d)
        page = view()
        device.by(page, "id_text_input").update(text="new draft", focused="true")
        self.d.link.stats = {"captureLayout": [0.43, 0.52]}
        self.d.link.act = Mock()
        self.d.tap = Mock()
        self.d.page = Mock(return_value=page)
        self.d.shell = Mock(return_value="successfully")
        with self.assertRaisesRegex(RuntimeError, "草稿"):
            self.d.fill(seed, "test only", None)
        self.d.link.act.assert_not_called()

    def test_consent_and_risk_boundaries(self):
        plan = dict(
            steps=[["open", "小艺"], ["type", "note"], ["submit", "text"], ["verify", "semantic", "test"]]
        )
        self.assertTrue(editor.accepts(dict(), plan))
        for key in ("navigation", "agent", "scope", "uses_image", "context_image"):
            self.assertFalse(editor.accepts({}, dict(plan, **{key: True})))
        for key in ("conversation", "auto_import", "visual_requested", "demonstration", "sample"):
            self.assertFalse(editor.accepts({key: True}, plan))
        for action in ("attach", "seek", "inspect", "tap", "visible", "back"):
            self.assertFalse(
                editor.accepts({}, dict(steps=[plan["steps"][0], [action, "x"], *plan["steps"][2:]]))
            )


class Scheduling(unittest.TestCase):
    def test_slow_first_focus_never_waits_for_an_unproven_query(self):
        for stats in (
            {"captureLayout": [0.74]},
            {"captureLayout": [0.72, 0.8], "Driver.findComponents": [0.75]},
        ):
            self.assertTrue(sensing.prefer_layout(SimpleNamespace(stats=stats), after_focus=True))
        self.assertFalse(
            sensing.prefer_layout(
                SimpleNamespace(stats={"captureLayout": [0.8, 0.7], "Driver.findComponents": [0.19, 0.18]}),
                after_focus=True,
            )
        )

    def test_paste_delay_adapts_only_to_observed_empty_echoes(self):
        link = SimpleNamespace(stats={"captureLayout": [0.37, 0.4]})
        old = sensing.settle(link, "paste")
        sensing.paste_result(link, False)
        self.assertAlmostEqual(old, sensing.settle(link, "paste"))
        sensing.paste_result(link, True)
        self.assertGreater(sensing.settle(link, "paste"), old)
        for _ in range(9):
            sensing.paste_result(link, True)
        self.assertLessEqual(sensing.settle(link, "paste"), 0.18)
        for _ in range(10):
            sensing.paste_result(link, False)
        self.assertAlmostEqual(sensing.settle(link, "paste"), old)


class PollingIntervals(unittest.TestCase):
    def test_slow_observations_space_reads_but_cannot_accelerate_cheap_connections(self):
        link = SimpleNamespace(stats={})
        self.assertEqual(sensing.cadence(link, 0.18), 0.18)
        for v in ([0.2], [0.3, 0.001], [float("inf"), 0.4]):
            link.stats["captureLayout"] = v
            self.assertEqual(sensing.cadence(link, 0.18), 0.18)
        link.stats["captureLayout"] = [0.22, 0.45]
        self.assertTrue(0.04 < sensing.cadence(link, 0.18) < 0.18)
        self.assertEqual(sensing.cadence(link, 0.005), 0.005)

    def test_slide_backoff_tracks_actions_not_content_or_goals(self):
        link = SimpleNamespace(stats={"captureLayout": [0.42, 0.43]})
        clean = SimpleNamespace(stats=link.stats)
        for k in ("tap", "back", "overlay"):
            start = sensing.settle(link, k)
            for _ in range(10):
                sensing.transition_result(link, k, True)
            self.assertLess(start, sensing.settle(link, k))
            self.assertLess(sensing.settle(link, k), 0.70)
            self.assertEqual(start, sensing.settle(clean, k))
            for o in ("tap", "back", "overlay"):
                if k != o:
                    self.assertEqual(sensing.settle(link, o), sensing.settle(clean, o))
            for _ in range(9):
                sensing.transition_result(link, k, False)
            self.assertEqual(sensing.settle(link, k), start)
