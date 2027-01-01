"""Concurrency boundaries of an observed reply. No model, USB, polling, or time limit assumptions."""

import json
import os
import threading
import time
import unittest
from concurrent.futures import Future
from unittest.mock import Mock, patch

from test_continuity import ID, display
from test_observation import Observing, current

import anticipation as early
import continuity
import engine
import grading
import modelmeter


def final(answer, evidence):
    return dict(
        prompt="Q",
        kind="text",
        answer=answer,
        observed=True,
        submission="observed",
        has_image=False,
        wait=2.2,
        send_at=1,
        reply_evidence=evidence,
    )


def observe(ticket, frames, receipt=None):
    source = receipt or continuity.Receipt("Q", set())
    for frame in frames:
        text = source.read(frame)
        ticket.observe(source, frame, text)
    return source


class Stability(unittest.TestCase):
    def new(self):
        self.fn = Mock(return_value="done")
        self.ticket = early.Ticket("Q", self.fn)
        self.addCleanup(self.ticket.close)
        return self.ticket

    def test_only_the_complete_matching_card_can_start_provisional_work(self):
        t = self.new()
        s = observe(t, [display("甲", complete=False), display("甲乙", complete=False)])
        self.assertIsNone(t.future)
        observe(t, [display("甲乙")], s)
        self.assertEqual(t.future.result(timeout=1), "done")
        self.assertIsNone(t.claim(final("甲乙", s.proof())))
        self.fn.assert_called_once_with("甲乙")

    def test_confirmation_is_single_use_and_bound_to_observed_turn(self):
        for bad in (
            {},
            {"answer": "乙"},
            {"submission": "unknown"},
            {"has_image": True},
            {"prompt": "Q2"},
            {"observed": False},
            {"kind": "state"},
            {"wait": None},
            {"reply_evidence": {}},
        ):
            with self.subTest(bad=bad):
                t = self.new()
                s = observe(t, [display("甲"), display("甲")])
                row = {**final("甲", s.proof()), **bad}
                if "wait" in bad:
                    del row["wait"]
                future = t.claim(row)
                if bad:
                    self.assertIsNone(future)
                else:
                    self.assertEqual(future.result(timeout=1), "done")
                self.assertIsNone(t.claim(final("甲", s.proof())))

    def test_late_edit_replacement_and_unbound_text_discard_work(self):
        for fault in (
            "new",
            "draft",
            "foreign",
            "interrupted",
            "host",
            "overlay",
            "missing",
            "old",
            "detached",
            "disabled",
            "duplicate",
        ):
            with self.subTest(fault=fault):
                t = self.new()
                a = display("原答案")
                if fault == "draft":
                    a[-1]["text"] = "草稿"
                if fault == "foreign":
                    a[-3]["owner"] = "other"
                if fault == "host":
                    a[-3]["hostWindowId"] = 999
                if fault == "overlay":
                    a.append({"id": "SideBarView"})
                if fault == "duplicate":
                    a.append(a[5])
                if fault == "missing":
                    del a[-3]
                s = continuity.Receipt("Q", {ID} if fault == "old" else set())
                if fault == "disabled":
                    s.invalidate()
                observe(t, [a], s)
                if fault in ("interrupted", "new", "detached"):
                    self.assertIsNotNone(t.future)
                else:
                    self.assertIsNone(t.future)
                if fault == "interrupted":
                    t.revoke()
                observe(
                    t, [display("原答案" if fault != "new" else "更新", question=fault != "detached")], s
                )
                self.assertIsNone(t.claim(final("原答案", s.proof())))

    def test_driver_can_grade_while_reading_but_never_sends_twice(self):
        started = threading.Event()
        m = Mock(side_effect=lambda text: started.set())
        ticket = early.Ticket("Q", m)
        self.addCleanup(ticket.close)

        def pages():
            yield display("短", complete=False)
            yield display("长回答")
            self.assertTrue(started.wait(1))
            yield display("长回答")

        d = Observing(pages())
        d.grading_ticket = ticket
        with patch("device.time.sleep"):
            _, word, _, _ = d.send(current(), "Q", "text")
        self.assertEqual(d.taps, ["send_hot_area"])
        self.assertEqual(word, "长回答")
        self.assertIsNotNone(ticket.claim(final(word, d.reply_evidence)))
        m.assert_called_once_with("长回答")

    def test_changes_in_flight_never_reuse_a_verdict(self):
        for change in ([display("乙")], [[]], [display("甲", complete=False)]):
            t = self.new()
            d = Observing([display("甲"), *change, display("乙"), display("乙")])
            d.grading_ticket = t
            with patch("device.time.sleep"):
                _, word, _, _ = d.send(current(), "Q", "text")
            self.assertEqual(d.taps, ["send_hot_area"])
            self.assertIsNone(t.claim(final(word, d.reply_evidence)))

    def test_result_clock_includes_only_unhidden_work(self):
        future = Future()
        future.set_result((dict(status="pass", reason="本轮内容符合。"), 11, 14, 100))
        j = dict(
            id="same",
            timing={"总计": 9.7},
            events=[],
            checks=[],
            trace=[{}],
            turns=[final("甲", {})],
            task="Q",
            plan={"steps": [["verify", "semantic", "hello"]]},
        )
        row = {}
        q = grading.Pending()
        self.addCleanup(q.close)
        with patch("grading.time.monotonic", return_value=12.5), patch("engine.report"):
            q.submit(j, row, Mock(), modelmeter.Meter(), prepared=future)
            q.finish(13)
        self.assertEqual(j["timing"]["总计"], 11.2)
        self.assertEqual(j["timing"]["验收"], 1.5)
        self.assertEqual(j["turns"][-1]["early_grade"]["overlap"], 1.5)
        self.assertEqual(j["parallel_grade"]["overlap"], 1)
        self.assertEqual(j["status"], "pass")

    def test_candidate_worker_has_no_page_or_fake_receipt(self):
        r = engine.Runner()
        self.addCleanup(r.shutdown)
        j = dict(
            task="Q",
            turns=[dict(kind="text", has_image=False, prompt="Q", extra_secret="hidden")],
            checks=[],
        )
        plan = dict(turns=1, steps=[["submit", "text"], ["verify", "semantic", "检查原文"]])
        m = modelmeter.Meter()
        for edit in ("screen", "conditional", "uses_image", "scope", "context_image", "agent"):
            self.assertIsNone(early.prepare(r, j, {**plan, edit: True}, 0, m))
        with patch.dict(os.environ, XY_DISABLE_EARLY_GRADE="1"):
            self.assertIsNone(early.prepare(r, j, plan, 0, m))
        r.planner = {"provider": "custom"}
        self.assertIsNone(early.prepare(r, j, plan, 0, m))
        r.planner = None
        ticket = early.prepare(r, j, plan, 0, m)
        self.addCleanup(ticket.close)
        with patch("cloud.judge", return_value={"status": "pass", "reason": "本轮完整说明成立"}) as judge:
            s = observe(ticket, [display("甲"), display("甲")])
            self.assertEqual(ticket.claim(final("甲", s.proof())).result(timeout=1)[0]["status"], "pass")
        params = judge.call_args.args
        self.assertEqual(params[2], dict(_format_origin="Q", prompt="Q", answer="甲", has_image=False))
        self.assertNotIn("hidden", json.dumps(params))
        self.assertNotIn(ID, str(params))

    def test_timing_is_clipped_at_both_sides_of_the_boundary(self):
        for at, expect in ((1, 0), (5, 2), (12, 4)):
            f = Future()
            f.set_result(({"status": "fail"}, 3, 7, time.time()))
            row = {}
            early.resolve(f, row, at)
            self.assertEqual(row["early_grade"]["overlap"], expect)
