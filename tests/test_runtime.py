"""Synchronous, in-process tests for different observations, unknown outcomes and generic constraints."""

from concurrent.futures import ThreadPoolExecutor
from unittest import TestCase
from unittest.mock import Mock

from test_agent import Stub

import intent
import supervision
from interaction import Exchange, Message


class Adapter(Stub):
    def __init__(self):
        super().__init__(lambda msg: None, lambda: None)
        self.last_click = 0.009
        self.next_composer = Mock(return_value=["fresh"])

    def fill(self, page, text, src=None):
        self.focus = page
        self.draft = [text, src]
        return self.draft

    def send(self, draft, text, kind):
        assert draft is self.draft and draft[0] == text
        self.sent.append(text)
        reply = "结果" if kind == "text" else object()
        return ["after"], reply, 1.5, "实际消耗2积分" if kind == "image" else None

    def send_state(self, draft, text, target):
        self.sent.append(text)
        return {"target": target, "samples": []}, 0.9


class Interactions(TestCase):
    def test_same_interface_for_different_observations(self):
        d = Adapter()
        for kind in ("text", "image", "state"):
            m = Message("按目标操作", kind, "目标应用" if kind == "state" else None)
            op = Exchange(d, m)
            o = op.run(["start"])
            self.assertEqual(op.receipt["submission"], "observed")
            self.assertEqual(o.click, 0.009)
            self.assertEqual(o.value is None, kind == "state")
            self.assertEqual(o.cost is not None, kind == "image")
            self.assertNotIn("status", op.receipt)
        self.assertEqual(len(d.sent), 3)

    def test_followup_reacquires_view_and_avoids_stale_checks(self):
        d = Adapter()
        d.reply_evidence = {"old": True}
        x = Exchange(d, Message("换一种表述", "text", screen=True))
        x.run(["old"], previous_kind="text")
        self.assertEqual(d.focus, ["fresh"])
        self.assertEqual(x.receipt["screen_proof"], {})
        self.assertNotIn("reply_evidence", x.receipt)
        Exchange(d, Message("下一句", "text")).run(["old"], previous_kind="image")
        self.assertEqual(d.focus, ["ready"])
        form = Exchange(d, Message("描述附件", "text"))
        form.run(["with-attachment"], previous_kind="text", attachment=object())
        self.assertTrue(form.receipt["has_image"])
        self.assertEqual(d.focus, ["with-attachment"])
        d.next_composer.assert_called_once()

    def test_one_attempt_even_across_threads(self):
        d = Adapter()
        op = Exchange(d, Message("文案压缩", "text"))
        op.prepare(["open"])

        def submit(_):
            try:
                return op.submit().value
            except RuntimeError:
                return None

        with ThreadPoolExecutor(5) as pool:
            results = list(pool.map(submit, range(9)))
        self.assertEqual(results.count("结果"), 1)
        self.assertEqual(d.sent, ["文案压缩"])

    def test_interruption_does_not_allow_reuse(self):
        d = Adapter()
        d.send = Mock(side_effect=TimeoutError())
        op = Exchange(d, Message("继续", "image"))
        with self.assertRaises(TimeoutError):
            op.run(["draft"])
        self.assertEqual(op.receipt["submission"], "unknown")
        with self.assertRaises(RuntimeError):
            op.submit()
        with self.assertRaises(RuntimeError):
            op.run(["new"])
        d.send.assert_called_once()
        j = dict(status="error", task="test", id="demo", turns=[op.receipt], timing={})
        self.assertEqual(supervision.outcome(j)["kind"], "unconfirmed")
        self.assertEqual(intent.summarize(j)["delivery"]["unconfirmed"], 1)
        self.assertIsNone(intent.summarize(j)["timing_s"]["interaction"])

    def test_invalid_observations_do_not_reach_the_adapter(self):
        for args in (
            ("", "text"),
            ("x", "tap"),
            ("x", "state"),
            ("x", "image", "app"),
            ("x", "image", None, True),
        ):
            with self.assertRaises(ValueError):
                Message(*args)
        with self.assertRaises(RuntimeError):
            Exchange(Adapter(), Message("x", "text")).submit()


class Decisions(TestCase):
    def test_only_read_only_work_may_follow_inconclusive_check(self):
        for action in ("submit", "type", "tap", "swipe", "agent", "attach", "seek", "unknown"):
            with self.subTest(action=action):
                self.assertEqual(
                    supervision.after_check({"status": "review"}, [["visible", "x"], [action]]), "stop"
                )
        self.assertEqual(supervision.after_check({"status": "review"}, [["verify"], ["absent"]]), "observe")
        self.assertEqual(supervision.after_check({"status": "pass"}, [["type", "x"]]), "continue")
        self.assertEqual(supervision.after_check({"status": "fail"}, [["visible", "x"]]), "stop")

    def test_evidence_gap_is_distinct_from_mismatch(self):
        job = dict(
            status="review",
            turns=[{"wait": 1.2, "answer": "完成"}],
            checks=[{"mode": "semantic", "status": "review"}],
        )
        self.assertEqual(supervision.outcome(job)["kind"], "verifier")
        self.assertEqual(supervision.outcome({**job, "recovery": {"ok": False}})["kind"], "recovery")
        self.assertEqual(supervision.outcome({**job, "status": "fail"})["kind"], "mismatch")
        self.assertEqual(supervision.outcome({"status": "error", "turns": []})["kind"], "interrupted")
        self.assertIsNone(supervision.outcome({"status": "pass"}))


class PageChanges(TestCase):
    def test_target_arrived_while_agent_was_choosing(self):
        from test_discovery import Lab, home, pick

        import navigator

        labels = ["运单样式", "纸张方向"]
        entry = "排版目录"
        d = Lab({"home": home([entry, "颜色指南"])}, {})

        def choose(payload):
            d.pages["home"] = home(labels)
            return pick(entry)(payload)

        step = ["seek", *labels]
        _, v, r = navigator.Navigator(d, choose=choose).seek(d.page(), step)
        self.assertEqual(v["status"], "pass", r)
        self.assertTrue(r["resampled_before_action"])
        self.assertEqual(len(r["samples"]), 2)
        self.assertEqual(d.actions, [])
        self.assertEqual(navigator.evaluate(r, step)["status"], "pass")
        r["samples"].pop()
        self.assertEqual(navigator.evaluate(r, step)["status"], "review")

    def test_ambiguous_first_frame_is_only_read_until_stable(self):
        from test_discovery import Lab, fresh, home

        import navigator

        target = "符号说明"
        d = Lab({"home": home([target])}, {})
        start = fresh([target]) + fresh(["其他内容"])
        choose = Mock(side_effect=AssertionError)
        _, v, r = navigator.Navigator(d, choose=choose).seek(start, ["seek", target])
        self.assertEqual(v["status"], "pass", r)
        self.assertEqual(r["settle_reads"], 2)
        self.assertFalse(choose.called or d.actions)

    def test_never_act_while_overlapping_or_on_a_permission_sheet(self):
        from test_discovery import Lab, box, fresh, home

        import navigator

        busy = fresh([]) + fresh([])
        for page in [busy, home() + [box("modal", "Dialog", [0, 0, 110, 200])]]:
            d = Lab({"home": page}, {})
            choose = Mock(side_effect=AssertionError)
            _, v, r = navigator.Navigator(d, choose=choose).seek(busy, ["seek", "使用手册"])
            self.assertEqual(v["status"], "review", r)
            self.assertLessEqual(r.get("settle_reads", 0), 4)
            self.assertFalse(choose.called or d.actions)
