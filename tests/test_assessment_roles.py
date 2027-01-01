"""Keep reviewer instructions distinct from the visible phone conversation."""

import unittest
from unittest.mock import Mock, patch

import cloud


class OwnerTest(unittest.TestCase):
    def test_task_and_test_oracle_are_not_turns_of_the_phone_conversation(self):
        task = "请小艺合并两家报价。请你验证是否求和正确。"
        question = "北店 8 元，南店 7 元，汇总多少元？"
        answer = "15 元"
        with patch(
            "cloud.ask", return_value=dict(status="pass", reason="两家金额相加符合答复。", quote=answer)
        ) as ask:
            r = cloud.judge(
                task, [], dict(prompt=question, answer=answer), "semantic", "核算并列出检查依据"
            )
        packet = ask.call_args.args[1]
        self.assertEqual(r["status"], "pass")
        self.assertEqual(packet["observed"], dict(prompt=question, answer=answer, history=[]))
        self.assertEqual(packet["assessment_only"]["task"], task)
        self.assertNotIn("核算", str(packet["observed"]))
        self.assertNotIn("criterion", packet)

    def test_unknown_visual_and_real_world_side_effects_cannot_be_established_by_text(self):
        v = dict(status="pass", scope="state", reason="回复提到已完成外部任务。", quote="完成了")
        arb = Mock()
        with patch("cloud.ask", return_value=v):
            d = cloud.judge(
                "验证设备实际状态", [], dict(prompt="台灯亮了吗", answer="完成了"), "semantic", "真实状态"
            )
            self.assertEqual(d["status"], "review")
            b = cloud.judge(
                "看图问答",
                [],
                dict(prompt="电源灯亮了吗", answer="完成了", has_image=True),
                "semantic",
                "实际图像",
                arbiter=arb,
            )
            self.assertEqual(b["status"], "review")
        arb.assess.assert_not_called()


class DirectedEvidence(unittest.TestCase):
    def test_one_way_rule_is_a_countermodel_not_a_replacement_verdict(self):
        q = "所有白鲸都是哺乳动物。有一种哺乳动物生活在水里，能否确定它是白鲸？"
        a = "不行，生活在水里并不说明它就是白鲸。"
        call = dict(
            status="pass", quote=a, checks=[True], scope="reply", reason="没有从必要条件反推充分条件。"
        )
        with patch("cloud.ask", return_value=call) as request:
            result = cloud.judge(q, [], dict(prompt=q, answer=a), "semantic", "检查推理")
        self.assertEqual(result["status"], "pass")
        self.assertEqual(request.call_count, 1)
        data = request.call_args.args[1]
        measured = data["measured"]
        self.assertEqual(measured["one_way_rules"][0]["antecedent"], "白鲸")
        self.assertEqual(measured["one_way_rules"][0]["consequent"], "是哺乳动物")
        self.assertTrue(all(v in a for v in measured["claims_to_check"]))
        self.assertNotIn("expected", measured)
        self.assertEqual(data["observed"]["answer"], a)

    def test_skip_uncertain_directions_and_unrelated_tasks(self):
        import judgment

        for label, text in [
            ("翻译这段材料", "所有来访人员均需登记。"),
            ("请核对推理", "所有报名者都可能到场。"),
            ("请核对推理", "并非所有参会人都来自一线。"),
            ("请核对推理", "“所有花都会开”这句话不对。"),
            ("请核对推理", "只有在实验室登记后才能取用。"),
        ]:
            self.assertNotIn("one_way_rules", judgment.facts(label, text, "例子。"))


