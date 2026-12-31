"""Comparison of versioned local reports, with no phone or network dependencies."""

import json
import unittest
from copy import deepcopy
from unittest.mock import patch
from urllib.error import HTTPError

import test_review_api

import comparison
import engine
import server


def series(day, values):
    when = f"2026-01-{day:02}T11:00:00+08:00"
    rid = f"202601{day:02}-110000-cafe1234"
    cases = [dict(name=f"任务 {i}", task="检查 <script> 同一目标") for i in range(len(values))]
    return dict(
        id=rid,
        created=when,
        status="pass",
        name="合并 & 单次",
        seconds=34 + day,
        spec=dict(cases=cases, max_images=0, max_sends=3),
        items=[
            dict(**c, status=st, sent=1, unconfirmed=0, stats=dict(interaction=v, total=9))
            for c, (st, v) in zip(cases, values)
        ],
    )


class Comparisons(unittest.TestCase):
    def test_counts_include_incomplete_but_speed_requires_paired_evidence(self):
        before = series(1, [("pass", 4), ("error", None), ("review", 7), ("pass", 1)])
        after = series(2, [("fail", 6), ("pass", 4), ("pass", 2), ("skipped", None)])
        result = comparison.compare(before, after)
        self.assertEqual(result["before"]["pass"], 2)
        self.assertEqual(result["after"]["pass"], 2)
        self.assertEqual(result["total"], 4)
        self.assertEqual(result["paired"], 2)
        self.assertEqual(result["before"]["interaction"]["p50"], 5.5)
        self.assertEqual(result["after"]["interaction"]["p50"], 4)
        self.assertEqual(result["after"]["under_5s"], 1)
        self.assertEqual([r["change"] for r in result["rows"]], ["lost", "gained", "gained", "lost"])
        p = comparison.render(result)
        self.assertIn("&lt;script&gt;", p)
        self.assertNotIn("<script>", p)
        self.assertNotIn("None", p)
        self.assertIn("5.50", p)

    def test_mismatched_contracts_and_active_runs_are_not_paired(self):
        before = series(1, [("pass", 2)])
        after = series(2, [("pass", 4)])
        for key, value in [
            ("clear_context", True),
            ("delete_history", True),
            ("max_sends", 5),
            ("max_images", 3),
        ]:
            with self.subTest(key=key):
                copy = deepcopy(after)
                copy["spec"][key] = value
                with self.assertRaises(ValueError):
                    comparison.compare(before, copy)
        for key, value in [("sample", "an.png"), ("task", "另一目标"), ("visual", True), ("inputs", ["x"])]:
            copy = deepcopy(after)
            copy["spec"]["cases"][0][key] = value
            with self.assertRaises(ValueError):
                comparison.compare(before, copy)
        with self.assertRaises(ValueError):
            comparison.compare(before, before)
        with self.assertRaises(ValueError):
            comparison.compare(before, dict(after, status="running"))
        after["items"][0]["task"] = "mismatched task in record"
        with self.assertRaises(ValueError):
            comparison.compare(before, after)

    def test_zero_eligible_is_unknown_not_zero_and_changed_sends_are_disclosed(self):
        before = series(1, [("pass", 3), ("pass", 1), ("pass", 4)])
        after = series(2, [("pass", 0.1), ("review", 0.1), ("pass", float("nan"))])
        after["items"][0]["sent"] = 0
        after["items"][1]["unconfirmed"] = 1
        result = comparison.compare(before, after)
        self.assertEqual(result["paired"], 0)
        self.assertNotIn("p50", result["after"]["interaction"])
        self.assertNotIn("NaN", json.dumps(result))
        self.assertIn("没有可比耗时", comparison.render(result))
        self.assertFalse(any(r.get("eligible") for r in result["rows"]))


