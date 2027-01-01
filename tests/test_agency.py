"""Exercise the controller against a changing, app-independent instrument."""

import unittest
from collections import deque
from importlib import import_module


class Port:
    def __init__(self, *frames):
        self.frames = deque(frames)
        self.actions = []
        self.last = None
        self.cancelled = False

    def observe(self):
        if self.frames:
            self.last = self.frames.popleft()
        return self.last

    def check(self):
        if self.cancelled:
            raise InterruptedError

    def perform(self, frame, option):
        self.actions.append((frame.key, option.name))


class LoopTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(
            __import__("importlib").util.find_spec("agency"), "missing grounded controller"
        )
        self.a = import_module("agency")
        self.calls = []

    def decide(self, request):
        self.calls.append(request)
        return {"pick": 2}

    def run_port(self, port, **kwargs):
        loop = self.a.Loop("检验温度读数", port, self.decide, **kwargs)
        return loop.run()

    def test_sole_action_needs_no_model_and_completes_on_observed_goal(self):
        a = self.a
        f = a.Frame("sensor", "1", (a.Tool("read", "读取"),))
        p = Port(f, a.Frame("receipt", "2", done=True))
        r = self.run_port(p)
        self.assertEqual(p.actions, [("1", "read")])
        self.assertTrue(r["completed"])
        self.assertFalse(self.calls)

    def test_unfamiliar_page_invokes_model_and_rebinds_after_selector_moves(self):
        a = self.a
        opts = (a.Tool("labels", "读标注", touch=True), a.Tool("chart", "读图表", touch=True))
        old, new = (a.Frame("monitor", k, opts, context={"mode": "夜间"}) for k in ("a", "b"))
        p = Port(old, new, new, new, a.Frame("done", "c", done=True))
        r = self.run_port(p)
        self.assertTrue(r["completed"])
        self.assertEqual(p.actions, [("b", "chart")])
        self.assertEqual(r["stale"], 1)
        self.assertEqual(self.calls[0]["context"], {"mode": "夜间"})
        self.assertNotIn("key", self.calls[0])

    def test_no_duplicate_effect_even_after_return_on_different_surface(self):
        a = self.a
        action = a.Tool("apply", "提交", touch=True, effect="delivery")
        f, g = [a.Frame("form", k, (action,)) for k in ("a", "b")]
        p = Port(f, f, g, g)
        r = self.run_port(p, grants={"delivery"})
        self.assertEqual(p.actions, [("a", "apply")])
        self.assertFalse(r["completed"])
        self.assertEqual(r["issued"], ["delivery"])

    def test_permission_is_not_inferred_from_button_or_model(self):
        a = self.a
        p = Port(a.Frame("new", "1", (a.Tool("pay", "付款", touch=True, effect="fee"),)))
        self.assertFalse(self.run_port(p)["completed"])
        self.assertFalse(p.actions or self.calls)

    def test_explicit_stop_and_malformed_choice_never_enter_the_executor(self):
        a = self.a
        f = a.Frame("any", "x", (a.Tool("one", "甲"), a.Tool("two", "乙")))
        for bad in ({"pick": 0}, {"pick": True}, {"pick": 3}, {"pick": 1, "tap": [1, 2]}, {}):
            p = Port(f)
            result = a.Loop("查验", p, lambda req: bad).run()
            self.assertFalse(result["completed"])
            self.assertFalse(p.actions)

    def test_same_page_uses_new_read_strategy_after_stalled_observation(self):
        a = self.a
        f = a.Frame("page", "same", (a.Tool("line", "行"), a.Tool("region", "分区")))
        p = Port(f, f, a.Frame("read", "new", done=True))
        r = self.run_port(p)
        self.assertTrue(r["completed"])
        self.assertEqual(p.actions, [("same", "region"), ("same", "line")])
        self.assertEqual(len(self.calls), 1)

    def test_changed_choices_invalidate_decision_even_if_view_key_reused(self):
        a = self.a
        old = a.Frame("picker", "1", (a.Tool("select", "勾选", touch=True),))
        new = a.Frame("picker", "1", (a.Tool("select", "提交", touch=True, effect="send"),))
        p = Port(old, new, new)
        self.assertFalse(self.run_port(p)["completed"])
        self.assertFalse(p.actions)

    def test_noop_read_exhaustion_is_not_a_pass(self):
        a = self.a
        p = Port(a.Frame("loop", "x", (a.Tool("read", "读"),)))
        r = self.run_port(p)
        self.assertFalse(r["completed"])
        self.assertEqual(len(p.actions), 1)

    def test_response_timeout_is_reserved_before_host_io(self):
        a = self.a
        p = Port(a.Frame("form", "x", (a.Tool("send", "发送", touch=True, effect="one"),)))

        def throw(*args):
            raise TimeoutError

        p.perform = throw
        loop = a.Loop("测试", p, self.decide, grants={"one"})
        with self.assertRaises(TimeoutError):
            loop.run()
        self.assertEqual(loop.report["issued"], ["one"])
        self.assertFalse(loop.report["completed"])
        with self.assertRaises(RuntimeError):
            loop.run()

    def test_cancel_during_decision_precedes_dispatch(self):
        a = self.a
        p = Port(a.Frame("x", "id", (a.Tool("a", "甲"), a.Tool("b", "乙"))))

        def stopped(req):
            p.cancelled = True
            return {"pick": 1}

        with self.assertRaises(InterruptedError):
            a.Loop("t", p, stopped).run()
        self.assertFalse(p.actions)

    def test_cycles_end_without_repeating_clicks(self):
        a = self.a
        f = a.Frame("first", "1", (a.Tool("go", "查看", touch=True),))
        g = a.Frame("second", "2", (a.Tool("back", "返回", touch=True),))
        p = Port(f, f, g, g, f, f)
        r = self.run_port(p)
        self.assertFalse(r["completed"])
        self.assertEqual(p.actions, [("1", "go"), ("2", "back")])