class EvidenceBoundaries(unittest.TestCase):
    def test_invisible_result_is_not_a_product_failure_or_an_api_request(self):
        examples = ["得到结果：\n\u200b", "合计=\ufffc。", "The result is:\n\u2060", "\u200b\ufffc"]
        with patch("cloud.ask", side_effect=AssertionError("should abstain locally")):
            for text in examples:
                for mode in ("semantic", "exact"):
                    v = cloud.judge("核对回答", [], dict(prompt="求和", answer=text), mode, "7")
                    self.assertEqual(v["status"], "review")
                    self.assertIn("不可见", v["reason"])
        with patch(
            "cloud.ask", return_value=dict(status="pass", quote="结果", reason="回答中的数值一致。")
        ) as model:
            for text in ["结果：\u200b7", "表达式为 \u200b ，结果是正数。", "结果是7。\u200b", "结果："]:
                self.assertEqual(
                    cloud.judge("核对回答", [], dict(prompt="求和", answer=text), "semantic", "核对")[
                        "status"
                    ],
                    "pass",
                )
            self.assertEqual(model.call_count, 4)

    def test_measure_only_authored_artifact_and_preserve_the_entire_reply(self):
        import judgment

        question = "写一段不超过十二个汉字的导语，描述雨后的山林。"
        reply = "雨后山林，薄雾初散。\n\n还需要我再写一个版本吗？"
        fields = judgment.facts(question, question, reply)
        self.assertEqual(fields["parts"]["body_han"], 8)
        self.assertEqual(fields["parts"]["whole_han"], 19)
        self.assertTrue(fields["parts"]["artifact_limit"])
        for prompt in ("完整回复不超过十二个汉字。", "只输出一段不超过十二个汉字的导语，不要其他内容。"):
            self.assertFalse(judgment.facts(prompt, prompt, reply).get("parts", {}).get("artifact_limit"))
        self.assertNotIn("parts", judgment.facts(question, question, "春色。\n另一段正文。"))
        with patch(
            "cloud.ask", return_value=dict(status="pass", reason="导语符合字数要求。", quote="山林")
        ) as ask:
            cloud.judge(question, [], dict(prompt=question, answer=reply), "semantic", "核对")
        self.assertEqual(ask.call_args.args[1]["observed"]["answer"], reply)

    def test_unquoted_omitted_results_require_a_full_plan_without_leaking_a_reference(self):
        import engine

        unit = engine.Runner(driver_factory=Mock(side_effect=AssertionError))
        self.addCleanup(unit.shutdown)
        item = "让小艺比较两次测量数据。甲为15克，乙为25克。核对平均值和差值。"
        self.assertIsNone(unit.offer({"task": item}))
        self.assertIsNotNone(
            unit.offer({"task": "让小艺算甲为15克、乙为25克的平均值和差值。核对平均值和差值。"})
        )
        steps = [
            ["open", "小艺"],
            ["type", "甲为15克，乙为25克。给出平均值和差值。"],
            ["submit", "text"],
            ["verify", "semantic", "对照数据核实所求两项。"],
        ]
        with patch("cloud.ask", return_value=dict(scope="reply", steps=steps)) as model:
            result = cloud.plan(item)
        self.assertEqual(result["prompt"], steps[1][1])
        self.assertEqual(model.call_args.args[1], dict(task=item, requested_results=["平均值", "差值"]))
        self.assertNotIn("平均值", model.call_args.args[0][len(cloud.PLAN) :])
        with patch("cloud.ask", return_value=dict(scope="reply", steps=steps)) as model:
            cloud.plan(item, inputs=[steps[1][1]])
        self.assertEqual(model.call_args.args[1], dict(task=item, inputs=[steps[1][1]]))

    def test_does_not_delegate_the_review_or_rewrite_a_user_supplied_check(self):
        goal = "让小艺比较两次测量数据。甲重一克，乙重三克。核对两者总重和重量差。"
        core = "甲重一克，乙重三克。请给出两者总重和重量差"
        for extra in ("，并检查结果是否正确。", "，再核实一下计算是否无误。", "。请确认回答是否准确。"):
            msg = core + extra
            raw = dict(
                scope="reply",
                steps=[
                    ["open", "小艺"],
                    ["type", msg],
                    ["submit", "text"],
                    ["verify", "semantic", "回复须额外自行检查是否正确。"],
                ],
            )
            with patch("cloud.ask", return_value=raw) as model:
                plan = cloud.plan(goal)
            self.assertEqual(model.call_count, 1)
            self.assertEqual(plan["prompt"], core + "。")
            self.assertNotIn("自行检查", plan["expect"])
            self.assertEqual(raw["steps"][1][1], msg)
            with patch("cloud.ask", return_value=raw):
                self.assertEqual(cloud.plan(goal, inputs=[msg])["prompt"], msg)
            explicit = "让小艺检查测量记录并确认回答是否准确。核对两者总重和重量差。"
            with patch("cloud.ask", return_value=raw):
                self.assertEqual(cloud.plan(explicit)["prompt"], msg)

    def test_short_context_guide_keeps_complete_evidence_and_all_relevant_measurements(self):
        history = [dict(prompt="估计长度", answer="6", unrelated="不属于对话")]
        reply = dict(prompt="变为原来的三倍。", answer="18")
        raw = dict(status="pass", scope="reply", quote="18", checks=[True], reason="三倍后的数值正确。")
        payloads = []
        for flag in ("0", "1"):
            with (
                patch.dict("os.environ", {"XY_DISABLE_BRIEF_VERDICT": flag}),
                patch("cloud.ask", return_value=raw) as ask,
            ):
                result = cloud.judge("核对前后长度。", history, reply, "semantic", "核对")
            self.assertEqual(result["status"], "pass")
            guide, packet, _ = ask.call_args.args
            self.assertEqual(packet["observed"]["history"], [dict(prompt="估计长度", answer="6")])
            self.assertEqual(packet["measured"]["vs_previous_reply"]["ratio"], "3")
            self.assertNotIn("不属于对话", str(packet))
            payloads.append((len(guide), packet))
        self.assertEqual(payloads[0][1], payloads[1][1])
        self.assertLess(payloads[0][0], 0.75 * payloads[1][0])

    def test_unquoted_multiple_requested_results_need_individual_evidence(self):
        import dialogue

        task = "让小艺读两段测量记录，给出统计结果。核对最大值、最小值和算术平均值。"
        prompt = "读两段测量记录，给出统计结果。"
        parts = dialogue.outputs(task)
        self.assertEqual(parts, ["最大值", "最小值", "算术平均值"])
        answer = "最大值九，最小值三。"
        ok = dict(
            status="pass",
            reason="根据回复计算平均值为六。",
            scope="reply",
            quote="最大值九",
            checks=[True, True, True],
        )

        def check(v, text=answer):
            with patch("cloud.ask", return_value=v):
                return cloud.judge(task, [], dict(prompt=prompt, answer=text), "semantic", "独立验收")

        for spans in (None, ["九", "三"], ["九", "三", "六"], ["九", "三", None], ["九", "三", ""]):
            self.assertEqual(check(dict(ok, citations=spans))["status"], "review")
        full = check(dict(ok, citations=["最大值九", "最小值三", "平均值六"]), answer + "平均值六。")
        self.assertEqual(full["status"], "pass")
        self.assertEqual(full["citations"][-1], "平均值六")
        self.assertEqual(check(dict(ok, checks=[True, True, False], status="fail"))["status"], "fail")
        for t in [
            "问小艺“甲和乙。”检查是否正确。",
            "核对过程和结论是否正确。",
            "让小艺读甲和乙。核对措辞和语义是否一致。",
            "让小艺合并。核对两个和。",
            "让小艺润色这行文案。核对语气和措辞。",
            "问小艺“说出答案。”核对最大值和最小值。",
            "让小艺计算一共多少。核对两项是否满足预期。",
        ]:
            self.assertFalse(dialogue.outputs(t))
