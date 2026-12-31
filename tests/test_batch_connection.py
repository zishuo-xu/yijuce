"""Reuse transport only. A fresh driver rechecks the live phone for each case."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from test_agent import Stub
from test_batches import make_plan, spec

import engine


class Transport:
    def __init__(self, d):
        self.phone = d
        self.closed = 0

    def close(self):
        self.closed += 1
        return True


class Reuse(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for attr in ("SAMPLES", "REPORTS"):
            ctx = patch.object(engine, attr, Path(tmp.name) / attr)
            ctx.start()
            self.addCleanup(ctx.stop)
        self.channels = []
        self.entered = []
        self.checked = []
        self.ids = iter(["device"] * 5)
        self.on_enter = lambda _: None
        env = patch.dict(os.environ, {"XY_DISABLE_REUSE": "0"})
        env.start()
        self.addCleanup(env.stop)
        tc = self

        class D(Stub):
            share_connection = True

            def __init__(self, *a):
                super().__init__(*a)
                self.id = next(tc.ids)
                self.link = None

            def warmup(self):
                tc.checked.append(self.link.phone is self)

            def connect(self):
                self.link = Transport(self)
                tc.channels.append(self.link)

            def close(self):
                if self.link:
                    return self.link.close()
                return True

            def chat(self, quick=True):
                tc.entered.append(self)
                tc.on_enter(self)
                return self.page()

        self.r = engine.Runner(driver_factory=D, planner_fn=make_plan)
        self.addCleanup(self.r.shutdown)

    def batch(self):
        uid = self.r.batches.start(spec("检查 42", "再查 42", "最后 42"))
        self.r.batches.worker.join(3)
        self.assertIsNone(self.r.batches.active)
        return self.r.batches.get(uid)

    def test_reuse_only_transport_and_release_at_end(self):
        b = self.batch()
        self.assertEqual(b["status"], "pass", b)
        self.assertEqual([c.closed for c in self.channels], [1])
        self.assertEqual(self.checked, [True] * 3)
        self.assertEqual(len(set(self.entered)), 3)
        self.assertEqual(b["summary"]["reused_connections"], 2)
        runs = [json.loads((engine.REPORTS / i["id"] / "run.json").read_text()) for i in b["items"]]
        self.assertEqual([j["connection"]["reused"] for j in runs], [False, True, True])
        self.assertEqual([j["released"] for j in runs], [None, None, True])
        self.assertEqual([len(j["turns"]) for j in runs], [1] * 3)

    def test_changed_phone_is_never_used(self):
        self.ids = iter(["first", "other", "other"])
        b = self.batch()
        self.assertEqual([i["status"] for i in b["items"]], ["pass", "error", "skipped"])
        self.assertEqual(len(self.entered), 1)
        self.assertEqual([c.closed for c in self.channels], [1])
        self.assertIn("设备", b["reason"])

    def test_stop_on_reused_link_closes_exactly_once(self):
        def on_enter(d):
            if len(self.entered) == 2:
                self.r.batches.cancel(self.r.batches.active)
                d.check()

        self.on_enter = on_enter
        b = self.batch()
        self.assertEqual([i["status"] for i in b["items"]], ["pass", "stopped", "skipped"])
        self.assertEqual([c.closed for c in self.channels], [1])

    def test_can_explicitly_disable(self):
        with patch.dict(os.environ, {"XY_DISABLE_REUSE": "1"}):
            b = self.batch()
        self.assertEqual([c.closed for c in self.channels], [1] * 3)
        self.assertEqual(b["summary"]["reused_connections"], 0)

    def test_exception_during_setup_cleans_reserved_resource(self):
        def stop(driver):
            if len(self.checked):
                raise RuntimeError("设备中断")
            self.checked.append(True)

        with patch.object(self.r.driver_factory, "warmup", stop):
            b = self.batch()
        self.assertEqual(b["status"], "error")
        self.assertEqual(len(self.entered), 1)
        self.assertEqual([c.closed for c in self.channels], [1])


class BatchLimits(unittest.TestCase):
    def test_bounded_reuse_can_outlast_ten_while_device_and_time_are_checked(self):
        from types import SimpleNamespace

        from link import BatchConnection

        s = BatchConnection()
        s.enabled = True

        def driver():
            d = SimpleNamespace(id="usb", share_connection=True, link=None)
            d.connect = lambda: setattr(d, "link", Transport(d))
            return d

        with patch("link.time.monotonic", return_value=101):
            for index in range(16):
                d = driver()
                self.assertEqual(s.connect(d), index != 0)
                self.assertIs(d.link.phone, d)
                self.assertEqual(s.retain(d), index < 15)
            self.assertIsNone(s.held)
            self.assertTrue(d.link.close())
            e = driver()
            self.assertFalse(s.connect(e))
        with patch("link.time.monotonic", return_value=252):
            self.assertFalse(s.retain(e))
            self.assertTrue(e.link.close())
