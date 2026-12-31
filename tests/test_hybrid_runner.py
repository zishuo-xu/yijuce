import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from test_agent import Stub
from test_batches import make_plan, spec
from test_jev import answers, route

import cloud
import engine
import jev
import modelmeter

GO = {"decision": {"mode": "hybrid", "provider": "opencode-go"}}
PLAIN = {"decision": {"mode": "planner"}}


def billed(task, api=None, **kwargs):
    with modelmeter.request("opencode-go", cloud.MODEL) as bill:
        bill.usage({"prompt_tokens": 145, "completion_tokens": 16})
        plan = make_plan(task, api)
        plan["steps"][1] = ["type", "从记录中提取登记编号，编号是 42。"]
        plan["steps"][-1] = ["verify", "semantic", "答复中的编号与原文一致"]
        return plan


class HybridRunner(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for key in ("REPORTS", "SAMPLES"):
            p = patch.object(engine, key, self.root / key)
            p.start()
            self.addCleanup(p.stop)
        self.r = engine.Runner(driver_factory=Stub, planner_fn=billed)
        self.addCleanup(self.r.shutdown)
        self.q = self.r.batches
        ctx = patch.object(jev.Transport, "__call__", side_effect=answers)
        blocked = patch("cloud.ask", side_effect=AssertionError("test must never request a real API"))
        self.addCleanup(blocked.stop)
        blocked.start()
        self.send = ctx.start()
        self.addCleanup(ctx.stop)

    def test_switch_requires_explicit_opt_in_and_does_not_leak_keys(self):
        self.assertEqual(self.r.state()["decision"]["mode"], "planner")
        self.send.assert_not_called()
        for d in (
            {"mode": "other"},
            {"mode": "hybrid"},
            {"mode": "planner", "key": "secret"},
            {"mode": "hybrid", "provider": "evil"},
            None,
        ):
            with self.assertRaises(ValueError):
                self.r.config(dict(decision=d))
        self.r.active = "test"
        with self.assertRaises(RuntimeError):
            self.r.config(GO)
        self.r.active = None
        self.send.assert_not_called()
        epoch = self.r.routes.epoch
        self.r.config(GO)
        self.assertGreater(self.r.routes.epoch, epoch)
        self.assertEqual(self.r.state()["decision"]["model"], "jev-1.16")
        self.assertEqual(self.r.decision_fn(route()), {"choice": "c1"})
        self.r.config(PLAIN)
        self.assertIsNone(self.r.hybrid)
        self.assertNotIn("credential", json.dumps(self.r.state()))

    def test_failed_switch_keeps_entire_previous_config_and_disallows_unexpected_cloud_use(self):
        self.send.side_effect = RuntimeError("HTTP 401")
        with self.assertRaisesRegex(RuntimeError, "401"):
            self.r.config({**GO, "planner": {"provider": "opencode-go", "model": "deepseek-v4-pro"}})
        self.assertEqual(self.r.state()["decision"]["mode"], "planner")
        self.assertEqual(self.r.state()["planner"], cloud.MODEL)
        self.send.side_effect = answers
        self.r.config(GO)
        self.r.config(dict(planner={"model": "local", "url": "http://127.0.0.1:1000/v1", "key": "private"}))
        self.assertEqual(self.r.state()["decision"]["mode"], "planner")
        self.assertNotIn("private", json.dumps(self.r.state()))

    def test_parallel_and_inline_billing_exactly_once_including_unique_planning(self):
        self.r.config(GO)
        uid = self.q.start(spec("请帮我检查乘积", "再核对乘积是否正确", "请帮我检查乘积"))
        self.q.worker.join(4)
        b = self.q.get(uid)
        self.assertEqual(b["status"], "pass", b["reason"])
        self.assertEqual(b["decision"]["mode"], "hybrid")
        self.assertEqual(b["model_usage"]["calls"], 5)
        self.assertEqual(
            sorted(e["phase"] for e in b["model_usage"]["events"]), ["judge"] * 3 + ["plan"] * 2
        )
        for row in b["items"]:
            j = json.loads((self.root / "REPORTS" / row["id"] / "run.json").read_text())
            self.assertEqual(j["checks"][-1]["assessor"], "jev-1.16")
            self.assertEqual(j["model_usage"]["calls"], 1)
            self.assertEqual(row["model_usage"]["calls"], 1)
        self.assertIn("Jev", self.q.html(uid))
        self.assertIn("OpenCode Go", self.q.html(uid))

    def test_route_only_can_choose_but_never_receives_a_text_answer(self):
        for provider in ("opencode-go", "typesafe"):
            self.send.reset_mock()
            self.r.config({"decision": {"mode": "hybrid", "provider": provider, "scope": "route"}})
            d = self.r.state()["decision"]
            self.assertEqual((d["scope"], d["provider"]), ("route", provider))
            self.assertEqual(self.r.decision_fn(route()), {"choice": "c1"})
            turn = {"prompt": "重复编号", "answer": "机密短答"}
            with patch.object(
                cloud,
                "ask",
                return_value={
                    "reason": "答复和预期编号一致。",
                    "status": "pass",
                    "quote": "机密短答",
                    "scope": "reply",
                    "checks": [True],
                },
            ) as primary:
                self.r.judge_fn("核验编号", [], turn, "semantic", "要求与指令相符", None)
                primary.assert_called_once()
            self.assertIsNone(self.r.hybrid.assess(dict(turn, task="核实")))
            self.assertEqual(self.send.call_count, 2)  # probe and navigation only
            self.assertNotIn(
                "机密短答", json.dumps([c.args for c in self.send.call_args_list], ensure_ascii=False)
            )

    def test_route_only_batch_defers_both_parallel_and_final_checks_to_primary(self):
        self.r.config({"decision": dict(GO["decision"], scope="route")})
        with patch(
            "cloud.ask",
            return_value={
                "reason": "答复中的编号与原文相同。",
                "status": "pass",
                "quote": "42",
                "scope": "reply",
                "checks": [True],
            },
        ) as primary:
            uid = self.q.start(spec("请帮我检查乘积", "再核对乘积是否正确"))
            self.q.worker.join(4)
            b = self.q.get(uid)
            self.assertEqual(b["status"], "pass", b["reason"])
            self.assertEqual(primary.call_count, 2)
        self.assertEqual(self.send.call_count, 1)
        self.assertEqual(b["decision"]["scope"], "route")
        self.assertIn("仅选路", self.q.html(uid))
        for row in b["items"]:
            j = json.loads((self.root / "REPORTS" / row["id"] / "run.json").read_text())
            self.assertEqual(j["decision"]["scope"], "route")
            self.assertNotIn("assessor", j["checks"][-1])
        self.r.config(GO)
        self.assertNotIn("scope", self.r.state()["decision"])

    def test_scope_failures_are_atomic_and_never_silently_enable_grading(self):
        self.r.config(GO)
        before = self.r.state()["decision"]
        for scope in (None, True, "text", "routing", "", ["route"], {"route": True}):
            with self.assertRaises(ValueError):
                self.r.config({"decision": dict(GO["decision"], scope=scope)})
        with self.assertRaises(ValueError):
            self.r.config({"decision": dict(GO["decision"], scope="route", url="https://example.org")})
        self.assertEqual(self.send.call_count, 1)
        self.send.side_effect = RuntimeError("Unavailable")
        with self.assertRaises(RuntimeError):
            self.r.config({"decision": dict(GO["decision"], scope="route")})
        self.assertEqual(self.r.state()["decision"], before)
        self.assertEqual(self.send.call_count, 2)

    def test_cached_preview_has_no_duplicate_usage(self):
        body = spec("核实这次结果", "核实这次结果")
        first = self.q.preview(body)
        self.assertEqual(first["model_usage"]["calls"], 1)
        again = self.q.preview(body)
        self.assertEqual(first["plans"], again["plans"])
        self.assertEqual(again["model_usage"]["calls"], 0)

    def test_rejected_credential_stops_new_actions_until_reconfigured(self):
        self.r.config(GO)
        self.send.side_effect = RuntimeError("Jev HTTP 429")
        with self.assertRaisesRegex(RuntimeError, "429"):
            self.r.decision_fn(route())
        with self.assertRaisesRegex(RuntimeError, "429"):
            self.r.start(dict(task="核对结果", execute=True))
        self.r.config(PLAIN)
        self.assertIsNone(self.r.hybrid)
