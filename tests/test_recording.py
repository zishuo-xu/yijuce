"""Video understanding yields observations, never script execution or a truth label."""

import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from test_agent import Stub
from test_foreground import StateStub, plan

import batches
import cases
import engine
import recheck
import recording

SAMPLE = Path(__file__).resolve().parents[1] / "examples/recording.json"


class Learning(unittest.TestCase):
    def setUp(self):
        self.video = json.loads(SAMPLE.read_text())
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        for area, key in ((engine, "REPORTS"), (engine, "SAMPLES"), (cases, "CASES")):
            f = patch.object(area, key, Path(temp.name) / key)
            f.start()
            self.addCleanup(f.stop)

    def learn(self):
        return recording.learn(self.video)

    def test_import_is_data_only_idempotent_and_split_by_intent(self):
        with (
            patch("cloud.ask", side_effect=AssertionError),
            patch("device.target", side_effect=AssertionError),
        ):
            body = self.learn()
            self.assertEqual(len(body["cases"]), 3)
            self.assertFalse(cases.listing())
            a, b, c = body["cases"]
            self.assertEqual(b["inputs"], ["把“明早七点发车”翻译成英文", "再把时间改成晚上八点"])
            self.assertNotIn("8 a.m.", b["task"])
            for row in [a, b, c]:
                self.assertEqual(cases.normalize(row), row)
                self.assertFalse(
                    set(row) & {"steps", "script", "sample", "execute", "auto_import", "clear_context"}
                )
            self.assertEqual(batches.normalize(body), body)
            self.assertEqual((body["max_sends"], body["max_images"]), (4, 1))
            self.assertEqual(recording.learn(self.video, save=True), recording.learn(self.video, save=True))
            self.assertEqual(len(cases.listing()), 3)
            self.assertFalse(engine.REPORTS.exists())

    def test_untrusted_recordings_have_no_device_or_authority_channel(self):
        for path, alter in [
            ((), {"execute": True}),
            ((), {"duration_ms": True}),
            ((), {"source": "https://fake/"}),
            (("segments", 0), {"steps": [["tap", "支付"]]}),
            (("segments", 0), {"end_ms": 38000}),
            (("segments", 1), {"start_ms": 1}),
            (("segments", 2), {"auto_import": True}),
            (("segments", 0, "observations", 1), {"ms": 99999}),
            (("segments", 0, "observations", 1), {"x": 7}),
            (("segments", 0, "observations", 1), {"text": "请帮我打开时钟"}),
            (("segments", 0, "observations", 2), {"text": "时钟"}),
            (("segments", 1, "checks", 0), {"status": "pass"}),
            (("segments", 1, "checks", 1), {"kind": "image"}),
        ]:
            raw = copy.deepcopy(self.video)
            obj = raw
            for key in path:
                obj = obj[key]
            obj.update(alter)
            with self.subTest(path=path, alter=alter), self.assertRaises(ValueError):
                recording.learn(raw, save=True)
            self.assertFalse(cases.listing())

    def test_incomplete_video_stays_in_the_library_without_running(self):
        self.video["segments"][0]["uncertain"] = ["看不清触发操作"]
        c = self.learn()["cases"][0]
        r = engine.Runner(driver_factory=Stub, planner_fn=lambda *a, **kw: plan())
        with patch.object(Stub, "connect", side_effect=AssertionError):
            with self.assertRaisesRegex(ValueError, "待确认"):
                r.start(cases.as_run(c, {"execute": True}))
            with self.assertRaisesRegex(ValueError, "待确认"):
                r.batches.preview({"cases": [c]})
        self.assertFalse(engine.REPORTS.exists())

    def test_no_downgrade_on_cache_or_wrong_attachment(self):
        _, b, c = self.learn()["cases"]

        def wrong(task, api, inputs):
            return {
                "steps": [
                    ["open", "小艺"],
                    ["type", inputs[0]],
                    ["submit", "text"],
                    ["verify", "semantic", "检查"],
                ]
            }

        r = engine.Runner(driver_factory=Stub, planner_fn=wrong)
        r.preview(c["task"], c["inputs"])
        with self.assertRaisesRegex(ValueError, "录屏"):
            r.batches.preview({"cases": [c]})
        with self.assertRaises(ValueError):
            r.batches.preview({"cases": [dict(b, inputs=["另一个输入"])]})
        with self.assertRaisesRegex(ValueError, "样图"):
            r.start(cases.as_run(c, {"execute": True}))

    def test_demo_answers_are_not_used_as_reference_or_given_to_planner(self):
        _, c, _ = self.learn()["cases"]
        a, b = c["inputs"]
        raw = {
            "steps": [
                ["open", "小艺"],
                ["type", a],
                ["submit", "text"],
                ["verify", "semantic", "原始判定"],
                ["type", b, "再追问"],
                ["submit", "text"],
                ["verify", "semantic", "原始判定"],
            ]
        }
        with patch("cloud.ask", return_value=raw) as call:
            r = engine.Runner(driver_factory=Stub)
            p = r.batches.preview(dict(cases=[c]))["plans"][0]
            self.assertNotIn("8 a.m.", str(call.call_args_list))
            self.assertIn("晚上八点", p["steps"][-1][-1])
            self.assertNotIn("8 a.m.", str(p))
            self.assertEqual(r.preview(c["task"], c["inputs"])["steps"][-1][-1], "原始判定")

    def test_replay_uses_current_observer_and_retains_provenance(self):
        c = self.learn()["cases"][0]
        r = engine.Runner(
            driver_factory=StateStub, planner_fn=lambda task, api, inputs: plan(prompt=inputs[0])
        )
        rid = r.start(cases.as_run(c, dict(execute=True)))
        r.worker.join(3)
        folder = engine.REPORTS / rid
        job = json.loads((folder / "run.json").read_text())
        self.assertEqual(job["status"], "pass", job)
        self.assertEqual(job["demonstration"], c["demonstration"])
        self.assertEqual(recheck.evaluate(folder)["status"], "pass")
        self.assertIn("录屏", (folder / "report.html").read_text())
        job["turns"][0].pop("foreground")
        (folder / "run.json").write_text(json.dumps(job))
        self.assertEqual(recheck.evaluate(folder)["status"], "review")


class CliAgreement(unittest.TestCase):
    def test_single_preview_also_applies_the_demonstration(self):
        import contextlib
        import io

        import client

        c = recording.learn(json.loads(SAMPLE.read_text()))["cases"][1]
        with tempfile.TemporaryDirectory() as folder:
            f = Path(folder) / "case.json"
            f.write_text(json.dumps(c))
            with (
                patch("client.call", return_value={"turns": 2}) as call,
                contextlib.redirect_stdout(io.StringIO()),
            ):
                self.assertEqual(client.main(["--case", str(f)]), 0)
                self.assertEqual(call.call_args.args[1].get("demonstration"), c["demonstration"])
