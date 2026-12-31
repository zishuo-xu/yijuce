"""Exercise the HTTP contract using temporary evidence only."""

import json
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from test_agent import Stub
from test_batches import make_plan

import engine
import server


class ReviewAPI(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        for obj, k, v in (
            (engine, "REPORTS", Path(t.name) / "reports"),
            (engine, "SAMPLES", Path(t.name) / "samples"),
            (server, "REPORTS", Path(t.name) / "reports"),
            (server, "runner", engine.Runner(driver_factory=Stub, planner_fn=make_plan)),
        ):
            ctx = patch.object(obj, k, v)
            ctx.start()
            self.addCleanup(ctx.stop)
        self.web = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        self.addCleanup(self.web.server_close)
        self.addCleanup(self.web.shutdown)
        threading.Thread(target=self.web.serve_forever, daemon=True).start()
        self.addCleanup(server.runner.shutdown)

    def call(self, path, body=None):
        req = Request(
            f"http://127.0.0.1:{self.web.server_port}/v1/" + path,
            data=None if body is None else json.dumps(body).encode(),
            headers={"Host": f"127.0.0.1:{server.PORT}", "Authorization": "Bearer " + server.TOKEN},
        )
        with urlopen(req, timeout=5) as resp:
            return resp.read().decode("utf-8-sig") if path.endswith((".csv", ".html")) else json.load(resp)

    def test_feedback_recheck_csv_and_settings(self):
        self.assertTrue(self.call("learning")["enabled"])
        self.assertFalse(self.call("learning", {"enabled": False})["enabled"])
        self.assertEqual(self.call("references"), [])
        uid = self.call("batches", dict(cases=["答案必须等于 42", "答案必须等于 43"], execute=True))["id"]
        server.runner.batches.worker.join(4)
        b = self.call("batches/" + uid)
        self.assertEqual(b["status"], "fail")
        self.assertIn("答案必须等于 42", self.call("batches/" + uid + "/report.csv"))
        report = self.call("batches/" + uid + "/report.html")
        self.assertIn("答案必须等于 42", report)
        self.assertIn("未通过", report)
        self.assertNotIn("<script", report.lower())
        rid = b["items"][0]["id"]
        before = self.call("runs/" + rid)
        with patch.object(Stub, "connect", side_effect=AssertionError):
            self.assertEqual(self.call("runs/" + rid + "/recheck", {})["status"], "pass")
            self.assertEqual(self.call("runs/" + rid + "/reference", {"label": "fail"})["label"], "fail")
            self.assertEqual(self.call("learning")["score"]["false_pass"], 1)
            self.assertEqual(self.call("references")[0]["id"], rid)
            self.assertEqual(self.call("runs/" + rid), before)
            self.call("learning", {"clear": True})
            self.assertEqual(self.call("learning")["score"]["eligible"], 1)
        for url, body in [
            ("runs/" + rid + "/recheck", {"visual": "false"}),
            ("runs/" + rid + "/reference", {}),
            ("learning", {"clear": "false"}),
        ]:
            with self.assertRaises(HTTPError) as e:
                self.call(url, body)
            self.assertEqual(e.exception.code, 400)
            e.exception.close()

    def test_hybrid_api_and_metered_plan_do_not_modify_legacy_wire_format(self):
        from test_hybrid_runner import billed
        from test_jev import answers

        import jev

        server.REPORTS.mkdir(parents=True, exist_ok=True)
        with patch.object(jev.Transport, "__call__", side_effect=answers):
            v = self.call("config/decision", {"mode": "hybrid", "provider": "opencode-go"})
            self.assertEqual(v["probe_usage"]["calls"], 1)
            self.assertEqual(v["decision"]["model"], "jev-1.16")
            with patch.object(server.runner, "planner_fn", side_effect=billed):
                target = {"task": "需要核对乘积"}
                first = self.call("plan/usage", target)
                self.assertEqual(first["model_usage"]["calls"], 1)
                self.assertEqual(first["plan"], self.call("plan", target))
                self.assertEqual(self.call("plan/usage", target)["model_usage"]["calls"], 0)
            self.assertEqual(
                self.call("config/decision", {"mode": "planner"})["decision"]["mode"], "planner"
            )
            self.assertFalse(self.call("runs"))
