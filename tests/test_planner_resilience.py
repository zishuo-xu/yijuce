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


class ScopedGrading(unittest.TestCase):
    def test_redundant_generic_judge_is_combined_not_repeated(self):
        task = "让小艺计算 17 加 41，只写数字，检查格式和结果。"
        raw = text_plan("计算 17 加 41，只写数字。", "exact", "58")
        raw["steps"].append(["verify", "semantic", "验收加法和输出格式"])
        with patch("cloud.ask", return_value=raw) as ask:
            plan = cloud.plan(task)
        self.assertEqual(ask.call_count, 1)
        self.assertEqual(len(plan["steps"]), 4)
        self.assertEqual(plan["mode"], "semantic")
        self.assertIn("验收加法和输出格式", plan["expect"])
        self.assertNotIn("58", plan["expect"])
        self.assertEqual(plan, cloud.validate(plan, task))

    def test_never_lose_specialist_checks_or_cross_turn_boundaries(self):
        q = "先问小艺“海水为什么是咸的？”再问“淡水呢？”分别检查回答。"
        text = [["open", "小艺"], ["type", "海水为什么是咸的？"], ["submit", "text"]]
        check = ["verify", "semantic", "解释原理"]
        next_step = [["type", "淡水呢？", "再问“淡水呢？”"], ["submit", "text"]]
        after = ["verify", "semantic", "核对和上一轮的关联"]
        raw = dict(steps=text + [check, check] + next_step + [check, after])
        with patch("cloud.ask", return_value=raw):
            plan = cloud.plan(q)
        self.assertEqual(plan["steps"], text + [check] + next_step + [check, after])
        self.assertEqual(plan["turns"], 2)
        self.assertEqual(len(raw["steps"]), 9)

    def test_untrusted_program_is_validated_before_compacting(self):
        task = "用小艺写一段歌词赏析并验收。"
        raw = text_plan("写一段歌词赏析。", "semantic", "核查")
        raw["steps"] += [raw["steps"][-1]] * 22
        with patch("cloud.ask", return_value=raw), self.assertRaises(ValueError):
            cloud.plan(task)
