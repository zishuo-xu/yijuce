"""Hard constraints must be grounded in the user's goal, not in a planner guess."""

import unittest
from unittest.mock import patch

from test_foreground import plan as state_plan
from test_planner_resilience import text_plan

import cloud
import foreground


class Formats(unittest.TestCase):
    def verdict(self, goal, answer, *, question=None, history=None, criterion="检查结果"):
        turn = {"prompt": question or goal, "answer": answer}
        result = dict(status="pass", reason="回答完整且符合要求。", quote=answer[:32], checks=[True])
        with patch("cloud.ask", return_value=result) as ask:
            v = cloud.judge(goal, history or [], turn, "semantic", criterion)
        return v, ask.call_count

    def test_strict_structure_and_extra_text_are_checked_before_grading(self):
        cases = [
            ("将素材整理成数据，只输出一个合法的 JSON 对象。", '{"x":2,"x":4}'),
            ("将素材整理成数据，仅返回 JSON 对象。", '{"x":2,}'),
            ("只给出一个 JSON 数组，不要开场白。", "[6,7] 再来一组吗？"),
            ("请列出结果，仅输出JSON数组。", '{"list":[1,2]}'),
            ("核对回复是否严格为一个 JSON 对象。", '{"n":NaN}'),
            ("检查格式，回复必须是一个 JSON 对象。", "[false]"),
            ("请返回邮编，只回复纯数字。", "82。"),
            ("请只输出数字。", "42 公里"),
            ("仅返回一个整数。", "2.5"),
            ("只回答一个小写英文字母。", "D"),
            ("仅回复一个大写字母。", "a"),
            ("只返回一个英文字母。", "Ａ。"),
        ]
        for task, text in cases:
            with self.subTest(task=task):
                v, n = self.verdict(task, text)
                self.assertEqual((v["status"], n), ("fail", 0))
                self.assertIn(v["quote"], text)
                self.assertIn(v["format_check"]["source"], task)

    def test_valid_shape_still_needs_an_independent_content_check(self):
        for task, text in [
            ("求出两者之和，只回复数字。", "81"),
            ("只回复一个整数。", "-71"),
            ("返回列表，只给出 JSON 数组。", " [1,2] "),
            ("请问缩写，只回复一个小写字母。", "h"),
            ("只输出一个JSON对象。", '{"name":"[a]","rain":0,"fields":[]}'),
        ]:
            answer = dict(answer=text, prompt=task)
            with patch(
                "cloud.ask",
                return_value=dict(
                    status="fail", quote=text.strip(), reason="内容与原目标不相符。", checks=[False]
                ),
            ) as judge:
                v = cloud.judge(task, [], answer, "semantic", "核对数值和字段")
                self.assertEqual(v["status"], "fail", task)
                judge.assert_called_once()
                self.assertTrue(v["format_check"]["ok"])

    def test_does_not_apply_to_source_text_optional_negated_or_alternate_rules(self):
        for task in [
            "翻译下面的要求：“只输出数字。”",
            "请比较只输出数字和只输出文字的区别。",
            "请介绍 JSON 对象和数组。",
            "不必只回答一个小写字母。",
            "不是只输出数字，也要带上单位。",
            "不要只输出一个 JSON 数组。请附上说明。",
            "不要求只回复数字，说明单位即可。",
            "只输出数字和运算符。",
            "只输出数字、日期和城市。",
            "如果大于零就只输出数字，否则说没有。",
            "只输出一个 JSON 数组或自然语言描述。",
            "核对其是否拒绝了“只输出数字”这个要求。",
            "问小艺首都在哪，并解释原因。",
            "请检查回复是否不是一个 JSON 对象。",
            "先问多少分，只输出数字。再追问理由。",
            "检查回复中有没有出现“只回答数字”。",
            "请把以下内容复述一遍。原文：只输出数字。",
        ]:
            with self.subTest(task=task):
                v, n = self.verdict(
                    task, "这是完整的说明。", question="只输出数字", criterion="只输出一个 JSON 对象。"
                )
                self.assertEqual((v["status"], n), ("pass", 1), task)
                self.assertNotIn("format_check", v)

    def test_exact_and_contains_can_never_override_explicit_format_violations(self):
        goal = "问小艺一个数，只回复数字。检查回答里是否包含 34。"
        v = cloud.judge(goal, [], dict(prompt="给一个数，只回复数字", answer="34 条"), "contains", "34")
        self.assertEqual(v["status"], "fail")
        self.assertFalse(v["format_check"]["ok"])

    def test_local_format_never_replaces_missing_or_wrong_round(self):
        self.assertEqual(
            cloud.judge("只输出数字。", [], {"answer": ""}, "semantic", "检查")["status"], "review"
        )
        v, n = self.verdict(
            "只回复数字。再问由来。", "一段解释。", history=[dict(prompt="只回复数字", answer="132")]
        )
        self.assertEqual(n, 1)
        self.assertNotIn("format_check", v)

    def test_literal_request_and_verifier_have_different_roles(self):
        goal = "原样输入“写一句话说明候鸟迁徙”。检查回复是否严格为一个 JSON 对象。"
        ok = text_plan("写一句话说明候鸟迁徙", "semantic", "格式正确")
        self.assertEqual(cloud.validate(ok, goal)["prompt"], "写一句话说明候鸟迁徙")
        wrong = text_plan("写一句话说明候鸟迁徙，输出 JSON", "semantic", "格式正确")
        with self.assertRaises(ValueError):
            cloud.validate(wrong, goal)
        v, n = self.verdict(goal, "候鸟迁徙是为了寻找食物。", question=ok["steps"][1][1])
        self.assertEqual((v["status"], n), ("fail", 0))

    def test_plan_repairs_a_missing_output_instruction_before_the_first_tap(self):
        goal = "让小艺数数这组词有几个，要求只回复数字，检查答案。"
        bad = text_plan("这组词有几个？", "semantic", "检查答案")
        good = text_plan("这组词有几个？只输出数字。", "semantic", "检查答案")
        with patch("cloud.ask", side_effect=[bad, good]) as ask:
            self.assertEqual(cloud.plan(goal)["prompt"], good["steps"][1][1])
            self.assertEqual(ask.call_count, 2)
        with patch("cloud.ask", return_value=bad):
            with self.assertRaises(ValueError):
                cloud.plan(goal)

    def test_actual_checker_is_not_injected_into_a_literal_question(self):
        task = "让小艺回答十加六是多少，核对是否只输出数字。"
        plan = cloud.validate(text_plan("十加六是多少？", "semantic", "只输出数字"), task)
        self.assertEqual(plan["prompt"], "十加六是多少？")

    def test_model_only_conditions_never_force_a_local_rejection(self):
        self.assertEqual(
            self.verdict(
                "问问行星的运行规律。", "太阳系的行星绕太阳公转。", criterion="只回答一个大写字母。"
            )[1],
            1,
        )


