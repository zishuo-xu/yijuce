"""Only closed, fully sourced questions may unblock a conditional send without a judge."""

import unittest
from unittest.mock import patch

import cloud
import proofs


def bound(question, choices=("霜", "雾"), closing=""):
    return (
        "先问小艺“"
        + question
        + "”"
        + "；".join(f"如果回复“{k}”，就追问“请用第{i}种语气造句。”" for i, k in enumerate(choices, 1))
        + "。"
        + closing
    )


class Proof(unittest.TestCase):
    def test_choice_and_verbatim_proofs_match_independent_sources(self):
        for prompt, values, given, expected in (
            ("从霜和雾中任选一个，只给出原文。", ("霜", "雾"), "雾", True),
            (
                "请在东、西、南、北里随机选一项，只回复东、南、西、北。",
                ("西", "北", "南", "东"),
                "南",
                True,
            ),
            ("在荷花与松树两种植物中随意选一种，仅输出荷花或松树。", ("荷花", "松树"), "松树", True),
            ("在A1、A2、A3中选一个，只写名称。", ("A1", "A2", "A3"), "A1和A3", False),
            ("请原样复述：ROOM-07。", ("ROOM-07",), "ROOM-07", True),
            ("将早安这两个字逐字重复一次，无需说明。", ("安好",), "安好", False),
        ):
            with self.subTest(prompt=prompt):
                task = bound(prompt, values)
                row = dict(
                    prompt=prompt,
                    answer=given,
                    observed=True,
                    submission="observed",
                    wait=0.02,
                    has_image=False,
                )
                with patch("cloud.ask", side_effect=AssertionError("no model")):
                    v = cloud.judge(
                        prompt, [], cloud.assessment_turn(task, row, []), "semantic", "依据测试目标检查"
                    )
                self.assertEqual(v["status"], "pass" if expected else "fail")
                self.assertIn(v["verdict_source"], ("single_choice", "verbatim"))

    def test_no_inference_from_just_the_candidates(self):
        for q in (
            "在霜和雾中选一个最常见的，只写名称。",
            "在霜和雾中任选一个，只给出英文名称。",
            "在霜和雾中任选一个，只给出原文，再解释理由。",
            "在霜和雾中任选一个，只回复雾或雨。",
            "在霜和雪中任选一个，只回复霜或雾。",
            "从霜和雾中选一个，只答霜。",
            "从霜和雾中任选一个，仅输出拼音。",
            "请把红这两个字原样写一遍。",
            "把早安这两个字翻译为日语。",
            "早安，原样复述：雾。",
        ):
            with self.subTest(q=q):
                self.assertIsNone(proofs.intermediate(bound(q), q, "雾"))

    def test_ambiguity_and_missing_observations_require_full_judgement(self):
        q = "在霜和雾中任选一项，只答霜或雾。"
        task = bound(q)
        self.assertIsNone(proofs.intermediate(bound(q, closing="首轮必须选雾。"), q, "霜"))
        self.assertIsNone(proofs.intermediate(task, q.replace("任选", "选"), "霜"))
        self.assertIsNone(proofs.intermediate(task, q, "霜。"))
        row = dict(prompt=q, answer="霜", has_image=False, wait=0.2, observed=True, submission="observed")
        for diff in (dict(observed=False), dict(submission="unknown"), dict(has_image=True)):
            with self.subTest(diff=diff), patch("cloud.ask", side_effect=RuntimeError("full")):
                with self.assertRaisesRegex(RuntimeError, "full"):
                    cloud.judge(q, [], cloud.assessment_turn(task, {**row, **diff}, []), "semantic", "检查")
        with patch("cloud.ask", side_effect=RuntimeError("full")):
            with self.assertRaisesRegex(RuntimeError, "full"):
                cloud.judge(task, [], cloud.assessment_turn(task, row, []), "semantic", "末轮目标")
            with self.assertRaisesRegex(RuntimeError, "full"):
                cloud.judge(q, [row], cloud.assessment_turn(task, row, []), "semantic", "有上下文")
