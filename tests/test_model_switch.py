"""The provider can change without changing the driver or weakening its contract."""

import json
import unittest
from io import BytesIO
from unittest.mock import patch

from test_foreground import TASK, plan

import cloud
import engine


class Providers(unittest.TestCase):
    def test_select_go_models_without_inheriting_another_url_or_secret(self):
        r = engine.Runner()
        with (
            # Exercise the provider even if a registered command can now bind locally.
            patch.dict("os.environ", XY_DISABLE_COMPACT_PLANNING="1"),
            patch("cloud.credential", return_value="only-go"),
            patch("urllib.request.build_opener") as client,
        ):
            client.return_value.open.return_value = BytesIO(
                json.dumps({"choices": [{"message": {"content": json.dumps(plan())}}]}).encode()
            )
            r.config({"planner": {"provider": "opencode-go", "model": "deepseek-v4-pro"}})
            self.assertEqual(r.preview(TASK)["mode"], "foreground")
            req = client.return_value.open.call_args.args[0]
            self.assertEqual(req.full_url, cloud.GO)
            self.assertEqual(req.get_header("Authorization"), "Bearer only-go")
            self.assertEqual(json.loads(req.data)["model"], "deepseek-v4-pro")
            self.assertNotIn("only-go", str(r.state()))
            for cfg in [
                dict(provider="opencode-go", model="other"),
                dict(provider="opencode-go", model="deepseek-v4-pro", url="https://test.invalid"),
                dict(provider="mlx", key="obscured"),
            ]:
                with self.assertRaises(ValueError):
                    r.config({"planner": cfg})

    def test_custom_service_never_gets_go_credential_or_go_specific_flags(self):
        with (
            patch("cloud.credential", side_effect=AssertionError),
            patch("urllib.request.build_opener") as client,
        ):
            client.return_value.open.return_value = BytesIO(
                json.dumps({"choices": [{"message": {"content": json.dumps(plan())}}]}).encode()
            )
            result = cloud.plan(TASK, cloud.adapter("http://127.0.0.1:38271/v1", "different", ""))
            self.assertEqual(result["mode"], "foreground")
            req = client.return_value.open.call_args.args[0]
            self.assertFalse(req.get_header("Authorization"))
            self.assertNotIn("thinking", json.loads(req.data))

    def test_local_choice_no_implicit_fallback(self):
        r = engine.Runner()
        with (
            patch("localvision.available", return_value=True),
            patch("cloud.credential", side_effect=AssertionError),
        ):
            r.config({"planner": {"provider": "mlx"}})
            self.assertTrue(r.state()["local_planner_selected"])
            with (
                patch("localvision.session", side_effect=RuntimeError("本机没有就绪")),
                self.assertRaisesRegex(RuntimeError, "没有就绪"),
            ):
                r.preview(TASK)
        with patch("localvision.available", return_value=False), self.assertRaises(ValueError):
            r.config({"planner": {"provider": "mlx"}})

    def test_unambiguous_json_with_formatting_but_no_conflicting_objects(self):
        self.assertEqual(cloud.response_object('  ```json\n{"a":1}\n```'), {"a": 1})
        self.assertEqual(cloud.response_object('{"a":1}\n\n附注文字'), {"a": 1})
        for raw in ['[{"a":1}]', '{"a":1}{"a":2}', '{"a":1,"a":2}', 'prefix {"a":1}', "{}\n[1]"]:
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                cloud.response_object(raw)

    def test_pinned_foreground_must_match_the_original_follow_up(self):
        task = "先问小艺计算器有哪些常见用途，核对答案，再让小艺打开计算器并确认前台。"
        raw = plan()
        raw["steps"][1:1] = [
            ["type", "计算器有哪些常见用途？"],
            ["submit", "text"],
            ["verify", "semantic", "用途"],
        ]
        fixed = json.loads(json.dumps(raw))
        fixed["steps"][4].append("再让小艺打开计算器")
        with patch("cloud.ask", side_effect=[raw, fixed]) as ask:
            result = cloud.plan(task)
            self.assertEqual(result["turns"], 2)
            self.assertEqual(ask.call_count, 2)

    def test_local_window_signal_survives_minor_plan_format_mismatch_only(self):
        raw = plan()
        raw["steps"][-2] = ["submit", "text"]
        with patch("cloud.ask", return_value=raw):
            self.assertEqual(cloud.plan(TASK)["steps"][-2], ["submit", "state"])
            with self.assertRaises(ValueError):
                cloud.plan("请将打开计算器翻译成法语")

    def test_local_constrained_decoding_does_not_change_remote_protocol(self):
        with patch("urllib.request.build_opener") as client:
            client.return_value.open.return_value = BytesIO(
                json.dumps({"choices": [{"message": {"content": json.dumps(plan())}}]}).encode()
            )
            result = cloud.plan(
                TASK, dict(cloud.adapter("http://127.0.0.1:14821/v1", "local", "local"), mlx_transport=True)
            )
            req = client.return_value.open.call_args.args[0]
            fmt = json.loads(req.data)["response_format"]
            self.assertEqual(fmt["type"], "json_schema")
            self.assertIn("steps", str(fmt))
            self.assertEqual(result["mode"], "foreground")

    def test_only_pinned_and_explicitly_quoted_followup_can_recover_missing_provenance(self):
        task = "先问甲，再追问“第二个问题”，检查意思。"
        first = "第一道题"
        later = "第二个问题"
        raw = dict(
            steps=[
                ["open", "小艺"],
                ["type", first],
                ["submit", "text"],
                ["verify", "semantic", "正确"],
                ["type", later],
                ["submit", "text"],
                ["verify", "semantic", "核实"],
            ]
        )
        with patch("cloud.ask", return_value=raw):
            self.assertIn(cloud.plan(task, inputs=[first, later])["steps"][4][2], task)
            for request, pinned in [
                (task, None),
                (task, [first, "其他"]),
                (task.replace("再追问", "检查"), [first, later]),
            ]:
                with self.assertRaises(ValueError):
                    cloud.plan(request, inputs=pinned)

    def test_check_knows_expected_direction_and_does_not_edit_user_config(self):
        r = engine.Runner()
        r.config({"vision": dict(url="https://vision.invalid/v1", model="vision", key="private-secret")})
        before = r.state()
        simple = {
            "steps": [
                ["open", "小艺"],
                ["type", "把蓝色翻译为英语"],
                ["submit", "text"],
                ["verify", "semantic", "颜色准确"],
            ]
        }
        with (
            patch("cloud.ask", return_value=simple),
            patch("cloud.judge", side_effect=[dict(status="pass"), dict(status="pass")]),
            patch("device.target", side_effect=AssertionError),
        ):
            v = r.check_model({"planner": {"provider": "opencode-go", "model": "deepseek-v4-pro"}})
            self.assertFalse(v["ok"])
            self.assertEqual([x["ok"] for x in v["items"]], [True, True, False])
        self.assertEqual(r.state(), before)
        self.assertNotIn("private-secret", str(v))
        r.config({"planner": {"provider": "opencode-go", "model": "deepseek-v4-pro"}})
        self.assertEqual(r.state()["vision"], "vision")
