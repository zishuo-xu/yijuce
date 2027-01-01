"""One inference configuration, strict separation of test data and application data."""

import base64
import io
import json
import os
import unittest
import urllib.error
from contextlib import redirect_stdout
from unittest.mock import patch

from PIL import Image, ImageColor

import bench
import cloud
import connection
import engine

CUSTOM = {"url": "https://provider.invalid/v1", "model": "multimodal-v1", "key": "test-confidential"}
PLAN = {
    "steps": [
        ["open", "小艺"],
        ["type", "把蓝色翻译为英文"],
        ["submit", "text"],
        ["verify", "semantic", "英文颜色要正确"],
    ]
}
GOCFG = {"provider": "opencode-go", "model": cloud.MODEL}


def envelope(data):
    return io.BytesIO(
        json.dumps({"choices": [{"message": {"content": json.dumps(data, ensure_ascii=False)}}]}).encode()
    )


def read_cards(req, **kwargs):
    payload = json.loads(req.data)
    parts = payload["messages"][1]["content"]
    if isinstance(parts, str):
        return envelope(PLAN)
    names = []
    assert len(parts) == 3
    assert json.loads(parts[0]["text"]) == {"allowed": list(connection.PALETTE)}
    for part in parts[1:]:
        data = part["image_url"]["url"]
        assert data.startswith("data:image/jpeg;base64,")
        with Image.open(io.BytesIO(base64.b64decode(data.split(",")[1]))) as card:
            assert card.size == (384, 128)
            for x in (64, 192, 320):
                pixel = card.getpixel((x, 64))
                names.append(
                    min(
                        connection.PALETTE,
                        key=lambda color: sum(abs(a - b) for a, b in zip(ImageColor.getrgb(color), pixel)),
                    )
                )
    assert len(set(names)) == 6
    return envelope({"colors": names})