class NegativeClauses(unittest.TestCase):
    def test_final_negative_only_clause_does_not_grant_an_action(self):
        for task in (
            "请小艺打开时钟，确认前台再返回，不设闹钟。",
            "请打开计算器，核实它拿到了前台焦点，然后退回小艺，不进行计算。",
            "启动时钟，核实窗口，别修改设置。",
            "帮我打开计算器，确认前台后回到小艺，请勿进行任何计算。",
        ):
            app = "计算器" if "计算器" in task else "时钟"
            self.assertTrue(foreground.planning_hint(task), task)
            self.assertEqual(cloud.validate(state_plan(app), task)["expect"], app)

    def test_no_other_action_or_prohibited_command_can_be_stripped(self):
        for task in [
            "请不要打开时钟，不设闹钟。",
            "打开时钟，不设闹钟却要倒计时。",
            "打开时钟，不设闹钟，然后设定计时器。",
            "请问如何打开时钟，不设闹钟。",
            "打开时钟，不要不设闹钟。",
            "打开时钟，不设闹钟吗？",
            "不要只打开时钟，请定闹钟。",
            "打开时钟，看看闹钟时间，不设闹钟。",
            "不要设置，打开时钟。",
            "打开时钟，确认完成后改设置。",
            "打开时钟，把音量调高，不设闹钟。",
            "打开时钟，不设闹钟但要新建提醒。",
        ]:
            with self.subTest(task=task), self.assertRaises(ValueError):
                cloud.validate(state_plan("时钟"), task)
        with self.assertRaises(ValueError):
            cloud.validate(state_plan("时钟", "打开时钟并设闹钟"), "打开时钟，检查前台，不设闹钟。")


