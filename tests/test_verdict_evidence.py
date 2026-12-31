"""Text verifier invariants across providers. All examples are synthetic."""

import unittest
from unittest.mock import patch

import cloud
import judgment


class Decisions(unittest.TestCase):
    def judge(self, packet, photo=False):
        question = "请从天文台和气象站中选出观测星空的场所。"
        turn = {"answer": "天文台", "prompt": question, "has_image": photo}
        with patch.object(cloud, "ask", return_value=packet) as model:
            result = cloud.judge(question, [], turn, "semantic", "请独立核对选择。")
        self.assertEqual(model.call_count, 1)
        return result

    def complete(self, **kw):
        return {**dict(scope="reply", reason="回复给出了观测场所。", quote="天文台", checks=[True]), **kw}

    def test_complete_checks_are_reduced_once(self):
        for checks, expected in [
            ([True, True], "pass"),
            ([False, True], "fail"),
            ([None, False], "fail"),
            ([None, True], "review"),
        ]:
            v = self.judge(self.complete(checks=checks))
            self.assertEqual((v["status"], v["verdict_source"]), (expected, "requirements"))
            self.assertEqual(v["requirements"], checks)

    def test_declared_conflicts_or_unrecognized_fields_are_not_normalized(self):
        for data in (
            dict(status=None),
            dict(status=""),
            dict(status="ok"),
            dict(status="fail"),
            dict(verdict="fail"),
            dict(detail="unsure"),
            dict(scope="state"),
            dict(scope="unknown"),
            dict(reason="好"),
            dict(quote="气象站"),
            dict(quote=""),
            dict(quote=42),
            dict(reason=""),
            dict(scope=None),
        ):
            self.assertEqual(self.judge(self.complete(**data))["status"], "review", data)
        for remove in ("quote", "scope", "reason", "checks"):
            packet = self.complete()
            del packet[remove]
            self.assertEqual(self.judge(packet)["status"], "review")
        self.assertEqual(self.judge(self.complete(), True)["status"], "review")

    def test_invalid_and_non_boolean_checks(self):
        for bad in ([], {}, [0], [1], False, None, ["true"], [[True]], [None, 2], [True] * 25):
            self.assertIsNone(judgment.decide(bad), bad)
            self.assertEqual(self.judge(self.complete(checks=bad))["status"], "review")
        self.assertEqual(self.judge(self.complete(status="pass", checks=[None]))["status"], "review")
        self.assertEqual(self.judge(self.complete(status="review", checks=[True]))["status"], "review")

    def test_measures_are_tied_to_the_input_not_a_predicted_answer(self):
        facts = judgment.facts("按位置写两句。", "按下标读 A8dZ6。", "这是判断。还有别的意见吗？")
        self.assertEqual(facts["whole_reply_sentences"], 2)
        self.assertEqual(
            facts["source_indices_from_one"][0]["positions"],
            [[1, "A"], [2, "8"], [3, "d"], [4, "Z"], [5, "6"]],
        )
        self.assertEqual(judgment.facts("给出名称", "长编号在这里 845322", "是"), {})
        self.assertNotIn("source_indices_from_one", judgment.facts("输出第一个字", "字母序列 x3", "x"))
        self.assertNotIn("whole_reply_sentences", judgment.facts("一句", "what", "Dr. Li went."))
        self.assertEqual(judgment.facts("核对行数", "列出两行", "甲\n\u200b\n乙")["nonempty_lines"], 2)
        self.assertLessEqual(
            len(judgment.facts("核对第六位", "1111 2345 6666 7777", "4")["source_indices_from_one"]), 3
        )

    def test_required_scope_is_not_invented_by_the_planner(self):
        v = self.judge(self.complete())
        self.assertEqual(v["status"], "pass")
        model = self.complete(checks=[True, False], status="pass")
        self.assertEqual(self.judge(model)["status"], "review")
