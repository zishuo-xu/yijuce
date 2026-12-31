"""Synthetic control trees. No real clearing, deleting or device access."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from test_agent import FOLLOW, MULTI, Stub, node

import cases
import cloud
import conversation as c
import device
import engine


def control(key="", text="", kind="Text", box=(10, 10, 70, 38), **kw):
    return {**node(key, text, kind, **kw), "b": list(box)}


def chat(ambiguous=False):
    items = [
        control("root", bundleName=device.APP),
        control("ChatTitleBar", box=(0, 0, 640, 130)),
        control("ChatTitleMenu", kind="Row", box=(380, 10, 625, 100)),
        control("id_text_input", kind="TextArea", box=(50, 1050, 525, 1120)),
        control("KeyBoard_plus_circle"),
    ]
    for i, key in enumerate(["", "title_bar.broadcastType.icon", ""]):
        items.append(
            control(key, kind="Button", box=(390 + i * 80, 12, 450 + i * 80, 92), clickable="true")
        )
    if ambiguous:
        items.append(control(kind="Button", box=(380, 10, 388, 18), clickable="true"))
    return items


def panel(full=True):
    a = [
        control("root", bundleName=device.APP),
        control("HdsTitleBar"),
        control("MoreMenu", kind="Button"),
        control(text="创建新话题"),
        control(text="搜索对话记录"),
        control(text="授权管理"),
        control(kind="Scroll", box=(0, 120, 640, 1150)),
    ]
    if full:
        for i, label in enumerate(["清除上下文", "删除对话记录"]):
            y = 700 + i * 160
            a.extend(
                [
                    control(kind="Button", box=(60, y, 590, y + 120), clickable="true"),
                    control(text=label, box=(90, y + 12, 310, y + 100)),
                ]
            )
    return a


def confirmation(title="确定要清除上下文吗？", action="清除"):
    return [
        control("root", bundleName=device.APP),
        control(kind="Dialog", box=(10, 380, 610, 810)),
        control(text=title, box=(65, 420, 500, 480)),
        control(text="取消", kind="Button", box=(24, 630, 275, 740), clickable="true"),
        control(text=action, kind="Button", box=(337, 630, 586, 740), clickable="true"),
    ]


class Selectors(unittest.TestCase):
    def test_actions_have_separate_exact_controls_and_reject_untrusted_text(self):
        self.assertEqual(c.menu_button(chat())["b"][0], 550)
        self.assertIsNone(c.menu_button(chat(True)))
        self.assertEqual(c.setting(panel(), "clear_context")["b"][1], 700)
        self.assertEqual(c.setting(panel(), "delete_history")["b"][1], 860)
        self.assertIsNone(c.setting(chat() + [control(text="删除对话记录")], "delete_history"))
        self.assertIsNone(c.setting(panel() + [panel()[-1]], "delete_history"))
        foreign = panel()
        foreign[-1]["owner"] = "other.app"
        self.assertIsNone(c.setting(foreign, "delete_history"))
        fake = panel()
        fake[-1]["text"] = "删除全部账号"
        self.assertIsNone(c.setting(fake, "delete_history"))

    def test_dialog_requires_exact_action_scope_cancel_and_app(self):
        self.assertIsNotNone(c.confirmation(confirmation(), "clear_context"))
        self.assertIsNone(c.confirmation(confirmation(), "delete_history"))
        for title in [
            "是否删除账户？",
            "清空全部应用数据",
            "删除所有设备的对话记录",
            "删除对话记录和记忆",
            "确定退出？",
        ]:
            self.assertIsNone(c.confirmation(confirmation(title, "删除"), "delete_history"), title)
        self.assertIsNotNone(c.confirmation(confirmation("是否删除对话记录？", "删除"), "delete_history"))
        self.assertIsNone(c.confirmation(confirmation()[0:3] + confirmation()[4:], "clear_context"))
        self.assertIsNone(c.confirmation(panel() + [control(text="确定")], "clear_context"))

    def test_missing_option_or_cancel_never_guesses_a_control(self):
        self.assertFalse(c.setting(panel(False), "clear_context"))
        self.assertIsNone(c.menu_button(chat() + [control("send_hot_area")]))
        broken = chat()
        broken[3]["text"] = "unfinished"
        self.assertIsNone(c.menu_button(broken))

    def test_simulated_flow_swipes_and_confirms_only_requested_operation(self):
        class Phone:
            def __init__(self):
                self.a = chat()
                self.actions = []

            def check(self):
                pass

            def log(self, _):
                pass

            def page(self):
                return self.a

            def tap(self, item):
                self.actions.append(item["b"][0])
                if item["b"][0] == 550:
                    self.a = panel(False)
                elif item["b"][1] == 700:
                    self.a = confirmation()
                elif item["b"][0] == 337:
                    self.a = chat() + [control(text="已清除上下文", kind="Toast")]
                else:
                    raise AssertionError("unsafe target")

            def ui(self, op, *args):
                self.actions.append(op)
                if op == "swipe":
                    self.a = panel()
                else:
                    raise AssertionError(op)

            def until(self, check, msg, seconds=9):
                if not check(self.a):
                    raise RuntimeError(msg)
                return self.a

        d = Phone()
        a = c.reset(d, chat(), "clear_context")
        self.assertEqual(d.actions, [550, "swipe", 60, 337])
        self.assertTrue(device.by(a, "id_text_input"))

    def test_model_or_imported_file_cannot_trigger_deletion(self):
        raw = {
            "task": "正常测试",
            "clear_context": True,
            "delete_history": True,
            "confirm_delete_history": True,
        }
        safe = cases.as_run(cases.normalize(raw), {"execute": True})
        self.assertFalse(safe.get("delete_history"))
        self.assertFalse(safe.get("clear_context"))
        for name in ("清除上下文", "删除对话记录"):
            with self.assertRaises(ValueError):
                cloud.validate(
                    {"steps": [["open", "小艺"], ["tap", name], ["visible", "输入框"]]}, "点" + name
                )
            with self.assertRaises(ValueError):
                cloud.validate(
                    {
                        "steps": [
                            ["open", "小艺"],
                            ["type", name],
                            ["submit", "text"],
                            ["verify", "semantic", "确认"],
                        ]
                    },
                    name,
                )


class Integration(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        for key in ("REPORTS", "SAMPLES"):
            ctx = patch.object(engine, key, Path(t.name) / key)
            ctx.start()
            self.addCleanup(ctx.stop)
        events = self.events = []

        class Driver(Stub):
            def reset_conversation(self, a, kind):
                events.append(kind)
                if getattr(self, "bad", False):
                    raise RuntimeError("证据不足")
                return a

            def send(self, *args):
                events.append("send")
                return super().send(*args)

        self.driver = Driver
        self.r = engine.Runner(
            driver_factory=Driver,
            planner_fn=lambda *args: {"steps": MULTI},
            judge_fn=lambda *args: dict(status="pass", reason="结果正确"),
        )
        self.addCleanup(self.r.shutdown)

    def start(self, **opts):
        return self.r.start(dict(task=FOLLOW, execute=True, **opts))

    def test_multi_turn_resets_once_per_case_and_dedupe_never_repeats(self):
        body = dict(clear_context=True, request_id="once-only-555")
        rid = self.start(**body)
        self.r.worker.join(4)
        self.assertEqual(rid, self.start(**body))
        self.assertEqual(self.events, ["clear_context", "send", "send"])
        j = json.loads((engine.REPORTS / rid / "run.json").read_text())
        self.assertEqual(j["preparation"][0]["status"], "confirmed")
        self.assertIn("会话准备", j["timing"])
        with self.assertRaises(RuntimeError):
            self.start(request_id=body["request_id"])

    def test_enabled_delete_requires_run_time_consent_no_coercion(self):
        for body in [
            dict(delete_history=True),
            dict(delete_history=1, confirm_delete_history=True),
            dict(clear_context="false"),
        ]:
            with self.assertRaises(ValueError):
                self.start(**body)
        self.start(delete_history=True, confirm_delete_history=True)
        self.r.worker.join(4)
        self.assertEqual(self.events, ["delete_history", "send", "send"])

    def test_batch_each_case_reset_before_first_interaction(self):
        req = dict(cases=[FOLLOW, FOLLOW], execute=True, delete_history=True, clear_context=True)
        with self.assertRaises(ValueError):
            self.r.batches.start(req)
        self.r.batches.start({**req, "confirm_delete_history": True})
        self.r.batches.worker.join(5)
        self.assertEqual(self.events, ["clear_context", "delete_history", "send", "send"] * 2)

    def test_stop_on_unverified_reset(self):
        self.driver.bad = True
        uid = self.r.batches.start(dict(cases=[FOLLOW, FOLLOW], execute=True, clear_context=True))
        self.r.batches.worker.join(5)
        b = self.r.batches.get(uid)
        self.assertEqual(self.events, ["clear_context"])
        self.assertEqual([x["status"] for x in b["items"]], ["error", "skipped"])
        self.assertFalse(b["summary"]["sent"])
