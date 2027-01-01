"""The accelerated focus observer cannot provide a destination or a submit button."""

import os
import time
import unittest
from unittest.mock import Mock, patch

from test_conversation import control
from test_editor_handoff import view
from test_sensing import live_driver

import device
import fieldcheck


def live(**kwargs):
    return {
        **dict(
            id="id_text_input",
            hostWindowId=17,
            text="",
            type="TextArea",
            focused=True,
            visible=True,
            enabled=True,
            bundleName=device.APP,
            bounds=dict(left=10, right=474, top=331, bottom=377),
        ),
        **kwargs,
    }


def echo(text):
    pt = view()
    device.by(pt, "id_text_input").update(text=text, focused="true")
    pt.extend(
        control(key, hostWindowId=17, kind="Button")
        for key in ("send_hot_area", "KeyBoard_arrow_up_circle")
    )
    return pt


class Focus(unittest.TestCase):
    def setUp(self):
        self.d = live_driver()
        self.d.experience = None
        self.d.allow_field_probe = True
        self.d.link.field_probe = None
        self.d.link.select.return_value = ["Component#51"]
        self.d.link.component.side_effect = None
        self.d.link.component.return_value = live()
        self.d.link.stats = {"captureLayout": [0.45, 0.45]}
        self.d.page = Mock()
        self.d.tap = Mock()
        fieldcheck.initialize(self.d)
        self.d.navigation_window.reset_mock()
        self.page = view()
        self.d._frame = (self.page, time.monotonic())

    def test_new_reference_only_reads_and_verifies_a_focused_field(self):
        fieldcheck.initialize(self.d)
        self.d.link.select.assert_called_once()
        value = self.d.acquire_composer(self.page, False)
        self.d.tap.assert_called_once_with(device.by(self.page, "id_text_input"))
        self.d.link.component.assert_called_once_with("Component#51", "getAllProperties")
        self.d.navigation_window.assert_called_once()
        self.assertEqual(value[0]["text"], "")
        self.assertEqual(value[0]["b"], [10, 331, 474, 377])
        self.assertEqual(self.d.bound_host, "17")
        self.assertEqual(self.d.probe_matches, 1)
        self.d.page.assert_not_called()

    def test_incomplete_or_lost_reference_uses_a_new_tree_without_another_touch(self):
        for obj in [
            None,
            {},
            live(id="another"),
            live(focused=False),
            live(hostWindowId=None),
            live(type="other"),
            live(bounds={}),
            live(enabled=None),
            RuntimeError(),
        ]:
            with self.subTest(obj=obj):
                self.setUp()
                self.d.link.component.side_effect = [obj, obj]
                fresh = view()
                device.by(fresh, "id_text_input")["focused"] = "true"
                self.d.page.return_value = fresh
                self.assertIs(self.d.acquire_composer(self.page, False), fresh)
                self.d.tap.assert_called_once()
                self.d.page.assert_called_once()
                self.assertEqual(self.d.full_focus, 1)

    def test_observed_draft_or_host_and_owner_conflict_stop_before_paste(self):
        for obj in [
            live(hostWindowId=100),
            live(bundleName="foreign"),
            live(text="draft"),
            live(value="draft"),
            live(enabled=False),
            live(visible=False),
        ]:
            with self.subTest(obj=obj):
                self.setUp()
                self.d.link.component.return_value = obj
                self.d.shell = Mock(return_value="successfully")
                with self.assertRaises(RuntimeError):
                    self.d.fill(self.page, "query")
                self.d.link.act.assert_not_called()
                self.d.page.assert_not_called()

    def test_blockers_old_frames_wrong_environment_and_nonchat_require_full_inspection(self):
        for faulty in ("old", "duplicate", "dialog", "sheet", "foreign", "unknown", "inactive", "off"):
            with self.subTest(faulty=faulty):
                self.setUp()
                before = device.by(self.page, "id_text_input")
                if faulty == "old":
                    self.d._frame = (self.page, time.monotonic() - 0.2)
                if faulty == "duplicate":
                    self.page.append(before)
                if faulty == "dialog":
                    self.page.append(control("d", kind="Dialog"))
                if faulty == "sheet":
                    self.page.append(control("SideBarView"))
                if faulty == "foreign":
                    before["owner"] = "other"
                if faulty == "unknown":
                    before.pop("hostWindowId")
                if faulty == "inactive":
                    self.d.allow_field_probe = False
                with patch.dict(os.environ, XY_DISABLE_FIELD_PROBE="1" if faulty == "off" else "0"):
                    self.assertIsNone(fieldcheck.candidate(self.d, self.page, before, False))

    def test_must_read_full_echo_from_same_window_even_with_verified_focus(self):
        self.d.page.return_value = echo("phrase")
        self.d.shell = Mock(return_value="successfully")
        with patch("device.time.sleep"):
            read = self.d.fill(self.page, "phrase")
        self.d.page.assert_called_once()
        self.d.link.act.assert_called_once_with("triggerCombineKeys", 2072, 2038)
        self.assertIs(read, self.d.page.return_value)
        for fault in (
            "text",
            "host",
            "missing",
            "duplicate",
            "dialog",
            "button",
            "owner",
            "sidebar",
            "content",
        ):
            with self.subTest(fault=fault):
                a = echo("phrase")
                focus = device.by(a, "id_text_input")
                if fault == "text":
                    focus["text"] = "phrase2"
                if fault == "host":
                    a[-1]["hostWindowId"] = 18
                if fault == "missing":
                    a.pop()
                if fault == "duplicate":
                    a.append(a[-1])
                if fault == "dialog":
                    a.append(control("d", kind="Dialog"))
                if fault == "button":
                    a[-1]["enabled"] = "false"
                if fault == "owner":
                    a[-1]["owner"] = "other"
                if fault == "sidebar":
                    a.append(control("SideBarView"))
                if fault == "content":
                    a[-1]["_ancestors"] = (("Scroll", "chat_page.chat_view"),)
                with self.assertRaises(RuntimeError):
                    fieldcheck.check_echo(a, "17", "phrase")

    def test_loss_of_focus_after_live_query_raises_before_pasting(self):
        self.d.navigation_window.return_value = False
        with self.assertRaises(RuntimeError):
            self.d.acquire_composer(self.page, False)
        self.d.link.act.assert_not_called()
        self.d.page.assert_not_called()

    def test_late_ime_gets_one_new_read_and_no_extra_input(self):
        self.d.link.component.side_effect = [live(focused=False), live()]
        result = self.d.acquire_composer(self.page, False)
        self.assertEqual(result[0]["focused"], "true")
        self.d.tap.assert_called_once()
        self.assertEqual(self.d.probe_rechecks, 1)
        self.assertEqual(self.d.probe_unfocused, 1)
        self.d.page.assert_not_called()
        self.assertEqual(self.d.probe_matches, 1)

    def test_slow_guard_requires_another_live_field_and_guard(self):
        now = [0.0]

        def active():
            now[0] += 0.178 if now[0] == 0 else 0.010
            return True

        self.d.navigation_window.side_effect = active
        self.d._frame = (self.page, 0)
        with patch("fieldcheck.time.monotonic", side_effect=lambda: now[0]):
            self.d.acquire_composer(self.page, False)
        self.assertEqual(self.d.probe_late, 1)
        self.assertEqual(self.d.probe_matches, 1)
        self.assertEqual(self.d.link.component.call_count, 2)
        self.assertEqual(self.d.navigation_window.call_count, 2)
        self.d.tap.assert_called_once()

    def test_conflict_during_recheck_is_terminal(self):
        self.d.link.component.side_effect = [live(focused=False), live(text="in progress")]
        with self.assertRaisesRegex(RuntimeError, "未粘贴"):
            self.d.acquire_composer(self.page, False)
        self.d.tap.assert_called_once()
        self.d.link.act.assert_not_called()
        self.d.page.assert_not_called()

    def test_clipboard_overlap_does_not_skip_focus_verification(self):
        from concurrent.futures import Future

        pending = Future()
        with patch("fieldcheck.wait") as waiting:
            self.d.acquire_composer(self.page, False, clipboard=pending)
        self.assertLessEqual(waiting.call_args.kwargs["timeout"], 0.26)
        self.d.link.component.assert_called_once()
        self.d.navigation_window.assert_called_once()
        self.d.link.act.assert_not_called()
