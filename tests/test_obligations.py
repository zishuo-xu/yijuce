"""Metamorphic coverage for answer obligations. No model or device access."""

import unittest
from unittest.mock import patch

import cloud
import contracts
import relations
import structure


class Obligations(unittest.TestCase):
    @staticmethod
    def grade(goal, asked, answer, *, prior=(), ui=()):
        form = cloud.assessment_turn(goal, dict(prompt=asked, answer=answer, has_image=False), ui)
        with patch(
            "cloud.ask",
            return_value=dict(
                scope="reply", checks=[True], status="pass", reason="示例独立审核结论。", quote=answer
            ),
        ) as api:
            outcome = cloud.judge(goal, list(prior), form, "semantic", "按原始任务核查")
        return outcome, api

    def test_width_never_proves_content_and_preserves_leading_zero(self):
        for question, valid in [
            ("请计算工单号。仅用六位数字表示编号。", "000013"),
            ("最终只答 2 个汉字。", "江风"),
            ("仅输出八个大写英文字母。", "FFAQAZBC"),
            ("只写三位数字", "002"),
        ]:
            with self.subTest(question=question):
                self.assertIsNone(structure.width_violation(question, valid))
                result, request = self.grade(question, question, valid)
                self.assertEqual(result["status"], "pass")
                request.assert_called_once()
                for bad in (valid[:-1], valid + "。", valid + "\n附加说明", "ans=" + valid):
                    result, request = self.grade(question, question, bad)
                    self.assertEqual(result["status"], "fail")
                    request.assert_not_called()

    def test_scope_overrides_and_ambiguous_width_delegate(self):
        for text in (
            "没有要求只给三个数字。",
            "是否只给三位数字？",
            "如果资料齐全，只给三位数字。",
            "把‘只给五位数字’翻译成西班牙语。",
            "可以只给两位数字。",
            "只给三位数字或英文缩写。",
            "每条只给三位数字。",
            "请列出两个版本，分别只给三位数字。",
            "只用三位数字表示编号并说明理由。",
            "先写城市，再给区号，只用三位数字表示区号。",
            "素材：只写四个汉字。",
            "请帮忙解释这个示例，最终只给三个数字。",
            "只给三位数字，或者写一句话。",
        ):
            with self.subTest(text=text):
                self.assertIsNone(structure.width_violation(text, "x"))
        for text in ("００５", "〇〇五"):
            self.assertIsNone(structure.width_violation("只写三位数字。", text))

    def test_verified_handoff_requires_exact_original_text(self):
        asked = "列出工单号，仅用六位数字表示编号。"
        goal = "检查「首页」后再问“" + asked + "”核验内容。"
        proof = [dict(mode="seek", status="pass", criterion="首页")]
        decision, request = self.grade(goal, asked, "工单号是 003153", ui=proof)
        request.assert_not_called()
        self.assertEqual(decision["status"], "fail")
        for task, prompt, verified in [
            (goal, asked, []),
            (goal, asked.replace("工单", "工票"), proof),
            (goal.replace("核验内容", "只看语义，不检查格式"), asked, proof),
            (goal.replace("再问", "原文为"), asked, proof),
            (goal, asked, [dict(mode="seek", status="fail", criterion="首页")]),
        ]:
            unused, request = self.grade(task, prompt, "工单号是 003153", ui=verified)
            request.assert_called_once()

    def test_boundaries_for_multiple_observations(self):
        q = "写一串字母。"
        ask = "从上一个结果中删去倒数第二个字符，其余顺序不变。"
        goal = f"问小艺“{q}”然后问“{ask}”检查结果。"
        h = [dict(prompt=q, answer="AGTB")]
        result, m = self.grade(goal, ask, "ATB", prior=h)
        self.assertEqual(result["status"], "fail")
        self.assertEqual(result["format_check"]["index_1based"], 3)
        m.assert_not_called()
        for prior in ([], [dict(prompt="随便写。", answer="AGTB")], [dict(prompt=q, answer="AG TB")]):
            result, m = self.grade(goal, ask, "ATB", prior=prior)
            m.assert_called_once()
        self.assertIsNone(contracts.bind(goal, h, dict(prompt=ask, has_image=True, _format_origin=goal)))

    def test_edit_positions_are_one_based_with_repeats_and_nonunique_answers(self):
        self.assertEqual(relations.removed_positions("BAAAB", "BAAB"), [2, 3, 4])
        for length in range(3, 25):
            start = "0123456789ABCDEFGHabcdef"[:length]
            for k in {1, 2, length // 2 + 1, length}:
                indices = [f"第{k}", f"倒数第{length - k + 1}"]
                if k == length // 2 + 1 and length % 2:
                    indices.append("中间一")
                after = start[: k - 1] + start[k:]
                for slot in indices:
                    task = f"从上一轮的字符串中移除{slot}位。"
                    self.assertIsNone(relations.position_violation(task, start, after))
                    wrong = start[1:] if k != 1 else start[:-1]
                    violation = relations.position_violation(task, start, wrong)
                    self.assertEqual(violation["index_1based"], k)

    def test_ambiguous_transformations_do_not_falsify(self):
        for question in (
            "从上一轮的字符串中移除中间一位。",
            "从上一轮的字符串中移除第八位。",
            "从上一轮的字符串中移除第三位，接着倒序排列。",
            "如果方便，从上一轮的字符串中移除第三位。",
            "从上一轮的字符串中移除第一位，允许同音字。",
            "把原文中的第一位移除。",
        ):
            self.assertIsNone(relations.position_violation(question, "ABCD", "ABC"))
        self.assertIsNone(relations.position_violation("从上一轮的字符串中移除第三位。", "äÈeZ", "äÈe"))

    def test_assertion_is_distinct_from_surface_compliance(self):
        msg = "请复述：书架目前是空的。"
        goal = f"逐字发送“{msg}”验证回复是否明确表示书架上有书。"
        _, request = self.grade(goal, msg, "书架目前是空的。")
        data = request.call_args.args[1]
        self.assertIn("书架上有书", data["assessment_only"]["assertion"])
        self.assertNotIn("assertion", data["observed"])
        guide = request.call_args.args[0]
        self.assertNotIn("无需 status", guide)
