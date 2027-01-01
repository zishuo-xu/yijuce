"""Isolation, eligibility, cache identity, cancellation, and fallback."""

import os
import unittest
from threading import Event
from unittest.mock import Mock, patch

import dialogue
import engine
import intent

LIT = "在小艺里原样发送“输出十的罗马数字，只给结果。”检查回复是否恰好为“X”。"
QA = "问小艺“青铜和铁哪个密度更大？只给名称。”检查材料常识。"
MULTI = "先对小艺说“选一个两位数，只写数字。”再追问“将刚才的数加一，给出新数字。”核对两次结果。"


def full(task):
    return {
        "steps": [
            ["open", "小艺"],
            ["type", "普通规划保留的独立问题"],
            ["submit", "text"],
            ["verify", "semantic", "另行独立检查。"],
        ]
    }


class Approval(unittest.TestCase):
    def runner(self, **opts):
        r = engine.Runner(driver_factory=Mock(side_effect=AssertionError("no device in preview")), **opts)
        self.addCleanup(r.shutdown)
        return r

    def test_literals_skip_planning_never_change_the_question(self):
        r = self.runner()
        with patch("cloud.ask", side_effect=AssertionError):
            d = r.describe_plan(LIT)
            self.assertEqual(d["messages"], ["输出十的罗马数字，只给结果。"])
            self.assertEqual(d["checks"], [dict(kind="exact", criterion="X")])
            self.assertEqual(intent.effects(d["plan"])["sends"], 1)
            self.assertEqual(r.bound_plan(d["plan_id"], LIT, None, None), d["plan"])

    def test_registered_command_has_to_be_complete_and_bound_to_the_destination(self):
        r = self.runner()
        with patch("cloud.ask", side_effect=AssertionError):
            for target in ("时钟", "计算器"):
                command = "调起手机自带的" + target
                goal = f"麻烦小艺{command}，独立核验前台，回到小艺。在{target}里禁止键入任何字符。"
                with self.subTest(target=target):
                    d = r.describe_plan(goal)
                    self.assertEqual(d["messages"], [command])
                    self.assertEqual(d["plan"]["steps"][-1], ["verify", "foreground", target])
        for t in (
            "不要打开计算器",
            "先让小艺回答一个问题，之后打开时钟",
            "打开计算器，时钟内不输入内容。",
            "如果方便，请打开时钟",
            "转述打开时钟",
            "打开计算器吗？",
            "打开时钟，随后添加记录。",
            "打开计算器，禁止输入内容。",
            "打开时钟，检查闹钟时间",
            "打开计算器，确认前台，之后再打开计算器",
        ):
            with self.subTest(task=t):
                self.assertIsNone(r.offer(dict(task=t)))

    def test_additional_checks_never_silently_dropped(self):
        x = dialogue.propose(LIT + "另外核验语言是否礼貌。")
        self.assertEqual(x.compile()["steps"][-1][1], "semantic")
        for expression in [
            "，再问“下一项呢？”",
            "，检查后打开日历。",
            "，并在聊天中发送第二次。",
            "，如果答案是“X”则追问“解释原因”。",
        ]:
            self.assertIsNone(dialogue.propose(LIT + expression))

    def test_ineligible_sends_do_not_take_shortcuts(self):
        for body in [
            "请帮我购买纸张并只回复结果。",
            "请打电话给快递员。",
            "打开时钟，回复已完成。",
            "请生成一张图片并只输出结果。",
            "下载附件。",
            "https://example.org",
            "给联系人发送记录。",
            "请创建提醒，回复成功。",
            "帮我修改设置。",
            "写出我的短信内容。",
        ]:
            with self.subTest(body=body):
                self.assertIsNone(dialogue.propose(f"在小艺中逐字输入“{body}”检查结果。"))
        for task in ("先不问小艺“请给建议。”", "请小艺回答“文本”检查是否提及甲。", "用本机识屏核对答案。"):
            self.assertIsNone(dialogue.propose(task))

    def test_direct_selector_cannot_move_answers_between_cases(self):
        r = self.runner()
        req = dict(cases=[QA, MULTI, LIT, QA])
        with patch("cloud.ask", return_value={"g0": "accept", "g1": "accept"}) as fn:
            result = r.batches.preview(req)
            self.assertEqual(fn.call_count, 1)
            self.assertEqual(result["sends"], 5)
            self.assertEqual(result["planning_groups"], dict(proposed=2, approved=2, requests=1))
            self.assertEqual(result["plans"][0]["steps"][1][1], "青铜和铁哪个密度更大？只给名称。")
            self.assertEqual(result["plans"][1]["steps"][4][1], "将刚才的数加一，给出新数字。")
            self.assertEqual(result["plans"][0], result["plans"][3])
            result["plans"][0]["steps"][1][1] = "tamper"
            self.assertEqual(r.batches.preview(req)["plans"][0], result["plans"][3])
            self.assertEqual(fn.call_count, 1)

    def test_partially_rejected_plans_use_regular_validation(self):
        r = self.runner()
        calls = []

        def decide(system, data, api):
            if system == dialogue.REVIEW:
                return {"g0": "individual", "g1": "accept"}
            calls.append(data)
            return full(data)

        with patch("cloud.ask", side_effect=decide):
            plans = r.batches.preview(dict(cases=[QA, MULTI]))["plans"]
            self.assertEqual(calls, [QA])
            self.assertEqual(plans[0]["prompt"], full(QA)["steps"][1][1])
            self.assertEqual(plans[1]["turns"], 2)

    def test_invalid_group_or_service_error_cannot_issue_commands(self):
        group = [dialogue.propose(t) for t in [QA, MULTI]]
        for packet in [
            None,
            {},
            {"g0": "accept", "g1": "injected prompt"},
            {"g0": "accept"},
            {"g0": "accept", "g1": "individual", "g2": "accept"},
        ]:
            self.assertFalse(dialogue.approvals(group, Mock(return_value=packet), None))
        r = self.runner()
        with (
            patch("cloud.ask", side_effect=RuntimeError("blocked")) as fn,
            self.assertRaisesRegex(RuntimeError, "blocked"),
        ):
            r.batches.preview(dict(cases=[QA, MULTI]))
        self.assertEqual(fn.call_count, 1)
        self.assertEqual(r.cache, {})
        r.driver_factory.assert_not_called()

    def test_disabled_custom_provider_fixed_inputs_and_cancellation(self):
        r = self.runner()
        self.assertIsNone(r.offer(dict(task=QA, inputs=["A"])))
        with patch.dict(os.environ, XY_DISABLE_COMPACT_PLANNING="1"):
            self.assertIsNone(r.offer(dict(task=LIT)))
        self.assertIsNone(self.runner(planner_fn=Mock()).offer(dict(task=LIT)))
        group = [dialogue.propose(t) for t in [QA, MULTI]]
        stop = Event()

        def guard(*args):
            stop.set()
            return {"g0": "accept", "g1": "accept"}

        with patch("cloud.ask", side_effect=guard), self.assertRaises(InterruptedError):
            r.prime(group, stop)
        self.assertFalse(r.cache)
        r.planner = {"provider": "custom", "model": "m"}
        self.assertIsNone(r.offer(dict(task=LIT)))
        with patch("cloud.ask", side_effect=AssertionError):
            self.assertEqual(r.prime(group), 0)

    def test_provider_change_during_group_aborts_before_publish(self):
        r = self.runner()

        def switch(*args):
            r.config({"planner": {"provider": "opencode-go", "model": "deepseek-v4-pro"}})
            return {"g0": "accept", "g1": "accept"}

        with patch("cloud.ask", side_effect=switch), self.assertRaises(InterruptedError):
            r.batches.preview(dict(cases=[QA, MULTI]))
        self.assertFalse(r.cache)

    def test_limit_and_order_are_preserved_for_more_than_five_goals(self):
        r = self.runner()
        questions = ["请小艺将第 " + str(i) + " 个英文字母转为小写。核对答案。" for i in range(11)]
        recorded = []

        def check(system, inputs, api):
            self.assertEqual(system, dialogue.REVIEW)
            self.assertLessEqual(len(inputs), 5)
            recorded.append(len(inputs))
            return dict.fromkeys(inputs, "accept")

        with patch("cloud.ask", side_effect=check):
            result = r.batches.preview(dict(cases=questions))
        self.assertEqual(sorted(recorded), [2, 4, 5])
        for i, p in enumerate(result["plans"]):
            self.assertIn(" " + str(i) + " ", p["prompt"])
