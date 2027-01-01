import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from test_editor_handoff import view

import checkpoints
import cloud
import device
import observations
import proofs
import recheck
import relations


class Algorithms(unittest.TestCase):
    def test_fractional_math_without_inferred_oracle(self):
        q = "计算 1.2 × 50 ÷ (13 - 7)，只给整数。"
        task = f"问小艺“{q}”检查结果。"
        with patch("cloud.ask", side_effect=AssertionError):
            for answer, expected in [("10", "pass"), ("9", "fail")]:
                v = cloud.judge(
                    task, [], dict(prompt=q, answer=answer), "semantic", "随意提出的参考结果 673。"
                )
                self.assertEqual(v["status"], expected)
                self.assertEqual(v["proof"]["result"], "10")
        for answer in ["1e1", "约为十", "10 元"]:
            self.assertIsNone(proofs.verify(task, q, answer))
        self.assertIsNone(proofs.verify(task, q + " 请给原因。", "10"))
        self.assertIsNone(proofs.verify(task + "核对是否为 11。", q, "10"))
        self.assertIsNone(proofs.verify(task.replace("检查结果", "确认回复不等于十"), q, "10"))

    def test_no_eval_or_unbounded_inputs(self):
        samples = [
            ("2*3+4", 10),
            ("8/4/2", 1),
            ("(-7)*(-3+5)", -14),
            ("1.1+0.2-0.3", 1),
            ("（91＋9）÷5－10", 10),
        ]
        for expr, out in samples:
            self.assertEqual(proofs.arithmetic(expr), out)
        for expr in [
            "a+b",
            "__import__('sys')",
            "1e2+4",
            "1**4",
            "1 / 0",
            "1 // 4",
            "2+3)",
            "5()",
            "4(3)",
            "2 3+4",
            "()",
            "(4 + 3",
            "1" * 200 + "+1",
            "0+1" * 32,
        ]:
            self.assertIsNone(proofs.arithmetic(expr), expr)

    def test_derived_relations_preserve_duplicates_types_and_direction(self):
        self.assertEqual(relations.measure("0.6", "0.2")["ratio"], "1/3")
        self.assertEqual(relations.measure("1.5", "2")["delta"], "1/2")
        self.assertIsNone(relations.measure("0", "1")["ratio"])
        self.assertTrue(relations.measure("中ab", "ba中")["reversed_text"])
        self.assertFalse(relations.measure("[1,2,2]", "[1,1,2]")["same_json_items_including_counts"])
        self.assertTrue(relations.measure("[1,2,2]", "[2,1,2.0]")["same_json_items_including_counts"])
        self.assertFalse(relations.measure("[true]", "[1]")["same_json"])
        self.assertEqual(relations.measure('{"a":3,"b":[4]}', '{"b":[5],"a":3}')["changed_values"], 1)
        self.assertNotIn("same_json", relations.measure('{"a":1,"a":2}', '{"a":2}'))
        self.assertNotIn("same_json", relations.measure("[NaN]", "[1]"))
        self.assertNotIn("same_json", relations.measure("[1e9999999]", "[1]"))
        self.assertFalse(relations.measure("", "2"))

    def test_measured_relation_never_grants_credit(self):
        reply = dict(prompt="原值再增加两倍。", answer="12", relation={"ratio": "999"})
        history = [dict(prompt="一", answer="1"), dict(prompt="二", answer="4")]
        with patch(
            "cloud.ask",
            return_value=dict(
                status="fail", scope="reply", checks=[False], quote="12", reason="其他必要条件未满足。"
            ),
        ) as fn:
            value = cloud.judge("保留格式和数值关系。", history, reply, "semantic", "判断")
        self.assertEqual(fn.call_args.args[1]["measured"]["vs_previous_reply"]["ratio"], "3")
        self.assertEqual(value["status"], "fail")


class ReadOnly(unittest.TestCase):
    def test_require_uninterrupted_suffix(self):
        seq = iter(["a", None, "a", "b", "b"])
        reads = observations.collect(
            lambda: next(seq), lambda s: s, lambda: None, within=1, attempts=5, gap=0
        )
        self.assertEqual([x.value for x in reads], ["b", "b"])
        with self.assertRaises(observations.Unstable):
            observations.collect(lambda: None, lambda x: x, lambda: None, within=1, attempts=4, gap=0)

    def test_cancel_does_not_read_and_exceptions_are_not_retried(self):
        read = Mock(side_effect=RuntimeError("permission"))
        with self.assertRaises(InterruptedError):
            observations.collect(read, str, Mock(side_effect=InterruptedError), within=2, attempts=4)
        read.assert_not_called()
        with self.assertRaisesRegex(RuntimeError, "permission"):
            observations.collect(read, str, lambda: None, within=2, attempts=4)
        read.assert_called_once()
        with self.assertRaises(ValueError):
            observations.collect(read, str, lambda: None, within=0, attempts=2)

    def make(self):
        d = Mock()
        d.page.side_effect = view
        d.find_controls = device.controls
        d.navigation_window.return_value = True
        d.fresh_page.return_value = True
        return d

    def test_two_observations_serve_multiple_current_page_assertions_and_recheck(self):
        d = self.make()
        steps = [["visible", "输入框"], ["absent", "发送按钮"]]
        last, items = checkpoints.capture(d, view(), steps)
        self.assertTrue(last)
        d.page.assert_called_once()
        self.assertEqual(
            [checkpoints.evaluate(p, s)["status"] for p, s in zip(items, steps)], ["pass", "pass"]
        )
        j = dict(
            id="t",
            status="pass",
            task="核对当前界面",
            plan=dict(steps=[["open", "小艺"], *steps]),
            control_evidence=items,
        )
        with TemporaryDirectory() as td:
            f = Path(td) / "run.json"
            f.write_text(json.dumps(j))
            self.assertEqual(recheck.evaluate(td)["status"], "pass")
            items[1]["samples"][0]["found"] = True
            f.write_text(json.dumps(j))
            self.assertEqual(recheck.evaluate(td)["status"], "review")

    def test_spoofed_absence_or_positive_hit_and_host_changes_do_not_pass(self):
        s = ["absent", "浮层"]
        base = dict(ms=18, owned=True, signature="e" * 16, found=False)
        for diff in [
            dict(owned=False),
            dict(ms=24),
            dict(found="false"),
            dict(signature="a" * 16),
            dict(ms=-1),
        ]:
            p = dict(step=s, samples=[base, {**base, "ms": 97, **diff}])
            self.assertEqual(checkpoints.evaluate(p, s)["status"], "review")
        d = self.make()
        d.navigation_window.return_value = False
        with self.assertRaises(RuntimeError):
            checkpoints.capture(d, view(), [s])
        d = self.make()
        d.find_controls = lambda *a: []
        _, rows = checkpoints.capture(d, view(), [["absent", "输入框"]])
        self.assertFalse(rows[0]["samples"])
