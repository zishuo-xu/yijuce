"""A photo question uses the same model only with explicit visual authorization."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image
from test_agent import Stub
from test_connection import CUSTOM

import cloud
import engine
import recheck

TASK = "把测试图片发给小艺，问它图中有多少个标记，验收数量是否与图片一致。"
PROMPT = "图中有多少个标记？"
STEPS = [
    ["open", "小艺"],
    ["attach"],
    ["type", PROMPT],
    ["submit", "text"],
    ["verify", "semantic", "标记数量正确"],
]
VERDICT = {
    "scope": "reply",
    "checks": [True],
    "status": "pass",
    "reason": "画面中有四十二个独立标记。",
    "quote": "42",
}


class PhotoPhone(Stub):
    def attach(self, page, name, source):
        assert name == "counts.png" and source.width == 512
        return page

    def fill(self, page, prompt, src=None):
        assert src is not None
        return [prompt]


class QuestionImage(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        base = Path(root.name)
        for ctx in (
            patch.object(engine, "REPORTS", base / "reports"),
            patch.object(engine, "SAMPLES", base / "samples"),
            patch.dict(
                os.environ, {"XY_MODEL_URL": "", "XY_PLAN_URL": "", "XY_VISION_URL": "", "XY_VIDEO_URL": ""}
            ),
            patch("cloud.credential", side_effect=AssertionError),
            patch("device.target", side_effect=AssertionError),
        ):
            ctx.start()
            self.addCleanup(ctx.stop)
        engine.SAMPLES.mkdir()
        from PIL import ImageDraw

        card = Image.new("RGB", (512, 384), "white")
        draw = ImageDraw.Draw(card)
        for j in range(6):
            for i in range(7):
                x, y = 50 + 68 * i, 40 + 61 * j
                draw.ellipse((x - 9, y - 9, x + 9, y + 9), fill="#0044af")
        card.save(engine.SAMPLES / "counts.png")
        self.runner = engine.Runner(driver_factory=PhotoPhone, planner_fn=lambda *a: {"steps": STEPS})
        self.runner.config({"model": CUSTOM})
        self.addCleanup(self.runner.shutdown)

    def sample(self, allow=True):
        with patch("cloud.ask", return_value=VERDICT) as model:
            run_id = self.runner.start(dict(task=TASK, execute=True, visual=allow, sample="counts.png"))
            self.runner.worker.join(5)
            self.assertIsNone(self.runner.active)
        folder = engine.REPORTS / run_id
        result = json.loads((folder / "run.json").read_text())
        self.assertNotEqual(result["status"], "error", result.get("reason"))
        return folder, result, model

    def test_question_contains_only_the_verified_current_photo(self):
        folder, result, model = self.sample()
        self.assertEqual(result["status"], "pass", result["reason"])
        model.assert_called_once()
        _, payload, api, images = model.call_args.args
        self.assertEqual(api, self.runner.planner)
        self.assertEqual(payload["observed"]["answer"], "42")
        self.assertEqual([im.size for im in images], [(512, 384)])
        self.assertEqual(result["checks"][-1]["evidence_source"], "input_image")
        self.assertNotIn(CUSTOM["key"], str(result))
        with patch("cloud.ask", return_value=VERDICT) as judge:
            report = self.check_again(folder)
            self.assertEqual(report["status"], "pass")
            self.assertEqual(judge.call_args.args[3][0].tobytes(), images[0].tobytes())
        self.assertEqual(json.loads((folder / "run.json").read_text()), result)

    def check_again(self, folder, **changes):
        params = dict(
            semantic=True, planner=self.runner.planner, vision=self.runner.image_api(), shared_model=True
        )
        return recheck.evaluate(folder, **{**params, **changes})

    def test_no_opt_in_or_legacy_split_keeps_photos_local(self):
        folder, result, model = self.sample(False)
        self.assertEqual(result["status"], "review")
        self.assertEqual(len(model.call_args.args), 3)
        for changes in ({"vision": None}, {"shared_model": False}):
            with patch("cloud.ask", return_value=VERDICT) as judge:
                self.assertEqual(self.check_again(folder, **changes)["status"], "review")
                self.assertEqual(len(judge.call_args.args), 3)
        with patch("cloud.ask", side_effect=AssertionError):
            self.assertEqual(self.check_again(folder, semantic=False)["status"], "review")
            self.assertEqual(
                self.check_again(folder, planner={**CUSTOM, "model": "different"})["status"], "review"
            )

    def test_wrong_image_missing_proof_or_unobserved_turn_cannot_be_forwarded(self):
        folder, result, _ = self.sample()
        row = result["turns"][0]
        with patch("cloud.ask", side_effect=AssertionError("stale input leak")):
            for tag in ("attachment_sha256", "has_image", "observed"):
                altered = row.copy()
                del altered[tag]
                (folder / "run.json").write_text(json.dumps({**result, "turns": [altered]}))
                self.assertEqual(self.check_again(folder)["status"], "review")
            (folder / "run.json").write_text(json.dumps(result))
            src = folder / "input.png"
            src.write_bytes(b"different file")
            self.assertEqual(self.check_again(folder)["status"], "review")
            src.unlink()
            src.symlink_to(engine.SAMPLES / "counts.png")
            self.assertEqual(self.check_again(folder)["status"], "review")
            src.unlink()
            self.assertEqual(self.check_again(folder)["status"], "review")

    def test_unreliable_assessment_cannot_be_a_visual_pass(self):
        folder, _, _ = self.sample()
        for extra in (
            {"quote": "not in answer"},
            {"checks": None},
            {"checks": [False]},
            {"scope": "state"},
        ):
            with patch("cloud.ask", return_value={**VERDICT, **extra}):
                self.assertEqual(self.check_again(folder)["status"], "review", extra)
        with patch("cloud.ask", side_effect=AssertionError):
            with self.assertRaises(ValueError):
                cloud.judge(
                    TASK,
                    [],
                    {"prompt": PROMPT, "answer": "42"},
                    "semantic",
                    "数量",
                    CUSTOM,
                    image=Image.new("RGB", (256, 256)),
                )
