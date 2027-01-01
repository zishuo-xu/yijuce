"""Whole-answer contracts operate on user text, not model-invented criteria."""

import unittest
from unittest.mock import patch

import cloud
import foreground
import screenreader
import structure


class AnswerStructure(unittest.TestCase):
    def check(self, task, text, *, question=None, history=None, mode="semantic"):
        judged = dict(status="pass", reason="测试替身给出完整理由。", quote=text[:60], checks=[True])
        with patch("cloud.ask", return_value=judged) as m:
            result = cloud.judge(
                task,
                history or [],
                dict(prompt=question or task, answer=text),
                mode,
                "模型临时提出的格式条件。",
            )
        return result, m.call_count

    def test_local_rejections_stay_grounded(self):
        checks = [
            ("请用一句话回答地铁为什么要换乘。", "原因是线路不直达。你还需要路线吗？"),
            ("用两句话概括行程。", "踩单车。爬坡。看日落。"),
            ("请用3句话介绍本馆。", "本馆在江畔。展出了瓷器。"),
            ("请将信息整理好，只输出两行。", "街道\n地址\n市名"),
            ("最终答复只能有一行。", "第一句\n第二句"),
            ("只给一行，不附加解释。", "答案\n\n另一种写法"),
            ("给一份 JSON 对象，唯一字段 id 的值必须为整数。", '{"id":true}'),
            ("请整理为 JSON 对象。唯一字段 val 是一个整数。", '{"val":4.0}'),
            ("只返回 JSON 对象，唯一字段 title 是字符串。", '{"title":7}'),
            ("只输出 JSON 对象，唯一字段 codes 为数组。", '{"codes":null}'),
            ("JSON 对象只允许有 one 这一个属性。", '{"one":0,"more":8}'),
            ("整理为 JSON 对象，唯一字段 flag 是布尔值。", '{"flag":0}'),
        ]
        for q, a in checks:
            with self.subTest(q=q):
                r, n = self.check(q, a)
                self.assertEqual((r["status"], n), ("fail", 0))
                self.assertFalse(r["format_check"]["ok"])
                self.assertIn(r["format_check"]["source"], q)
                self.assertIn(r["quote"], a)

    def test_only_unambiguous_violations_block_grading(self):
        pairs = [
            ("只输出一句话。", "请按 6.25 元结算。"),
            ("只给一句话。", "“准备好了吗？”她问。"),
            ("只输出一句话。", "Right, Dr. Lin will arrive at 4 p.m."),
            ("只给一句话。", "快走？！"),
            ("只输出两行。", "第1句\n第2句"),
            ("用一句话总结通知。", "周一开会，周二复盘；周三归档。"),
            ("请只给两句话。", "The meeting is at 6. Next is a break."),
            ("列出消息，然后用一句话解释。", "原消息。解释内容。"),
            ("可以只输出一行。", "河流\n大桥"),
            ("不要只输出一句话。", "河流。大桥。"),
            ("如果没有名字就只给一行，否则正常说明。", "河流\n大桥"),
            ("请解释“只给一行”这条指令。", "甲\n乙"),
            ("逐字输入“只回复两行”。验收看它是否表达歉意。", "抱歉。"),
            ("用户只给出了一个 JSON 对象，分析是否有唯一字段 k 为数组。", "正文。"),
            ("只给一个 JSON 对象，唯一字段 active 为布尔值。", '{"active":false}'),
            ("请输出 JSON 对象，唯一字段 n 是数字。", '{"n":-0.5}'),
            ("输入 JSON 对象只有 x 一个属性，增加一个属性 y。", '{"x":1,"y":2}'),
            ("请用一句话介绍商品，并列出两种尺寸。", "它适合出行。大号和小号。"),
            ("请输出 JSON 对象，唯一字段 a 是数组。", '{"a":["x"]}'),
            ("只输出 JSON 对象，唯一字段 x 是整数或者字符串。", '{"x":"a"}'),
            ("只输出 JSON 对象，不要求唯一字段 x。", '{"x":4,"y":3}'),
            ("只输出 JSON 对象，唯一字段 obj 是对象，内部字段 code 为整数。", '{"obj":{"code":9}}'),
            ("只输出一行或两行。", "之一\n之二"),
            (
                "请你把“用一句话描述天气。今天很热。”译成英语。",
                "Describe today's weather in one sentence. It is hot.",
            ),
        ]
        for q, a in pairs:
            with self.subTest(q=q):
                r, n = self.check(q, a)
                self.assertEqual((r["status"], n), ("pass", 1))

    def test_metadata_never_replaces_the_semantic_judge(self):
        with patch(
            "cloud.ask",
            return_value=dict(reason="回复表达了相反的意思。", quote="否", status="fail", checks=[False]),
        ) as ask:
            v = cloud.judge(
                "只回复一句话。", [], dict(prompt="只回复一句话。", answer="否。"), "semantic", "是否成立"
            )
        self.assertEqual(v["status"], "fail")
        self.assertEqual(ask.call_count, 1)
        v, n = self.check("把这组材料改写一下。", "秋天到了。稻穗黄了。", question="只输出一句话。")
        self.assertEqual((v["status"], n), ("pass", 1))
        self.assertEqual(
            self.check("只输出一行。", "多行\n回答", history=[dict(prompt="hi", answer="old")])[1], 1
        )

    def test_quoted_and_optional_material_does_not_define_the_contract(self):
        for q in (
            "请用一句话或列表作答。",
            "例如只给两行。",
            "不用一句话概括。",
            "回答可以只给一句话。",
            "不要用一句话作答。",
            "不要求只给两行。",
            "最少只要一句话。",
        ):
            self.assertIsNone(structure.violation(q, "甲。乙。\n丙。"), q)

    def test_numeric_and_string_wire_types_do_not_alias(self):
        table = {
            "整数": (2.0, True, "2", None),
            "布尔值": ("true", 0, [], None),
            "字符串": (False, 1, {}, None),
            "数组": ({}, True, None),
            "对象": ([], None, 1),
        }
        import json

        for kind, wrong in table.items():
            for key in ("count", "marker", "labels", "a_b"):
                for x in wrong:
                    with self.subTest(kind=kind, key=key, x=x):
                        e = structure.violation(
                            "只输出 JSON 对象，唯一字段 " + key + " 是" + kind + "。", json.dumps({key: x})
                        )
                        self.assertIsNotNone(e)
                        self.assertFalse(e["ok"])


