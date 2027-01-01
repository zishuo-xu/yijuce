"""Simulated native surfaces. No monkey-patching of the interaction or proof checks."""

import copy
import json
import shlex
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from test_destinations import drawer, node, screen
from test_discovery import Lab

import cloud
import engine
import intent
import livefields
import recheck
import textpanel

TEXT = "Two red books lie on a bench."
ANSWER = "长椅上有两本红色的书。"
TARGET = "中文 (简体)"
TASK = f"请进入「小艺翻译」智能体，使用「文本翻译」把“{TEXT}”译成简体中文，核对数量和位置，再返回普通对话。"


def landing():
    p = screen(textpanel.NAME, header="independent_page_title")
    card = node("", "Stack", [20, 200, 540, 548], clickable="true")
    p.extend(
        [
            card,
            node("", "Text", [47, 241, 327, 295], textpanel.MODE, _ancestors=[("Stack", ""), ("Flex", "")]),
            node("", "Text", [48, 312, 431, 361], "请输入要翻译的内容"),
            node("", "Text", [66, 610, 344, 668], "同声传译"),
        ]
    )
    return p


def field(value="", answer=None, language=TARGET, focused="true"):
    def child(kind, identity, names, b, txt="", **kw):
        return node(identity, kind, b, txt, _ancestors=[("Column", key) for key in names], **kw)

    page = [
        child("Text", "", ["TranslateTitleComponent"], [160, 31, 410, 96], "文本翻译"),
        child("Text", "", ["origin_language_selector"], [165, 148, 280, 202], "自动检测"),
        child("Text", "", ["language_selector.build.select_target"], [325, 148, 480, 202], language),
        child("Button", "", ["back_button"], [8, 8, 102, 114], clickable="true"),
        child(
            "TextArea",
            "text_input_area",
            ["text_translate_page_grid", "text_input_area_flex"],
            [25, 266, 560, 441],
            value,
            focused=focused,
            clickable="true",
        ),
        child("Button", "btn_record_wrap", [], [12, 700, 177, 757], clickable="true"),
    ]
    if answer is not None:
        page.append(
            child(
                "Text",
                "text_area",
                ["text_translate_page_grid", "text_area_column"],
                [25, 448, 560, 612],
                answer,
            )
        )
    return page