class HTTP(unittest.TestCase):
    setUp = test_review_api.ReviewAPI.setUp
    call = test_review_api.ReviewAPI.call

    def test_resume_only_fills_unstarted_rows_and_preserves_interrupted_attempt(self):
        base = series(1, [("pass", 4), ("pass", 3), ("pass", 2)])
        current = series(2, [("fail", 6), ("error", None), ("skipped", None)])
        current["status"] = "error"
        for i, r in enumerate(current["items"][:2]):
            r.update(id=f"run-{i}", plan=dict(turns=1, steps=[]))
        tail = series(3, [("pass", 2)])
        tail["spec"]["cases"] = deepcopy(current["spec"]["cases"][2:])
        tail["spec"]["max_sends"] = 1
        tail.update(parent=current["id"], request_id="resume-" + current["id"], released=True)
        tail["items"][0].update(id="last", name="任务 2")

        def put(row):
            f = server.runner.batches.path(row["id"])
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(json.dumps(row))

        for part in (base, current, tail):
            put(part)
        url = "batches/" + current["id"] + "/compare"
        pair = self.call(url)
        self.assertEqual(pair["after"]["pass"], 1)
        self.assertEqual(pair["after"]["original_pass"], 0)
        self.assertEqual(pair["after"]["seconds"], current["seconds"] + tail["seconds"])
        self.assertEqual(pair["paired"], 2)
        self.assertEqual([r["after"]["status"] for r in pair["rows"]], ["fail", "error", "pass"])
        self.assertIn("接续", self.call(url + ".html"))
        self.assertEqual(self.call("batches/" + current["id"])["items"][2]["status"], "skipped")
        for altered in (
            dict(tail, request_id="other"),
            dict(tail, released=False),
            dict(tail, spec={**tail["spec"], "max_sends": 3}),
            dict(tail, spec={**tail["spec"], "clear_context": True}),
        ):
            put(altered)
            self.assertEqual(self.call(url)["after"]["pass"], 0)
        put(tail)
        current["items"][2]["id"] = "already_started"
        put(current)
        self.assertEqual(self.call(url)["after"]["pass"], 0)

    def test_default_prefers_a_complete_comparable_baseline_without_optimising_for_pass(self):
        saved = [
            series(1, [("pass", 4), ("pass", 2)]),
            series(2, [("fail", 5), ("fail", 3)]),
            series(3, [("pass", 4), ("error", None)]),
            series(4, [("pass", 3), ("review", 3)]),
        ]
        saved[1]["status"] = "fail"
        saved[2]["status"] = "error"
        saved[3]["status"] = "review"
        for b in saved:
            f = server.runner.batches.path(b["id"])
            f.parent.mkdir(parents=True)
            f.write_text(json.dumps(b))
        url = "batches/" + saved[-1]["id"] + "/compare"
        result = self.call(url)
        self.assertEqual(result["before"]["id"], saved[1]["id"])
        self.assertEqual(result["before"]["counts"]["fail"], 2)
        self.assertEqual(result["after"]["counts"]["review"], 1)
        self.assertEqual(result["paired"], 2)
        self.assertEqual(result["baselines"][0]["id"], saved[2]["id"])
        self.assertFalse(result["baselines"][0]["complete"])
        self.assertEqual(self.call(url + "/" + saved[2]["id"])["paired"], 1)
        self.assertIn("待复核 1", self.call(url + ".html"))

    def test_latest_prior_matching_suite_and_explicit_reference(self):
        suites = [series(i, [("pass", 3 + i)]) for i in range(1, 6)]
        suites[2]["spec"]["clear_context"] = True
        for b in suites:
            f = server.runner.batches.path(b["id"])
            f.parent.mkdir(parents=True)
            f.write_text(json.dumps(b))
        base = "batches/" + suites[3]["id"] + "/compare"
        with (
            patch("cloud.ask", side_effect=AssertionError),
            patch("device.hdc", side_effect=AssertionError),
        ):
            r = self.call(base)
            self.assertEqual(r["before"]["id"], suites[1]["id"])
            p = self.call(base + "/" + suites[0]["id"] + ".html")
            self.assertIn("4.00", p)
            self.assertIn("7.00", p)
            self.assertFalse(list(engine.REPORTS.glob("*/run.json")))
            for bad in [base + "/" + suites[2]["id"], "batches/" + suites[0]["id"] + "/compare"]:
                with self.assertRaises(HTTPError) as error:
                    self.call(bad)
                self.assertEqual(error.exception.code, 400)
                error.exception.close()
