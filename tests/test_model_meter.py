"""No HTTP, device, identity or prompts are needed for the accounting tests."""

import json
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock, patch

import cloud
import modelmeter as mm


class MeterTest(unittest.TestCase):
    def test_auth_failure_is_scoped_to_one_batch_and_never_counts_unsent_calls(self):
        from urllib.error import HTTPError

        successful = Mock()

        def work(code):
            with mm.request("custom", "test"):
                if code:
                    raise HTTPError("https://invalid.invalid", code, "private-provider-response", {}, None)
                successful()

        for code in [401, 403]:
            gate = mm.Access()
            first = mm.Meter(access=gate)
            other = mm.Meter(access=gate)
            with self.assertRaises(HTTPError) as rejected:
                first.call("plan", work, code)
            rejected.exception.close()
            with self.assertRaisesRegex(RuntimeError, "HTTP " + str(code)):
                other.call("judge", work, None)
            self.assertEqual(mm.combine(first, other)["calls"], 1)
            self.assertEqual(first.summary()["events"][0]["http_status"], code)
            self.assertNotIn("private-provider-response", str(first.summary()))
        successful.assert_not_called()
        clean = mm.Meter(access=mm.Access())
        with self.assertRaises(HTTPError) as transient:
            clean.call("plan", work, 503)
        transient.exception.close()
        clean.call("judge", work, None)
        self.assertEqual(clean.summary()["calls"], 2)
        successful.assert_called_once()

    def test_malformed_model_responses_retain_only_a_diagnostic_category(self):
        from io import BytesIO

        secret = "never include the invalid reply"
        api = dict(model="test", key="offline", url="https://example.invalid/test")
        for content, expected in [
            (None, "missing_content"),
            (" ", "empty_content"),
            (secret, "invalid_json"),
            ('{"a":1,"a":2}', "ambiguous_response"),
            ("{} {}", "ambiguous_response"),
            ("[]", "ambiguous_response"),
        ]:
            with self.subTest(expected=expected), patch("urllib.request.build_opener") as client:
                packet = {"choices": [{"message": {"content": content}}]}
                client.return_value.open.return_value = BytesIO(json.dumps(packet).encode())
                m = mm.Meter()
                with self.assertRaises(cloud.ModelResponseError):
                    m.call("plan", cloud.ask, "test", {"task": secret}, api)
                self.assertEqual(m.summary()["events"][0]["error_kind"], expected)
                self.assertEqual(m.summary()["calls"], 1)
                self.assertEqual(client.return_value.open.call_count, 1)
                self.assertNotIn(secret, str(m.summary()))

    def test_request_scopes_isolate_parallel_tasks_and_count_real_tokens(self):
        left, right = mm.Meter(), mm.Meter()

        def ask(n):
            with mm.request("opencode-go", "deepseek-v4.1-flash") as record:
                record.usage(
                    {
                        "prompt_tokens": n,
                        "completion_tokens": 3,
                        "prompt_tokens_details": {"cached_tokens": 5},
                    }
                )
                record.usage(
                    {
                        "prompt_tokens": n,
                        "completion_tokens": 3,
                        "prompt_tokens_details": {"cached_tokens": 5},
                    }
                )
                return "ok"

        with ThreadPoolExecutor(2) as pool:
            result = list(
                pool.map(lambda p: p[0].call("plan", ask, p[1]), [(left, 40), (right, 50), (left, 60)])
            )
        self.assertEqual(result, ["ok"] * 3)
        first = left.summary()
        self.assertEqual(first["providers"]["opencode-go"]["input_tokens"], 100)
        self.assertEqual(first["providers"]["opencode-go"]["cached_tokens"], 10)
        self.assertIsNone(first["providers"]["opencode-go"]["estimated_usd"])
        self.assertEqual(right.summary()["calls"], 1)
        self.assertEqual(mm.combine(first, right.summary())["calls"], 3)
        ask(70)
        self.assertEqual(first, left.summary())

    def test_overlap_counts_each_in_flight_interval_once_and_does_not_persist_clock(self):
        a, b = mm.Meter(), mm.Meter()
        origin = 87654321.25
        for m, phase, left, right in (
            (a, "plan_group", 1, 4),
            (a, "plan", 2, 3),
            (b, "route", 3, 5),
            (b, "judge", 8, 9),
            (b, "judge", 8, 10),
        ):
            m.add(
                dict(phase=phase, provider="custom", ok=True, seconds=right - left),
                (origin + left, origin + right),
            )
        total = mm.combine(a, b)
        self.assertEqual(total["calls"], 5)
        self.assertEqual(total["by_phase"], dict(plan_group=1, plan=1, route=1, judge=2))
        self.assertEqual(total["active_seconds"], 6.0)
        self.assertEqual(total["peak_parallel"], 2)
        self.assertEqual(total["providers"]["custom"]["seconds"], 9)
        self.assertNotIn("87654", json.dumps(total))
        self.assertIn("合并规划 1 次", mm.describe(total))
        self.assertIn("并发去重", mm.describe(total))
        self.assertNotIn("active_seconds", mm.combine(a.summary(), b))
        self.assertEqual(mm.combine(a.summary(), b)["by_phase"], total["by_phase"])

    def test_unknown_usage_and_failures_never_become_free_requests(self):
        def failure():
            with mm.request("typesafe", "jev-1.16.0"):
                raise RuntimeError("private payload")

        def missing():
            with mm.request("typesafe", "jev-1.16.0") as req:
                req.usage({"input_tokens": False, "output_tokens": 8})

        meter = mm.Meter()
        with self.assertRaises(RuntimeError):
            meter.call("judge", failure)
        meter.call("route", missing)
        s = meter.summary()
        ts = s["providers"]["typesafe"]
        self.assertEqual(s["calls"], 2)
        self.assertEqual((ts["errors"], ts["unmetered"]), (1, 2))
        self.assertIsNone(ts["estimated_usd"])
        self.assertNotIn("private", json.dumps(s))

    def test_expiring_rate_is_selected_from_actual_request_date(self):
        self.assertEqual(mm.jev_rate("jev-1.16.0", "2026-12-31"), 0.021)
        self.assertEqual(mm.jev_rate("jev-1.16.0", "2027-01-01"), 0.042)
        self.assertIsNone(mm.jev_rate("no-such-model", "2026-12-31"))
        meter = mm.Meter()

        def operation():
            with mm.request("typesafe", "jev-1.16.0") as req:
                req.usage({"input_tokens": 1000, "output_tokens": 20000})
                req.note("accepted", 0.93)

        with patch("modelmeter.utc_day", return_value="2026-12-31"):
            meter.call("judge", operation)
        v = meter.summary()
        self.assertEqual(v["providers"]["typesafe"]["estimated_usd"], 0.000021)
        self.assertEqual(v["events"][0]["outcome"], "accepted")
        self.assertEqual(v["events"][0]["confidence"], 0.93)

    def test_transport_meter_does_not_change_result_or_leak_content(self):
        m = mm.Meter()
        response = Mock()
        response.read.return_value = json.dumps(
            {
                "usage": {"prompt_tokens": 91, "completion_tokens": 12},
                "choices": [{"message": {"content": '{"ok": true}'}}],
            }
        ).encode()
        from contextlib import nullcontext

        with (
            patch("cloud.credential", return_value="dummy-secret"),
            patch("urllib.request.build_opener") as opener,
        ):
            opener.return_value.open.return_value = nullcontext(response)
            self.assertEqual(
                m.call("plan", cloud.ask, "PRIVATE PHRASE", {"secret": "private text"}), {"ok": True}
            )
        s = m.summary()
        self.assertEqual(s["providers"]["opencode-go"]["input_tokens"], 91)
        self.assertNotIn("private", json.dumps(s).lower())
        self.assertNotIn("dummy", json.dumps(s))

    def test_go_costs_are_receipts_not_token_estimates_and_unknown_does_not_mean_free(self):
        m = mm.Meter()

        def record(model, data):
            with mm.request("opencode-go", model) as obs:
                obs.usage(data)

        for name, cost, weight in [
            ("jev-1.16", 0.00000695, 0.00004171),
            ("deepseek-v4.1-flash", 0.0000108, 0.00000648),
        ]:
            m.call(
                "judge",
                record,
                name,
                {
                    "input_tokens": 331,
                    "output_tokens": 38,
                    "cost": 0,
                    "opencode": {
                        "billing_source": "go",
                        "list_cost": cost,
                        "allowance": weight,
                        "ignored": "no-copy",
                    },
                },
            )
        summary = m.summary()
        self.assertEqual(summary["providers"]["opencode-go"]["charged_usd"], 0)
        self.assertAlmostEqual(summary["providers"]["opencode-go"]["list_usd"], 0.00001775)
        self.assertAlmostEqual(summary["providers"]["opencode-go"]["allowance"], 0.00004819)
        self.assertEqual(summary["events"][0]["billing_source"], "go")
        self.assertNotIn("no-copy", json.dumps(summary))
        self.assertIn("额度", mm.describe(summary))
        m.call(
            "plan",
            record,
            "deepseek-v4.1-flash",
            {
                "input_tokens": 1,
                "output_tokens": 1,
                "cost": 0,
                "opencode": {"billing_source": "go", "list_cost": -1, "allowance": True},
            },
        )
        for k in ("allowance", "list_usd"):
            self.assertIsNone(m.summary()["providers"]["opencode-go"][k])

    def test_quota_guard_rejects_balance_billing_without_ignoring_receipt(self):
        m = mm.Meter()

        def bad():
            with mm.request("opencode-go", "jev-1.16") as obs:
                obs.usage(
                    {"cost": 0.000023, "opencode": {"billing_source": "balance", "list_cost": 0.000023}}
                )

        with self.assertRaisesRegex(RuntimeError, "订阅"):
            m.call("route", bad)
        self.assertEqual(m.summary()["providers"]["opencode-go"]["charged_usd"], 0.000023)
        self.assertEqual(m.summary()["events"][0]["billing_source"], "balance")
