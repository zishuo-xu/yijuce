"""Independent checks with asymmetric calibration patches, never a phone photo."""

import sys
import unittest
from pathlib import Path

from PIL import Image, ImageOps

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import cloud
import quality


def patchwork():
    a = Image.new("RGB", (480, 320), (213, 205, 194))
    for color, box in [
        ((184, 17, 34), (23, 20, 141, 178)),
        ((35, 56, 75), (168, 15, 338, 257)),
        ((20, 117, 73), (30, 220, 119, 287)),
        ((225, 178, 25), (337, 110, 458, 294)),
    ]:
        a.paste(color, box)
    return a


class LocalChecks(unittest.TestCase):
    def test_distinguish_rotation_from_reflection(self):
        src = patchwork()
        images = {
            "flip": ImageOps.mirror(src),
            "vflip": ImageOps.flip(src),
            "rotate180": src.transpose(Image.Transpose.ROTATE_180),
            "right90": src.transpose(Image.Transpose.ROTATE_270),
            "left90": src.transpose(Image.Transpose.ROTATE_90),
        }
        for mode, out in images.items():
            with self.subTest(mode=mode):
                self.assertIn(mode, cloud.IMAGE_MODES)
                self.assertEqual(quality.analyze(src, out, mode)["status"], "pass")
                self.assertEqual(quality.analyze(src, src, mode)["status"], "fail")
                for other in images:
                    if mode != other:
                        self.assertNotEqual(quality.analyze(src, images[other], mode)["status"], "pass")

    def test_selective_color_conversion_and_protection(self):
        a = patchwork()
        b = a.copy()
        b.paste((37, 81, 202), (23, 20, 141, 178))
        mode = "recolor:red:blue"
        self.assertTrue(hasattr(quality, "image_mode"))
        self.assertTrue(quality.image_mode(mode))
        self.assertEqual(quality.analyze(a, b, mode)["status"], "pass")
        self.assertEqual(quality.analyze(a, a, mode)["status"], "fail")
        b.paste((220, 190, 209), (168, 15, 338, 257))
        self.assertNotEqual(quality.analyze(a, b, mode)["status"], "pass")
        self.assertEqual(quality.analyze(a, a, "recolor:purple:green")["status"], "review")

    def test_second_color_pair_without_custom_coordinates(self):
        a = ImageOps.flip(patchwork())
        b = a.copy()
        b.paste((200, 62, 174), (30, 33, 119, 100))
        self.assertTrue(hasattr(quality, "image_mode"))
        self.assertEqual(quality.analyze(a, b, "recolor:green:magenta")["status"], "pass")
        self.assertEqual(quality.analyze(a, b, "recolor:green:orange")["status"], "fail")

    def test_color_op_is_bounded_and_not_an_action(self):
        def plan(mode):
            return cloud.validate(
                {
                    "steps": [
                        ["open", "小艺"],
                        ["attach"],
                        ["type", "测试"],
                        ["submit", "image"],
                        ["verify", mode, "换色并保留画面"],
                    ]
                },
                "核对颜色",
            )

        self.assertTrue(hasattr(quality, "image_mode"))
        self.assertEqual(plan("recolor:yellow:green")["mode"], "recolor:yellow:green")
        for bogus in (
            "recolor:red:red",
            "recolor:red:__",
            "recolor:blue",
            "recolor:gray:blue",
            "recolor:blue:green:more",
        ):
            with self.assertRaises(ValueError):
                plan(bogus)

    def test_reject_whole_scene_color_replacement_as_brightening(self):
        a = patchwork()
        b = a.copy()
        b.paste((222, 255, 87), (168, 15, 338, 257))
        self.assertNotEqual(quality.analyze(a, b, "bright")["status"], "pass")
        self.assertEqual(quality.analyze(a, a, "bright")["status"], "fail")

    def test_partial_or_ambiguous_evidence_must_abstain(self):
        a = patchwork()
        sym = Image.new("RGB", (400, 300), "gray")
        sym.paste("white", (75, 76, 325, 210))
        self.assertEqual(quality.analyze(sym, sym, "flip")["status"], "review")
        self.assertEqual(
            quality.analyze(a, ImageOps.mirror(a).resize((110, 90)), "flip")["status"], "review"
        )
        self.assertEqual(quality.analyze(a, a, "review")["status"], "review")


if __name__ == "__main__":
    unittest.main()
