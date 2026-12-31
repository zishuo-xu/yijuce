"""The grader must not get credit for abstaining, and missing labels are not successes."""

import unittest

import reporting


class ScoreTests(unittest.TestCase):
    def test_known_confusion_table_and_abstention(self):
        self.assertTrue(hasattr(reporting, "score"))
        v = reporting.score(
            [
                ("pass", "pass"),
                ("fail", "fail"),
                ("pass", "fail"),
                ("fail", "pass"),
                ("review", "fail"),
                ("error", "pass"),
                ("pass", None),
            ]
        )
        self.assertEqual(v["eligible"], 6)
        self.assertEqual(v["judged"], 4)
        self.assertEqual(v["correct"], 2)
        self.assertEqual(v["false_pass"], 1)
        self.assertEqual(v["false_fail"], 1)
        self.assertAlmostEqual(v["accuracy"], 0.5)
        self.assertAlmostEqual(v["coverage"], 4 / 6, places=3)
        self.assertAlmostEqual(v["end_to_end"], 2 / 6, places=3)

    def test_no_reference_is_not_perfect_accuracy(self):
        self.assertTrue(hasattr(reporting, "score"))
        for items in [[], [("review", "fail")], [("fail", "excluded")]]:
            self.assertIsNone(reporting.score(items)["accuracy"])

    def test_invalid_outcome_or_reference_cannot_be_credited(self):
        self.assertTrue(hasattr(reporting, "score"))
        for items in [[("pass", "maybe")], [("false", "pass")]]:
            with self.assertRaises(ValueError):
                reporting.score(items)


class FirstDecisions(unittest.TestCase):
    def test_first_coverage_not_conflated_with_success_accuracy_or_complete_time(self):
        from batches import summary

        rows = [
            dict(status="pass", stats={"interaction": 1.623}),
            dict(status="fail", stats={"interaction": 5.0}),
            dict(status="review", stats={"interaction": 5.1}),
            dict(status="pass", unconfirmed=1, stats={"interaction": 0.1}),
            dict(status="error"),
            dict(status="skipped"),
        ]
        s = summary(rows)
        self.assertEqual(s["first_decisions"], 2)
        self.assertEqual(s["within_5s"], 2)
        self.assertEqual(s["timing"]["interaction"]["n"], 3)
        self.assertNotIn("accuracy", s)

    def test_comparison_coverage_keeps_abstention_and_incomplete_cases_in_denominator(self):
        from test_comparison import series

        from comparison import compare, render

        x = compare(
            series(1, [("review", 6), ("fail", 1), ("pass", 5)]),
            series(2, [("pass", 3), ("fail", 4), ("pass", 2)]),
        )
        self.assertEqual((x["before"]["first_decisions"], x["after"]["first_decisions"]), (2, 3))
        text = render(x)
        self.assertIn("首判覆盖", text)
        self.assertIn("最慢", text)
        self.assertIn("2/3 → 3/3", text)


class FourSecondBudget(unittest.TestCase):
    def test_exactly_four_is_not_below_four_and_all_cases_stay_in_denominator(self):
        from test_comparison import series

        import batches
        import comparison

        data = [("pass", 1.0)] * 18 + [("fail", 3.999), ("review", 4.0)]
        old = series(1, data)
        data[-2] = ("pass", 4.0)
        new = series(2, data)
        result = comparison.compare(old, new)
        self.assertEqual((result["before"]["under_4s"], result["after"]["under_4s"]), (19, 18))
        self.assertEqual(result["before"]["interaction"]["p95"], 3.999)
        self.assertEqual(result["after"]["interaction"]["p95"], 4)
        self.assertEqual(batches.summary(old["items"])["within_4s"], 19)
        self.assertEqual(batches.summary(new["items"])["within_5s"], 20)
        page = comparison.render(result)
        self.assertIn("3.999", page)
        self.assertIn("4.000", page)
        self.assertIn("P95", page)
        self.assertIn("少于 4 秒", page)

    def test_misses_are_excluded_from_speed_but_not_completion(self):
        import batches

        s = batches.summary(
            [
                dict(status="review", stats={"interaction": 1}),
                dict(status="skipped"),
                dict(status="pass", unconfirmed=1, stats={"interaction": 1}),
            ]
        )
        self.assertEqual((s["within_4s"], s["timing"]["interaction"]["n"], s["total"]), (1, 1, 3))
