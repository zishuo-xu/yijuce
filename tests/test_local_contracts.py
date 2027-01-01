"""Lossless local binding, ambiguity fallbacks, and independent checks."""

import os
import unittest
from unittest.mock import patch

import test_toolbar as fixtures
from test_decisions import TASK
from test_toolbar import clean

import cloud
import dialogue
import engine
import navigator
import surface


class Bind(unittest.TestCase):
    def setUp(self):
        self.r = engine.Runner()
        self.addCleanup(self.r.shutdown)

    def test_quoted_choices_are_exactly_the_same_program_in_batch_and_preview(self):
        with patch("cloud.ask", side_effect=AssertionError):
            p = self.r.preview(TASK)
            self.assertTrue(p["conditional"])
            self.assertEqual(
                p["steps"][4], ["choose", "鹅", "把它的名字翻译为法语。", "鹿", "用它组一个词。"]
            )
            self.assertEqual(self.r.batches.preview({"cases": [TASK]})["plans"], [p])
            r = self.r.preview("问小艺“把浅灰色的英文翻译写成大写。”检查答案。")
            self.assertEqual(r["prompt"], "把浅灰色的英文翻译写成大写。")
            self.assertEqual(r["steps"][-1][1], "semantic")

    def test_eligibility_requires_complete_input_boundaries_and_no_other_actions(self):
        for s in [
            "请不要" + TASK,
            "先检查首页再" + TASK,
            TASK + "并听写一段录音，打开页面。",
            TASK.replace("若回答", "若答案含"),
            TASK.replace("如果回复", "别如果回复"),
            TASK.replace("用它组一个词。", "给某人打电话。"),
            TASK.replace("用它组一个词。", "发给朋友。"),
            TASK + "否则再发“可以不选”。",
            TASK + "最后清空上下文。",
            TASK + "最后修改设置。",
            TASK + "然后输入“新的问题”。",
            TASK + "如果不对就换一个应用。",
        ]:
            with self.subTest(s=s):
                self.assertIsNone(self.r.offer(dict(task=s)))
        for k in ("inputs", "sample", "visual", "auto_import", "demonstration"):
            self.assertIsNone(self.r.offer(dict(task=TASK, **{k: True})))
        with patch.dict(os.environ, XY_DISABLE_COMPACT_PLANNING="1"):
            self.assertIsNone(self.r.offer(dict(task=TASK)))

    def test_intermediate_equation_must_be_a_verbatim_bound_question(self):
        question = "计算 83 × 4 + 7，只给整数。"
        goal = f"先问小艺“{question}”接着问“再加十呢？”检查结果。"

        def send(q, answer):
            t = cloud.assessment_turn(goal, dict(prompt=q, answer=answer, has_image=False), [])
            return cloud.judge(q, [], t, "semantic", "独立求解")

        with patch("cloud.ask", side_effect=AssertionError):
            self.assertEqual(send(question, "339")["status"], "pass")
            self.assertEqual(send(question, "340")["status"], "fail")
        with patch(
            "cloud.ask",
            return_value=dict(scope="reply", quote="7", reason="需要人工检查内容。", checks=[None]),
        ) as remote:
            self.assertEqual(send(question.replace("83", "0"), "7")["status"], "review")
            remote.assert_called_once()

    def test_unrelated_prompt_cannot_donate_a_format(self):
        goal = "先问小艺“只写数字。”接着问“详细解释。”检查答案。"
        current = cloud.assessment_turn(
            goal, dict(prompt="详细解释。", answer="说明文字。", has_image=False), []
        )
        with patch(
            "cloud.ask",
            return_value=dict(scope="reply", quote="说明", reason="有对应的文字内容。", checks=[True]),
        ) as fn:
            self.assertEqual(
                cloud.judge(
                    goal, [dict(prompt="只写数字。", answer="74")], current, "semantic", "独立检查"
                )["status"],
                "pass",
            )
            self.assertEqual(fn.call_count, 1)

    def test_explicit_stop_only_and_unknown_or_missing_conditions(self):
        with patch("cloud.ask", side_effect=AssertionError):
            p = self.r.preview(TASK + "不匹配时停止，不要发送追问。")
            self.assertTrue(p["conditional"])
        self.assertIsNone(dialogue.alternatives(TASK.replace("若回答", "如果它的回答中含有")))
        self.assertIsNone(dialogue.alternatives("先问小艺一首诗。如果回复“秋”，就追问“请翻译。”"))


