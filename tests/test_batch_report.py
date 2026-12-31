"""Aggregate offline reports contain only this batch, and never include executable reply text."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from test_agent import Stub
from test_batches import make_plan

import engine
import reporting


class BatchEvidence(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.report_dir = Path(tmp.name) / "reports"
        for key, name in [("REPORTS", "reports"), ("SAMPLES", "samples")]:
            c = patch.object(engine, key, Path(tmp.name) / name)
            c.start()
            self.addCleanup(c.stop)
        self.runner = engine.Runner(driver_factory=Stub, planner_fn=make_plan)
        self.addCleanup(self.runner.shutdown)
        self.b = self.runner.batches

    def batch(self):
        uid = self.b.start(dict(name="例子 & <table>", cases=["希望是 42", "希望是 43"], execute=True))
        self.b.worker.join(3)
        return uid

    def test_auto_file_and_offline_regeneration_are_equivalent(self):
        uid = self.batch()
        path = self.report_dir / "batches" / uid / "report.html"
        self.assertTrue(path.exists())
        raw = path.read_text()
        self.assertIn("例子 &amp; &lt;table&gt;", raw)
        for term in (
            "希望是 42",
            "希望是 43",
            "未通过",
            "手机操作",
            "等待",
            "自动验收",
            "报告依据",
            "42",
            "43",
        ):
            self.assertIn(term, raw)
        with (
            patch("cloud.ask", side_effect=AssertionError),
            patch.object(Stub, "connect", side_effect=AssertionError),
        ):
            self.assertEqual(self.b.html(uid), raw)
        self.assertNotIn("<script", raw.lower())
        self.assertNotIn("https://", raw)

    def test_arbitrary_text_is_escaped_and_foreign_or_missing_evidence_omitted(self):
        uid = self.batch()
        rid = self.b.get(uid)["items"][0]["id"]
        job = self.report_dir / rid / "run.json"
        value = json.loads(job.read_text())
        value["turns"][0]["answer"] = "<script>bad()</script>"
        job.write_text(json.dumps(value))
        raw = self.b.html(uid)
        self.assertIn("&lt;script&gt;bad()&lt;/script&gt;", raw)
        self.assertNotIn("<script", raw.lower())
        value["batch"] = "wrong"
        job.write_text(json.dumps(value))
        self.assertNotIn("bad()", self.b.html(uid))
        job.unlink()
        self.assertIn("明细不可用", self.b.html(uid))

    def test_partial_counts_exclude_no_observation_and_format_missing_durations(self):
        j = {
            "status": "error",
            "id": "x",
            "created": "now",
            "reason": "停止",
            "name": "试验",
            "seconds": 5,
            "items": [
                dict(name="未启动", task="样例", status="skipped", reason="不继续"),
                dict(
                    name="中断",
                    task="样例",
                    status="error",
                    reason="中断",
                    unconfirmed=1,
                    stats=dict(total=15, interaction=0.2),
                ),
                dict(
                    name="需复核",
                    task="样例",
                    status="review",
                    reason="缺证",
                    stats=dict(total=5, interaction=4.9, wait=0.1),
                ),
            ],
        }
        page = reporting.batch_html(j, lambda rid: None)
        self.assertIn("操作少于 4 秒", page)
        self.assertIn("0 / 1", page)
        j["items"][-1]["stats"]["interaction"] = 3.999
        self.assertIn("1 / 1", reporting.batch_html(j, lambda rid: None))
        self.assertIn("未确认发送", page)
        self.assertNotIn("None", page)
        self.assertNotIn("准确率 100%", page)
