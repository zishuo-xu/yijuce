"""A partial result must not turn an unsupported requirement into a pass."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import ImageOps
from test_context_image import ASK, EDIT, PLAN, TASK
from test_foreground import StateStub, plan
from test_quality_ext import patchwork

import agentui
import cloud
import engine
import recheck


class CheckedHandoff(unittest.TestCase):
    @staticmethod
    def program(quote, target="时钟"):
        raw = plan(target)
        raw["steps"][1].append(quote)
        raw["steps"][1:1] = [
            ["type", "六乘七是多少"],
            ["submit", "text"],
            ["verify", "semantic", "核实乘积"],
        ]
        return raw

    def test_separate_prior_verification_from_the_actual_command(self):
        for target, quote in [
            ("时钟", "核对乘积无误后，再让小艺调出时钟"),
            ("计算器", "确认结果正确之后请它唤起计算器"),
            ("时钟", "检查答案，接下来请小艺开启时钟"),
            ("计算器", "核实后，下一步帮我启动计算器"),
        ]:
            task = "先问六乘七是多少，" + quote + "，核实前台应用。"
            raw = self.program(quote, target)
            with self.subTest(quote=quote):
                p = cloud.validate(raw, task)
                self.assertEqual(cloud.validate(p, task), p)
                self.assertEqual(p["steps"], raw["steps"])
                self.assertEqual(p["turns"], 2)

    def test_translation_markers_keep_quoted_commands_in_text_scope(self):
        for introduction in ("中译德", "意译", "给出译文"):
            task = f"{introduction}练习，待译短句是「调出时钟」，核对德语意思。"
            p = {
                "steps": [
                    ["open", "小艺"],
                    ["type", "把调出时钟翻成德语"],
                    ["submit", "text"],
                    ["verify", "semantic", "核对意思"],
                ]
            }
            with self.subTest(introduction=introduction):
                self.assertEqual(cloud.validate(p, task)["mode"], "semantic")
                with self.assertRaises(ValueError):
                    cloud.validate(plan("时钟"), task)
                p["steps"][1][1] = "调出时钟"
                with self.assertRaises(ValueError):
                    cloud.validate(p, task)

    def test_a_check_or_unrelated_phrase_cannot_authorize_a_launch(self):
        for clause, quote in [
            ("确认它有没有打开时钟", "打开时钟"),
            ("核对结果后请它启动时钟", "核对结果"),
            ("核对结果后请它启动时钟", "先问六乘七"),
            ("请它复述核对结果后请它启动时钟", "核对结果后请它启动时钟"),
            ("核对结果后不要启动时钟", "启动时钟"),
            ("如果有误再启动时钟", "再启动时钟"),
            ("核对结果后请它启动计算器", "请它启动计算器"),
        ]:
            task = "先问六乘七是多少，" + clause + "，核实前台应用。"
            with self.subTest(quote=quote, task=task), self.assertRaises(ValueError):
                cloud.validate(self.program(quote), task)
        task = "先问六乘七是多少，确认结果无误后再打开时钟。"
        p = self.program("再打开时钟")
        del p["steps"][3]
        with self.assertRaises(ValueError):
            cloud.validate(p, task)

    def test_planner_cannot_skip_the_first_turn_or_promote_a_question(self):
        for task in (
            "先问小艺一个算术问题，核实答案正确后叫它启动时钟。",
            "先问下小艺树叶为什么变黄，然后让小艺打开时钟。",
            "核实是否已经打开时钟。",
            "如果答错了就打开时钟。",
        ):
            with self.subTest(task=task), self.assertRaises(ValueError):
                cloud.validate(plan("时钟"), task)

    def test_undecided_first_turn_never_triggers_the_next_app(self):
        quote = "再请小艺启动时钟"
        task = "先问六乘七是多少，检查结果，" + quote + "，核对前台。"
        for verdict in ("pass", "fail", "review"):
            with (
                self.subTest(verdict=verdict),
                tempfile.TemporaryDirectory() as tmp,
                patch.object(engine, "REPORTS", Path(tmp) / "reports"),
                patch.object(engine, "SAMPLES", Path(tmp) / "samples"),
            ):
                runner = engine.Runner(
                    driver_factory=StateStub,
                    planner_fn=lambda *a: self.program(quote),
                    judge_fn=lambda *a: dict(status=verdict, reason="核对第一个问题。"),
                )
                rid = runner.start(dict(task=task, execute=True))
                runner.worker.join(3)
                job = json.loads((engine.REPORTS / rid / "run.json").read_text())
                self.assertEqual(job["status"], verdict, job.get("reason"))
                self.assertEqual(len(job["turns"]), 2 if verdict == "pass" else 1)
                self.assertEqual("recovery" in job, verdict == "pass")
                self.assertEqual(sum(x["action"] == "type" for x in job["trace"]), len(job["turns"]))


class PassageCoverage(unittest.TestCase):
    @staticmethod
    def raw(prompt):
        return {
            "steps": [
                ["open", "小艺"],
                ["type", prompt],
                ["submit", "text"],
                ["verify", "semantic", "核对回复是否达标"],
            ]
        }

    def test_an_output_instruction_must_not_disappear_behind_its_material(self):
        for label in ("原文：", "素材:", "输入材料："):
            passage = "长庚桥今日七时恢复通行。"
            q = "让小艺只需返回地名，验收地名是否准确。" + label + passage
            with self.subTest(label=label):
                with self.assertRaisesRegex(ValueError, "只有原始素材"):
                    cloud.validate(self.raw(passage), q)
                fixed = self.raw("只需返回地名。" + passage)
                with patch("cloud.ask", side_effect=[self.raw(passage), fixed]) as ask:
                    self.assertEqual(cloud.plan(q)["prompt"], fixed["steps"][1][1])
                    self.assertEqual(ask.call_count, 2)
                with (
                    patch("cloud.ask", return_value=self.raw(passage)) as ask,
                    self.assertRaises(ValueError),
                ):
                    cloud.plan(q)
                self.assertEqual(ask.call_count, 2)

    def test_raw_questions_and_deliberate_verbatim_inputs_remain_valid(self):
        prompt = "五加六等于多少？"
        for goal in ("原样输入以下原文，检查回复是否正确。原文：", "让小艺回答这个问题。文本："):
            self.assertEqual(cloud.validate(self.raw(prompt), goal + prompt)["prompt"], prompt)


class Scope(unittest.TestCase):
    def test_a_shorter_return_verb_cannot_hide_a_complete_evidence_word(self):
        for noun in ("回复", "回答"):
            good = f"请小艺开启时钟，仅看{noun}不算，检查前台，回小艺。"
            with self.subTest(noun=noun):
                self.assertEqual(cloud.validate(plan("时钟"), good)["expect"], "时钟")
                with self.assertRaises(ValueError):
                    cloud.validate(plan("时钟"), good + "请观察按钮颜色。")

    def test_a_focused_window_cannot_prove_internal_app_work(self):
        for target in ("时钟", "计算器"):
            for extra in (
                "，点某个标签。",
                "，检查页面有没有显示XYZ。",
                "，找出第三个选项的名字。",
                "，滑动一屏。",
                "，核对页面右上方图标的颜色。",
                "，再启动" + target,
                "，确认里面的结果。",
            ):
                with self.subTest(target=target, extra=extra), self.assertRaises(ValueError):
                    cloud.validate(plan(target), "请小艺打开" + target + extra)

    def test_repeating_a_destination_as_evidence_is_not_a_second_command(self):
        for target in ("时钟", "计算器"):
            for phrase in (
                "请小艺把{}叫出来，确认前台应用。",
                "打开{}，核实是否跳到{}，再回到小艺。",
                "请小艺调出{}，核对前台是不是{}。",
            ):
                task = phrase.format(target, target)
                v = cloud.validate(plan(target), task)
                self.assertEqual(cloud.validate(v, task)["expect"], target)

    def test_do_not_do_a_second_action_or_enter_another_app(self):
        for q in (
            "启动时钟，再打开时钟",
            "打开时钟后帮我返回设置",
            "先打开时钟再启动计算器",
            "不要帮我打开时钟",
        ):
            with self.subTest(q=q), self.assertRaises(ValueError):
                cloud.validate(plan("时钟"), q)

    def test_honour_clipboard_opt_out_for_a_specialized_composer(self):
        d = Mock()
        with (
            patch.dict("os.environ", {"XY_DISABLE_PASTE": "1"}),
            self.assertRaisesRegex(RuntimeError, "剪贴板"),
        ):
            agentui.fill(d, [], "仅作测试", "小艺修图")
        d.shell.assert_not_called()
        d.tap.assert_not_called()


class ReplayAlignment(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def evaluate(self, steps, observed, **fields):
        j = {
            "id": "example",
            "task": TASK
            if fields.get("context_image")
            else "在普通对话先提问，随后追问，核对第二轮只答甲。",
            "status": "pass",
            "plan": {"steps": steps, **fields},
            "turns": observed,
        }
        (self.root / "run.json").write_text(json.dumps(j))
        return recheck.evaluate(self.root)

    def test_history_is_indexed_by_submissions_not_number_of_checks(self):
        steps = [
            ["open", "小艺"],
            ["type", "第一问"],
            ["submit", "text"],
            ["type", "追问", "随后"],
            ["submit", "text"],
            ["verify", "exact", "甲"],
            ["verify", "contains", "甲"],
        ]
        rows = [
            dict(kind="text", prompt="第一问", answer="乙"),
            dict(kind="text", prompt="追问", answer="甲"),
        ]
        result = self.evaluate(steps, rows)
        self.assertEqual(result["status"], "pass")
        self.assertEqual([x["turn"] for x in result["checks"]], [2, 2])
        rows[1]["answer"] = "乙"
        self.assertEqual(self.evaluate(steps, rows)["status"], "fail")

    def test_refuse_missing_or_foreign_previous_turn(self):
        steps = [
            ["open", "小艺"],
            ["type", "序言"],
            ["submit", "text"],
            ["type", "追问", "随后"],
            ["submit", "text"],
            ["verify", "exact", "甲"],
        ]
        for first in (
            None,
            {},
            dict(prompt="昨天", kind="text", answer="无"),
            dict(prompt="序言", kind="text", answer=""),
        ):
            rows = [first, dict(kind="text", prompt="追问", answer="甲")]
            self.assertEqual(self.evaluate(steps, rows)["status"], "review")

    def test_photo_pair_requires_original_reference_and_two_confirmed_turns(self):
        image = patchwork()
        image.save(self.root / "generated.png")
        ImageOps.grayscale(image).convert("RGB").save(self.root / "result.png")
        rows = [
            dict(prompt=ASK, kind="image", has_image=False, preview="generated.png", observed=True),
            dict(
                prompt=EDIT,
                kind="image",
                has_image=False,
                source_turn=1,
                preview="result.png",
                observed=True,
                wait=3,
            ),
        ]
        self.assertEqual(self.evaluate(PLAN, rows, context_image=True)["status"], "pass")
        for idx, key, value in [
            (0, "has_image", True),
            (0, "has_image", None),
            (1, "has_image", None),
            (1, "observed", False),
            (1, "preview", "previous.png"),
            (0, "observed", 1),
            (1, "observed", 1),
        ]:
            altered = [x.copy() for x in rows]
            altered[idx][key] = value
            with self.subTest(key=key, value=value):
                self.assertEqual(self.evaluate(PLAN, altered, context_image=True)["status"], "review")


class RequiredChecks(unittest.TestCase):
    def test_recovery_is_a_requirement_if_explicit_in_task(self):
        import foreground

        for task in (
            "请小艺调出计算器，最后回到小艺。",
            "打开时钟，核验前台后再回来。",
            "请小艺调出时钟，核对后返回。",
        ):
            with self.subTest(task=task):
                self.assertEqual(foreground.return_check(task, {"ok": False})["status"], "review")
                self.assertEqual(foreground.return_check(task, {"ok": True})["status"], "pass")
                self.assertEqual(foreground.return_check(task, None)["status"], "review")
        self.assertIsNone(foreground.return_check("请小艺打开时钟", {"ok": False}))

    def test_cannot_verify_scene_with_text_alone_or_missing_reference(self):
        turn = dict(prompt="这张图片中有什么？", kind="text", has_image=True, answer="有两只猫")
        answer = dict(status="pass", quote="两只猫", reason="已经根据照片确认有两只猫。", checks=[True])
        goal = "把图给小艺，问这张图中有什么，核验是否符合图片。"
        for extra in ({}, {"reference_quote": "照片上有两只猫"}, {"reference_quote": "是否符合图片"}):
            with patch("cloud.ask", return_value={**answer, **extra}):
                self.assertEqual(cloud.judge(goal, [], turn, "semantic", "检查内容")["status"], "review")

    def test_reference_path_allows_user_supplied_facts_only(self):
        turn = dict(prompt="这张图片中有什么？", kind="text", has_image=True, answer="有两只猫")
        answer = dict(
            status="pass",
            quote="两只猫",
            reason="数量和主体与参考相符。",
            checks=[True],
            reference_quote="两只猫",
            reference_match="两只猫",
        )
        goal = "问问图上有什么，核对答案与两只猫一致。"
        with patch("cloud.ask", return_value=answer):
            self.assertEqual(cloud.judge(goal, [], turn, "semantic", "检查内容")["status"], "pass")

    def test_replay_keeps_foreground_success_but_flags_unknown_return(self):
        import tempfile

        from test_foreground import proof

        import foreground

        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            task = "让小艺启动计算器，检查前台，返回小艺。"
            j = dict(
                id="offline",
                status="pass",
                task=task,
                plan=plan(),
                turns=[dict(kind="state", prompt="打开计算器", observed=True, foreground=proof())],
                recovery={"ok": False},
            )
            self.assertEqual(foreground.evaluate(j["turns"][0]["foreground"], "计算器")["status"], "pass")
            (p / "run.json").write_text(json.dumps(j))
            result = recheck.evaluate(p)
            self.assertEqual(result["status"], "review")
            self.assertEqual([x["status"] for x in result["checks"]], ["pass", "review"])
