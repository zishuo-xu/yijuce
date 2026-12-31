"""Distinguish visual correspondence, correct editing and preservation."""

import io
import unittest

import numpy as np
from PIL import Image
from test_quality_ext import patchwork

import quality
import recheck


def scene(seed=217, size=(384, 334)):
    rng = np.random.default_rng(seed)
    width, height = size
    image = Image.new("RGB", size, (175, 189, 206))
    for _ in range(46):
        x, y = rng.integers([6, 6], [width - 50, height - 50])
        w, h = rng.integers(12, 105, 2)
        color = tuple(int(z) for z in rng.integers(19, 243, 3))
        image.paste(color, (x, y, min(x + w, width - 5), min(y + h, height - 5)))
    return image


class Lineage(unittest.TestCase):
    def test_exact_and_recompressed_counterparts(self):
        import lineage

        p = scene()
        for mode in quality.TRANSFORMS:
            z = quality.aligned(p, mode)
            file = io.BytesIO()
            z.save(file, "JPEG", quality=82)
            out = Image.open(io.BytesIO(file.getvalue()))
            audit = lineage.compare(p, out, mode)
            self.assertEqual(audit["content"], "supported", audit)
            self.assertFalse(audit["conflict"])
            self.assertEqual(
                recheck.image_check(p, out, "调整方向", mode, "", chained=True)[0]["status"], "pass"
            )

    def test_separate_surviving_content_from_destroyed_background(self):
        import lineage

        p = scene()
        for mode in ("left90", "flip", "vflip"):
            part = quality.aligned(p, mode)
            part.paste((245, 238, 234), (35, 16, part.width * 2 // 3, part.height // 3))
            audit = lineage.compare(p, part, mode)
            self.assertEqual(audit["content"], "supported", audit)
            self.assertTrue(audit["conflict"], audit)
            verdict, record = recheck.image_check(p, part, "只改方向，保留细节", mode, "", chained=True)
            self.assertEqual(verdict["status"], "fail")
            self.assertEqual(record["lineage"], audit)

    def test_unrelated_examples_and_repeated_patterns_do_not_establish_origin(self):
        import lineage

        for seed in (101, 145, 226, 944, 1521):
            data = lineage.compare(scene(4), scene(seed), "flip")
            self.assertNotEqual(data["content"], "supported", data)
        tile = Image.fromarray(np.uint8(200 * (np.indices((352, 352))[0] // 11 % 2) + 30)).convert("RGB")
        for simple in (tile, Image.new("RGB", (384, 384), "pink")):
            self.assertNotEqual(lineage.compare(simple, simple, "flip")["content"], "supported")

    def test_same_subject_without_any_requested_edit_is_never_pass(self):
        p = scene()
        v, r = recheck.image_check(p, p, "左右反向", "flip", "", chained=True)
        self.assertEqual(v["status"], "fail")
        self.assertEqual(r["lineage"]["content"], "supported")
        self.assertEqual(
            recheck.image_check(p, p, "旋转", "right90", "", chained=True)[1]["lineage"]["alignment"],
            "original",
        )

    def test_local_semantic_edit_must_not_be_graded_as_a_global_transform(self):
        p = scene()
        out = p.copy()
        out.paste("red", (45, 12, 220, 192))
        v, r = recheck.image_check(p, out, "修改一个物体", "review", "", chained=True)
        self.assertEqual(v["status"], "review")
        self.assertFalse(r["lineage"]["conflict"])

    def test_low_information_can_be_inconclusive(self):
        import lineage

        p = patchwork()
        self.assertFalse(lineage.compare(p, Image.new("RGB", p.size, "black"), "warm")["conflict"])
        self.assertEqual(lineage.compare(p, p.resize((100, 50)), "flip")["content"], "uncertain")
