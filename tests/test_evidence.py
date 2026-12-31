"""Checks on unrelated synthetic fixtures. No private observations are required."""

import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image, ImageEnhance, ImageOps
from test_quality_ext import patchwork

import cloud
import quality


class EvidenceTests(unittest.TestCase):
    def judge(self, text, quote):
        with patch.object(
            cloud, "ask", return_value={"status": "pass", "quote": quote, "reason": "两项信息全部正确。"}
        ):
            return cloud.judge(
                "提取两项", [], {"answer": text, "prompt": "提取信息"}, "semantic", "地点和房号"
            )

    def test_returns_a_real_verbatim_span_across_formatting(self):
        text = "\u200b旅店：海湾\n \n\ufeff房间：307\u2060\n再见"
        v = self.judge(text, "旅店：海湾 房间：307")
        self.assertEqual(v["status"], "pass")
        self.assertIn(v["quote"], text)
        self.assertIn("307", v["quote"])
        self.assertIn("\n", v["quote"])

    def test_never_ignore_changed_words_numbers_or_negation(self):
        for actual, fake in [
            ("预计 80", "预计 8 0"),
            ("无房间：38", "无房间：83"),
            ("门口不开放", "门口开放"),
            ("不是北京", "\u200b"),
        ]:
            self.assertEqual(self.judge(actual, fake)["status"], "review")
        self.assertEqual(
            cloud.judge("检查", [], {"answer": "大\u200b写"}, "exact", "大写")["status"], "fail"
        )

    def test_saturation_down_supported(self):
        a = patchwork()
        self.assertEqual(
            quality.analyze(a, ImageEnhance.Color(a).enhance(0.45), "desaturate")["status"], "pass"
        )
        self.assertEqual(quality.analyze(a, a, "desaturate")["status"], "fail")

    def test_localized_collateral_damage_cannot_hide_in_global_average(self):
        a = patchwork()
        b = a.copy()
        b.paste((32, 149, 218), (23, 20, 141, 178))
        mode = "recolor:red:blue"
        self.assertEqual(quality.analyze(a, b, mode)["status"], "pass")
        b.paste((18, 127, 214), (359, 149, 403, 190))
        verdict = quality.analyze(a, b, mode)
        self.assertEqual(verdict["status"], "fail")
        self.assertGreater(verdict["metrics"]["color_coverage"], 0.8)
        self.assertGreater(verdict["metrics"]["collateral_share"], 0.005)
        self.assertIn("非目标", verdict["reason"])

    def test_small_sporadic_noise_is_not_a_second_object(self):
        a = patchwork()
        b = a.copy()
        b.paste((25, 68, 183), (23, 20, 141, 178))
        arr = np.array(b)
        arr[::8, ::9] = [180, 38, 175]
        self.assertEqual(quality.analyze(a, Image.fromarray(arr), "recolor:red:blue")["status"], "pass")

    def test_high_contrast_wrong_layout_vs_inadequate_evidence(self):
        a = patchwork()
        x = ImageOps.flip(a)
        b = Image.fromarray(np.roll(np.asarray(x), (154, 170), axis=(0, 1)))
        self.assertEqual(quality.analyze(a, b, "vflip")["status"], "fail")
        self.assertEqual(quality.analyze(a, b.crop((0, 0, 240, 320)), "vflip")["status"], "review")
        self.assertEqual(quality.analyze(a, Image.new("RGB", a.size, "black"), "vflip")["status"], "review")
        self.assertEqual(
            quality.analyze(a, Image.fromarray(np.roll(np.asarray(x), 2, 0)), "vflip")["status"], "pass"
        )
