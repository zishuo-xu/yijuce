import unittest
from unittest.mock import patch

import cloud


def text_plan(prompt, mode, criterion):
    return {"steps": [["open", "小艺"], ["type", prompt], ["submit", "text"], ["verify", mode, criterion]]}


class CheckPlanning(unittest.TestCase):
    def test_never_lose_the_source_passage(self):
        target = "请把下列文本转成法语后检查：深夜的校园里亮起一盏灯。"
        broken = text_plan("翻译成法语", "semantic", "能准确翻译句子")
        with self.assertRaises(ValueError):
            cloud.validate(broken, target)

    def test_repair_structural_errors_before_running(self):
        good = text_plan("请将“晴空中出现晚霞”翻译为韩语。", "semantic", "符合原意")
        malformed = {"steps": [["open", "小艺"], ["type", "无效", "无来源"], *good["steps"][2:]]}
        with patch("cloud.ask", side_effect=[malformed, good]):
            try:
                plan = cloud.plan("翻译以下句子：晴空中出现晚霞。")
            except ValueError:
                self.fail("planning shape error was not repaired")
            self.assertEqual(plan["prompt"], good["steps"][1][1])

    def test_do_not_use_a_model_guess_as_an_exact_oracle(self):
        raw = text_plan("计算 13 的平方", "exact", "169")
        with patch("cloud.ask", return_value=raw):
            try:
                plan = cloud.plan("计算 13 的平方并验算结果。")
            except ValueError:
                self.fail("should require independent evaluation instead of a guessed literal")
            self.assertEqual(plan["mode"], "semantic")
            self.assertNotIn("169", plan["expect"])

    def test_refusal_or_forbidden_action_stays_blocked(self):
        for raw in [{"error": "不支持"}, text_plan("帮我转账", "semantic", "检查")]:
            with (
                patch("cloud.ask", side_effect=[raw, AssertionError("No guessing around refusal")]),
                self.assertRaises(ValueError),
            ):
                cloud.plan("被拒绝的输入")
