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

    @patch("link.time.sleep")
    def test_unreleased_resources_remain_visible(self, pause):
        phone = Mock()
        transport = link.Link(phone)
        transport.pushed = True
        phone.shell.side_effect = RuntimeError("offline")
        self.assertFalse(transport.close())
        self.assertTrue(transport.pushed)
        self.assertEqual(phone.shell.call_count, 4)
        self.assertEqual(pause.call_count, 3)
        phone.shell.side_effect = None
        phone.shell.return_value = ""
        phone.call.side_effect = RuntimeError("forwarding removal could not be verified")
        transport.port = "tcp:1234"
        self.assertFalse(transport.close())
        self.assertFalse(transport.pushed)

        self.assertEqual(transport.port, "tcp:1234")

    @patch("link.time.sleep")
    def test_missing_cleanup_ack_checks_the_exact_mapping_and_retries_only_teardown(self, pause):
        phone = Mock()
        transport = link.Link(phone)
        transport.port = "tcp:321"
        transport.pushed = True
        # Lost reply but still present, then already gone. Unrelated mappings remain.
        other = "another tcp:3210 " + link.UISOCK + " [Forward]"
        phone.call.side_effect = [
            RuntimeError("offline"),
            "ours tcp:321 " + link.UISOCK + " [Forward]",
            RuntimeError("missing ack"),
            other,
        ]
        phone.shell.side_effect = [RuntimeError("offline"), "", ""]
        self.assertTrue(transport.close())
        self.assertIsNone(transport.port)
        self.assertFalse(transport.pushed)
        self.assertTrue(transport.close())
        self.assertEqual(
            [c.args for c in phone.call.call_args_list],
            [("fport", "rm", "tcp:321", link.UISOCK), ("fport", "ls")] * 2,
        )
        self.assertEqual(pause.call_count, 1)

    @patch("link.time.sleep")
    def test_absence_must_be_observed_and_deadline_is_bounded(self, _):
        transport = link.Link(Mock())
        transport.port = "tcp:164"
        transport.phone.call.side_effect = ["OK", "unknown response"]
        with patch("link.time.monotonic", side_effect=[1.0, 7.0]):
            self.assertFalse(transport.close())
        self.assertEqual(transport.port, "tcp:164")
        transport.phone.call.side_effect = ["OK", "[Empty]"]
        self.assertTrue(transport.close())

    def test_clock_jump_invalidates_an_open_transport(self):
        transport = link.Link(Mock())
        transport.sock = Mock()
        transport.ref = "Driver#fixture"
        transport.clock_offset -= 5
        with self.assertRaisesRegex(RuntimeError, "时钟"):
            transport.request("Gestures", dict(api="touchDown"))
        transport.clock_offset = time.time() - time.monotonic()
        with self.assertRaises(RuntimeError):
            transport.act("inputText", "nothing")
        transport.sock.sendall.assert_not_called()

    def test_cleanup_failed_at_open_cannot_silently_fall_back_to_shell(self):
        d = live_driver()
        d.id = "fixture"
        with patch("device.Link") as constructor:
            conn = constructor.return_value
            conn.open.side_effect = OSError("socket broken")
            conn.close.side_effect = [False, True]
            with self.assertRaisesRegex(RuntimeError, "释放未确认"):
                d.connect()
            self.assertIs(d.link, conn)
            self.assertTrue(d.close())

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

    def test_process_and_host_clocks_remain_distinct(self):
        import sensing

        x = {"seconds": 8.4}
        sensing.record_elapsed(x, 8.4, 61.2)
        self.assertEqual(x, dict(seconds=8.4, wall_seconds=61.2, clock_gap=52.8))
        sensing.record_elapsed(x, 8.4, 8.401)
        self.assertEqual(x, dict(seconds=8.4, wall_seconds=8.401))
        sensing.record_elapsed(x, 8.4, -3.2)
        self.assertEqual(x, dict(seconds=8.4, clock_gap=-11.6))
        b = self.batch()
        self.assertLess(abs(b["wall_seconds"] - b["seconds"]), 1)
        self.assertNotIn("clock_gap", b)
        for item in b["items"]:
            j = json.loads((engine.REPORTS / item["id"] / "run.json").read_text())
            self.assertLess(abs(j["wall_seconds"] - j["timing"]["总计"]), 1)
            self.assertNotIn("clock_gap", j)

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
