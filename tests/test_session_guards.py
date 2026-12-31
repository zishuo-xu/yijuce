"""Safety at handoff, transport teardown and interrupted timing boundaries."""

import json
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import test_batch_connection
import test_toolbar
from test_editor_handoff import view
from test_sensing import live_driver

import device
import editor
import engine
import link


class SessionSafety(unittest.TestCase):
    def test_recheck_exact_process_ownership_on_teardown_timeout(self):
        client = Mock()
        transport = link.Link(client)
        transport.pushed = True
        cmd = f"shell 615 1 0 0 ? 00:00:00 uitest start-daemon singleness --extension-name {transport.name}"
        foreign = cmd.replace("615", "888").replace("uitest ", "example ")
        other = cmd.replace("615", "777") + ".other"
        client.shell.side_effect = ["\n".join([foreign, other, cmd]), RuntimeError("timeout"), "", ""]
        self.assertTrue(transport.close())
        self.assertFalse(transport.pushed)
        self.assertEqual(len([c for c in client.shell.call_args_list if c.args[0] == "kill"]), 1)
        self.assertEqual(client.shell.call_args_list[1].args, ("kill", "-9", "615"))
        self.assertNotIn("*", client.shell.call_args_list[-1].args[0])
        self.assertTrue(transport.close())
        self.assertEqual(client.shell.call_count, 4)

    def test_unreleased_resources_remain_visible(self):
        phone = Mock()
        transport = link.Link(phone)
        transport.pushed = True
        phone.shell.side_effect = RuntimeError("offline")
        self.assertFalse(transport.close())
        self.assertTrue(transport.pushed)
        self.assertEqual(phone.shell.call_count, 2)
        phone.shell.side_effect = None
        phone.shell.return_value = ""
        phone.call.side_effect = RuntimeError("forwarding removal could not be verified")
        transport.port = "tcp:1234"
        self.assertFalse(transport.close())
        self.assertFalse(transport.pushed)

    def test_post_capture_refresh_requires_bound_one_use_foreground_receipt(self):
        for fault in ("ok", "expired", "different_frame", "other_observation", "ordinary", "draft"):
            d = live_driver()
            d.link = SimpleNamespace(observation=object())
            d.experience = None
            t = editor.Transfer()
            with patch("time.monotonic", return_value=1.0):
                a = view()
                d._frame = (a, 0.99)
                t.observe(d, a)
                a = view()
                if fault == "draft":
                    device.by(a, "id_text_input")["text"] = "do not use"
                d._frame = (a, 0.925)
                d.link.observation = object()
                d._owner = (
                    d._frame if fault != "different_frame" else (view(), 0.925),
                    d.link.observation if fault != "other_observation" else object(),
                    0.96 if fault == "expired" else 0.999,
                )
                t.observe(d, a, guarded=fault != "ordinary")
            with self.subTest(fault=fault), patch("time.monotonic", return_value=1.05):
                self.assertEqual(bool(t.take(d)), fault == "ok")
                self.assertIsNone(t.take(d))


class ToolbarSafety(unittest.TestCase):
    setUp = test_toolbar.Transfer.setUp
    capture = test_toolbar.Transfer.capture

    def test_input_bar_requires_consistent_empty_unfocused_composer(self):
        self.d.experience = None
        for issue in ("ok", "changed", "focus", "agent", "untrusted"):
            p = view()
            a = view()
            if issue == "changed":
                device.by(a, "id_text_input")["b"][0] += 1
            if issue == "focus":
                device.by(a, "id_text_input")["focused"] = "true"
            if issue == "agent":
                a.append(test_toolbar.control("agentName"))
            if issue == "untrusted":
                device.by(a, "id_text_input")["bundleName"] = "unknown"
            ticket = self.capture(p, a)
            opening = ticket.take(self.d, self.hint, self.step)
            with self.subTest(issue=issue):
                self.assertEqual(bool(opening and opening.empty_input), issue == "ok")
                self.assertIsNone(ticket.composer)


class TimingBoundaries(unittest.TestCase):
    setUp = test_batch_connection.Reuse.setUp
    batch = test_batch_connection.Reuse.batch

    def test_failed_input_still_charges_the_time_spent(self):
        def stop(*args):
            time.sleep(0.065)
            raise TimeoutError("test transport timeout")

        with patch.object(self.r.driver_factory, "fill", side_effect=stop):
            b = self.batch()
        self.assertEqual(b["status"], "error")
        j = json.loads((engine.REPORTS / b["items"][0]["id"] / "run.json").read_text())
        self.assertEqual(j["trace"][-1]["action"], "type")
        self.assertTrue(j["trace"][-1]["interrupted"])
        self.assertGreaterEqual(j["trace"][-1]["seconds"], 0.06)
        self.assertGreaterEqual(j["timing"]["操作"], 0.06)
        self.assertEqual(j["turns"], [])