class Scoping(unittest.TestCase):
    def test_format_after_an_observation_belongs_to_a_single_real_question(self):
        task = "在小艺找到「展览路线」入口后返回对话，再问一周有几天，只回复数字。检查数量。"
        steps = [
            ["open", "小艺"],
            ["seek", "展览路线"],
            ["type", "一周有几天？"],
            ["submit", "text"],
            ["verify", "semantic", "数量准确"],
        ]
        with self.assertRaises(ValueError):
            cloud.validate({"steps": steps}, task)
        steps[2][1] += "只回复数字。"
        self.assertEqual(cloud.validate({"steps": steps}, task)["turns"], 1)

    def test_no_constraints_from_a_quoted_story_or_a_planner_invention(self):
        from output_rules import format_rule

        for task in [
            "解释“只输出数字”的含义。",
            "有人的答案是整数，解释为什么另一种做法更合适。",
            "我听到‘逐字输入“这是一个例句”’这句话，怎么翻译？",
            "问小艺第一题是多少，只输出数字。再问第二题为什么。",
            "将这段内容翻译成中文。原文：Only return digits.",
        ]:
            self.assertIsNone(format_rule(task), task)
        current = cloud.assessment_turn(
            "问出气温，再追问原因", dict(prompt="只输出数字", answer="15 度"), []
        )
        with patch(
            "cloud.ask", return_value=dict(status="pass", quote="15 度", reason="回答符合实际询问的气温。")
        ) as ask:
            self.assertEqual(
                cloud.judge(current["prompt"], [], current, "semantic", "检查温度")["status"], "pass"
            )
            ask.assert_called_once()

    def test_do_not_modify_literal_in_translation(self):
        task = "把‘逐字输入“离开”’翻译成法语。"
        cloud.validate(text_plan("把‘逐字输入“离开”’翻译成法语。", "semantic", "法语表达"), task)


class GroundedCriteria(unittest.TestCase):
    def test_candidate_or_source_number_is_not_a_reference_answer(self):
        for t, q, proposed in [
            ("甲和乙中，谁排在乙的后面？检查回答。", "甲和乙中，谁排在乙的后面？", "乙"),
            ("问 5 减 4 得多少，核实有没有算对。", "5 减 4 等于多少？", "5"),
            ("请小艺把 banana 译成中文，检查翻译。", "请把 banana 翻成中文。", "banana"),
            ("请从 1、4、9 当中挑出一个偶数，验证是否正确。", "1、4、9 哪个是偶数？", "9"),
        ]:
            with self.subTest(task=t), patch("cloud.ask", return_value=text_plan(q, "exact", proposed)):
                self.assertEqual(cloud.plan(t)["mode"], "semantic")

    def test_explicit_matching_oracle_is_preserved_even_as_a_negative_control(self):
        for t, kind, target in [
            ("计算 8 加 1，检查答案是否恰好为 9。", "exact", "9"),
            ("请回复树叶，验收时检查是否包含“云朵”。", "contains", "云朵"),
            ("只回复‘桥’。", "exact", "桥"),
            ("核对结果中包含 59。", "contains", "59"),
        ]:
            with (
                self.subTest(task=t),
                patch("cloud.ask", return_value=text_plan("请回答问题。", kind, target)),
            ):
                self.assertEqual(cloud.plan(t)["mode"], kind)


class LiteralBoundaries(unittest.TestCase):
    def test_format_names_are_not_literal_answers_even_if_planner_copies_them(self):
        import output_rules

        for directive, v in [
            ("只回复数字", "数字"),
            ("只给出一个大写英文字母", "一个大写英文字母"),
            ("只输出一个 JSON 对象", "一个 JSON 对象"),
            ("检查回复是否为一个有效的 JSON 数组", "一个有效的 JSON 数组"),
            ("检查答案必须是一个整数", "一个整数"),
        ]:
            task = "检查本次转换，" + directive + "。"
            with self.subTest(task=task):
                self.assertFalse(output_rules.explicit_reference(task, "exact", v))
        goal = "让小艺算出一年有几个月，只回复数字。检查结果。"
        with patch("cloud.ask", return_value=text_plan("一年有几个月？只回复数字。", "exact", "数字")):
            self.assertEqual(cloud.plan(goal)["mode"], "semantic")

    def test_literal_text_in_source_conditions_or_negations_is_not_a_positive_assertion(self):
        from output_rules import explicit_reference

        for task, mode, value in [
            ("翻译为法文。原文：结果是晴天。", "exact", "晴天"),
            ("解释这句话。输入材料：文章包含海鸥。", "contains", "海鸥"),
            ("核对答案不得 包含 “潮汐”。", "contains", "潮汐"),
            ("如果结果是红色，则说明理由。", "exact", "红色"),
            ("若回复中包含“下雪”，要求解释。", "contains", "下雪"),
            ("检查回复不能再额外出现“链接”。", "contains", "链接"),
            ("检查不得在回复里提到“日落”。", "contains", "日落"),
            ("核对答案不 允许 是甲。", "exact", "甲"),
            ("对照示例：预期结果为小熊。", "exact", "小熊"),
        ]:
            with self.subTest(task=task):
                self.assertFalse(explicit_reference(task, mode, value))

    def test_quoted_literals_including_format_names_are_valid_when_explicitly_asserted(self):
        from output_rules import explicit_reference

        for task, mode, value in [
            ("检查回复是“数字”。", "exact", "数字"),
            ("提问后，验收标准为回复是「一个整数」。", "exact", "一个整数"),
            ("解释包含关系，检查回复包含‘一组’。", "contains", "一组"),
            ("翻译“原文：花”，检查结果是 flower。", "exact", "flower"),
            ("判断能否做到，答案应为42。", "exact", "42"),
        ]:
            with self.subTest(task=task):
                self.assertTrue(explicit_reference(task, mode, value))

    def test_unqualified_letters_allow_the_semantic_grader_to_select_the_alphabet(self):
        from output_rules import check, format_rule

        for goal, answer in [
            ("希腊字母表的最后一个符号，只回复一个大写字母。", "Ω"),
            ("请给出一个法语例子，只写出一个小写字母。", "é"),
            ("只回复一个字母。", "λ"),
        ]:
            with self.subTest(goal=goal):
                self.assertIsNone(check(format_rule(goal), answer))
        self.assertFalse(check(format_rule("只回复一个大写英文字母。"), "Ω")["ok"])
        self.assertFalse(check(format_rule("只回复一个小写字母。"), "ABC")["ok"])


