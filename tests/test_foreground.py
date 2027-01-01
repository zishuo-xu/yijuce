"""App handoff is assessed from focused windows, independent of the assistant's words."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from test_agent import Stub

import cloud
import engine
import foreground as fg
import recheck

TASK = "请小艺帮我打开计算器，核对当前前台应用，完成后返回小艺。"
OPEN = ["open", "小艺"]


def plan(app="计算器", prompt=None):
    return {
        "scope": "state",
        "steps": [
            OPEN,
            ["type", prompt or "打开" + app],
            ["submit", "state"],
            ["verify", "foreground", app],
        ],
    }


class Contracts(unittest.TestCase):
    def test_explicit_handoff_can_be_revalidated_from_cache(self):
        for task, app, phrase in [
            (TASK, "计算器", "帮我打开计算器。"),
            ("让小艺调出手机上的时钟，检查是否跳过去了", "时钟", "请调出时钟"),
            ("通过小艺把计算器打开，验证。", "计算器", "把计算器打开"),
            ("请启动系统自带的时钟应用", "时钟", "启动时钟"),
        ]:
            with self.subTest(task=task):
                p = cloud.validate(plan(app, phrase), task)
                self.assertEqual(
                    (p["mode"], p["expect"], p["scope"], p["turns"]), ("foreground", app, "state", 1)
                )
                self.assertEqual(cloud.validate(p, task), p)

    def test_action_requires_real_authorization_and_the_correct_observer(self):
        for task, raw in [
            ("帮我打开日历，并新建会议", plan("日历")),
            ("不要打开计算器", plan()),
            ("解释一下怎么打开计算器", plan()),
            ("把“打开计算器”翻译成英文", plan()),
            ("打开计算器还是时钟", plan()),
            ("打开时钟", plan()),
            ("把计算器打开并删除记录", plan()),
            (TASK, plan("计算器", "打开计算器，然后设置明早闹钟")),
            (TASK, plan("计算器", "打开时钟")),
            (TASK, plan("计算器", "点这里")),
            (TASK, dict(plan(), scope="reply")),
            (TASK, {"scope": "state"}),
            (TASK, {"scope": "state", "steps": [OPEN, ["attach"], *plan()["steps"][1:]]}),
            (TASK, {"scope": "state", "steps": [*plan()["steps"], ["back"], ["visible", "输入框"]]}),
            (
                TASK,
                {
                    "steps": [
                        OPEN,
                        ["type", "打开计算器"],
                        ["submit", "text"],
                        ["verify", "semantic", "已打开"],
                    ]
                },
            ),
            (
                TASK,
                {"steps": [OPEN, ["type", "已完成"], ["submit", "text"], ["verify", "semantic", "已打开"]]},
            ),
            (TASK, {"scope": "state", "steps": [*plan()["steps"][:-1], ["verify", "contains", "计算器"]]}),
        ]:
            with self.subTest(task=task, raw=raw), self.assertRaises(ValueError):
                cloud.validate(raw, task)

    def test_explicit_ui_checks_and_prior_dialogue_can_precede_a_handoff(self):
        task = "先问计算器有什么用途，检查答案，再让小艺打开计算器并核对前台。"
        p = plan()
        p["steps"] = [
            OPEN,
            ["visible", "输入框"],
            ["type", "计算器有什么用途？"],
            ["submit", "text"],
            ["verify", "semantic", "用途"],
            ["type", "打开计算器", "再让小艺打开计算器"],
            *p["steps"][2:],
        ]
        self.assertEqual(cloud.validate(p, task)["turns"], 2)

    def test_discussing_an_app_stays_in_chat(self):
        task = "将“打开计算器”翻译成英文。"
        self.assertEqual(
            cloud.validate(
                {"steps": [OPEN, ["type", task], ["submit", "text"], ["verify", "semantic", "检查译文"]]},
                task,
            )["mode"],
            "semantic",
        )

    def test_goal_and_prompt_cannot_be_swapped_by_provider(self):
        with patch("cloud.ask", return_value=plan("时钟")), self.assertRaises(ValueError):
            cloud.plan(TASK)


def proof(app="计算器", samples=None):
    return {
        "version": 1,
        "observer": "UiWindow.focused",
        "before": "小艺",
        "target": app,
        "samples": [[90, "小艺"], [520, app], [910, app]] if samples is None else samples,
    }


class Evidence(unittest.TestCase):
    def test_fresh_stable_focus_is_necessary(self):
        self.assertEqual(fg.evaluate(proof(), "计算器")["status"], "pass")
        for data in [
            None,
            {},
            dict(proof(), before="计算器"),
            dict(proof(), version=True),
            dict(proof(), observer="reply"),
            proof("时钟"),
            proof(samples=[]),
            proof(samples=[[90, "计算器"]]),
            proof(samples=[[90, "计算器"], [91, "计算器"]]),
            proof(samples=[[30, "计算器"], [420, "计算器"], [650, "小艺"]]),
            proof(samples=[[30, "计算器"], [200, "未知"], [440, "计算器"]]),
            proof(samples=[[30, "计算器"], [12000, "计算器"]]),
            proof(samples=[[30, "计算器"], [29, "计算器"]]),
            proof(samples=[[True, "计算器"], [520, "计算器"]]),
            proof(samples=[[580, "其他应用"], [930, "其他应用"]]),
            proof(samples=[[0, {}]]),
            {"answer": "已打开"},
        ]:
            with self.subTest(data=data):
                self.assertEqual(fg.evaluate(data, "计算器")["status"], "review")

    def test_success_claim_is_ignored_and_wrong_app_is_a_failure(self):
        data = proof(samples=[[n, "小艺"] for n in range(100, 12300, 300)])
        data["answer"] = "已成功打开计算器"
        self.assertEqual(fg.evaluate(data, "计算器")["status"], "fail")
        data["samples"][2][1] = "未知"
        self.assertEqual(fg.evaluate(data, "计算器")["status"], "review")
        self.assertEqual(
            fg.evaluate(proof(samples=[[30, "时钟"], [760, "时钟"], [1120, "时钟"]]), "计算器")["status"],
            "fail",
        )

    def test_window_reader_never_collects_other_app_text(self):
        from unittest.mock import Mock

        link = Mock()
        link.act.return_value = "UiWindow#2"
        link.call.side_effect = [
            "private.bundle",
            True,
            "com.huawei.hmos.calculator",
            False,
            "com.huawei.hmos.clock",
            True,
        ]
        self.assertEqual([fg.focus(link) for _ in range(3)], ["其他应用", "未知", "时钟"])
        link.tree.assert_not_called()
        link.act.assert_called_with("findWindow", {"focused": True})

    def test_no_back_on_uncertain_or_changed_screen(self):
        from unittest.mock import Mock

        for observed in ["其他应用", "未知", "时钟", "桌面"]:
            d = Mock()
            d.focused_app.return_value = observed
            self.assertFalse(fg.restore(d, proof())["ok"])
            d.ui.assert_not_called()
            d.page.assert_not_called()
        d = Mock()
        d.focused_app.side_effect = ["计算器", "小艺"]
        self.assertTrue(fg.restore(d, proof())["ok"])
        d.ui.assert_called_once_with("keyEvent", "Back")
        d = Mock()
        d.focused_app.return_value = "计算器"
        self.assertFalse(fg.restore(d, proof(samples=[[20, "计算器"]]))["ok"])
        d.ui.assert_not_called()


class StateStub(Stub):
    def preflight_state(self):
        self.preflight = True

    def send_state(self, a, prompt, target):
        assert self.preflight and a == [prompt]
        self.sent.append(prompt)
        self.last_click = 0.03
        return proof(target), 0.91

    def restore_state(self, data):
        return dict(ok=True, action="back", reason="已返回小艺并核对焦点。")


class StateExecution(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for attr in ("SAMPLES", "REPORTS"):
            ctx = patch.object(engine, attr, Path(tmp.name) / attr)
            ctx.start()
            self.addCleanup(ctx.stop)

    def runner(self, cls=StateStub):
        return engine.Runner(
            driver_factory=cls,
            planner_fn=lambda *a: plan(),
            judge_fn=lambda *a: self.fail("must read system state"),
        )

    def test_evidence_report_and_local_recheck(self):
        r = self.runner()
        with patch("cloud.ask", side_effect=AssertionError):
            rid = r.start(dict(task=TASK, execute=True))
            r.worker.join(3)
            folder = engine.REPORTS / rid
            job = json.loads((folder / "run.json").read_text())
            self.assertEqual(job["status"], "pass", job)
            self.assertTrue(job["recovery"]["ok"])
            self.assertEqual(job["turns"][0]["foreground"], proof())
            self.assertNotIn("answer", job)
            self.assertEqual(job["checks"][0]["mode"], "foreground")
            self.assertEqual(recheck.evaluate(folder, semantic=True)["status"], "pass")
            html = (folder / "report.html").read_text()
            self.assertIn("前台应用", html)
            self.assertIn("已返回小艺", html)
            job["turns"][0].pop("foreground")
            job["turns"][0]["answer"] = "我已经打开了计算器"
            (folder / "run.json").write_text(json.dumps(job))
            self.assertEqual(recheck.evaluate(folder, semantic=True)["status"], "review")

    def test_preflight_before_drafting_or_session_preparation(self):
        class Unsupported(StateStub):
            def preflight_state(self):
                raise RuntimeError("不能读取焦点")

            def chat(self, *a, **kw):
                raise AssertionError

        r = self.runner(Unsupported)
        rid = r.start(dict(task=TASK, execute=True, clear_context=True))
        r.worker.join(3)
        j = json.loads((engine.REPORTS / rid / "run.json").read_text())
        self.assertIn("不能读取焦点", j["reason"])
        self.assertFalse(j["turns"])
        self.assertFalse(j["preparation"])

    def test_requested_return_without_evidence_abstains_and_pauses_queue(self):
        class FailedReturn(StateStub):
            def restore_state(self, data):
                raise RuntimeError("模拟连接断开")

        r = self.runner(FailedReturn)
        uid = r.batches.start(dict(cases=[TASK, TASK], execute=True))
        r.batches.worker.join(3)
        b = r.batches.get(uid)
        self.assertEqual(b["status"], "error")
        self.assertEqual([i["status"] for i in b["items"]], ["review", "skipped"])
        job = json.loads((engine.REPORTS / b["items"][0]["id"] / "run.json").read_text())
        self.assertEqual(job["checks"][0]["status"], "pass")
        self.assertEqual(job["checks"][1]["mode"], "return")
        self.assertEqual(b["summary"]["sent"], 1)
        self.assertIn("返回", b["reason"])
        self.assertFalse(b["items"][0]["recovery"]["ok"])

    def test_state_driver_sends_once_and_does_not_read_target_content(self):
        from unittest.mock import Mock

        from test_agent import node

        import device

        page = [
            node("id_text_input", "打开计算器", bundleName=device.APP),
            node("send_hot_area"),
            node("KeyBoard_arrow_up_circle"),
        ]
        d = object.__new__(device.Driver)
        d.log = d.check = lambda *a: None
        d.focused_app = Mock(side_effect=["小艺", "计算器", "计算器", "计算器", "计算器"])
        d.active_app = Mock(return_value="计算器")
        d.tap = Mock()
        d.page = Mock(side_effect=AssertionError)
        data, seconds = d.send_state(page, "打开计算器", "计算器")
        self.assertGreater(seconds, 0.3)
        self.assertEqual(fg.evaluate(data, "计算器")["status"], "pass")
        d.tap.assert_called_once()
        d.focused_app.return_value = "未知"
        d.focused_app.side_effect = None
        with self.assertRaises(RuntimeError):
            d.send_state(page, "打开计算器", "计算器")
        d.tap.assert_called_once()


class ActiveWindow(unittest.TestCase):
    def test_v2_requires_corresponding_active_owner_and_fresh_sample(self):
        data = dict(proof(), version=2, active=[990, "计算器"])
        self.assertEqual(fg.evaluate(data, "计算器")["status"], "pass")
        for bad in [
            None,
            [],
            [1, "计算器"],
            [3300, "计算器"],
            [990, "时钟"],
            [990, "未知"],
            ["a", "计算器"],
        ]:
            with self.subTest(sample=bad):
                self.assertEqual(fg.evaluate(dict(data, active=bad), "计算器")["status"], "review")

    def test_new_measurement_keeps_active_check_separate_from_focus(self):
        from unittest.mock import Mock

        link = Mock()
        link.act.return_value = "UiWindow#42"
        link.call.side_effect = ["com.huawei.hmos.calculator", True]
        self.assertEqual(fg.active(link), "计算器")
        link.act.assert_called_once_with("findWindow", {"actived": True})
        link.call.assert_called_with("UiWindow.isActived", "UiWindow#42", [])


class StateGrammar(unittest.TestCase):
    def test_transition_word_only_modifies_provable_window_state(self):
        for task in [
            "调出时钟，确认时钟变为当前活动窗口再切回小艺主对话。",
            "进入时钟，核对时钟成为系统前台，再返回小艺的普通会话。",
            "打开时钟，观察前台窗口，回到小艺原来的对话页面。",
        ]:
            with self.subTest(task=task):
                self.assertIsNotNone(fg.bind(task))
                self.assertEqual(fg.return_check(task, dict(ok=True))["status"], "review")
                self.assertEqual(fg.return_check(task, dict(ok=True, main=True))["status"], "pass")

    def test_unsupported_meanings_are_not_silently_removed(self):
        for task in [
            "开启时钟，确认为普通应用。",
            "打开时钟，核实时钟成为系统应用。",
            "调出时钟，返回小艺普通对话然后删除对话。",
            "调出时钟，再启动时钟。",
            "启动时钟，位置变为系统前台。",
            "打开时钟，切回计算器主对话。",
            "调出时钟，回到小艺主对话并解释界面。",
        ]:
            self.assertIsNone(fg.bind(task), task)

    def test_main_return_requires_a_live_main_composer_without_any_extra_gesture(self):
        from unittest.mock import Mock

        from test_destinations import screen

        page = screen("小艺")
        for pages, ok in [([page], True), ([screen("专用对话")] * 3, False)]:
            d = Mock()
            d.navigation_window.return_value = True
            d.page.side_effect = pages
            with patch.object(fg.time, "sleep"):
                recovery = fg.confirm_main(d, "打开时钟，返回小艺普通对话。", dict(ok=True, action="back"))
            self.assertEqual(recovery["ok"], ok)
            self.assertEqual(recovery["main"], ok)
            d.ui.assert_not_called()
            d.tap.assert_not_called()
        d = Mock()
        self.assertFalse(fg.confirm_main(d, "打开时钟，返回小艺主对话。", dict(ok=False))["ok"])
        d.page.assert_not_called()
