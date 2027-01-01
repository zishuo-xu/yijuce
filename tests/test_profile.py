import json
import os
import tempfile
import unittest
import urllib.request
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from test_compact_planner import LIT

import cloud
import device
import engine

URL = "http://192.168.90.25:8011"
REMOTE = "192.168.90.18:48883"
CFG = dict(url=URL, model="team/test-model", target=REMOTE, lan_http=True, compact=True)


class Config(unittest.TestCase):
    def setUp(self):
        import localprofile

        self.profile = localprofile
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "profile.json"
        for obj in [
            patch.object(localprofile, "PATH", self.path),
            patch.dict(os.environ, XY_MODEL_URL="", XY_PLAN_URL="", XY_VISION_URL="", XY_HDC_TARGET=""),
        ]:
            obj.start()
            self.addCleanup(obj.stop)

    def test_named_endpoint_never_grants_blanket_lan_access(self):
        with self.assertRaises(ValueError):
            cloud.adapter(URL, "demo", "k")
        for url in [
            "http://192.0.2.4:8080",
            "http://169.254.1.2:80",
            "http://service.internal:80",
            "http://192.168.3.7:0",
            "http://192.168.3.7",
            "http://192.168.3.7:80/path?extra",
            "http://key@192.168.0.4:42",
            "http://192.168.2.3:1234/../etc",
            "http://192.168.0.4:8000#x",
        ]:
            with self.subTest(url=url), self.assertRaises(ValueError):
                self.profile.validate({**CFG, "url": url})
        with self.assertRaises(ValueError):
            self.profile.validate({**CFG, "lan_http": False})
        valid = self.profile.validate(CFG)
        self.assertEqual(valid["url"], URL + "/v1/chat/completions")
        self.assertEqual(self.profile.validate(valid), valid)
        self.assertNotEqual(
            self.profile.account(valid), self.profile.account({**valid, "model": "changed"})
        )

    def test_profile_and_api_keep_secret_and_lan_access_isolated(self):
        with patch.object(self.profile, "save_key") as save:
            self.profile.install(CFG, "private-test-key")
        self.assertEqual(save.call_count, 1)
        self.assertNotIn("private-test-key", self.path.read_text())
        self.assertFalse(self.path.stat().st_mode & 0o077)
        with (
            patch.object(self.profile, "read_key", return_value="private-test-key"),
            patch("cloud.credential", side_effect=AssertionError),
        ):
            r = engine.Runner()
            self.addCleanup(r.shutdown)
            self.assertEqual(r.planner["url"], URL + "/v1/chat/completions")
            self.assertTrue(r.offer(dict(task=LIT)).literal)
            self.assertEqual(r.state()["planner"], CFG["model"])
            self.assertEqual(r.state()["text_provider"], "custom")
            self.assertNotIn("private-test-key", str(r.state()))
            with patch("urllib.request.build_opener") as opener:
                opener.return_value.open.return_value = BytesIO(
                    b'{"choices":[{"message":{"content":"{}"}}]}'
                )
                self.assertEqual(cloud.ask("probe", {}, r.planner), {})
                request = opener.return_value.open.call_args.args[0]
                self.assertEqual(request.full_url, URL + "/v1/chat/completions")
                self.assertEqual(request.get_header("Authorization"), "Bearer private-test-key")
                self.assertTrue(
                    any(
                        isinstance(t, urllib.request.ProxyHandler) and not t.proxies
                        for t in opener.call_args.args
                    )
                )
                self.assertTrue(any(isinstance(t, cloud.NoRedirect) for t in opener.call_args.args))
                self.assertNotIn("x-opencode", str(request.headers).lower())
                self.assertNotIn("thinking", json.loads(request.data))
        with self.assertRaises(ValueError):
            engine.Runner.provider(dict(url=URL, model="demo", key="", lan_http=True), text=True)

    def test_remote_selection_ignores_other_connections_and_never_falls_back(self):
        with patch.dict(os.environ, XY_HDC_TARGET=REMOTE):
            usb = "other\tUSB\tConnected\tlocalhost"
            with patch("device.hdc", return_value=REMOTE + "\tTCP\tConnected\tlocalhost\n" + usb) as h:
                self.assertEqual(device.target(), REMOTE)
                h.assert_called_once_with("list", "targets", "-v")
            for line in [
                usb,
                REMOTE + " USB Connected",
                REMOTE + " TCP Offline",
                REMOTE + "9 TCP Connected",
            ]:
                with patch("device.hdc", return_value=line), self.assertRaises(RuntimeError):
                    device.target()
        for target in [
            "192.168.1.8:70000",
            "-t another",
            "10.0.0.1:x",
            "192.168.1.0:0",
            "10.0.0.1;touch",
            "test.local:1234",
            "8.8.8.8:12",
        ]:
            with self.assertRaises(ValueError):
                self.profile.remote(target)

    def test_corruption_or_missing_secret_stops_before_any_network_call(self):
        with patch.object(self.profile, "save_key"):
            self.profile.install(CFG, "token")
        with (
            patch.object(self.profile, "read_key", side_effect=RuntimeError("missing")),
            patch("cloud.credential", side_effect=AssertionError),
            self.assertRaises(RuntimeError),
        ):
            engine.Runner()
        self.path.chmod(0o644)
        with self.assertRaises(ValueError):
            self.profile.load()
        self.path.chmod(0o600)
        self.path.write_text(json.dumps({**CFG, "key": "inline"}))
        with self.assertRaises(ValueError):
            self.profile.load()
