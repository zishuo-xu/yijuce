import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor

import engine


def response(value):
    return {
        "steps": [["open", "小艺"], ["type", value], ["submit", "text"], ["verify", "semantic", "核对结果"]]
    }


class ParallelPreview(unittest.TestCase):
    def runner(self, fn):
        r = engine.Runner(
            planner_fn=fn, driver_factory=lambda *_: self.fail("planning cannot touch hardware")
        )
        self.addCleanup(r.shutdown)
        return r

    def test_duplicate_goals_share_only_model_work_and_have_separate_steps(self):
        calls = []

        def plan(task, api):
            calls.append(task)
            time.sleep(0.04)
            return response(task)

        r = self.runner(plan)
        result = r.batches.preview({"cases": ["甲", "甲", "甲", "乙", "乙", "甲"]})
        self.assertCountEqual(calls, ["甲", "乙"])
        self.assertEqual(result["sends"], 6)
        result["plans"][0]["steps"][1][1] = "改写"
        self.assertEqual(result["plans"][1]["steps"][1][1], "甲")
        self.assertEqual(r.preview("甲")["steps"][1][1], "甲")

    def test_failed_model_work_can_be_retried_but_no_background_retry(self):
        n = []

        def fail_once(task, api):
            n.append(task)
            if len(n) == 1:
                time.sleep(0.06)
                raise RuntimeError("模拟失败")
            return response(task)

        r = self.runner(fail_once)
        with ThreadPoolExecutor(max_workers=3) as pool:
            calls = [pool.submit(r.preview, "相同目标") for _ in range(3)]
            for call in calls:
                with self.assertRaisesRegex(RuntimeError, "模拟失败"):
                    call.result(timeout=2)
        self.assertEqual(len(n), 1)
        self.assertEqual(r.preview("相同目标")["prompt"], "相同目标")
        self.assertEqual(len(n), 2)

    def test_different_inputs_and_provider_switch_do_not_share_pending_result(self):
        start, release = threading.Event(), threading.Event()

        def plan(task, api, inputs=None):
            if api is None:
                start.set()
                release.wait(3)
            return response(inputs[0] if inputs else ("旧" if api is None else "新"))

        r = self.runner(plan)
        with ThreadPoolExecutor(max_workers=3) as pool:
            old = pool.submit(r.preview, "目标")
            self.assertTrue(start.wait(1))
            r.config({"planner": {"provider": "opencode-go", "model": "deepseek-v4-pro"}})
            try:
                self.assertEqual(pool.submit(r.preview, "目标").result(1)["prompt"], "新")
                self.assertEqual(r.preview("目标", ["原话"])["prompt"], "原话")
            finally:
                release.set()
            self.assertEqual(old.result()["prompt"], "旧")
        self.assertEqual(r.preview("目标")["prompt"], "新")
