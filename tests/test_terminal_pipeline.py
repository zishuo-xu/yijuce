"""Decouple only the last text grade, after resolving every interaction prerequisite."""

import hashlib
import json
import threading
import unittest
from unittest.mock import patch

import test_batches
from test_agent import FOLLOW, MULTI, Stub
from test_batches import spec
from test_grading import semantic

import engine
import grading


def proof(answer):
    return dict(
        version=1,
        source="本机视觉",
        lines=1,
        status="pass",
        confidence=0.92,
        digest=hashlib.sha256(answer.encode()).hexdigest(),
    )


class Terminal(unittest.TestCase):
    setUp = test_batches.BatchTests.setUp
    wait = test_batches.BatchTests.wait

    def test_final_turn_retains_context_and_can_overlap_only_after_first_pass(self):
        steps = MULTI[:-1] + [["verify", "semantic", "确认沿用第一轮数值"]]
        sent = threading.Event()
        after = threading.Event()
        history = []

        class D(Stub):
            def send(self, *args):
                if sent.is_set():
                    after.set()
                return super().send(*args)

        def judge(task, prior, turn, *rest):
            if task == FOLLOW:
                history.append(([t["answer"] for t in prior], turn["answer"]))
                sent.set()
                return {"status": "fail" if after.wait(1) else "review", "reason": "本轮判断"}
            return {"status": "pass", "reason": "初次判断"}

        self.r.judge_fn = judge
        self.r.driver_factory = D
        self.r.planner_fn = lambda task, *a, **k: {"steps": steps} if task == FOLLOW else semantic(task)
        b = self.wait(self.q.start(spec(FOLLOW, "再做一道独立计算")))
        run = json.loads((engine.REPORTS / b["items"][0]["id"] / "run.json").read_text())
        self.assertEqual(history, [(["42"], "43")])
        self.assertEqual(run["status"], "fail", run)
        self.assertTrue(run["parallel_grade"]["finished"])
        self.assertEqual([c["turn"] for c in run["checks"]], [1, 2])
        self.assertEqual(len(run["turns"]), 2)

    def test_a_missing_or_tampered_screen_can_never_be_sent_for_a_background_pass(self):
        p = dict(turns=1, steps=semantic("核对")["steps"], screen="reply")
        row = dict(
            turns=[
                dict(answer="海鸥", prompt="名称？", kind="text", observed=True, screen_proof=proof("海鸥"))
            ]
        )
        self.assertTrue(grading.eligible(row, p, 3, True))
        for damaged in [
            None,
            {},
            proof("另一个"),
            {**proof("海鸥"), "status": "review"},
            {**proof("海鸥"), "confidence": 0.1},
        ]:
            row["turns"][0]["screen_proof"] = damaged
            self.assertFalse(grading.eligible(row, p, 3, True))

    def test_earlier_checks_cannot_be_outstanding_or_silently_lost(self):
        steps = MULTI[:-1] + [["verify", "semantic", "验证后续结果"]]
        p = dict(steps=steps, turns=2)
        turns = [dict(kind="text", observed=True, prompt="问题", answer=str(i)) for i in (1, 2)]
        row = dict(turns=turns, checks=[dict(mode="semantic", status="pass", turn=1)])
        self.assertTrue(grading.eligible(row, p, 6, True))
        for checks in [
            [],
            [dict(status="review", turn=1)],
            [dict(status="pass", turn=2)],
            [dict(status="fail", turn=1)],
        ]:
            self.assertFalse(grading.eligible(dict(turns=turns, checks=checks), p, 6, True))
        for extra in ({"has_image": True}, {"kind": "state"}, {"observed": False}):
            self.assertFalse(grading.eligible({**row, "turns": [turns[0] | extra, turns[1]]}, p, 6, True))
        self.assertFalse(grading.eligible(row, p, 3, True))

    def test_fail_fast_prevents_followup_when_opening_answer_is_wrong(self):
        count = []

        class D(Stub):
            def send(self, *args):
                count.append(True)
                return super().send(*args)

        self.r.driver_factory = D
        self.r.judge_fn = lambda *a, **kw: dict(reason="不正确", status="fail")
        self.r.planner_fn = lambda task, *a, **k: {"steps": MULTI} if task == FOLLOW else semantic(task)
        b = self.wait(self.q.start(spec(FOLLOW, "第二个单独目标")))
        self.assertEqual(len(count), 2)
        self.assertEqual(b["items"][0]["sent"], 1)
        self.assertEqual(b["items"][0]["status"], "fail")

    def test_go_worker_limit_is_bounded_and_does_not_change_local_provider(self):
        import batches

        self.assertEqual(batches.planning_width(self.r, 20), 5)
        self.assertEqual(batches.planning_width(self.r, 2), 2)
        self.r.planner = {"local_mlx": True}
        self.assertEqual(batches.planning_width(self.r, 20), 1)
        self.r.planner = {"url": "https://example.test/v1"}
        self.assertEqual(batches.planning_width(self.r, 20), 3)
        with patch.dict("os.environ", XY_PLAN_WORKERS="0"):
            self.assertEqual(batches.planning_width(self.r, 20), 3)
        with patch.dict("os.environ", XY_PLAN_WORKERS="4"):
            self.assertEqual(batches.planning_width(self.r, 20), 4)
        with patch.dict("os.environ", XY_PLAN_WORKERS="80"):
            self.assertEqual(batches.planning_width(self.r, 20), 3)
