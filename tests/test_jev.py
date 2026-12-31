"""Protocol, safety, routing and grading tests. Offline by default."""

import json
import unittest
from unittest.mock import Mock, patch

import cloud
import jev
import modelmeter


def answers(packet, *, selections=None, probability=0.98, confidence=0.96):
    obj = {
        "model": packet["model"],
        "usage": {
            "input_tokens": 660,
            "output_tokens": 30,
            "cost": 0,
            "opencode": {"billing_source": "go", "allowance": 0.000031, "list_cost": 0.000011},
        },
        "answers": {},
    }
    for k, q in packet["questions"].items():
        opts = list(q["criteria"])
        pick = (selections or {}).get(k, opts[0])
        obj["answers"][k] = dict(
            type="choice",
            choice=pick,
            confidence=confidence,
            probabilities={
                v: probability if v == pick else (1 - probability) / (len(opts) - 1) for v in opts
            },
        )
    return obj


def route(level=0):
    return dict(
        targets=["杂志库", "校园卡"],
        level=level,
        surface="sheet",
        inside=None,
        visible=[],
        remaining=6,
        candidates=[
            {"key": "c1", "name": "校园服务", "role": "entry", "x": 555},
            {"key": "c2", "name": "更多频道", "role": "entry"},
        ],
        raw="HIDDEN",
    )


def text_turn():
    return dict(
        task="核实客服答复是否说清材料",
        criterion="须把两项材料说全",
        prompt="要提交身份证和申请表，请复述。",
        answer="申请表与身份证。",
        history=[],
        raw="HIDDEN",
    )


class Protocol(unittest.TestCase):
    def test_go_and_direct_never_share_key_or_domain(self):
        for provider, host, path, model, key in [
            ("opencode-go", "opencode.ai", "/inference/go/systemone/v1/systemone", "jev-1.16", "GO-SECRET"),
            ("typesafe", "api.typesafe.ai", "/v1/systemone", "jev-1.16.0", "TS-SECRET"),
        ]:
            with (
                patch("cloud.credential", return_value="GO-SECRET") as go,
                patch("jev.direct_key", return_value="TS-SECRET") as direct,
            ):
                service = jev.Transport(provider)
                stub = Mock()
                stub.getresponse.return_value.status = 200
                stub.getresponse.return_value.read.return_value = b'{"answers":{}}'
                with patch("jev.http.client.HTTPSConnection", return_value=stub) as https:
                    self.assertEqual(service(dict(model=model)), {"answers": {}})
                self.assertEqual(https.call_args.args[0], host)
                method, actual, body, headers = stub.request.call_args.args
                self.assertEqual((method, actual), ("POST", path))
                self.assertEqual(json.loads(body)["model"], model)
                self.assertEqual(headers["Authorization"], "Bearer " + key)
                self.assertEqual(
                    (go.called, direct.called), (provider == "opencode-go", provider == "typesafe")
                )
                self.assertNotIn("SECRET", repr(service))
                service.close()
        for value in ("http://untrusted", None, "openrouter", ""):
            with self.assertRaises(ValueError):
                jev.Transport(value)

    def test_no_redirect_retry_secret_or_error_echo(self):
        for status in (302, 401, 429, 503):
            with (
                patch("cloud.credential", return_value="dummy-key"),
                patch("jev.http.client.HTTPSConnection") as conn,
            ):
                conn.return_value.getresponse.return_value.status = status
                conn.return_value.getresponse.return_value.read.return_value = b'{"message":"PRIVATE"}'
                with self.assertRaisesRegex(RuntimeError, str(status)) as bad:
                    jev.Transport("opencode-go")({})
                self.assertNotRegex(str(bad.exception), "PRIVATE|dummy-key")
                self.assertEqual(conn.return_value.request.call_count, 1)

    def test_invalid_answer_never_calls_text_model_or_clicks(self):
        for field, value in [
            ("model", "other"),
            ("choice", "goto"),
            ("confidence", True),
            ("confidence", float("nan")),
            ("probabilities", {"c1": 1}),
            ("probabilities", {"c1": 0.1, "c2": 0.8, "stop": 0.1}),
            ("type", "arbitrary"),
        ]:

            def bad(p):
                r = answers(p)
                (r if field == "model" else r["answers"]["route"])[field] = value
                return r

            f = Mock()
            policy = jev.Policy(send=bad)
            with self.assertRaises(RuntimeError):
                policy.choose(route(), f)
            self.assertTrue(policy.fault)
            f.assert_not_called()

    def test_probe_checks_live_fixture_not_just_auth(self):
        meter = modelmeter.Meter()
        good = jev.Policy(send=answers)
        meter.call("probe", good.probe)
        self.assertEqual(meter.summary()["events"][0]["outcome"], "probe")
        with self.assertRaises(RuntimeError):
            jev.Policy(send=lambda p: answers(p, selections={"category": "tool"})).probe()