class SharedModel(unittest.TestCase):
    def setUp(self):
        for ctx in [
            patch.dict(
                os.environ, {"XY_MODEL_URL": "", "XY_PLAN_URL": "", "XY_VISION_URL": "", "XY_VIDEO_URL": ""}
            ),
            patch("device.hdc", side_effect=AssertionError("no phone")),
            patch("device.target", side_effect=AssertionError("no phone")),
        ]:
            ctx.start()
            self.addCleanup(ctx.stop)
        self.runner = engine.Runner()
        self.addCleanup(self.runner.shutdown)

    def test_image_and_planning_share_provider_without_implicit_upload(self):
        with (
            patch("cloud.credential", return_value="test-go-credential"),
            patch("urllib.request.build_opener") as client,
        ):
            self.assertTrue(self.runner.state()["model_shared"])
            self.assertEqual(self.runner.state()["planner"], self.runner.state()["vision"])
            self.assertEqual(self.runner.image_api(), GOCFG)
            client.assert_not_called()
            with self.assertRaises(ValueError):
                cloud.ask("no permission", {}, None, [Image.new("RGB", (32, 32))])
            client.assert_not_called()
            client.return_value.open.side_effect = read_cards
            result = self.runner.check_model({"scope": "connection"})
            self.assertTrue(result["ok"], result)
            self.assertEqual(["connection", "planning", "vision"], [i["id"] for i in result["items"]])
            self.assertEqual(2, result["model_usage"]["calls"])
            self.assertEqual(2, client.return_value.open.call_count)
            for a in client.return_value.open.call_args_list:
                req = a.args[0]
                self.assertEqual(req.full_url, cloud.GO)
                self.assertEqual(req.get_header("Authorization"), "Bearer test-go-credential")
                self.assertEqual(json.loads(req.data)["model"], cloud.MODEL)
            self.assertNotIn("test-go-credential", str(result))

    def test_candidate_check_does_not_save_change_or_invalidate_an_approved_plan(self):
        r = self.runner
        r.config({"model": {**CUSTOM, "model": "currently-active"}})
        prev = r.state()
        generation = r.preview_epoch
        with (
            patch("cloud.credential", side_effect=AssertionError),
            patch("urllib.request.build_opener") as client,
        ):
            client.return_value.open.side_effect = read_cards
            result = r.check_model({"model": CUSTOM})
            self.assertTrue(result["ok"], result)
            self.assertEqual(r.state(), prev)
            self.assertEqual(r.preview_epoch, generation)
            self.assertEqual(client.return_value.open.call_count, 2)
            for item in client.return_value.open.call_args_list:
                req = item.args[0]
                self.assertEqual(req.full_url, CUSTOM["url"] + "/chat/completions")
                self.assertEqual(req.get_header("Authorization"), "Bearer " + CUSTOM["key"])
                self.assertNotIn("thinking", json.loads(req.data))
                self.assertEqual(json.loads(req.data)["model"], CUSTOM["model"])
            r.config({"model": CUSTOM})
        self.assertNotEqual(r.preview_epoch, generation)
        self.assertEqual(r.image_api(), r.planner)
        self.assertEqual(r.state()["vision"], CUSTOM["model"])
        for value in [CUSTOM["url"], CUSTOM["key"]]:
            self.assertNotIn(value, str(r.state()) + str(result))

    def test_legacy_split_is_not_redirected_to_new_destinations(self):
        r = self.runner
        r.config({"planner": CUSTOM})
        self.assertIsNone(r.image_api())
        r.config({"vision": {**CUSTOM, "model": "legacy-image"}})
        self.assertFalse(r.state()["model_shared"])
        r.config({"planner": GOCFG})
        self.assertEqual(r.image_api()["model"], "legacy-image")
        r.config({"model": GOCFG})
        self.assertEqual(r.image_api(), GOCFG)
        self.assertIsNone(r.vision)
        self.assertTrue(r.shared_model)

    def test_one_environment_config_and_conflicting_configuration(self):
        with patch.dict(
            os.environ,
            {"XY_MODEL_URL": CUSTOM["url"], "XY_MODEL_KEY": CUSTOM["key"], "XY_MODEL_ID": CUSTOM["model"]},
        ):
            runner = engine.Runner()
            self.addCleanup(runner.shutdown)
            self.assertEqual(runner.planner, runner.image_api())
            self.assertTrue(runner.state()["model_shared"])
            self.assertEqual(runner.state()["planner"], CUSTOM["model"])
            with (
                patch.dict(os.environ, {"XY_VISION_URL": CUSTOM["url"], "XY_VISION_MODEL": "old"}),
                self.assertRaises(ValueError),
            ):
                engine.Runner()

    def test_untrusted_input_cannot_trigger_actions_or_partial_config(self):
        r = self.runner
        original = r.preview_epoch
        with patch("cloud.ask", side_effect=AssertionError):
            for invalid in [
                dict(vision=CUSTOM, model=CUSTOM),
                dict(model=None),
                dict(model=CUSTOM, execute=True),
                dict(model={**CUSTOM, "provider": "opencode-go"}),
                dict(model=CUSTOM, planner=CUSTOM),
                {"model": {}},
            ]:
                with self.assertRaises(ValueError):
                    r.check_model(invalid)
                with self.assertRaises(ValueError):
                    r.config(invalid)
            with self.assertRaises(ValueError):
                r.check_model({"scope": "device"})
            r.active = "busy"
            with self.assertRaises(RuntimeError):
                r.check_model({})
        self.assertEqual(original, r.preview_epoch)

    def test_timeout_is_identifiable_without_replaying_or_leaking_request_data(self):
        for error in (TimeoutError(CUSTOM["key"]), urllib.error.URLError(TimeoutError(CUSTOM["url"]))):
            with (
                patch("urllib.request.build_opener") as client,
                patch("cloud.credential", side_effect=AssertionError),
            ):
                client.return_value.open.side_effect = error
                result = self.runner.check_model({"model": CUSTOM})
            self.assertEqual(client.return_value.open.call_count, 1)
            self.assertFalse(result["ok"] or result["connected"])
            self.assertIn("超时", result["items"][0]["reason"])
            self.assertEqual(result["model_usage"]["events"][0]["error_kind"], "timeout")
            self.assertEqual(result["model_usage"]["calls"], 1)
            self.assertNotIn(CUSTOM["key"], str(result))
            self.assertNotIn(CUSTOM["url"], str(result))

    def test_http_error_never_echoes_secrets_or_retries_automatically(self):
        for code, label in ((401, "密钥"), (403, "无权"), (429, "受限"), (503, "服务")):
            with (
                self.subTest(code=code),
                patch("urllib.request.build_opener") as client,
                patch("cloud.credential", side_effect=AssertionError),
            ):
                client.return_value.open.side_effect = urllib.error.HTTPError(
                    CUSTOM["url"], code, CUSTOM["key"], {}, None
                )
                result = self.runner.check_model({"model": CUSTOM})
                self.assertFalse(result["ok"] or result["connected"])
                self.assertEqual(client.return_value.open.call_count, 1)
                reason = result["items"][0]["reason"]
                self.assertIn(str(code), reason)
                self.assertIn(label, reason)
                self.assertNotIn(CUSTOM["key"], str(result))
                self.assertNotIn(CUSTOM["url"], str(result))

    def test_invalid_plan_and_unreadable_image_are_separate_from_connection(self):
        for bad in [dict(steps=[["open", "小艺"]]), {"gesture": "tap"}]:
            with patch("cloud.ask", side_effect=[bad, {"colors": []}]) as ask:
                result = self.runner.check_model({"model": CUSTOM})
                self.assertTrue(result["connected"])
                self.assertFalse(result["ok"])
                self.assertEqual([i["ok"] for i in result["items"]], [True, False, False])
                self.assertEqual(ask.call_count, 2)
        with patch("urllib.request.build_opener") as client:
            client.return_value.open.side_effect = [io.BytesIO(b'{"choices":[]}'), envelope({"colors": []})]
            result = self.runner.check_model({"model": CUSTOM})
            self.assertTrue(result["connected"])
            self.assertFalse(result["items"][1]["ok"])
            self.assertIn("JSON", result["items"][1]["reason"])

    def test_text_only_endpoint_and_no_credit_fallback(self):
        with patch("cloud.ask", side_effect=[PLAN, RuntimeError("HTTP 415 test-confidential")]):
            v = self.runner.check_model({"model": CUSTOM})
            self.assertEqual([q["ok"] for q in v["items"]], [True, True, False])
            self.assertNotIn(CUSTOM["key"], str(v))
            self.assertIn("415", v["items"][-1]["reason"])
        with patch("cloud.ask", side_effect=RuntimeError("Go 未按订阅抵扣")) as ask:
            v = self.runner.check_model({})
            self.assertIn("订阅", v["items"][0]["reason"])
            ask.assert_called_once()

    def test_cli_checks_current_service_and_has_machine_readable_exit_codes(self):
        for good, connected, code in [(True, True, 0), (False, True, 2), (False, False, 3)]:
            with (
                patch("bench.health", return_value=True),
                patch("client.call", return_value={"ok": good, "connected": connected}) as c,
                redirect_stdout(io.StringIO()) as out,
            ):
                self.assertEqual(bench.main(["check-model"]), code)
                self.assertIs(json.loads(out.getvalue())["ok"], good)
                c.assert_called_once_with("check-model", {"scope": "connection"})
        with (
            patch("bench.health", return_value=None),
            patch("cloud.credential", side_effect=RuntimeError("无凭据")),
            redirect_stdout(io.StringIO()) as out,
        ):
            self.assertEqual(bench.main(["check-model"]), 3)
            self.assertIn("凭据", json.loads(out.getvalue())["items"][0]["reason"])