class ActiveHint(unittest.TestCase):
    setUp = fixtures.Transfer.setUp
    capture = fixtures.Transfer.capture

    def test_a_valid_graph_hint_can_reuse_toolbars_but_not_prior_proofs(self):
        p = clean()
        target = self.step[1:]
        key = surface.project(p, target).key
        option = next(c for c in surface.project(p, target).choices if c.name == "更多菜单")
        book = self.hint.book
        book.remember(key, surface.key_for([None, sorted(target)]), option.identity)
        self.hint = navigator.Ranking(self.step, self.pool, lambda _: self.fail("no model needed"), book)
        self.assertFalse(self.hint.offer(p))
        self.assertIsNone(self.hint.future)
        token = self.capture()
        seed = token.take(self.d, self.hint, self.step)
        self.assertIsNotNone(seed)
        self.assertFalse(seed.view.hits)
        book.clear()
        self.assertFalse(self.hint.locally_ranked(seed.view))

    def test_no_unrequested_switch_between_seek_and_subpage(self):
        self.assertIsNone(self.capture().take(self.d, self.hint, ["inspect", "目录", *self.step[1:]]))


class ClauseScope(unittest.TestCase):
    def test_named_parent_and_quoted_target_are_enough_for_inspection(self):
        program = [["open", "小艺"], ["inspect", "辅助功能", "显示字幕"]]
        for t in (
            "请在小艺里点开「辅助功能」，看看「显示字幕」有没有。",
            "在小艺中进入「辅助功能」，核实「显示字幕」是否可见。",
        ):
            navigator.validate_goals(program, t, "小艺")
        for t in (
            "不要进入「辅助功能」，只看看「显示字幕」。",
            "在小艺里检查「辅助功能」和「显示字幕」。",
            "把这段话翻译成英文，进入「辅助功能」，核实「显示字幕」是否可见。",
            "进入「辅助功能」，请启用「显示字幕」。",
        ):
            with self.assertRaises(ValueError, msg=t):
                navigator.validate_goals(program, t, "小艺")

    def test_domain_in_a_literal_question_never_grants_navigation(self):
        def validate(task, question):
            navigator.validate_goals(
                [
                    ["open", "小艺"],
                    ["seek", "搜索"],
                    ["type", question],
                    ["submit", "text"],
                    ["verify", "semantic", "用语是否合适"],
                ],
                task,
                "小艺",
            )

        lead = "请在小艺里找到「搜索」入口，回到对话后再问"
        for q in ("在短信术语中，SMS 如何拼写？", "从相册这个词能否看出它的用途？"):
            validate(lead + "“" + q + "”", q)
            with self.assertRaises(ValueError):
                validate(lead + "“" + q + "”", q + "改写")
            with self.assertRaises(ValueError):
                validate(lead + q, q)
        for q in (
            "在相册里找旅行照。",
            "打开相册这个词对应的应用。",
            "从短信读一个号码。",
            "在短信术语中，从相册选择一张照片。",
        ):
            with self.assertRaises(ValueError, msg=q):
                validate(lead + "“" + q + "”", q)

    def test_foreground_ownership_and_restrictions_must_refer_to_the_same_app(self):
        import foreground

        for name in foreground.APPS:
            start = f"请打开{name}，核实焦点窗口归属于{name}，再回到小艺"
            for where in ("目标应用", name):
                task = start + f"，不要在{where}中执行其他操作。"
                self.assertEqual(foreground.bind(task).target, name)
            other = next(app for app in foreground.APPS if app != name)
            for end in (
                f"，别在{other}里做操作。",
                "，再输入数字。",
                "，不要在目标应用中执行其他操作，然后提交。",
                "，禁止返回。",
            ):
                self.assertIsNone(foreground.bind(start + end), end)
            self.assertIsNone(foreground.bind(f"打开{name}，核实前台属于{other}。"))
            self.assertIsNone(foreground.bind(f"打开{name}，核实它属于系统应用。"))