class Hybrid(unittest.TestCase):
    def test_grounded_navigation_strips_secrets_and_does_not_generate_commands(self):
        send = Mock(side_effect=answers)
        f = Mock()
        j = jev.Policy(send=send)
        self.assertEqual(j.choose(route(), f), {"choice": "c1"})
        f.assert_not_called()
        data = send.call_args.args[0]
        self.assertEqual(set(data["questions"]["route"]["criteria"]), {"c1", "c2", "stop"})
        self.assertNotRegex(json.dumps(data), "HIDDEN|555")
        self.assertEqual(data["model"], "jev-1.16")
        self.assertEqual(
            jev.Policy(send=lambda p: answers(p, selections={"route": "stop"})).choose(route(), f),
            {"choice": "stop"},
        )
        self.assertEqual(
            jev.Policy(send=lambda p: answers(p, selections={"route": "back"})).choose(route(1), f),
            {"choice": "back"},
        )
        f.assert_not_called()

    def test_weak_signals_defer_once_and_are_metered(self):
        for kw in ({"probability": 0.36}, {"confidence": 0.13}):
            m = modelmeter.Meter()
            j = jev.Policy(send=lambda p: answers(p, **kw))
            f = Mock(return_value={"choice": "c2"})
            self.assertEqual(m.call("route", j.choose, route(), f), {"choice": "c2"})
            f.assert_called_once_with(route())
            self.assertEqual(m.summary()["events"][0]["outcome"], "escalated")
            self.assertIsNone(j.assess(text_turn()))

    def test_two_independent_checks_and_boundary_in_one_request(self):
        send = Mock(side_effect=answers)
        j = jev.Policy(send=send)
        d = text_turn()
        v = j.assess(d)
        self.assertEqual((v["status"], v["quote"], v["checks"]), ("pass", d["answer"], [True, True]))
        self.assertEqual(len(send.call_args.args[0]["questions"]), 3)
        self.assertNotIn("HIDDEN", json.dumps(send.call_args.args[0]))
        send.assert_called_once()
        miss = jev.Policy(send=lambda p: answers(p, selections={"coverage": "missing"})).assess(d)
        self.assertEqual((miss["status"], miss["checks"]), ("fail", [True, False]))
        for choices in (
            {"scope": "reasoning"},
            {"scope": "external"},
            {"content": "unknown"},
            {"coverage": "unknown"},
        ):
            with self.subTest(choices):
                self.assertIsNone(jev.Policy(send=lambda p: answers(p, selections=choices)).assess(d))

    def test_hybrid_respects_local_deterministic_checks_and_blind_image(self):
        arb = Mock()
        self.assertEqual(
            cloud.judge("复述", [], {"prompt": "水", "answer": "水"}, "exact", "水", arbiter=arb)["status"],
            "pass",
        )
        with patch(
            "cloud.ask",
            return_value={
                "status": "pass",
                "quote": "水",
                "reason": "文字确实出现目标名词。",
                "checks": [True],
            },
        ):
            blind = cloud.judge(
                "图中物体",
                [],
                {"prompt": "是什么", "answer": "水", "has_image": True},
                "semantic",
                "准确",
                arbiter=arb,
            )
        self.assertEqual(blind["status"], "review")
        arb.assess.assert_not_called()

    def test_hybrid_pass_must_quote_real_reply_and_deferred_answer_still_checked(self):
        d = text_turn()
        args = (d["task"], [], dict(prompt=d["prompt"], answer=d["answer"]), "semantic", d["criterion"])
        with patch(
            "cloud.ask",
            return_value={
                "status": "pass",
                "quote": "不存在",
                "reason": "推理说明答复合理。",
                "checks": [True],
            },
        ) as ask:
            result = cloud.judge(*args, arbiter=jev.Policy(send=answers))
            self.assertEqual((result["status"], result["assessor"]), ("pass", "jev-1.16"))
            ask.assert_not_called()
            result = cloud.judge(*args, arbiter=jev.Policy(send=lambda p: answers(p, confidence=0.2)))
            self.assertEqual(result["status"], "review")
            ask.assert_called_once()
        j = jev.Policy(send=Mock())
        self.assertIsNone(j.assess({**d, "answer": "文" * 1200}))
        j.send.assert_not_called()

    def test_new_numbers_needing_a_derivation_go_directly_to_reasoning(self):
        data = text_turn()
        transport = Mock(side_effect=answers)
        j = jev.Policy(send=transport)
        for a in ("+9.28 km", "109", "−531 元", "37.1%", "03:40", "三十七"):
            d = {
                **data,
                "task": "求给定变化后的结果。",
                "prompt": "原来有若干，改变后呢？",
                "answer": a,
                "criterion": "核算",
            }
            with self.subTest(a=a):
                self.assertIsNone(j.assess(d))
        transport.assert_not_called()

    def test_extracting_a_number_from_the_source_can_use_jev(self):
        d = {**text_turn(), "answer": "68", "prompt": "编号 68，单据已收妥，请只提取编号"}
        j = jev.Policy(send=answers)
        self.assertEqual(j.assess(d)["status"], "pass")
