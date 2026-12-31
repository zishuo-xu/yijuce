"""One phone at a time, without waiting for unrelated terminal NLP checks."""

import json
import os
import threading
import unittest
from unittest.mock import patch

import test_batches
from test_agent import FOLLOW, MULTI, Stub
from test_batches import make_plan, spec

import engine
import grading


def semantic(task, *args, **kwargs):
    steps = make_plan(task)["steps"]
    return {"steps": steps[:-1] + [["verify", "semantic", "根据题意核实结果为四十二。"]]}


class GradeTests(unittest.TestCase):
    setUp = test_batches.BatchTests.setUp
    wait = test_batches.BatchTests.wait

    def test_verified_first_evidence_survives_a_slow_failure_during_second_case(self):
        second = threading.Event()
        answered = threading.Event()
        events = []

        class D(Stub):
            def send(self, *args):
                events.append("send")
                if len(events) == 2:
                    second.set()
                    answered.wait(1)
                return super().send(*args)

        def judge(goal, previous, current, mode, criterion, api):
            if "甲" in goal:
                ok = second.wait(1)
                answered.set()
                return dict(status="fail" if ok else "review", reason="首项结论")
            return dict(status="pass", reason="后项结论")

        self.r.driver_factory = D
        self.r.planner_fn = semantic
        self.r.judge_fn = judge
        b = self.wait(self.q.start(spec("核对甲的计算结果", "核对乙的计算结果")))
        self.assertEqual(events, ["send", "send"])
        self.assertEqual([row["status"] for row in b["items"]], ["fail", "pass"])
        records = [json.loads((engine.REPORTS / i["id"] / "run.json").read_text()) for i in b["items"]]
        self.assertEqual([r["checks"][-1]["reason"] for r in records], ["首项结论", "后项结论"])
        self.assertTrue(records[0]["parallel_grade"]["finished"])
        self.assertNotIn("parallel_grade", records[1])
        self.assertEqual(b["summary"]["sent"], 2)
        self.assertEqual(b["status"], "fail")
        self.assertIn("首项结论", self.q.html(b["id"]))

    def test_background_model_failure_is_review_and_never_retried(self):
        calls = []
        self.r.planner_fn = semantic

        def judge(*args):
            calls.append(args[0])
            if "第一" in args[0]:
                raise RuntimeError("服务暂时不可用")
            return {"status": "pass", "reason": "后一项有证据"}

        self.r.judge_fn = judge
        b = self.wait(self.q.start(spec("核对第一项计算", "核对第二项计算")))
        self.assertEqual(len(calls), 2)
        self.assertEqual(b["status"], "review")
        self.assertEqual([i["status"] for i in b["items"]], ["review", "pass"])
        self.assertTrue(b["released"])
        self.assertFalse(any(i.get("grading") for i in b["items"]))

    def test_multiturn_and_device_side_checks_always_block(self):
        item = dict(task=FOLLOW, turns=[dict(kind="text")], conversation={})
        p = dict(turns=2, steps=MULTI)
        self.assertFalse(grading.eligible(item, p, 3, True))
        p = dict(turns=1, steps=semantic("测试")["steps"])
        for opt in (dict(scope="state"), dict(uses_image=True), dict(agent="x"), dict(screen="reply")):
            self.assertFalse(grading.eligible(item, {**p, **opt}, 3, True))
        self.assertTrue(grading.eligible(item, p, 3, True))
        self.assertFalse(grading.eligible(item, p, 3, False))
        self.assertFalse(grading.eligible(item, p, 2, True))
        with patch.dict(os.environ, XY_DISABLE_PARALLEL_GRADE="1"):
            self.assertFalse(grading.eligible(item, p, 3, True))

    def test_cancellation_does_not_start_more_devices_or_orphan_an_earlier_job(self):
        entered = []
        queue = self.q

        class D(Stub):
            def chat(self, quick=True):
                entered.append(1)
                if len(entered) == 2:
                    queue.cancel(queue.active)
                    self.check()
                return self.page()

        self.r.driver_factory = D
        self.r.planner_fn = semantic
        self.r.judge_fn = lambda *args: dict(status="pass", reason="已核实")
        b = self.wait(self.q.start(spec("核对甲", "核对乙", "核对丙")))
        self.assertEqual(len(entered), 2)
        self.assertEqual([i["status"] for i in b["items"]], ["pass", "stopped", "skipped"])
        self.assertEqual(b["status"], "stopped")
        self.assertTrue(b["released"])
        self.assertFalse(
            any(json.loads(p.read_text())["status"] == "running" for p in engine.REPORTS.glob("*/run.json"))
        )
