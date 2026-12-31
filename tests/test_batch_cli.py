import contextlib
import csv
import io
import json
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch

import client
import reporting


class BatchClient(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.d = Path(t.name)
        self.f = self.d / "tasks.json"
        self.f.write_text(
            json.dumps(
                dict(
                    name="自然语言",
                    cases=["一", "二"],
                    max_images=0,
                    delete_history=True,
                    confirm_delete_history=True,
                )
            )
        )
        self.events = []
        self.batch = dict(
            id="ABC",
            status="fail",
            items=[
                dict(
                    name="=4*8",
                    task="任务,包含逗号",
                    status="fail",
                    id="aa",
                    reason="<script>\u0001",
                    stats=dict(total=4.2, interaction=1.6),
                ),
                dict(name="第二条", task="二", status="skipped", reason="暂缓"),
            ],
        )

    def call(self, path, body=None):
        self.events.append((path, body))
        if path == "batches/preview":
            return dict(sends=2, images=0, plans=[])
        if path == "batches":
            return dict(id="ABC")
        if path == "batches/ABC":
            return self.batch
        if path == "references":
            return [dict(id="20260102-140000-aaaaaaaa", original="pass", label="fail")]
        if path.endswith("/recheck"):
            return dict(status="fail", reason="回答不符合要求")
        raise AssertionError("Unexpected request")

    def cli(self, args, fn=client.main):
        self.log = io.StringIO()
        with (
            patch("client.call", side_effect=self.call),
            contextlib.redirect_stderr(io.StringIO()),
            contextlib.redirect_stdout(self.log),
        ):
            return fn(args)

    def test_preview_and_execute_share_queue_and_no_consent_inheritance(self):
        self.assertEqual(self.cli(["--suite", str(self.f)]), 0)
        self.assertEqual(self.events[0][0], "batches/preview")
        out = self.d / "out.xml"
        sheet = self.d / "tab.csv"
        self.assertEqual(
            self.cli(
                [
                    "--suite",
                    str(self.f),
                    "--execute",
                    "--clear-context",
                    "--junit",
                    str(out),
                    "--csv",
                    str(sheet),
                ]
            ),
            1,
        )
        self.assertEqual([p for p, _ in self.events], ["batches/preview", "batches", "batches/ABC"])
        self.assertNotIn("delete_history", self.events[1][1])
        self.assertTrue(self.events[1][1]["clear_context"])
        xml = ET.parse(out).getroot()
        self.assertEqual(xml.get("skipped"), "1")
        self.assertAlmostEqual(float(xml.get("time")), 4.2)
        self.assertIn("1.6", sheet.read_text())
        self.assertIn("'=4*8", sheet.read_text())

    def test_one_line_format_and_formula_safe_export(self):
        f = self.d / "lines.txt"
        f.write_text("第一句\r\n\n第二句\n", encoding="utf-8-sig")
        self.assertEqual(self.cli(["--suite", str(f)]), 0)
        self.assertEqual([r["task"] for r in self.events[0][1]["cases"]], ["第一句", "第二句"])
        self.batch["items"][0]["reason"] = "  @SUM(123)"
        table = list(csv.reader(io.StringIO(reporting.batch_csv(self.batch["items"]))))
        self.assertEqual(len(table), 3)
        self.assertTrue(any(col.startswith("'") and "SUM" in col for col in table[1]))

    def test_rechecking_has_no_route_to_a_device(self):
        self.assertEqual(self.cli(["--labeled"], client.recheck_main), 1)
        self.assertEqual(len(self.events), 2)
        self.assertFalse(self.events[-1][1].get("semantic"))
        self.assertFalse(self.events[-1][1].get("visual"))
        data = json.loads(self.log.getvalue())
        self.assertEqual(data["original"]["false_pass"], 1)
        self.assertEqual(data["rechecked"]["correct"], 1)

    def test_inconsistent_or_unconfirmed_timers_are_not_success_latency(self):
        import batches

        measured = batches.measure(
            dict(
                status="pass",
                timing={"操作": 0.5, "总计": 1},
                turns=[dict(wait=0.01, click=0.02, send_at=0.4)],
            )
        )
        self.assertEqual(measured["stats"]["wait"], 0)
        unfinished = batches.measure(
            dict(status="stopped", timing={"操作": 1.2, "总计": 1.4}, turns=[dict(send_at=1.1)])
        )
        self.assertIsNone(unfinished["stats"]["wait"])
        self.assertIsNone(unfinished["stats"]["interaction"])
        self.assertEqual(batches.summary([measured, unfinished])["timing"]["total"]["n"], 1)

    def test_parallel_recheck_is_bounded_and_keeps_its_input_order(self):
        import threading
        import time

        active = peak = 0
        mutex = threading.Lock()
        ids = [f"20260102-140000-{i:08d}" for i in range(7)]

        def call(path, body=None):
            nonlocal active, peak
            if path == "references":
                return [dict(id=i, original="pass", label="pass") for i in ids]
            self.assertTrue(path.endswith("/recheck"))
            with mutex:
                active += 1
                peak = max(active, peak)
            time.sleep(0.03 if ids[0] in path else 0.01)
            with mutex:
                active -= 1
            return dict(status="pass", reason="检查通过")

        self.call = call
        self.assertEqual(self.cli(["--labeled"], client.recheck_main), 0)
        self.assertEqual(peak, 3)
        self.assertEqual([x["id"] for x in json.loads(self.log.getvalue())["items"]], ids)


class HtmlExport(unittest.TestCase):
    def test_single_and_batch_are_fetched_from_the_authenticated_service(self):
        with tempfile.TemporaryDirectory() as folder:
            uid = "20260203-123456-12345678"
            file = Path(folder) / "out.html"
            job = {"id": uid, "status": "pass", "items": []}
            for single in (False, True):
                suite = Path(folder) / "goals.txt"
                suite.write_text("观察输入框")
                subject = ["检查输入框"] if single else ["--suite", str(suite)]
                output = file if single else file.with_name("batch.html")

                def service(path, body=None):
                    return b"<!doctype html>" if path.endswith("/report.html") else job

                with (
                    patch("client.call", side_effect=service) as service,
                    contextlib.redirect_stdout(io.StringIO()),
                    contextlib.redirect_stderr(io.StringIO()),
                ):
                    argv = subject + ["--execute", "--html", str(output)]
                    self.assertEqual(client.main(argv), 0)
                    service.assert_called_with(("runs/" if single else "batches/") + uid + "/report.html")
                    self.assertEqual(output.read_text(), "<!doctype html>")
                    service.reset_mock()
                    with self.assertRaises(SystemExit):
                        client.main(argv)
                    service.assert_not_called()
