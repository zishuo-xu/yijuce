"""Hints are not device instructions. Throw them away on any scope mismatch."""

import json
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock

from test_discovery import Lab, fresh, home, pick

import navigator
import surface


class Forecast(unittest.TestCase):
    def setUp(self):
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.addCleanup(self.pool.shutdown)
        self.book = navigator.Memory()
        self.step = ["seek", "展馆编号", "轮渡时间"]
        self.portal = "活动指南"
        self.d = Lab(
            {"home": home([self.portal, "分类目录"]), "result": fresh(self.step[1:])},
            {("home", self.portal): "result"},
        )

    def future(self, choose=None):
        return navigator.Ranking(self.step, self.pool, choose or pick(self.portal), self.book)

    def run_with(self, hint, choose=None, step=None):
        nav = navigator.Navigator(
            self.d, choose=choose or Mock(side_effect=AssertionError), book=self.book, ranking=hint
        )
        return nav.seek(self.d.page(), step or self.step)

    def test_only_candidate_names_go_to_the_worker_no_handle_or_content(self):
        seen = []

        def choose(data):
            seen.append(data)
            return pick(self.portal)(data)

        view = self.d.page()
        view.append(
            {**view[-1], "text": "只可在本地出现", "_ancestors": (("Scroll", "chat_page.chat_view"),)}
        )
        hint = self.future(choose)
        self.assertTrue(hint.offer(view))
        hint.future.result(timeout=2)
        self.assertFalse(self.d.actions)
        self.assertEqual(len(seen), 1)
        body = json.dumps(seen, ensure_ascii=False)
        for value in ("只可在本地出现", "navigation.item", "bounds", "hostWindow"):
            self.assertNotIn(value, body)
        # Coordinates can move. The live control, including its new box, must be used.
        self.d.pages["home"][-2]["b"][0] += 5
        _, v, r = self.run_with(hint)
        self.assertEqual(v["status"], "pass", r)
        self.assertTrue(r["ranking"]["ready"])
        self.assertEqual(r["decisions"], 1)
        self.assertEqual(self.d.actions, [self.portal, "返回"])
        self.assertEqual(len(r["samples"]), 2)

    def test_edited_page_target_or_memory_reset_invalidates_the_suggestion(self):
        for fault in ("page", "epoch", "goal"):
            with self.subTest(fault=fault):
                self.setUp()
                hint = self.future(lambda _: {"choice": "stop"})
                self.assertTrue(hint.offer(self.d.page()))
                hint.future.result(timeout=2)
                step = list(self.step)
                if fault == "page":
                    self.d.pages["home"][-1]["text"] = "通行目录"
                elif fault == "epoch":
                    self.book.clear()
                else:
                    step.pop()
                resolve = Mock(side_effect=pick(self.portal))
                _, v, r = self.run_with(hint, resolve, step)
                self.assertEqual(v["status"], "pass", r)
                self.assertNotIn("ranking", r)
                resolve.assert_called_once()

    def test_draft_no_hint_and_model_refusal_no_second_provider(self):
        hint = self.future(lambda _: {"choice": "stop"})
        page = self.d.page()
        next(n for n in page if n["id"] == "id_text_input")["text"] = "private"
        self.assertFalse(hint.offer(page))
        self.assertIsNone(hint.future)
        self.assertTrue(hint.offer(self.d.page()))
        self.assertFalse(hint.offer(self.d.page()))
        _, v, r = self.run_with(hint)
        self.assertEqual(v["status"], "review", r)
        self.assertFalse(self.d.actions)

    def test_an_inflight_answer_cannot_authorize_a_stale_tap(self):
        ready = threading.Event()

        def choose(payload):
            ready.wait(2)
            self.d.pages["home"][-2]["text"] = "新导览"
            return pick(self.portal)(payload)

        hint = self.future(choose)
        hint.offer(self.d.page())

        class Delayed(navigator.Navigator):
            def decide(self, view, available):
                ready.set()
                return super().decide(view, available)

        nav = Delayed(self.d, choose=Mock(side_effect=AssertionError), book=self.book, ranking=hint)
        _, v, r = nav.seek(self.d.page(), self.step)
        self.assertEqual(v["status"], "review", r)
        self.assertFalse(self.d.actions)

    def test_verified_group_can_suggest_but_never_prove_a_larger_group(self):
        page = self.d.page()
        _, v, _ = self.run_with(None, pick(self.portal))
        self.assertEqual(v["status"], "pass")
        self.d.pages["extra"] = fresh(["其他服务"])
        self.d.edges[("home", "分类目录")] = "extra"
        self.step.append("报到位置")
        unused = Mock(side_effect=AssertionError)
        hint = self.future(unused)
        self.assertFalse(hint.offer(page))
        self.assertIsNone(hint.future)
        _, v, r = self.run_with(hint, lambda _: {"choice": "stop"})
        self.assertEqual(v["status"], "review")
        self.assertEqual(r["trace"][0]["via"], "关联记忆")
        self.assertEqual(r["samples"], [])
        self.assertTrue(r["restored"])
        self.assertNotIn("报到位置", str(self.book.entries))

    def test_conflicting_known_target_does_not_prefer_group(self):
        self.run_with(None, pick(self.portal))
        self.step.append("雪场通道")
        key = surface.project(self.d.page(), self.step[1:]).key
        self.book.remember(key, surface.key_for(["label", "雪场通道"]), "another")
        hint = self.future(lambda _: {"choice": "stop"})
        self.assertTrue(hint.offer(self.d.page()))
        _, v, _ = self.run_with(hint)
        self.assertEqual(v["status"], "review")
        self.assertEqual(self.d.actions, [self.portal, "返回"])


