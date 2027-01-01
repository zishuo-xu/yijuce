"""Blind scoring cannot leak the verdict or omit an inconvenient task."""

import json
import unittest


class IndependentReview(unittest.TestCase):
    def setUp(self):
        import audit

        self.a = audit
        self.b = dict(id="suite", status="fail", released=True, items=[], spec={"cases": []})
        self.r = {}
        for i, status in enumerate(("pass", "fail", "pass", "review", "error", "skipped"), 1):
            task = "目标" + str(i)
            self.b["spec"]["cases"].append(dict(task=task))
            row = dict(task=task, status=status, name=task)
            self.b["items"].append(row)
            if status == "skipped":
                continue
            rid = "r" + str(i)
            row.update(id=rid)
            self.r[rid] = dict(
                id=rid,
                task=task,
                batch="suite",
                status=status,
                reason="偷偷泄露",
                turns=[
                    dict(
                        prompt="问",
                        answer="答",
                        kind="text",
                        observed=True,
                        submission="observed",
                        wait=1.0,
                        early_grade=dict(status="偷偷泄露"),
                    )
                ],
                checks=[dict(reason="偷偷泄露")],
                plan=dict(turns=1),
                released=True,
                events=["偷偷泄露"],
                sample="偷偷泄露",
            )
        self.packet = self.a.blind(self.b, self.r)
        self.labels = dict(
            fingerprint=self.packet["fingerprint"],
            labels=[
                dict(index=i, reference=v, assisted=False, verified=v != "uncertain")
                for i, v in enumerate(["pass", "fail", "fail", "pass", "uncertain", "uncertain"], 1)
            ],
        )

    def test_observations_are_separate_from_verdict_and_provider(self):
        text = json.dumps(self.packet, ensure_ascii=False)
        for secret in ["偷偷泄露", "status", "reason", "checks", "model_usage", "early_grade"]:
            self.assertNotIn(secret, text)
        self.assertEqual(len(self.packet["cases"]), 6)
        self.assertIn("答", text)

    def test_finding_a_product_failure_counts_but_incorrect_and_missing_verdict_do_not(self):
        s = self.a.score(self.b, self.r, self.labels)
        self.assertEqual((s["autonomous"], s["total"]), (2, 6))
        self.assertAlmostEqual(s["autonomy_rate"], 1 / 3)
        self.assertEqual(s["first"]["false_pass"], 1)
        self.assertEqual(s["first"]["abstained"], 1)
        self.assertAlmostEqual(s["first"]["accuracy"], 2 / 3)
        self.labels["labels"][1]["assisted"] = True
        s = self.a.score(self.b, self.r, self.labels)
        self.assertEqual(s["autonomous"], 1)
        self.assertEqual(s["assisted"], 1)

    def test_unconfirmed_delivery_or_return_cannot_earn_completion(self):
        self.r["r1"]["turns"][0]["submission"] = "unknown"
        self.r["r2"]["recovery"] = dict(ok=False)
        self.labels["fingerprint"] = self.a.blind(self.b, self.r)["fingerprint"]
        self.assertEqual(self.a.score(self.b, self.r, self.labels)["autonomous"], 0)

    def test_changed_evidence_and_incomplete_labels_are_rejected(self):
        with self.assertRaises(ValueError):
            self.a.score(self.b, self.r, {**self.labels, "labels": self.labels["labels"][:-1]})
        self.r["r1"]["turns"][0]["answer"] = "改"
        with self.assertRaises(ValueError):
            self.a.score(self.b, self.r, self.labels)
        self.b["items"].pop()
        with self.assertRaises(ValueError):
            self.a.blind(self.b, self.r)
