"""Count real I/O, never alter an assertion to meet a time target."""

import time
import unittest
from unittest.mock import Mock, patch

from test_agent import node
from test_discovery import Lab, fresh, home, run

import device
import sensing


def composer(focused="true"):
    return [
        node("id_text_input", "", ty="TextInput", bundleName=device.APP, focused=focused),
        node("KeyBoard_plus_circle", ty="Image", bundleName=device.APP),
    ]


def live_driver():
    with patch("device.target", return_value="test"):
        d = device.Driver(lambda *a: None, lambda: None)
    d.link = Mock()
    d.navigation_window = Mock(return_value=True)
    d.link.act.return_value = ["field", "plus"]

    def properties(r, method):
        assert method == "getAllProperties"
        n = composer()[int(r == "plus")]
        return {**n, "hostWindowId": 37, "bounds": dict(left=25, top=534, right=282, bottom=620)}

    d.link.component.side_effect = properties
    return d


class Sensing(unittest.TestCase):
    def test_keyboard_animation_chooses_a_full_observation_with_real_timing_history(self):
        d = live_driver()
        d.link.stats = {"captureLayout": [0.36, 0.34, 0.37, 0.31], "Driver.findComponents": [0.18]}
        d.page = Mock(return_value=composer())
        d.tap = Mock()
        d.acquire_composer(composer("false"), False)
        d.page.assert_called_once()
        d.navigation_window.assert_called_once()
        self.assertFalse(d.link.act.called)
        self.assertEqual(d.full_focus, 1)
        self.assertFalse(sensing.prefer_layout(d.link, after_focus=False))
        self.assertTrue(sensing.prefer_layout(d.link, after_focus=True))
        d.link.stats = {"captureLayout": [0.9, 0.87, 0.89], "Driver.findComponents": [0.19, 0.17]}
        self.assertFalse(sensing.prefer_layout(d.link, after_focus=True))
        d.link.stats = {"captureLayout": [0.33, 0.31, 0.34], "Driver.findComponents": [0.72, 0.61, 0.56]}
        self.assertTrue(sensing.prefer_layout(d.link, after_focus=False))
        d.link.stats = {"captureLayout": ["nan", 0.4], "Driver.findComponents": [None]}
        self.assertFalse(sensing.prefer_layout(d.link, after_focus=True))

    def test_full_focus_fallback_honours_host_window_and_overlay_blockers(self):
        for fault in (
            "host",
            "layer",
            "draft",
            "attachments",
            "duplicate",
            "owner",
            "changed",
            "send",
            "locked",
        ):
            with self.subTest(fault):
                d = live_driver()
                d.link.stats = {"captureLayout": [0.32, 0.37], "Driver.findComponents": [0.18]}
                d.tap = Mock()
                before = composer("false")
                before[0]["hostWindowId"] = 19
                current = composer()
                current[0]["hostWindowId"] = 19
                if fault == "host":
                    current[0]["hostWindowId"] = 20
                if fault == "layer":
                    current.append(node("SideBarView"))
                if fault == "locked":
                    current.append(node("ScreenLockRootComponent"))
                if fault == "draft":
                    current[0]["text"] = "unexpected"
                if fault == "send":
                    current.append(node("send_hot_area"))
                if fault == "attachments":
                    current.append(node("summary_cell_loading_progress"))
                if fault == "duplicate":
                    current.append(current[0].copy())
                if fault == "owner":
                    current[0]["owner"] = "wrong"
                if fault == "changed":
                    d.navigation_window.return_value = False
                d.page = Mock(return_value=current)
                with self.assertRaises(RuntimeError):
                    d.acquire_composer(before, False)
                d.link.act.assert_not_called()

    def test_reuse_only_a_just_captured_confirmed_full_editor(self):
        for fault in ("none", "aged", "copied", "background", "image"):
            with self.subTest(fault):
                d = live_driver()
                p = composer()
                p[0]["hostWindowId"] = 37
                d._frame = (p, time.monotonic() - (0.2 if fault == "aged" else 0))
                if fault == "image":
                    p.append(node("summary_cell_image"))
                d.page = Mock(return_value=p)
                d.link.act.return_value = ["field"]
                if fault == "background":
                    d.navigation_window.return_value = False
                    with self.assertRaises(RuntimeError):
                        d.acquire_composer(p, False)
                    continue
                d.acquire_composer(list(p) if fault == "copied" else p, fault == "image")
                if fault == "none":
                    d.link.act.assert_not_called()
                    d.page.assert_not_called()
                    self.assertIsNone(d._frame)
                    d.navigation_window.assert_called_once()
                elif fault == "image":
                    d.page.assert_called_once()
                else:
                    self.assertTrue(d.link.act.called)

    def test_next_turn_requeries_after_judgement_and_falls_back_on_extra_controls(self):
        d = live_driver()
        d.page = Mock(return_value="fresh layout")
        self.assertEqual(len(d.next_composer()), 2)
        d.page.assert_not_called()
        d.link.act.return_value = ["field", "plus", "send"]
        self.assertEqual(d.next_composer(), "fresh layout")
        self.assertEqual(d.fast_fields, 1)
        d.link.act.return_value = ["field", "plus"]
        d.navigation_window.return_value = False
        with self.assertRaises(RuntimeError):
            d.next_composer()

    def test_portable_sensing_output_is_escaped_and_old_records_work(self):
        import csv
        import io

        import reporting
        from batches import summary

        row = dict(name="demo", status="pass", sensing={"queries": 4, "layout_ms": 489, "screens": 1})
        line = reporting.sensor_line(summary([row])["sensing"])
        self.assertIn("局部查询 4 次", line)
        self.assertIn("0.49 s", line)
        self.assertEqual(reporting.sensor_html({}), "")
        proof = reporting.sensor_html(dict(turns=[dict(screen_proof={"reason": "a<script>"})]))
        self.assertNotIn("<script>", proof)
        self.assertIn("&lt;script&gt;", proof)
        data = list(
            csv.DictReader(io.StringIO(reporting.batch_csv([row, dict(name="old", status="pass")])))
        )
        self.assertEqual(data[0]["局部查询次数"], "4")
        self.assertEqual(data[1]["局部查询次数"], "")

    def test_preview_file_is_removed_after_transfer_in_shared_session(self):
        from PIL import Image

        d = live_driver()
        d.link.remote = "/data/local/tmp/xybench_session.so"
        d.shell = Mock(side_effect=["", "cleaned"])
        d.call = lambda *args: Image.new("RGB", (45, 53)).save(args[-1])
        self.assertEqual(d.thumb_screen().size, (45, 53))
        self.assertFalse(d.link.used_preview)
        self.assertIn("xybench_session.so.jpeg", d.shell.call_args.args[0])

    def test_filter_query_can_confirm_focus_without_a_whole_tree(self):
        d = live_driver()
        d.link.act.return_value = ["field"]
        d.page = Mock(side_effect=AssertionError("unneeded layout"))
        d.tap = Mock()
        p = d.acquire_composer(composer("false"), False)
        self.assertEqual(device.by(p, "id_text_input")["focused"], "true")
        self.assertEqual(d.tap.call_count, 1)
        d.navigation_window.assert_called()
        self.assertEqual(d.fast_fields, 1)

    def test_ambiguous_query_and_attachment_require_full_checks(self):
        d = live_driver()
        d.page = Mock(return_value=composer())
        d.link.act.return_value = ["field", "plus", "draft"]
        d.tap = Mock()
        d.acquire_composer(composer("false"), False)
        self.assertEqual(d.page.call_count, 1)
        attached = composer() + [node("summary_cell_image")]
        d.page.return_value = attached
        d.acquire_composer(attached, True)
        self.assertEqual(d.page.call_count, 2)
        self.assertEqual(d.fast_fields, 0)

    def test_never_paste_after_a_focused_window_change(self):
        d = live_driver()
        d.page = Mock(return_value=composer())
        d.tap = Mock()
        d.link.act.return_value = ["field"]
        d.navigation_window.return_value = False
        with self.assertRaises(RuntimeError):
            d.acquire_composer(composer("false"), False)
        self.assertNotIn("triggerCombineKeys", [c.args[0] for c in d.link.act.call_args_list])

    def test_one_field_selector_retains_blockers_and_rejects_window_replacement(self):
        d = live_driver()
        d.link.act.return_value = ["field"]
        d.tap = Mock()
        fields = composer("false")
        fields[0]["hostWindowId"] = "238"
        with self.assertRaises(RuntimeError):
            d.acquire_composer(fields, False)
        self.assertEqual(d.link.component.call_count, 1)
        selector = d.link.call.call_args_list[0].args[2][0]
        self.assertNotIn("KeyBoard_plus_circle", selector)
        for key in (
            "SideBarView",
            "send_hot_area",
            "id_text_input",
            "summary_cell_image",
            "summary_cell_loading_progress",
        ):
            self.assertIn(key, selector)
        d.link.act.return_value = ["field", "unexpected"]
        self.assertIsNone(d.composer_probe())

    def test_malformed_or_mixed_component_metadata_never_counts_as_empty(self):
        for fault in [
            {"bounds": {}},
            {"hostWindowId": 12},
            {"enabled": False},
            {"bundleName": "foreign.app"},
            {"visible": "false"},
        ]:
            d = live_driver()
            raw = d.link.component.side_effect
            d.link.component.side_effect = lambda r, method: {
                **raw(r, method),
                **(fault if r == "field" else {}),
            }
            d.warmup()
            self.assertIsNone(d.empty_composer(), fault)

    def test_windowed_io_only_reports_this_job(self):
        d = live_driver()
        d.link.stats = {
            "captureLayout": [1.002],
            "Driver.findComponents": [0.18],
            "UiWindow.isFocused": [0.012],
        }
        meter = sensing.Meter(d)
        d.link.stats["captureLayout"].extend([0.13, 0.21])
        d.link.stats["UiWindow.isFocused"].append(0.007)
        d.link.stats["Driver.findWindow"] = [0.021]
        d.link.stats["Driver.findComponents"].append(0.1)
        d.fast_fields = 1
        m = meter.summary({"navigation": [{"shared_reads": 1, "screens": [{"ms": 120}]}], "turns": []})
        self.assertEqual(
            (m["layouts"], m["layout_ms"], m["window_ms"], m["queries"], m["query_ms"]),
            (2, 340, 28, 1, 100),
        )
        self.assertEqual(
            (m["shared_reads"], m["fast_fields"], m["screens"], m["screen_ms"]), (1, 1, 1, 120)
        )
        self.assertNotIn("test", str(m))

    def test_message_or_hint_cannot_prove_a_visible_control(self):
        for src in ("stream_text_card.build.text", "human_text_card.build.text-x", "chat_message"):
            page = [
                node(src, "专用面板"),
                node("", "专用面板", _ancestors=(("List", "chat_page.chat_view"),)),
            ]
            self.assertFalse(device.controls(page, "专用面板"))

    def test_only_a_new_verified_frame_shortcuts_a_direct_next_step(self):
        class Recent(Lab):
            def page(self):
                self.current = super().page()
                return self.current

            def fresh_page(self, p):
                return p is self.current

        d = Recent(
            {"home": home(["天气指南"]), "result": fresh(["降水分布"])}, {("home", "天气指南"): "result"}
        )
        _, v, r = run(d, Mock(side_effect=AssertionError), ["seek", "降水分布"])
        self.assertEqual(v["status"], "pass")
        self.assertLessEqual(r["reads"], 4)
        self.assertEqual(len(r["samples"]), 2)
        self.assertTrue(r["restored"])
        self.assertEqual(d.actions, ["天气指南", "返回"])

    def test_a_saved_frame_expires_on_accessibility_action(self):
        d = live_driver()
        d.link.tree.return_value = {
            "attributes": {"bounds": "[0,0][200,400]", "id": "dummy", "type": "Row"}
        }
        p = d.page()
        self.assertTrue(d.fresh_page(p))
        self.assertFalse(d.fresh_page(p.copy()))
        d.ui("keyEvent", "Back")
        self.assertFalse(d.fresh_page(p))
        q = d.page()
        with patch("device.time.monotonic", return_value=time.monotonic() + 0.17):
            self.assertFalse(d.fresh_page(q))