class Delivery(unittest.TestCase):
    def test_start_ranking_on_completed_turn_not_streaming_toolbar(self):
        from unittest.mock import patch

        from test_agent import answer
        from test_observation import Observing, current

        step = ["seek", "参考手册"]
        initial = home(["游览指南", "主题目录"]) + answer()[:-1]
        final = home(["活动指南", "主题目录"]) + answer()
        seen = []

        def choose(data):
            seen.append([x["name"] for x in data["candidates"]])
            return {"choice": "stop"}

        with ThreadPoolExecutor(max_workers=1) as pool, patch("device.time.sleep"):
            hint = navigator.Ranking(step, pool, choose, navigator.Memory())
            d = Observing([initial, final, final])
            d.lookahead = hint
            d.send(current(), "Q", "text")
            hint.future.result(timeout=2)
            self.assertEqual(seen, [["主题目录", "活动指南"]])
            self.assertEqual(d.taps, ["send_hot_area"])

    def test_forecast_can_arrive_from_a_prior_turn_and_is_validated_again(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch

        from test_agent import FOLLOW, MULTI, Stub
        from test_batches import spec
        from test_discovery import GOAL, PLAN, TARGETS

        import engine

        events = []

        class Phone(Stub):
            fast_observe = True

            def __init__(self, *args):
                super().__init__(*args)
                self.lab = Lab({"home": home(), "end": fresh(TARGETS)}, {("home", "游览指南"): "end"})
                self.link = True
                self.order = 0

            def warmup(self):
                pass

            def focused_app(self):
                return "小艺"

            def active_app(self):
                return "小艺"

            def page(self):
                return self.lab.page()

            def ui(self, *args):
                return self.lab.ui(*args)

            def tap(self, n):
                return self.lab.tap(n)

            def send(self, a, prompt, mode):
                self.order += 1
                events.append("submit")
                if self.order == 1 and getattr(self, "lookahead", None):
                    self.lookahead.offer(self.page())
                    self.lookahead.future.result(timeout=2)
                return self.page(), str(41 + self.order), 0.002, None

        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(engine, "REPORTS", Path(tmp) / "r"),
            patch.object(engine, "SAMPLES", Path(tmp) / "s"),
        ):

            def choose(payload):
                events.append("rank")
                return pick("游览指南")(payload)

            r = engine.Runner(
                driver_factory=Phone,
                planner_fn=lambda task, *_: {"steps": MULTI} if task == FOLLOW else PLAN,
                decision_fn=choose,
                judge_fn=lambda *a: dict(status="pass", reason="确认本轮回答。"),
            )
            try:
                b = r.batches.start(spec(FOLLOW, GOAL))
                r.batches.worker.join(4)
                result = r.batches.get(b)
                self.assertEqual(result["status"], "pass", result.get("reason"))
                self.assertEqual(events, ["submit", "rank", "submit"])
                job = json.loads((engine.REPORTS / result["items"][1]["id"] / "run.json").read_text())
                self.assertTrue(job["navigation"][0]["ranking"]["ready"])
            finally:
                r.shutdown()