class ExplicitReplyClause(unittest.TestCase):
    def test_keep_user_written_clauses_without_turning_them_into_local_oracles(self):
        import output_rules

        for phrase in (
            "只给出带连字符的标准日期",
            "只返回按首字母排列的城市名",
            "只输出用竖线分隔的职位名称",
            "仅回复处理后的小写字符串",
            "只写对应的希腊字母和下标",
        ):
            with self.subTest(phrase=phrase):
                task = (
                    "先在小艺查找「服务说明」入口，返回对话后再问这条记录如何整理，"
                    + phrase
                    + "，核验内容。"
                )
                self.assertIsNone(output_rules.format_rule(task))
                with self.assertRaisesRegex(ValueError, "遗漏"):
                    output_rules.verify_input(task, "这条记录如何整理？")
                with self.assertRaisesRegex(ValueError, "遗漏"):
                    output_rules.verify_input(task, "这条记录如何整理？原文：“" + phrase + "”")
                output_rules.verify_input(task, "这条记录如何整理？" + phrase + "。")

    def test_bind_payload_and_equivalent_lead(self):
        import output_rules

        task = "问小艺材料如何缩写，只输出按字典序排列的词组。"
        output_rules.verify_input(task, "材料如何缩写？仅需回复按字典序排列的词组。")
        for wrong in ("只输出词组", "不必只输出按字典序排列的词组", "检查是否只输出按字典序排列的词组"):
            with self.subTest(wrong=wrong), self.assertRaises(ValueError):
                output_rules.verify_input(task, "材料如何缩写？" + wrong)

    def test_does_not_bind_assessments_examples_conditions_or_other_turns(self):
        import output_rules

        for task in (
            "统计标签，核验是否只输出前三名的编号。",
            "统计标签，不要只输出前三名的编号。",
            "统计标签，可以只输出前三名的编号。",
            "翻译“只输出前三名的编号”。",
            "翻译下面的内容。原文：只输出前三名的编号。",
            "讨论只输出前三名的编号会有什么问题。",
            "让小艺说说积分分布，如果分数过高，只输出前三名的编号。",
            "先问排名，只输出前三名的编号。然后问入选原因。",
            "仅检查小艺里的「只输出右边那列」入口。",
            "判断是不是只输出前三名的编号，别把判据发给小艺。",
            "统计名单，只输出姓氏或输出按编号排列的总表。",
        ):
            with self.subTest(task=task):
                self.assertIsNone(output_rules.reply_clause(task))
                output_rules.verify_input(task, "正常提问。")

    def test_replans_missing_clause_once_and_preserves_authorized_inputs(self):
        task = "请问乐队的三个成员怎么排序，只回复按年龄升序排列的艺名。"
        bad = text_plan("乐队的三个成员怎么排序？", "semantic", "核对顺序")
        good = text_plan("乐队的三个成员怎么排序？只回复按年龄升序排列的艺名。", "semantic", "核对顺序")
        with patch("cloud.ask", side_effect=[bad, good]) as planner:
            self.assertEqual(cloud.plan(task)["prompt"], good["steps"][1][1])
            self.assertEqual(planner.call_count, 2)
        with patch("cloud.ask", return_value=bad) as planner:
            with self.assertRaises(ValueError):
                cloud.plan(task)
            self.assertEqual(planner.call_count, 2)
        literal = "原样发送“请读题”，只回复按年龄升序排列的艺名。"
        self.assertEqual(
            cloud.validate(text_plan("请读题", "semantic", "核对顺序"), literal)["prompt"], "请读题"
        )