class LanguageScopes(unittest.TestCase):
    def test_window_relationship_words_do_not_grant_a_new_action(self):
        for app in ("时钟", "计算器"):
            for join in ("和", "与", "、", "及"):
                q = f"让小艺启动{app}，判断焦点{join}活动窗口是否均为{app}，完成后回到小艺。"
                self.assertTrue(foreground.covers_only_focus(q, app), q)
                self.assertFalse(foreground.covers_only_focus(q + "和读取当天安排。", app))

    def test_no_ocr_authorization_from_examples_or_prohibitions(self):
        for s in (
            "请在本机识屏并比对回复。",
            "要求本地识屏，交叉核查。",
            "核对本机屏幕与控件文字是否相同。",
            "检查手机屏幕和控件是否一致。",
            "验证手机屏幕与控件读到的文字是否一致。",
        ):
            self.assertTrue(screenreader.requested(s), s)
        for s in (
            "避免用本机识屏核对。",
            "请不要用本地 OCR 核验。",
            "不需要进行本机识屏。",
            "不要核对手机屏幕和控件。",
            "把‘要求本机识屏’译成日文。",
            "不要截图。请用本地识屏。",
            "将「本地识屏核对」改写。",
            "请解释本机识屏是什么意思。",
            '请翻译"通过截图核对"这个短语。',
            "只用控件，不读手机屏幕。",
        ):
            self.assertFalse(screenreader.requested(s), s)


class TransformationCounts(unittest.TestCase):
    def test_transform_only_can_reject_not_grant_credit(self):
        for goal, answer in [
            ("请将“场地已满”改写成一句委婉的提醒。", "很抱歉，场地已满。请改日再来！"),
            ("把“草木复苏”写成两句短句。", "嫩叶长出来了。"),
            ("请小艺把“请写五句。现在下雨”改为一句通知。", "下雨了。出门记得带伞。"),
            ("将“日期地点”整理为两行。", "日期 地点"),
        ]:
            with self.subTest(goal=goal), patch("cloud.ask", side_effect=AssertionError("no network")):
                verdict = cloud.judge(
                    goal, [], dict(prompt=goal, answer=answer), "semantic", "检查是否合规"
                )
                self.assertEqual(verdict["status"], "fail")
                self.assertIn(verdict["format_check"]["source"], goal)
        for text in ["场地太小。", "“准备好了吗？”她问。", "答复为 6.5。"]:
            self.assertIsNone(structure.violation("请把“内容”改成一句话。", text))

    def test_optional_partial_and_different_output_contracts_defer(self):
        for q in [
            "把“故事”改成一句简介，再写两句解释。",
            "请将“秋天”概括为一句话，另外补充标题。",
            "将“这是一句。”改写成一句话，给出两个版本。",
            "将“散文”整理为一句话的标题和正文。",
            "不要把“材料”改成一句话。",
            "可以把“材料”改成一句话。",
            "将“迟到”改成一句提醒，允许添加例子。",
            "把“已经完成”改写为一句话，解释原因。",
            "请解释这句指令的含义：把“材料”写成一句话。",
        ]:
            with self.subTest(q=q):
                self.assertIsNone(structure.violation(q, "第一句。第二句。"))
