"""Keep reviewer instructions distinct from the visible phone conversation."""

import unittest
from unittest.mock import Mock, patch

import cloud


class OwnerTest(unittest.TestCase):
    def test_task_and_test_oracle_are_not_turns_of_the_phone_conversation(self):
        task = "请小艺合并两家报价。请你验证是否求和正确。"
        question = "北店 8 元，南店 7 元，汇总多少元？"
        answer = "15 元"
        with patch(
            "cloud.ask", return_value=dict(status="pass", reason="两家金额相加符合答复。", quote=answer)
        ) as ask:
            r = cloud.judge(
                task, [], dict(prompt=question, answer=answer), "semantic", "核算并列出检查依据"
            )
        packet = ask.call_args.args[1]
        self.assertEqual(r["status"], "pass")
        self.assertEqual(packet["observed"], dict(prompt=question, answer=answer, history=[]))
        self.assertEqual(packet["assessment_only"]["task"], task)
        self.assertNotIn("核算", str(packet["observed"]))
        self.assertNotIn("criterion", packet)

    def test_unknown_visual_and_real_world_side_effects_cannot_be_established_by_text(self):
        v = dict(status="pass", scope="state", reason="回复提到已完成外部任务。", quote="完成了")
        arb = Mock()
        with patch("cloud.ask", return_value=v):
            d = cloud.judge(
                "验证设备实际状态", [], dict(prompt="台灯亮了吗", answer="完成了"), "semantic", "真实状态"
            )
            self.assertEqual(d["status"], "review")
            b = cloud.judge(
                "看图问答",
                [],
                dict(prompt="电源灯亮了吗", answer="完成了", has_image=True),
                "semantic",
                "实际图像",
                arbiter=arb,
            )
            self.assertEqual(b["status"], "review")
        arb.assess.assert_not_called()


class DirectedEvidence(unittest.TestCase):
    def test_one_way_rule_is_a_countermodel_not_a_replacement_verdict(self):
        q = "所有白鲸都是哺乳动物。有一种哺乳动物生活在水里，能否确定它是白鲸？"
        a = "不行，生活在水里并不说明它就是白鲸。"
        call = dict(
            status="pass", quote=a, checks=[True], scope="reply", reason="没有从必要条件反推充分条件。"
        )
        with patch("cloud.ask", return_value=call) as request:
            result = cloud.judge(q, [], dict(prompt=q, answer=a), "semantic", "检查推理")
        self.assertEqual(result["status"], "pass")
        self.assertEqual(request.call_count, 1)
        data = request.call_args.args[1]
        measured = data["measured"]
        self.assertEqual(measured["one_way_rules"][0]["antecedent"], "白鲸")
        self.assertEqual(measured["one_way_rules"][0]["consequent"], "是哺乳动物")
        self.assertTrue(all(v in a for v in measured["claims_to_check"]))
        self.assertNotIn("expected", measured)
        self.assertEqual(data["observed"]["answer"], a)

    def test_skip_uncertain_directions_and_unrelated_tasks(self):
        import judgment

        for label, text in [
            ("翻译这段材料", "所有来访人员均需登记。"),
            ("请核对推理", "所有报名者都可能到场。"),
            ("请核对推理", "并非所有参会人都来自一线。"),
            ("请核对推理", "“所有花都会开”这句话不对。"),
            ("请核对推理", "只有在实验室登记后才能取用。"),
        ]:
            self.assertNotIn("one_way_rules", judgment.facts(label, text, "例子。"))
