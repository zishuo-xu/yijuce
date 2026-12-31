"""Native video adapters take whole clips with specific consent. No media goes to the text API."""

import base64
import json
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

import test_review_api
from test_recording import SAMPLE

import bench
import cases
import cloud
import engine
import recording
import server

VIDEO = b"\x00\x00\x00\x18ftypisom" + b"0" * 90


class WholeVideo(unittest.TestCase):
    def test_explicit_video_destination_and_no_pause_for_action(self):
        api = cloud.adapter("http://127.0.0.1:14745/v1", "test-video", "test-key")
        raw = json.loads(SAMPLE.read_text())
        resp = {"choices": [{"message": {"content": json.dumps(raw)}}]}
        with (
            patch("cloud.credential", side_effect=AssertionError),
            patch("urllib.request.build_opener") as call,
        ):
            for clip, dest in [(b"not-video", api), (VIDEO, None), (VIDEO, {"provider": "opencode-go"})]:
                with self.assertRaises(ValueError):
                    recording.analyze(clip, dest)
            call.assert_not_called()
            call.return_value.open.return_value = BytesIO(json.dumps(resp).encode())
            data = recording.analyze(VIDEO, api)
            self.assertEqual(data, raw)
            req = call.return_value.open.call_args.args[0]
            self.assertEqual(req.full_url, api["url"])
            self.assertEqual(req.get_header("Authorization"), "Bearer test-key")
            msg = json.loads(req.data)["messages"][-1]["content"]
            self.assertEqual(
                msg[-1]["video_url"]["url"], "data:video/mp4;base64," + base64.b64encode(VIDEO).decode()
            )
            self.assertNotIn("test-key", str(data))

    def test_dedicated_video_switch_cannot_redirect_other_credentials(self):
        r = engine.Runner()
        self.assertIsNone(r.state()["video"])
        r.config_video({"url": "https://video.invalid/v1", "model": "mock", "key": "not-in-state"})
        d = r.state()
        self.assertEqual(d["video"]["host"], "video.invalid")
        self.assertNotIn("not-in-state", str(d))
        self.assertIsNone(r.vision)
        self.assertIsNone(r.planner)
        with self.assertRaises(ValueError):
            r.video_input(VIDEO, "incorrect")
        token = d["video"]["revision"]
        r.config_video({"url": "https://different.invalid/v1", "model": "mock", "key": "other"})
        with self.assertRaises(ValueError):
            r.video_input(VIDEO, token)
        with patch("recording.analyze", return_value={}) as analyze:
            r.video_input(VIDEO, r.state()["video"]["revision"])
            self.assertEqual(analyze.call_args.args[1]["key"], "other")
        r.config_video(None)
        self.assertIsNone(r.state()["video"])

    def test_learn_command_is_local_and_offline_for_observations(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch("cloud.ask", side_effect=AssertionError),
            patch("device.target", side_effect=AssertionError),
            patch.object(cases, "CASES", Path(tmp) / "cases"),
        ):
            out = Path(tmp) / "learned.json"
            self.assertEqual(bench.main(["learn", str(SAMPLE), "--out", str(out)]), 0)
            self.assertEqual(len(json.loads(out.read_text())["cases"]), 3)
            self.assertFalse(cases.CASES.exists())


class HTTP(unittest.TestCase):
    setUp = test_review_api.ReviewAPI.setUp
    call = test_review_api.ReviewAPI.call

    def test_learn_endpoint_cannot_run_a_test(self):
        from urllib.error import HTTPError

        raw = json.loads(SAMPLE.read_text())
        with (
            patch.object(cases, "CASES", engine.REPORTS.parent / "cases"),
            patch("cloud.ask", side_effect=AssertionError),
        ):
            result = self.call("learn", dict(recording=raw))
            self.assertEqual(result["max_sends"], 4)
            self.assertFalse(cases.listing())
            for extra in [dict(execute=True), dict(save="true"), dict(clear_context=True)]:
                with self.assertRaises(HTTPError) as err:
                    self.call("learn", dict(recording=raw, **extra))
                self.assertEqual(err.exception.code, 400)
                err.exception.close()
            saved = self.call("learn", dict(recording=raw, save=True))
            self.assertEqual(len(saved["cases"]), 3)
            self.assertTrue(all(c["id"] for c in saved["cases"]))
            self.assertFalse(server.runner.active)
            self.assertFalse(engine.REPORTS.exists())
