"""Exercise local previews, receipts and report summaries without a real phone or API."""

import json
import os
import tempfile
import threading
import unittest
import urllib.error
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import Mock, patch

from test_agent import Stub
from test_batches import make_plan

import client
import cloud
import engine
import intent
import server

GOAL = "请计算六乘七，验收回复必须等于 42"


class LocalBench(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        http = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        self.addCleanup(http.server_close)
        self.addCleanup(http.shutdown)
        self.patches = [
            patch.dict(
                os.environ,
                {
                    "XY_PLAN_URL": "",
                    "XY_MODEL_URL": "",
                    "XY_VISION_URL": "",
                    "XY_VIDEO_URL": "",
                    "XY_STATE_DIR": str(root),
                    "XY_PORT": str(http.server_port),
                },
            ),
            patch.object(server, "PORT", http.server_port),
            patch.object(server, "REPORTS", root / "reports"),
            patch.object(engine, "REPORTS", root / "reports"),
            patch.object(engine, "SAMPLES", root / "samples"),
            patch.object(cloud, "credential", side_effect=RuntimeError("unused")),
            patch.object(server, "target", side_effect=AssertionError("No device probe")),
            patch.object(cloud, "ask", side_effect=AssertionError("No cloud")),
        ]
        for ctx in self.patches:
            ctx.start()
            self.addCleanup(ctx.stop)
        (root / "api-token").write_text(server.TOKEN)
        engine.REPORTS.mkdir()
        engine.SAMPLES.mkdir()
        self.driver = Mock(side_effect=Stub)
        self.planner = Mock(side_effect=make_plan)
        self.runner = engine.Runner(driver_factory=self.driver, planner_fn=self.planner)
        ctx = patch.object(server, "runner", self.runner)
        ctx.start()
        self.addCleanup(ctx.stop)
        self.addCleanup(self.runner.shutdown)
        threading.Thread(target=http.serve_forever, daemon=True).start()

    def tearDown(self):
        self.assertFalse(cloud.ask.called)
        self.assertFalse(server.target.called)

    def test_check_uses_only_public_model_fixtures_and_no_phone_or_history(self):
        from test_connection import CUSTOM, PLAN

        data = {"scope": "connection", "model": CUSTOM}
        before = client.call("state")
        with patch("cloud.ask", side_effect=[PLAN, {"colors": []}]) as ask:
            result = client.call("check-model", data)
            self.assertTrue(result["connected"])
            self.assertFalse(result["ok"])
            self.assertEqual(ask.call_count, 2)
            self.assertEqual(client.call("state"), before)
            self.assertNotIn(CUSTOM["key"], str(result))
            for wrong in ({"execute": True}, {"task": "run"}, {"visual": True}, {"model": None}):
                with self.assertRaises(urllib.error.HTTPError) as err:
                    client.call("check-model", {**data, **wrong})
                err.exception.close()
            self.assertEqual(ask.call_count, 2)
        stored = client.call("config", {"model": CUSTOM})
        self.assertTrue(stored["model_shared"])
        self.assertEqual(stored["planner"], stored["vision"])
        self.assertNotIn(CUSTOM["key"], str(stored))
        self.assertFalse(list(engine.REPORTS.iterdir()))
        self.assertFalse(self.driver.called or self.planner.called)

    def test_preview_binding_expires_without_replanning_or_preparing_usb(self):
        p = self.runner.describe_plan(GOAL)
        self.assertEqual(p["messages"], [p["plan"]["steps"][1][1]])
        self.assertEqual(p["effects"]["sends"], 1)
        req = {"task": GOAL, "plan_id": p["plan_id"], "execute": True}
        for change in (
            {"task": GOAL + "!"},
            {"plan_id": None},
            {"plan_id": "p1_" + "0" * 64},
            {"inputs": ["wrong"]},
        ):
            with self.assertRaisesRegex(ValueError, "预览"):
                self.runner.start({**req, **change})
        key = (GOAL, ())
        stamp, cached = self.runner.cache[key]
        altered = {**cached, "steps": [*cached["steps"][:-1], ["verify", "exact", "99"]]}
        self.runner.cache[key] = (stamp, altered)
        with self.assertRaises(ValueError):
            self.runner.start(req)
        self.runner.cache[key] = (stamp - 601, cached)
        with self.assertRaises(ValueError):
            self.runner.start(req)
        self.runner.cache[key] = (stamp, cached)
        self.runner.config({"decision": {"mode": "planner"}})
        with self.assertRaises(ValueError):
            self.runner.start(req)
        self.assertFalse(self.driver.called)
        self.assertEqual(self.planner.call_count, 1)

    def test_request_context_changes_invalidate_preview(self):
        def change(task, api=None):
            self.runner.config({"decision": {"mode": "planner"}})
            return make_plan(task)

        self.runner.planner_fn = change
        with self.assertRaisesRegex(ValueError, "配置"):
            self.runner.describe_plan(GOAL)
        self.assertFalse(self.driver.called)

    def test_no_private_data_in_summary(self):
        r = intent.summarize(
            dict(
                status="running",
                id="offline",
                task="x",
                events=["sensitive"],
                turns=[{"prompt": "question", "answer": "x" * 1001}],
                trace=[{"path": "secret"}],
            )
        )
        self.assertTrue(r["evidence"][0]["truncated"])
        self.assertIsNone(r["timing_s"]["interaction"])
        self.assertFalse(r["final"])
        self.assertNotIn("sensitive", json.dumps(r))
        self.assertNotIn("secret", json.dumps(r))

    def test_disconnect_can_be_resolved_with_only_a_receipt_lookup(self):
        from concurrent.futures import ThreadPoolExecutor

        p = client.call("plan/usage", {"task": GOAL})
        key = "synthetic-receipt-012"
        body = dict(task=GOAL, request_id=key, execute=True, plan_id=p["plan_id"])
        self.assertEqual(client.call("receipts/" + key), {"found": False})
        with ThreadPoolExecutor(4) as pool:
            ids = list(pool.map(lambda _: client.call("runs", body)["id"], range(4)))
        self.assertEqual(len(set(ids)), 1)
        receipt = client.call("receipts/" + key)
        self.assertEqual(receipt, {"run_id": ids[0], "plan_id": p["plan_id"], "found": True})
        self.runner.worker.join(4)
        self.assertEqual(self.driver.call_count, 1)
        self.assertEqual(self.planner.call_count, 1)
        row = client.call("runs/" + ids[0] + "/summary")
        self.assertEqual(row["status"], "pass")
        self.assertEqual(row["evidence"][0]["answer"], "42")
        self.assertEqual(row["delivery"]["observed"], 1)
        self.assertFalse(row["delivery"]["auto_resend"])
        self.assertEqual(len(client.call("runs/recent")), 1)
        self.assertLess(len(json.dumps(client.call("runs/recent"))), len(json.dumps(client.call("runs"))))
        self.assertEqual(set(client.call("runs/recent")[0]), {"id", "created", "task", "status", "timing"})
        with self.assertRaises(urllib.error.HTTPError) as error:
            client.call("runs", {**body, "task": "另一个目标"})
        error.exception.close()

    def test_inconclusive_prior_verification_stops_next_send(self):
        j = "先将海岸译成英文，再把它放进一个短句，检查两轮。"
        self.runner.planner_fn = lambda *args: {
            "steps": [
                ["open", "小艺"],
                ["type", "翻译海岸"],
                ["submit", "text"],
                ["verify", "semantic", "译文正确"],
                ["type", "写个句子", "再把它放进一个短句"],
                ["submit", "text"],
                ["verify", "semantic", "使用上轮的单词"],
            ]
        }
        self.runner.judge_fn = Mock(return_value={"status": "review", "reason": "模拟验收缺少必要的证据"})
        run_id = self.runner.start(dict(task=j, execute=True))
        self.runner.worker.join(4)
        row = client.call("runs/" + run_id)
        self.assertEqual(row["status"], "review", row.get("reason"))
        self.assertEqual(len(row["turns"]), 1)
        self.assertEqual(row["halt"]["remaining_sends"], 1)
        self.assertEqual(row["outcome"]["kind"], "verifier")
        self.assertIn("已停止后续 1 次发送", (engine.REPORTS / run_id / "report.html").read_text())

    def test_cannot_submit_untrusted_actions_in_place_of_a_goal(self):
        for key in ("plan", "steps", "actions"):
            with self.assertRaises(urllib.error.HTTPError) as error:
                client.call("runs", {"task": GOAL, "execute": True, key: []})
            error.exception.close()
        self.assertFalse(self.driver.called or self.planner.called)
