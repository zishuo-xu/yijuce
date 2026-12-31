import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import ImageOps
from test_quality_ext import patchwork

import recheck


class RecheckTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = Path(tmp.name)
        self.job = {
            "id": "offline",
            "status": "error",
            "task": "核对结果",
            "turns": [{"prompt": "给出答案", "answer": "abc", "kind": "text"}],
            "plan": {
                "steps": [
                    ["open", "小艺"],
                    ["type", "给出答案"],
                    ["submit", "text"],
                    ["verify", "exact", "abc"],
                ]
            },
        }

    def check(self, **kwargs):
        p = self.d / "run.json"
        saved = json.dumps(self.job)
        p.write_text(saved)
        v = recheck.evaluate(self.d, **kwargs)
        self.assertEqual(p.read_text(), saved)
        return v

    def test_strict_text_never_calls_a_model(self):
        with patch("cloud.ask", side_effect=AssertionError):
            self.assertEqual(self.check()["status"], "pass")
            self.job["turns"][0]["answer"] = "abc 还有问题吗？"
            self.assertEqual(self.check()["status"], "fail")

    def test_no_network_by_default_and_no_reuse_of_past_conclusions(self):
        self.job["plan"]["steps"][-1][1] = "semantic"
        self.job["status"] = "pass"
        self.job["checks"] = [dict(status="pass")]
        with patch(
            "cloud.ask", return_value=dict(status="fail", reason="与正确答案不相符", quote="abc")
        ) as ask:
            self.assertEqual(self.check()["status"], "review")
            ask.assert_not_called()
            self.assertEqual(self.check(semantic=True)["status"], "fail")
            ask.assert_called_once()

    def test_missing_or_mispaired_turn_is_not_a_success(self):
        self.job["plan"]["steps"] += [
            ["type", "追问", "再问"],
            ["submit", "text"],
            ["verify", "exact", "abc"],
        ]
        self.assertEqual(self.check()["status"], "review")
        self.job["turns"].append(dict(prompt="不相关", kind="text", answer="abc"))
        self.assertEqual(self.check()["status"], "review")

    def test_no_ui_reobservation_from_a_status(self):
        self.job["plan"]["steps"] = [["open", "小艺"], ["visible", "菜单"]]
        self.job["turns"] = []
        self.assertEqual(self.check()["status"], "review")

    def test_recovery_needs_stable_matching_evidence(self):
        self.job["plan"]["steps"] = [
            ["open", "小艺"],
            ["attach"],
            ["type", "翻转"],
            ["submit", "image"],
            ["verify", "flip", "左右翻转"],
        ]
        self.job["turns"] = [dict(prompt="翻转", has_image=True, kind="image")]
        a = patchwork()
        a.save(self.d / "input.png")
        rec = self.d / "recovered"
        rec.mkdir()
        ImageOps.mirror(a).save(rec / "result.png")
        self.assertEqual(self.check()["status"], "review")
        for rid, p, twice in (
            ("old", "翻转", True),
            ("offline", "错图", True),
            ("offline", "翻转", False),
            ("offline", "翻转", True),
        ):
            (rec / "recovery.json").write_text(json.dumps(dict(rid=rid, prompt=p, seen_twice=twice)))
            v = self.check()
            if rid == "offline" and p == "翻转" and twice:
                self.assertEqual(v["status"], "pass")
                self.assertTrue(v["recovered"])
            else:
                self.assertEqual(v["status"], "review")

    def test_visual_only_on_demand_when_required(self):
        self.job["plan"]["steps"] = [
            ["open", "小艺"],
            ["type", "一张画"],
            ["submit", "image"],
            ["verify", "review", "主题"],
        ]
        self.job["turns"] = [dict(prompt="一张画", has_image=False, kind="image", observed=True)]
        patchwork().save(self.d / "result.png")
        with patch(
            "cloud.compare", return_value={"status": "pass", "reason": "画面符合主题要求"}
        ) as compare:
            self.assertEqual(self.check()["status"], "review")
            compare.assert_not_called()
            self.assertEqual(self.check(vision={"model": "mock"})["status"], "pass")
            compare.assert_called_once()

    def test_intermediate_judge_cannot_see_a_future_question(self):
        self.job["task"] = "先求正方形周长，然后追问红色面积是多少"
        self.job["plan"]["steps"] = [
            ["open", "小艺"],
            ["type", "周长是多少"],
            ["submit", "text"],
            ["verify", "semantic", "核对周长"],
            ["type", "红色面积是多少", "追问"],
            ["submit", "text"],
            ["verify", "semantic", "核对面积"],
        ]
        self.job["turns"] = [
            dict(kind="text", prompt="周长是多少", answer="周长八米"),
            dict(kind="text", prompt="红色面积是多少", answer="面积四平方米"),
        ]
        captured = []

        def ask(system, payload, api):
            captured.append(payload)
            return dict(
                status="pass",
                reason="依据本次条件答复正确",
                quote=payload["observed"]["answer"],
                checks=[True],
            )

        with patch("cloud.ask", side_effect=ask):
            self.assertEqual(self.check(semantic=True)["status"], "pass")
        self.assertNotIn("红色", json.dumps(captured[0], ensure_ascii=False))
        self.assertEqual(captured[1]["observed"]["history"][0]["answer"], "周长八米")
        self.assertIn("红色", captured[1]["assessment_only"]["task"])
        self.assertNotIn("红色", captured[1]["observed"]["history"][0]["prompt"])
