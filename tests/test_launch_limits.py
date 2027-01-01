"""Distinguish a restriction on the destination from a ban on sending."""

import unittest

from test_foreground import plan

import cloud
import foreground


class DestinationLimits(unittest.TestCase):
    def test_bound_negative_after_a_completed_launch_clause(self):
        for app in ("计算器", "时钟"):
            for term in (
                "不要在目标应用里输入任何数字。",
                "不许键入数值！",
                "请勿录入表达式。",
                "不用填写任何数字。",
            ):
                task = f"请小艺调出{app}，单独核查活跃窗口，切回小艺。" + term
                with self.subTest(task=task):
                    verified = cloud.validate(plan(app), task)
                    self.assertEqual(verified["mode"], "foreground")
                    self.assertIn(app, foreground.planning_hint(task))

    def test_deny_sending_still_wins_and_no_extra_commands(self):
        for tail in (
            "不要输入。",
            "不要输入指令。",
            "请不要发消息。",
            "不要输入公式，然后点击确认。",
            "不要输入数字但要保存。",
            "不要输入数字？",
            "请勿在小艺里输入数字。",
            "不要输入号码给联系人。",
            "禁止输入或发送。",
            "不要输入数字，再打开时钟。",
        ):
            with self.subTest(tail=tail), self.assertRaises(ValueError):
                cloud.validate(plan(), "帮我打开计算器，验证前台。" + tail)
        for task in (
            "不要打开计算器，不能输入数字。",
            "不要输入任何东西，打开计算器。",
            "翻译一下打开计算器。不要输入表达式。",
            "如果可以就打开计算器。禁止输入数值。",
        ):
            with self.subTest(task=task), self.assertRaises(ValueError):
                cloud.validate(plan(), task)
        with self.assertRaises(ValueError):
            cloud.validate(plan("计算器", "打开计算器输入数字"), "打开计算器。不要输入数字。")

    def test_a_negative_object_list_does_not_authorize_an_operation(self):
        task = "请小艺打开时钟，核实前台后返回小艺。"
        for suffix in ("禁止新增、删除或调整任何数据。", "不用更改或取消现有的设置。"):
            self.assertEqual(cloud.validate(plan("时钟"), task + suffix)["turns"], 1)
        for suffix in (
            "不删除或添加记录并提交。",
            "不取消闹钟，只修改设置。",
            "不改动或发送记录。",
            "小艺中不输入内容。",
        ):
            with self.subTest(suffix=suffix), self.assertRaises(ValueError):
                cloud.validate(plan("时钟"), task + suffix)

    def test_unknown_in_app_action_is_not_turned_into_just_a_launch(self):
        for detail in ("键入算式", "在应用内操作", "核对计时器读数", "点右下角", "查看世界时间"):
            with self.subTest(detail=detail), self.assertRaises(ValueError):
                cloud.validate(plan("时钟"), f"请打开时钟，{detail}。不要输入数字。")
