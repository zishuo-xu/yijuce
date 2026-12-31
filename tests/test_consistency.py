"""Conflicting assessments and unobserved actions must not silently pass."""

import unittest
from unittest.mock import patch

from test_quality_ext import patchwork

import cloud
import recheck


class ConsistencyTests(unittest.TestCase):
    def text(self, **extra):
        v = dict(status="pass", reason="已经核对了所有结果。", quote="已完成")
        with patch("cloud.ask", return_value={**v, **extra}):
            return cloud.judge(
                "核对结果", [], {"prompt": "执行操作", "answer": "已完成"}, "semantic", "按要求实现目标"
            )

    def test_action_claim_is_not_independent_confirmation(self):
        self.assertEqual(self.text(scope="state", checks=[True])["status"], "review")
        self.assertEqual(self.text(scope="reply", checks=[True])["status"], "pass")

    def test_verdict_must_match_checks(self):
        for val in [[False], [True, False], [None], [1], ["true"], [], None]:
            self.assertEqual(self.text(checks=val)["status"], "review", val)
        self.assertEqual(self.text(status="fail", checks=[False, True])["status"], "fail")
        self.assertEqual(self.text(status="fail", checks=[True])["status"], "review")

    def test_new_state_without_independent_driver_is_blocked_pre_send(self):
        with patch(
            "cloud.ask",
            return_value={
                "scope": "state",
                "steps": [
                    ["open", "小艺"],
                    ["type", "帮我做一件事"],
                    ["submit", "text"],
                    ["verify", "semantic", "检查实际生效"],
                ],
            },
        ):
            with self.assertRaisesRegex(ValueError, "状态"):
                cloud.plan("核实系统执行")

    def test_semantic_comparison_uses_two_views_without_sharing_answers(self):
        p, n = (
            dict(status="pass", reason="画面要求全部符合。"),
            dict(status="fail", reason="缺少关键编辑效果。"),
        )
        a = patchwork()
        with patch("cloud.ask", side_effect=[p, n]) as ask:
            verdict, record = recheck.image_check(
                a, a, "应当更换背景", "review", "改背景", vision={"model": "fake"}
            )
        self.assertEqual(verdict["status"], "review")
        self.assertEqual(ask.call_count, 2)
        self.assertNotIn(p["reason"], str(ask.call_args_list[-1].args[1]))
        self.assertEqual(record["visual"]["status"], "review")
        self.assertEqual(len(record["visual"]["observations"]), 2)
        self.assertNotEqual(ask.call_args_list[0].args[0], ask.call_args_list[1].args[0])

    def test_same_label_with_conflicting_observations_still_abstains(self):
        a = patchwork()
        first = dict(
            status="fail", reason="目标变化未实现。", change=False, preservation=True, quality=True
        )
        second = dict(
            status="fail", reason="主体变化已实现但有瑕疵。", change=True, preservation=True, quality=False
        )
        with patch("cloud.ask", side_effect=[first, second]):
            v = cloud.compare_edit({}, {"prompt": "处理样图"}, a, a)
        self.assertEqual(v["status"], "review")

    def test_claimed_local_edit_needs_changes_in_the_right_region(self):
        a = patchwork()
        b = a.copy()
        b.paste((25, 70, 218), (60, 53, 116, 88))
        base = dict(
            status="pass", reason="局部变化满足图中要求。", change=True, preservation=True, quality=True
        )
        for location, target in [([1], "pass"), ([9], "review"), ([], "review"), (["1"], "review")]:
            with patch("cloud.ask", return_value=dict(**base, regions=location)):
                v = cloud.compare_edit({}, {"prompt": "核对指定对象变更"}, a, b)
            self.assertEqual(v["status"], target, location)
        with patch("cloud.ask", return_value=dict(**base, regions=[1])):
            self.assertEqual(
                cloud.compare_edit({}, {"prompt": "核对指定对象变更"}, a, a)["status"], "review"
            )