class Simulated(Lab):
    """State-based fake. A paste can be observed even if its acknowledgement was lost."""

    def __init__(self, fault=None):
        super().__init__({}, {})
        self.link = self
        self.state = "home"
        self.clip = None
        self.pastes = 0
        self.fault = fault
        self.obs = 0
        self.typed = []
        self.touches = []
        self.window = True

    def navigation_window(self):
        return self.window

    def chat(self, *args, **kwargs):
        raise AssertionError("unexpected chat fallback")

    def tap(self, n):
        if self.state == "result":
            time.sleep(0.008)
        self.touches.append(n.get("text") or n["type"])
        transition = {
            ("home", "Button"): "list",
            ("list", textpanel.NAME): "parent",
            ("parent", textpanel.MODE): "field",
            ("result", "Button"): "parent",
            ("parent", "Button"): "return",
            ("return", "ListItem"): "home",
        }
        self.state = transition[(self.state, self.touches[-1])]

    def page(self):
        if self.state == "home":
            return screen("小艺")
        if self.state in ("list", "return"):
            return drawer(textpanel.NAME)
        if self.state == "parent":
            if self.fault == "leaving" and self.pastes and not getattr(self, "delayed", False):
                self.delayed = True
                return field(self.clip, ANSWER)
            p = landing()
            if self.fault == "other" and self.pastes:
                p[3]["text"] = "其他页面"
            if self.fault == "other-mode":
                p[6]["text"] = "拍照翻译"
            if self.fault == "no-parent-exit":
                p[1]["accessibilityText"] = "使用麦克风"
            if self.fault == "ambiguous":
                p.append(copy.deepcopy(p[4]))
            if self.fault == "switch":
                p.append(node("", "Switch", [51, 415, 138, 501]))
            return p
        if self.state == "field":
            self.obs += 1
            p = field()
            if self.fault == "no-exit":
                p[3]["enabled"] = "false"
            if self.fault == "misleading-exit":
                p[3]["description"] = "发送"
            if self.fault == "exit-drift" and self.obs == 3:
                p[3]["hint"] = "朗读"
            if self.fault == "draft":
                p[4]["text"] = "本地已有草稿"
            if self.fault == "old":
                p = field(answer="旧结果")
            if self.fault == "opt":
                p[2]["text"] = "英语"
            if self.fault == "focus":
                p[4]["focused"] = "false"
            if self.fault == "moved" and self.obs == 3:
                p[4]["b"][0] += 6
            if self.fault == "popup":
                p.append(node("dlg", "Dialog", [11, 300, 301, 350]))
            if self.fault == "foreign":
                p[4]["hostWindowId"] = "122"
            if self.fault == "multiple":
                p.append(copy.deepcopy(p[4]))
            return p
        assert self.state == "result"
        self.obs += 1
        p = field(self.clip, ANSWER)
        if self.fault == "exit-after":
            p[3]["description"] = "删除记录"
        if self.fault == "echo":
            p[4]["text"] += "?"
        if self.fault == "transient" and self.obs <= 2:
            p[-1].update(id="", text="临时预览", _ancestors=[("Flex", "text_input_area_flex")])
        if self.fault == "unstable" and self.obs == 1:
            p[-1]["text"] = "稍后才稳定"
        if self.fault == "shift" and self.obs >= 3:
            p[-1]["text"] = "结果更新了"
        if self.fault == "target-lost" and self.obs == 3:
            p[2]["text"] = "英语"
        if self.fault == "dictionary":
            p[-1].update(id="dictionary.result", _ancestors=[("Flex", "dictionary_content")])
        if self.fault == "stale":
            p[-1]["_ancestors"].append(("Row", "chat_item"))
        if self.fault == "orphan":
            p[-1]["hostWindowId"] = "different"
        if self.fault == "bad_back":
            p[3]["enabled"] = "false"
        return p

    def shell(self, cmd):
        a, b, self.clip = shlex.split(cmd)
        assert (a, b) == ("testhelper", "set-pastedata")
        self.typed.append(self.clip)
        return "successfully"

    def act(self, *args):
        assert args == ("triggerCombineKeys", 2072, 2038) and self.state == "field"
        self.pastes += 1
        self.state = "result"
        self.obs = 0
        if self.fault == "uncertain":
            raise EOFError("lost receipt")


