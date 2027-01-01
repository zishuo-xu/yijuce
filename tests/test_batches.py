"""Queue locking, replay safety, budgets and per-case evidence."""

import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_agent import Stub

import engine


def make_plan(task, api=None, **kwargs):
    return {
        "steps": [
            ["open", "小艺"],
            ["type", "请计算 6×7，只输出数字"],
            ["submit", "text"],
            ["verify", "exact", task[-2:]],
        ]
    }


def spec(*cases):
    return dict(
        name="离线批次",
        cases=[dict(task=t) for t in cases],
        execute=True,
        request_id="offline-suite-101",
        max_images=0,
    )


class BatchTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for key in ("REPORTS", "SAMPLES"):
            context = patch.object(engine, key, Path(tmp.name) / key)
            context.start()
            self.addCleanup(context.stop)
        self.r = engine.Runner(driver_factory=Stub, planner_fn=make_plan)
        self.assertTrue(hasattr(self.r, "batches"), "Need a batch owner shared by every runner entry point")
        self.q = self.r.batches
        self.addCleanup(self.r.shutdown)

    def wait(self, uid):
        self.q.worker.join(5)
        self.assertIsNone(self.q.active)
        return self.q.get(uid)

    def test_keep_going_after_product_failure_and_deduplicate(self):
        body = spec("应恰好为 41", "应恰好为 42")
        uid = self.q.start(body)
        b = self.wait(uid)
        self.assertEqual(b["status"], "fail", b)
        self.assertEqual([r["status"] for r in b["items"]], ["fail", "pass"])
        self.assertEqual(b["summary"]["counts"]["pass"], 1)
        self.assertEqual(b["summary"]["sent"], 2)
        self.assertEqual(self.q.start(body), uid)
        self.assertEqual(len(list(engine.REPORTS.glob("*/run.json"))), 2)
        with self.assertRaises(RuntimeError):
            self.q.start(spec("应恰好为 42"))

    def test_optional_plan_isolation_keeps_all_rows_and_one_budget(self):
        base = self.r.planner_fn

        def independent(task, api=None, **kw):
            if "不支持" in task:
                raise ValueError("当前证据不充分")
            return base(task, api, **kw)

        self.r.planner_fn = independent
        body = spec("计算并核对42", "目标不支持", "再独立核对42")
        with self.assertRaises(ValueError):
            self.q.preview(body)
        body.update(independent=True, max_sends=2)
        p = self.q.preview(body)
        self.assertEqual(p["sends"], 2)
        self.assertEqual(len(p["plans"]), 3)
        self.assertTrue(p["plans"][1]["unavailable"])
        run = self.wait(self.q.start(body))
        self.assertEqual([r["status"] for r in run["items"]], ["pass", "skipped", "pass"])
        self.assertNotIn("id", run["items"][1])
        self.assertEqual(run["summary"]["sent"], 2)
        self.assertEqual(run["status"], "review")
        self.assertTrue(run["released"])

    def test_early_structural_rejection_cannot_stop_other_independent_goals(self):
        real = self.r.offer

        def offer(case):
            if case["task"] == "无效目标":
                raise ValueError("无法绑定")
            return real(case)

        body = spec("无效目标", "独立核对42")
        with patch.object(self.r, "offer", side_effect=offer):
            with self.assertRaises(ValueError):
                self.q.preview(body)
            p = self.q.preview(dict(body, independent=True))
            self.assertTrue(p["plans"][0]["unavailable"])
            self.assertEqual(p["sends"], 1)
            self.assertFalse(list(engine.REPORTS.glob("*/run.json")))

    def test_isolation_never_exempts_global_limits_or_transport_failure(self):
        base = self.r.planner_fn

        def independent(task, api=None, **kw):
            if task == "不可解析":
                raise ValueError("不支持")
            if task == "连接中断":
                raise RuntimeError("模型连接失败")
            return base(task, api, **kw)

        self.r.planner_fn = independent
        for k, bad in enumerate(["不可解析", "连接中断"]):
            body = spec(bad, "核对42")
            body.update(independent=True, max_sends=0 if not k else 2, request_id="refuse-only-" + str(k))
            r = self.wait(self.q.start(body))
            self.assertTrue(all("id" not in entry for entry in r["items"]))
            self.assertEqual(r["status"], "error")
        with self.assertRaises(ValueError):
            self.q.start(dict(spec("核对42"), independent="yes"))

    def test_unavailable_local_reader_stops_entire_queue_before_first_send(self):
        with patch("screenreader.available", return_value=False):
            b = self.wait(self.q.start(spec("应恰好为 42", "用屏幕识别核对本轮回复，应恰好为 42")))
        self.assertEqual(b["status"], "error")
        self.assertIn("识屏", b["reason"])
        self.assertFalse(list(engine.REPORTS.glob("*/run.json")))

    def test_image_budget_checked_before_any_gesture(self):
        self.r.planner_fn = lambda *a: {
            "steps": [
                ["open", "小艺"],
                ["type", "画张画"],
                ["submit", "image"],
                ["verify", "review", "检查对应主题"],
            ]
        }
        b = self.wait(self.q.start(spec("创作")))
        self.assertEqual(b["status"], "error")
        self.assertIn("上限", b["reason"])
        self.assertFalse(list(engine.REPORTS.glob("*/run.json")))

    def test_cannot_start_unconfirmed_or_unsafe_batch(self):
        for payload in [
            spec(),
            dict(spec("题目"), execute=False),
            dict(spec("题目"), max_images=-1),
            dict(spec("题目"), max_images=True),
            dict(spec("题目"), cases=[{"task": "UI", "steps": [["tap", "发送"]]}]),
        ]:
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                self.q.start(payload)
        self.assertIsNone(self.q.active)

    def test_stop_propagates_and_locks_survive_browser_exit(self):
        ready = threading.Event()
        release = threading.Event()

        class Waiting(Stub):
            def fill(self, *a):
                ready.set()
                release.wait(2)
                self.check()
                return super().fill(*a)

        self.r.driver_factory = Waiting
        uid = self.q.start(spec("应恰好为 42", "继续检查 42"))
        try:
            self.assertTrue(ready.wait(2))
            self.assertEqual(self.r.state()["batch"], uid)
            with self.assertRaises(RuntimeError):
                self.r.start(dict(task="竞争手机", execute=True))
            with self.assertRaises(RuntimeError):
                self.r.config({})
            with self.assertRaises(RuntimeError):
                self.q.start(dict(spec("争夺手机"), request_id="other-key-99"))
            self.q.cancel(uid)
        finally:
            release.set()
        b = self.wait(uid)
        self.assertEqual(b["status"], "stopped")
        self.assertEqual([r["status"] for r in b["items"]], ["stopped", "skipped"])
        self.assertFalse(self.r.active)
        self.assertEqual(b["summary"]["sent"], 0)

    def test_uncertain_send_is_never_retried(self):
        class Failing(Stub):
            def send(self, *a):
                raise RuntimeError("连接中断")

        self.r.driver_factory = Failing
        b = self.wait(self.q.start(spec("第一题 42", "第二题 42")))
        self.assertEqual([r["status"] for r in b["items"]], ["error", "skipped"])
        self.assertEqual(len(list(engine.REPORTS.glob("*/run.json"))), 1)
        self.assertEqual(b["summary"]["unconfirmed"], 1)
        self.assertEqual(len(self.q.listing()), 1)
        self.assertFalse(self.r.state()["batch"])

    def test_continue_only_unsent_skips_including_budget(self):
        class Failing(Stub):
            def send(self, *args):
                raise RuntimeError("连接中断")

        self.r.driver_factory = Failing
        uid = self.q.start(spec("第一题 42", "第二题 42", "最后 42"))
        b = self.wait(uid)
        self.assertEqual([v["status"] for v in b["items"]], ["error", "skipped", "skipped"])
        self.r.driver_factory = Stub
        self.assertTrue(hasattr(self.q, "resume_skipped"))
        with self.assertRaises(ValueError):
            self.q.resume_skipped(uid, {})
        child = self.q.resume_skipped(uid, {"execute": True})
        new = self.wait(child)
        self.assertEqual(new["parent"], uid)
        self.assertEqual([v["task"] for v in new["items"]], ["第二题 42", "最后 42"])
        self.assertEqual(self.q.resume_skipped(uid, {"execute": True}), child)
        self.assertEqual(len(list(engine.REPORTS.glob("*/run.json"))), 3)
        self.assertEqual(new["status"], "pass")

    def test_recovery_no_retry_after_crash(self):
        uid = self.q.start(spec("应恰好为 42"))
        b = self.wait(uid)
        b["status"] = "running"
        b["items"][0]["status"] = "running"
        self.q.save(b)
        self.q.recover()
        b = self.q.get(uid)
        self.assertEqual(b["status"], "error")
        self.assertFalse(self.r.active)
        self.assertEqual(self.q.start(spec("应恰好为 42")), uid)
        self.assertEqual(len(list(engine.REPORTS.glob("*/run.json"))), 1)

    def test_preview_never_runs_phone(self):
        b = self.q.preview(spec("题 42", "另一题 42"))
        self.assertEqual((b["sends"], b["images"]), (2, 0))
        self.assertEqual(b["plans"][0]["steps"][-1], ["verify", "exact", "42"])
        self.assertFalse(list(engine.REPORTS.glob("*/run.json")))

    def test_missing_test_image_never_selected_by_guessing(self):
        self.r.planner_fn = lambda *a: {
            "steps": [
                ["open", "小艺"],
                ["attach"],
                ["type", "调整颜色"],
                ["submit", "image"],
                ["verify", "gray", "去色"],
            ]
        }
        b = self.wait(self.q.start(dict(spec("测试图片"), max_images=1)))
        self.assertEqual(b["status"], "error")
        self.assertIn("样图", b["reason"])
        self.assertFalse(list(engine.REPORTS.glob("*/run.json")))

    def test_http_preflight_start_history_and_evidence(self):
        import urllib.error
        import urllib.request

        import server

        with (
            server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler) as http,
            patch.object(server, "PORT", http.server_port),
            patch.object(server, "runner", self.r),
            patch.object(server, "REPORTS", engine.REPORTS),
        ):
            threading.Thread(target=http.serve_forever, daemon=True).start()

            def call(url="", body=None, auth=True):
                req = urllib.request.Request(
                    f"http://127.0.0.1:{http.server_port}/v1/batches" + url,
                    data=None if body is None else json.dumps(body).encode(),
                    headers={"Authorization": "Bearer " + server.TOKEN if auth else ""},
                )
                with urllib.request.urlopen(req, timeout=4) as response:
                    return json.load(response)

            try:
                with self.assertRaises(urllib.error.HTTPError) as ex:
                    call(auth=False)
                self.assertEqual(ex.exception.code, 401)
                ex.exception.close()
                try:
                    preview = call("/preview", spec("应恰好为 42"))
                except urllib.error.HTTPError as e:
                    self.fail(f"Preview missing, HTTP {e.code}")
                self.assertEqual(preview["sends"], 1)
                uid = call("", spec("应恰好为 42"))["id"]
                self.wait(uid)
                self.assertEqual(call("/" + uid)["status"], "pass")
                self.assertEqual(call()[0]["id"], uid)
                self.assertIn("id", call("/" + uid)["items"][0])
            finally:
                http.shutdown()


if __name__ == "__main__":
    unittest.main()
