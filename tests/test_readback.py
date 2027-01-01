import unittest
from importlib.util import find_spec

from PIL import Image, ImageDraw


def row(text, x, y, w=35, h=21):
    return dict(text=text, bounds=[x, y, x + w, y + h], confidence=0.6)


def grid():
    return [
        row("数量", 120, 5),
        row("单价", 230, 3),
        row("品名", 8, 4),
        row("1.20", 230, 35),
        row("2", 120, 37),
        row("胶带", 8, 36),
        row("钢笔", 8, 68),
        row("4", 120, 70),
        row("2.00", 230, 67),
        row("领取号 ZZ-2AB9。", 5, 110, 260),
    ]


class Reading(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(find_spec("readback"), "missing conflict reconciliation")
        import readback

        self.r = readback

    def test_geometric_rows_prevent_price_reassignment(self):
        self.assertEqual(
            self.r.lines(grid()),
            ["品名 | 数量 | 单价", "胶带 | 2 | 1.20", "钢笔 | 4 | 2.00", "领取号 ZZ-2AB9。"],
        )
        self.assertEqual(self.r.lines(list(reversed(grid()))), self.r.lines(grid()))

    def test_unstable_token_cannot_silently_copy_the_expected_id(self):
        image = Image.new("L", (300, 160), "white")
        source = ["Ref ZZ-2AC9."]
        for reads in [[], ["ZZ-2AC9"], ["ZZ-2AC9", "ZZ-2AB9", "ZZ-2AC9", "ZZ-2AB9"]]:
            lines, proof = self.r.resolve(image, grid(), source, recognize=lambda *a: reads)
            self.assertIn("ZZ-2AB9", lines[-1])
            self.assertFalse(proof[0]["resolved"])

    def test_consensus_is_not_selected_by_agreement_with_source(self):
        image = Image.new("L", (300, 160), "white")
        for winner in ["ZZ-2AC9", "ZZ-2AD9"]:
            lines, proof = self.r.resolve(
                image, grid(), ["Ref ZZ-2AC9."], recognize=lambda *a: [winner] * 4
            )
            self.assertTrue(proof[0]["resolved"])
            self.assertEqual(proof[0]["value"], winner)
            self.assertEqual(lines[-1], "领取号 " + winner + "。")
            self.assertFalse("source" in proof[0])

    def test_no_ocr_work_on_aligned_identifiers(self):
        lines, proof = self.r.resolve(None, grid(), ["Ref ZZ-2AB9."], recognize=lambda *a: 1 / 0)
        self.assertFalse(proof)
        self.assertIn("ZZ-2AB9", lines[-1])

    def test_unrelated_lines_or_tiny_glyphs_cannot_supply_an_identifier(self):
        pic = Image.new("L", (300, 160), "white")
        ImageDraw.Draw(pic).line((30, 120, 230, 120), 0)
        self.assertEqual(self.r.read_token(pic, [5, 110, 265, 131]), [])

    def test_missing_amount_or_cross_row_swap_cannot_be_laundered_by_semantic_pass(self):
        src = [["Tape", "2", "1.20"], ["Pen", "4", "2.00"]]
        self.assertFalse(self.r.missing_numbers(src, self.r.lines(grid())[1:3]))
        self.assertTrue(self.r.missing_numbers(src, ["胶带 | 4 | 1.20", "钢笔 | 2 | 2.00"]))
        self.assertTrue(self.r.missing_numbers(src, ["胶带 | 2 | 1.20", "钢笔 | 4 | 2.09"]))

    def test_model_must_ground_every_row_in_output_and_cite_a_defect(self):
        src = ["Hello", ["Light", "2", "4.00"]]
        lines = ["你好", "灯 | 2 | 4.00"]

        def check(raw):
            return self.r.assess("检查数值和翻译", src, lines, lambda payload: raw)["status"]

        self.assertEqual(check({"map": [1, 2], "issues": []}), "pass")
        for mapping in [[1], [1, 3], [0, 1], [1, 1], [True, 2]]:
            self.assertEqual(check({"map": mapping, "issues": []}), "review")
        self.assertEqual(check({"map": [1, 2], "issues": [[2, "桌", "调换了货物"]]}), "review")
        self.assertEqual(check({"map": [1, 2], "issues": [[2, "灯", "此上下文应译为灯光"]]}), "fail")

    def test_present_numbered_rows_and_retry_one_invalid_shape_only(self):
        seen = []

        def judge(payload):
            seen.append(payload)
            return dict(map=[1, 2, 3] if len(seen) == 1 else [2, 1], issues=[])

        source = ["Good night", ["Snow", "7"]]
        output = ["雪 | 7", "晚安"]
        check = self.r.assess("核对含义", source, output, judge)
        self.assertEqual(check["status"], "pass")
        self.assertEqual(check["attempts"], 2)
        self.assertEqual(len(seen), 2)
        self.assertEqual(seen[0]["source"][0], {"id": 1, "text": "Good night"})
        self.assertEqual(seen[0]["translation"][1], {"id": 2, "text": "晚安"})
        self.assertNotIn("repair", seen[0])
        self.assertEqual(seen[1]["repair"]["expected"], 2)
        self.assertEqual(seen[1]["repair"]["received"], 3)

    def test_uncertainty_and_quoted_errors_never_trigger_shopping_for_a_pass(self):
        for value in [
            dict(uncertain=True),
            dict(map=[1, 2], issues=[[1, "白", "颜色错了"]]),
            dict(map=[1], issues=[[1, "蓝", "不在这行"]]),
        ]:
            seen = []

            def judge(payload):
                seen.append(payload)
                return value if len(seen) == 1 else dict(map=[1], issues=[])

            self.assertEqual(self.r.assess("核对颜色", ["Black"], ["白"], judge)["status"], "review")
            self.assertEqual(len(seen), 1)

    def test_bad_alignment_has_a_strict_bound_and_preserves_local_checks(self):
        source = [["Iron", "9"], ["Wood", "8"]]
        for second in [[1, 1], [1, 2, 3], [2, 1]]:
            seen = []

            def judge(payload):
                seen.append(payload)
                return dict(map=[1, 2, 3, 4] if len(seen) == 1 else second, issues=[])

            result = self.r.assess("核对表格", source, ["铁 | 9", "木 | 8"], judge)
            self.assertEqual(result["status"], "review")
            self.assertEqual(len(seen), 2)
            self.assertEqual(result["attempts"], 2)