class Native(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for var in ("REPORTS", "SAMPLES"):
            ctx = patch.object(engine, var, Path(tmp.name) / var)
            ctx.start()
            self.addCleanup(ctx.stop)
        no_api = patch.object(cloud, "ask", side_effect=AssertionError("unexpected planning request"))
        no_api.start()
        self.addCleanup(no_api.stop)

    def runner(self, fault=None):
        self.dev = Simulated(fault)

        def factory(log, check):
            self.dev.log = log
            self.dev.check = check
            return self.dev

        self.grade = Mock(return_value={"status": "pass", "reason": "原文的必要信息均已匹配。"})
        runner = engine.Runner(driver_factory=factory, judge_fn=self.grade)
        self.addCleanup(runner.shutdown)
        return runner

    def exercise(self, fault=None, task=TASK):
        runner = self.runner(fault)
        uid = runner.batches.start(dict(cases=[task], max_sends=1, max_images=0, execute=True))
        runner.batches.worker.join(8)
        run = runner.batches.get(uid)
        self.assertNotIn(run["status"], ("running", "planning"))
        self.assertTrue(run["items"][0].get("id"), str(run.get("reason", "")))
        self.folder = engine.REPORTS / run["items"][0]["id"]
        return json.loads((self.folder / "run.json").read_text())

    def test_one_paste_one_receipt_one_judgement_and_back(self):
        job = self.exercise()
        self.assertEqual(job["status"], "pass", str(job["events"]) + job["reason"])
        self.assertEqual(
            self.dev.touches, ["Button", textpanel.NAME, textpanel.MODE, "Button", "Button", "ListItem"]
        )
        self.assertEqual(self.dev.pastes, 1)
        self.assertEqual(self.dev.typed, [TEXT])
        self.assertEqual(self.dev.state, "home")
        self.grade.assert_called_once()
        self.assertEqual(self.grade.call_args.args[2]["answer"], ANSWER)
        self.assertEqual(job["turns"][0]["field_evidence"]["pastes"], 1)
        self.assertTrue(job["recovery"]["ok"])
        self.assertTrue(job["navigation"][0]["restored"])
        self.assertTrue(intent.effects(job["plan"])["auto_on_paste"])
        evidence = intent.summarize(job)["evidence"][0]
        self.assertTrue(evidence["returned"])
        self.assertEqual(evidence["input_method"], "auto_on_paste")
        self.assertEqual(len(evidence["result_ms"]), 2)
        self.assertEqual((self.folder / "report.html").read_text().count("返回后核对"), 2)
        self.assertGreater(job["timing"]["返回小艺"], 0)
        self.assertTrue(livefields.verify(job["plan"], job["turns"][0], job["navigation"], job["recovery"]))

    def test_task_binds_source_and_locale_not_a_control_script(self):
        for source in (
            "Please don't touch the wet paint.",
            "品川駅までお願いします。",
            "Demain à quatre heures.",
        ):
            for language, label in (("简体中文", TARGET), ("法语", "法语"), ("英语", "英语")):
                task = f"在小艺翻译的文本翻译中，把“{source}”翻译成{language}。核对意思。"
                p = cloud.plan(task)
                self.assertEqual(cloud.validate(p, task), p)
                self.assertEqual(p["steps"][1][-1], label)
                self.assertEqual(intent.describe(p)["messages"], [source])
                self.assertEqual(intent.effects(p)["sends"], 1)
                self.assertTrue(intent.effects(p)["navigation"])
                self.assertFalse(intent.effects(p)["images"])
                self.assertEqual(cloud.plan(task, inputs=[source]), p)
                with self.assertRaises(ValueError):
                    cloud.plan(task, inputs=["不同原文"])

    def test_no_ordinary_fallback_or_other_side_effects(self):
        p = cloud.plan(TASK)
        self.assertIsNone(textpanel.resolve("问小艺翻译一下这句话。"))
        invalid = [
            TASK.replace("进入", "不要进入"),
            TASK.replace("小艺翻译", "别的页面"),
            TASK + "并打开相机。",
            TASK.replace("核对数量", "切换语言并核对数量"),
            TASK.replace(TEXT, "https://example.org"),
            TASK.replace(TEXT, "口令"),
            TASK.replace(TEXT, "两句”与“另一句"),
            TASK + "请清空历史。",
            TASK.replace(TEXT, "a\nb"),
        ]
        for task in invalid:
            with self.assertRaises(ValueError):
                cloud.validate(p, task)
        for change in (
            ["field", textpanel.NAME, textpanel.MODE, "英语"],
            ["type", "different"],
            ["submit", "image"],
            ["tap", "按钮"],
        ):
            q = copy.deepcopy(p)
            idx = {"field": 1, "type": 2, "submit": 3, "tap": 1}[change[0]]
            q["steps"][idx] = change
            with self.assertRaises(ValueError):
                cloud.validate(q, TASK)
        with self.assertRaises(ValueError):
            cloud.validate({"steps": [p["steps"][0], *p["steps"][2:]]}, TASK)

    def test_do_not_modify_a_draft_switch_language_or_use_a_lookalike(self):
        for fault in (
            "draft",
            "old",
            "opt",
            "focus",
            "foreign",
            "multiple",
            "popup",
            "switch",
            "ambiguous",
        ):
            with self.subTest(fault=fault):
                j = self.exercise(fault)
                self.assertNotEqual(j["status"], "pass")
                self.assertEqual(self.dev.pastes, 0)
                self.assertFalse(self.dev.typed)
                self.assertFalse(j["turns"])
                self.grade.assert_not_called()
                self.assertNotIn("本地已有草稿", str(j))

    def test_a_moving_editor_aborts_after_clipboard_preparation(self):
        j = self.exercise("moved")
        self.assertEqual(self.dev.typed, [TEXT])
        self.assertEqual(self.dev.pastes, 0)
        self.assertFalse(j["turns"])

    def test_ambiguous_acknowledgment_and_wrong_echo_do_not_replay(self):
        for fault in ("uncertain", "echo"):
            with self.subTest(fault=fault):
                j = self.exercise(fault)
                self.assertEqual(self.dev.pastes, 1)
                self.assertEqual(j["turns"][0]["submission"], "unknown")
                self.assertEqual(j["outcome"]["kind"], "unconfirmed")
                self.grade.assert_not_called()

    def test_content_loaded_late_must_be_read_twice_in_the_actual_output(self):
        for fault, count in (("transient", 4), ("unstable", 3)):
            with self.subTest(fault=fault):
                j = self.exercise(fault)
                self.assertEqual(j["status"], "pass", j["reason"])
                self.assertEqual(self.dev.pastes, 1)
                self.assertEqual(j["turns"][0]["field_evidence"]["samples"][-1]["read"], count)
                self.assertNotIn("临时预览", str(j))
                self.assertNotIn("稍后才稳定", str(j))

    def test_missing_output_or_different_window_cannot_pass(self):
        for fault in ("dictionary", "orphan", "stale"):
            with self.subTest(fault=fault), patch("livefields.time.sleep", return_value=None):
                j = self.exercise(fault)
                self.assertNotEqual(j["status"], "pass")
                self.assertLessEqual(self.dev.pastes, 1)
                self.grade.assert_not_called()

    def test_no_blind_back_and_no_verdict_when_result_or_parent_changed(self):
        for fault in ("shift", "target-lost", "bad_back", "other"):
            with self.subTest(fault=fault):
                j = self.exercise(fault)
                self.assertEqual(self.dev.pastes, 1)
                self.assertEqual(j["status"], "review", j["reason"])
                self.assertFalse(j["recovery"]["ok"])
                self.grade.assert_not_called()
                self.assertNotIn("ListItem", self.dev.touches)
                self.assertEqual(self.dev.touches.count("Button"), 2 if fault == "other" else 1)

    def test_replay_requires_both_samples_origin_and_original_request(self):
        job = self.exercise()
        with patch("cloud.judge", return_value={"status": "pass", "reason": "符合原文。"}) as judge:
            self.assertEqual(recheck.evaluate(self.folder, semantic=True)["status"], "pass")
            judge.assert_called_once()
            judge.reset_mock()
            for change in (
                "answer",
                "prompt",
                "host",
                "same",
                "direction",
                "title",
                "missing",
                "old",
                "return",
                "goal",
                "mode",
                "metadata",
                "role",
                "extra",
                "source",
                "clock",
                "double",
            ):
                j = copy.deepcopy(job)
                t = j["turns"][0]
                e = t["field_evidence"]
                m = e["samples"][1]
                if change == "answer":
                    t["answer"] = "陌生回复"
                if change == "prompt":
                    t["prompt"] = "别的原文"
                if change == "host":
                    m["same_host"] = False
                if change == "same":
                    m["read"] -= 1
                if change == "direction":
                    m["locale"] = "俄语"
                if change == "title":
                    m["title"] = "普通对话"
                if change == "missing":
                    e["samples"].pop()
                if change == "old":
                    m["answer"] = "旧的回复"
                if change == "return":
                    j["recovery"]["ok"] = False
                if change == "goal":
                    j["task"] = TASK.replace(TEXT, "Good morning!")
                if change == "mode":
                    j["plan"]["steps"][1][2] = "拍照翻译"
                if change == "metadata":
                    j["plan"].pop("panel")
                if change == "role":
                    e["output"] = "hint"
                if change == "extra":
                    j["turns"].append(t)
                if change == "source":
                    e["parent"] = "not-verified"
                if change == "clock":
                    m["ms"] += 6000
                if change == "double":
                    e["pastes"] = 2
                (self.folder / "run.json").write_text(json.dumps(j))
                self.assertEqual(recheck.evaluate(self.folder, semantic=True)["status"], "review", change)
            judge.assert_not_called()

    def test_disabled_paste_never_enters_a_mode_or_writes(self):
        with patch.dict("os.environ", {"XY_DISABLE_PASTE": "1"}):
            j = self.exercise()
        self.assertNotEqual(j["status"], "pass")
        self.assertEqual(self.dev.touches, [])
        self.assertEqual(self.dev.typed, [])

    def test_source_can_linger_during_return_but_never_supplies_the_parent(self):
        j = self.exercise("leaving")
        self.assertEqual(j["status"], "pass", j["reason"])
        self.assertEqual(self.dev.pastes, 1)
        self.assertIn("已确认返回普通对话", (self.folder / "report.html").read_text())

    def test_batch_without_one_unit_of_send_budget_does_not_touch_the_device(self):
        runner = self.runner()
        uid = runner.batches.start(dict(cases=[TASK], max_sends=0, max_images=0, execute=True))
        runner.batches.worker.join(6)
        batch = runner.batches.get(uid)
        self.assertEqual(batch["status"], "error")
        self.assertEqual(self.dev.touches, [])
        self.assertEqual(self.dev.pastes, 0)
        self.assertNotIn("id", batch["items"][0])

    def test_empty_or_unstable_provenance_never_authorizes_a_translation(self):
        for fault in ("history", "same", "disabled", "loading"):
            nodes = field("unit", ANSWER)
            if fault == "history":
                nodes[-1]["_ancestors"].append(("Row", "chat_item"))
            if fault == "same":
                nodes.append(copy.deepcopy(nodes[-1]))
            if fault == "disabled":
                nodes[-1]["enabled"] = "false"
            if fault == "loading":
                nodes.append(
                    node(
                        "",
                        "LoadingProgress",
                        [1, 15, 24, 52],
                        _ancestors=[("Column", "text_translate_page_grid")],
                    )
                )
            import destinations

            view = textpanel.snapshot(destinations._owned(nodes), "121", TARGET)
            self.assertFalse(view and view.answer)

    def test_a_destination_can_bind_word_order_without_a_second_planner(self):
        runner = self.runner()
        for request in (
            f"请在小艺翻译里将“{TEXT}”译为中文并核对数量。",
            f"打开小艺，进入「小艺翻译」智能体，翻译成中文：‘{TEXT}’，验证数量。",
            f"进入小艺翻译智能体，输入“{TEXT}”，翻译成简体中文，然后检查数量。",
            f"在小艺翻译里的文本翻译页面，翻成中文，原文是“{TEXT}”。核对位置并返回普通对话。",
        ):
            with self.subTest(request=request):
                plan = runner.preview(request)
                self.assertEqual(plan["prompt"], TEXT)
                self.assertEqual(plan["steps"][1], ["field", textpanel.NAME, textpanel.MODE, TARGET])
                self.assertEqual(intent.effects(plan)["sends"], 1)
        for request in (
            "让小艺翻译中文成日文。",
            "问小艺“在小艺翻译里如何翻译成英语”。",
            "问小艺翻译以下句子",
        ):
            self.assertFalse(livefields.requested(request))

    def test_invalid_native_requests_are_not_sent_for_remote_planning(self):
        for request in (
            TASK.replace(TEXT, "我的验证码是 123456"),
            TASK.replace("“" + TEXT + "”", "这段话"),
            TASK.replace("简体中文", "别的语言"),
            TASK.replace("再返回", "不要返回"),
            TASK.replace(TEXT, "https://example.test/private"),
            TASK.replace("核对数量", "打开相册并核对数量"),
        ):
            with self.subTest(request=request), self.assertRaises(ValueError):
                cloud.plan(request)
        import recording

        with self.assertRaisesRegex(ValueError, "专用输入框"):
            recording.align(cloud.plan(TASK), {"uncertain": []})

    def test_return_requires_real_parent_samples_in_the_correct_order(self):
        job = self.exercise()
        for key in ("surface", "read", "ms", "hits", "foreground", "header", "owner", "title", "absent"):
            with self.subTest(key=key):
                run = copy.deepcopy(job)
                nav = run["navigation"][0]
                if key == "absent":
                    nav.pop("resumed")
                else:
                    nav["resumed"][1][key] = nav["resumed"][0][key] if key in ("ms", "read") else None
                self.assertFalse(
                    livefields.verify(run["plan"], run["turns"][0], run["navigation"], run["recovery"])
                )
        self.assertEqual(
            job["navigation"][0]["resumed"][-1]["surface"], job["turns"][0]["field_evidence"]["parent"]
        )

    def test_failed_submission_has_elapsed_time_but_no_delivery_claim(self):
        job = self.exercise("uncertain")
        from batches import measure

        attempt = next(s for s in job["trace"] if s["action"] == "submit")
        self.assertTrue(attempt["interrupted"])
        self.assertGreaterEqual(attempt["seconds"], 0)
        self.assertIsNone(measure(job)["stats"]["interaction"])
        self.assertEqual(measure(job)["unconfirmed"], 1)
        report = (self.folder / "report.html").read_text()
        self.assertIn("尝试粘贴 1 次", report)
        self.assertNotIn("自动产生结果", report)

    def test_inspection_can_share_a_batch_with_a_field_but_never_spends_a_send(self):
        runner = self.runner()
        visit = "进入「小艺翻译」智能体，核对「文本翻译」和「同声传译」是否同屏，再返回普通对话。"
        for goals in ([visit, TASK], [TASK, visit]):
            data = runner.batches.preview(dict(cases=goals, max_sends=1, max_images=0))
            self.assertEqual(data["sends"], 1)
            self.assertEqual(data["model_usage"]["calls"], 0)
            self.assertEqual([p["turns"] for p in data["plans"]], [int(t == TASK) for t in goals])
            self.assertEqual(self.dev.touches, [])

    def test_conflicting_card_or_return_action_prevents_entry_or_paste(self):
        for fault in ("other-mode", "no-parent-exit", "no-exit", "misleading-exit", "exit-drift"):
            with self.subTest(fault=fault):
                job = self.exercise(fault)
                self.assertNotEqual(job["status"], "pass")
                self.assertEqual(self.dev.pastes, 0)
                if fault in ("other-mode", "no-parent-exit"):
                    self.assertNotIn(textpanel.MODE, self.dev.touches)
                if fault != "exit-drift":
                    self.assertEqual(self.dev.typed, [])
                self.grade.assert_not_called()
        job = self.exercise("exit-after")
        self.assertEqual(job["status"], "review")
        self.assertEqual(self.dev.pastes, 1)
        self.assertEqual(self.dev.state, "result")
        self.assertFalse(job["recovery"]["ok"])
        self.grade.assert_not_called()

    def test_no_action_on_ambiguous_card_then_continue_only_after_verified_return(self):
        r = self.runner("other-mode")
        goal = "进入「小艺翻译」智能体，核对「文本翻译」是否可见，再返回普通对话。"
        uid = r.batches.start(dict(cases=[TASK, goal], max_images=0, max_sends=1, execute=True))
        r.batches.worker.join(10)
        b = r.batches.get(uid)
        self.assertEqual([item["status"] for item in b["items"]], ["review", "pass"])
        self.assertTrue(b["items"][0]["recovery"]["ok"])
        self.assertEqual(b["items"][0]["sent"], 0)
        self.assertEqual(self.dev.pastes, 0)
        self.assertNotIn(textpanel.MODE, self.dev.touches)
        self.assertEqual(self.dev.state, "home")

    def test_temporary_ambiguity_must_disappear_before_entry(self):
        r = self.runner()
        old = self.dev.page
        counts = []

        def delayed():
            page = old()
            if self.dev.state == "parent" and not self.dev.pastes:
                counts.append(1)
                if len(counts) <= 2:
                    page.append(copy.deepcopy(page[4]))
            return page

        self.dev.page = delayed
        uid = r.batches.start(dict(cases=[TASK], max_images=0, max_sends=1, execute=True))
        r.batches.worker.join(8)
        b = r.batches.get(uid)
        self.assertEqual(b["status"], "pass", b["reason"])
        self.assertGreaterEqual(len(counts), 4)
        self.assertEqual(self.dev.pastes, 1)

    def test_hit_region_rejects_competing_actions_and_mixed_labels(self):
        for label in ("同声传译", "陌生按钮", "清空记录", "立即订阅", "拍照翻译"):
            card = landing()
            card[6]["text"] = label
            self.assertIsNone(textpanel.tile(card, "121"))
        for attr in ("accessibilityText", "description", "hint"):
            card = landing()
            card[6][attr] = "请输入要翻译的内容"
            self.assertIs(textpanel.tile(card, "121"), card[5])
            card[6][attr] = "进入其他页面"
            self.assertIsNone(textpanel.tile(card, "121"))
            screen = field()
            screen[3][attr] = "返回上一页"
            self.assertIs(textpanel.back(screen, "121"), screen[3])
            screen[3][attr] = "使用麦克风"
            self.assertIsNone(textpanel.back(screen, "121"))
        for handler, page, box in (
            (textpanel.tile, landing(), [170, 164, 690, 278]),
            (textpanel.back, field(), [26, 36, 450, 147]),
        ):
            overlay = node("another.action", "Button", box, "别的操作", clickable="true")
            self.assertIsNone(handler([*page, overlay], "121"))
            self.assertIsNotNone(handler(page, "121"))
