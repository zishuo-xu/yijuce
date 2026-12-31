import os
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from test_quality_ext import patchwork

import engine
import localvision
import recheck


class LocalVisionTests(unittest.TestCase):
    def test_choice_is_explicit_and_does_not_change_text_provider(self):
        with patch.dict(os.environ, {"XY_PLAN_URL": "", "XY_VISION_URL": ""}):
            run = engine.Runner()
        run.planner = {"model": "own", "url": "https://example.invalid", "key": "never-copy"}
        with patch("localvision.available", return_value=False):
            self.assertFalse(run.state()["local_vision_available"])
            with self.assertRaises(ValueError):
                run.use_local_vision(True)
        with (
            patch("localvision.available", return_value=True),
            patch("subprocess.Popen", side_effect=AssertionError),
        ):
            run.use_local_vision(True)
            self.assertTrue(run.state()["local_vision_selected"])
            self.assertEqual(run.planner["model"], "own")
            self.assertNotIn("never-copy", str(run.state()))
            self.assertIsNotNone(run.vision)
            run.active = "ongoing"
            with self.assertRaises(RuntimeError):
                run.use_local_vision(False)
            run.active = None
            run.use_local_vision(False)
            self.assertIsNone(run.vision)
            run.vision = {"model": "configured", "key": "existing"}
            with self.assertRaises(RuntimeError):
                run.use_local_vision(True)
            self.assertEqual(run.vision["model"], "configured")
            with self.assertRaises(ValueError):
                run.use_local_vision("true")

    def test_external_service_is_used_unchanged_and_no_silent_fallback(self):
        cfg = dict(url="https://example.invalid", model="remote", key="configured")
        with patch("subprocess.Popen", side_effect=AssertionError), localvision.session(cfg) as provider:
            self.assertIs(cfg, provider)
        with (
            patch("localvision.available", return_value=False),
            self.assertRaises(RuntimeError),
            localvision.session(localvision.config()),
        ):
            pass

    def test_same_temporary_provider_for_both_views_and_release_after_error(self):
        events = []

        @contextmanager
        def serve(_):
            events.append("start")
            try:
                yield {"model": "fake"}
            finally:
                events.append("stop")

        a = patchwork()
        with (
            patch("localvision.session", side_effect=serve),
            patch("cloud.compare_edit", side_effect=RuntimeError("本地模型退出")) as ask,
        ):
            result, _ = recheck.image_check(
                a, a, "检查区域", "review", "清理背景", vision=localvision.config()
            )
            self.assertEqual(result["status"], "review")
            self.assertEqual(ask.call_args.args[0]["model"], "fake")
        self.assertEqual(events, ["start", "stop"])

    def test_only_installed_local_files_are_discoverable(self):
        with tempfile.TemporaryDirectory() as tmp, patch("localvision.BASE", Path(tmp)):
            self.assertFalse(localvision.available())
            self.assertFalse(any(Path(tmp).iterdir()))

    def test_authenticated_models_list_is_not_readiness(self):
        from io import BytesIO
        from unittest.mock import Mock
        from urllib.error import HTTPError

        child = Mock()
        child.poll.return_value = None

        def denied():
            return HTTPError("http://127.0.0.1/v1/models", 401, "auth", {}, None)

        wait = BytesIO(b'{"model_ready":false,"preload_in_progress":true}')
        done = BytesIO(b'{"model_ready":true,"preload_in_progress":false}')
        wait.status = done.status = 200
        fake = Mock()
        fake.open.side_effect = [denied(), wait, denied(), done]
        with patch("urllib.request.build_opener", return_value=fake), patch("localvision.time.sleep"):
            localvision._ready(child, "http://127.0.0.1:9/v1", "dummy")
        self.assertEqual(fake.open.call_count, 4)
        self.assertEqual(fake.open.call_args.args[0].full_url, "http://127.0.0.1:9/health")
