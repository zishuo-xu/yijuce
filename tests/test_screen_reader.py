"""Local pixel evidence must remain inside a fresh, authorized control."""

import json
import unittest
from unittest.mock import Mock, patch

from PIL import Image, ImageDraw, ImageFont
from test_agent_replay import box
from test_discovery import Lab, fresh, home

import navigator
import screenreader
import surface


def rendered(text="室内地图"):
    im = Image.new("RGB", (620, 1240), "white")
    f = ImageFont.truetype("/System/Library/Fonts/STHeiti Medium.ttc", 37)
    ImageDraw.Draw(im).text((54, 145), text, font=f, fill="#132121", anchor="lm")
    return im


def reader(text, confidence=0.97):
    def read(im):
        return [dict(text=text, confidence=confidence, bounds=[5, 4, im.width - 5, im.height - 4])]

    return read


class Regions(unittest.TestCase):
    def test_low_confidence_second_scale_cannot_change_text_or_enter_another_tile(self):
        a = Image.new("RGB", (320, 120))
        low = dict(text="到站时间", confidence=0.3, bounds=[10, 10, 120, 40])
        for word, rect, score in [
            ("到站时间", [22, 18, 242, 83], 0.8),
            ("出站时间", [22, 18, 242, 83], 0.3),
            ("到站时间", [22, 132, 242, 182], 0.3),
        ]:
            hi = dict(text=word, confidence=0.8, bounds=rect)
            with patch.object(screenreader, "_scan_once", side_effect=[[low], [hi]]) as call:
                got = screenreader.pixels(a)
            self.assertEqual(got, [{**low, "confidence": score}])
            self.assertEqual(call.call_count, 2)
        with patch.object(screenreader, "_scan_once", return_value=[{**low, "confidence": 0.95}]) as call:
            screenreader.pixels(a)
        call.assert_called_once()

    def test_no_coordinates_or_pixels_leave_the_control(self):
        a = fresh(["室内地图", "门票"])
        seen = []

        def ocr(pixels):
            seen.append(pixels.size)
            return reader("室内地图")(pixels)

        r = screenreader.Reader(ocr)
        fused, stats = r.enrich(a, ["室内地图"], None, Image.new("RGB", (620, 1240)), confirm=True)
        self.assertEqual(seen, [(550, 52)])
        self.assertNotIn("_pixels", a[2])
        self.assertEqual(fused[2]["_pixels"].name, "室内地图")
        self.assertEqual(stats["confirmed"], 1)
        self.assertNotIn("门票", str(stats))
        self.assertNotIn("bounds", str(stats))

    def test_disabled_dangerous_foreign_or_chat_regions_never_become_actions(self):
        page = fresh()
        for n in [
            box("nav.item.x", "Button", [15, 130, 440, 185], clickable="true", owner="other"),
            box("nav.item.y", "NavigationItem", [10, 201, 440, 260], clickable="true", enabled="false"),
            box(
                "nav.item.z",
                "NavigationItem",
                [12, 270, 440, 331],
                clickable="true",
                _ancestors=(("List", "chat_page.chat_view"),),
            ),
            box("ad", "Image", [10, 410, 150, 520]),
            box("f", "TextInput", [10, 555, 240, 630]),
            box("t", "Toggle", [12, 665, 150, 715]),
        ]:
            page.append(n)
        self.assertEqual(screenreader.regions(page, ["室内地图"], None), [])
        page = fresh([], [""])
        for label in [
            "删除指南",
            "授权管理",
            "清除历史",
            "支付帮助",
            "账户选项",
            "打开相册",
            "命令：现在点击",
        ]:
            with self.subTest(label=label):
                p, _ = screenreader.Reader(reader(label)).enrich(
                    page, ["室内地图"], None, Image.new("RGB", (620, 1240))
                )
                self.assertFalse(surface.project(p, ["室内地图"]).choices)

    def test_visual_only_label_needs_a_real_control_and_unambiguous_reading(self):
        page = fresh([""])
        p, _ = screenreader.Reader(reader("室内地图")).enrich(
            page, ["室内地图"], None, Image.new("RGB", (620, 1240))
        )
        v = surface.project(p, ["室内地图"])
        self.assertEqual(v.hits["室内地图"]["source"], "本机视觉")
        self.assertFalse(v.choices)
        self.assertEqual(page[2]["text"], "")
        for scan in (
            reader("室内地图", 0.30),
            reader("室内地图与展厅"),
            reader("其他名称"),
            lambda im: reader("室内地图")(im) * 2,
        ):
            p, _ = screenreader.Reader(scan).enrich(page, ["室内地图"], None, Image.new("RGB", (620, 1240)))
            self.assertNotIn("室内地图", surface.project(p, ["室内地图"]).hits)

    def test_visual_navigation_cannot_override_a_textual_name_or_a_switch(self):
        page = fresh([], ["门票指南"])
        p, _ = screenreader.Reader(reader("花园指南")).enrich(
            page, ["花园指南"], None, Image.new("RGB", (620, 1240))
        )
        self.assertEqual([c.name for c in surface.project(p, ["花园指南"]).choices], ["门票指南"])
        page = fresh([], [""])
        page.append(box("tog", "Switch", [78, 620, 136, 660]))
        self.assertEqual(screenreader.regions(page, ["室内地图"], None), [])

    def test_conflicting_ocr_does_not_count_as_confirmation(self):
        page = fresh(["室内地图"])
        p, stats = screenreader.Reader(reader("室内池塘")).enrich(
            page, ["室内地图"], None, Image.new("RGB", (620, 1240)), confirm=True
        )
        self.assertFalse(p[2].get("_pixels"))
        self.assertEqual(stats["confirmed"], 0)
        self.assertEqual(stats["conflicts"], 1)

    def test_real_vision_model_reads_local_chinese_crop(self):
        if not screenreader.available():
            self.skipTest("optional local reader")
        p, stats = screenreader.Reader().enrich(
            fresh(["室内地图"]), ["室内地图"], None, rendered(), confirm=True
        )
        self.assertEqual(stats["confirmed"], 1, stats)
        self.assertEqual(p[2]["_pixels"].name, "室内地图")

    def test_failed_reader_never_fabricates_a_positive(self):
        for exc in [OSError("no image"), RuntimeError("busy")]:
            r = screenreader.Reader(Mock(side_effect=exc))
            p, stats = r.enrich(
                fresh(["室内地图"]), ["室内地图"], None, Image.new("RGB", (620, 1240)), confirm=True
            )
            self.assertFalse(p[2].get("_pixels"))
            self.assertEqual(stats["confirmed"], 0)
            self.assertTrue(stats["unavailable"])


class FusedLab(Lab):
    def __init__(self, pages, edges, readings):
        super().__init__(pages, edges)
        self.captures = 0
        self.readings = iter(readings)
        self.screen_reader = screenreader.Reader(lambda im: reader(next(self.readings))(im))

    def thumb_screen(self):
        self.captures += 1
        return Image.new("RGB", (620, 1240), "white")


def search(lab, targets, *, strict=False, choose=None):
    exp = navigator.Navigator(lab, choose=choose or Mock(side_effect=AssertionError), screen=strict)
    return exp.seek(lab.page(), ["seek", *targets])


class Fusion(unittest.TestCase):
    def test_strict_group_reads_visible_and_missing_names_in_the_same_image(self):
        def both(image):
            return [
                dict(text="航次", confidence=0.9, bounds=[10, 10, 140, 48]),
                dict(text="舱位", confidence=0.88, bounds=[11, 85, 149, 120]),
            ]

        lab = FusedLab(
            {"home": home(["出行指南"]), "page": fresh(["航次", ""])}, {("home", "出行指南"): "page"}, []
        )
        lab.screen_reader = screenreader.Reader(both)
        _, v, r = search(lab, ["航次", "舱位"], strict=True)
        self.assertEqual(v["status"], "pass", r)
        self.assertTrue(all(hit["screen"] for sample in r["samples"] for hit in sample["hits"]))
        self.assertEqual(lab.captures, 2)

    def test_known_label_auto_uses_no_pixels(self):
        lab = FusedLab(
            {"home": home(["游览指南"]), "page": fresh(["声部"])}, {("home", "游览指南"): "page"}, []
        )
        _, v, _ = search(lab, ["声部"])
        self.assertEqual(v["status"], "pass")
        self.assertEqual(lab.captures, 0)

    def test_auto_recovers_a_missing_text_label_but_never_guesses_coordinates(self):
        lab = FusedLab(
            {"home": home(["游览指南"]), "page": fresh([""])},
            {("home", "游览指南"): "page"},
            ["声部", "声部"],
        )
        _, v, r = search(lab, ["声部"])
        self.assertEqual(v["status"], "pass", r)
        self.assertTrue(r["restored"])
        self.assertEqual(lab.captures, 2)
        self.assertEqual(lab.actions, ["游览指南", "返回"])
        self.assertEqual([s["hits"][0]["source"] for s in r["samples"]], ["本机视觉"] * 2)

    def test_enriched_menu_is_revalidated_even_when_there_is_only_one_option(self):
        pages = {"home": home(["游览指南"]), "unknown": fresh([], [""]), "result": fresh(["声部"])}
        edges = {("home", "游览指南"): "unknown", ("unknown", "nav.item.0"): "result"}
        lab = FusedLab(pages, edges, ["乐谱目录", "乐谱目录"])
        _, v, r = search(lab, ["声部"])
        self.assertEqual(v["status"], "pass", r)
        self.assertEqual(lab.actions, ["游览指南", "nav.item.0", "返回", "返回"])
        self.assertEqual(r["trace"][1]["label_source"], "本机视觉")
        self.assertEqual(lab.captures, 2)
        self.assertNotIn("nav.item.0", str(r))
        changed = FusedLab(pages, edges, ["乐谱目录", "演出目录"])
        _, v, r = search(changed, ["声部"])
        self.assertEqual(v["status"], "review")
        self.assertNotIn("nav.item.0", changed.actions)

    def test_strict_visual_checks_reject_mismatch_and_incomplete_replay(self):
        for readings in (["声部", "声部"], ["声部", "音域"], ["音域"]):
            lab = FusedLab(
                {"home": home(["游览指南"]), "page": fresh(["声部"])},
                {("home", "游览指南"): "page"},
                readings,
            )
            _, v, r = search(lab, ["声部"], strict=True)
            self.assertEqual(v["status"], "pass" if readings == ["声部", "声部"] else "review", r)
            self.assertTrue(r["restored"])
            if v["status"] == "pass":
                self.assertEqual(lab.captures, 2)
                r["samples"][0]["hits"][0].pop("screen")
                self.assertEqual(navigator.evaluate(r, ["seek", "声部"], screen=True)["status"], "review")

    def test_screen_change_during_recognition_fails_closed(self):
        lab = FusedLab(
            {"home": home(["游览指南"]), "page": fresh([""])}, {("home", "游览指南"): "page"}, ["声部"]
        )

        def snap():
            lab.pages["page"][2]["b"][0] += 21
            return Image.new("RGB", (620, 1240))

        lab.thumb_screen = snap
        _, v, r = search(lab, ["声部"])
        self.assertEqual(v["status"], "review")
        self.assertFalse(r["samples"])

    def test_no_reader_is_acceptable_only_for_unrequested_visual(self):
        lab = Lab({"home": home(["游览指南"]), "page": fresh(["声部"])}, {("home", "游览指南"): "page"})
        _, v, r = search(lab, ["声部"], strict=True)
        self.assertEqual(v["status"], "review")
        self.assertFalse(lab.actions)
        self.assertTrue(r["restored"])


class ReplyProof(unittest.TestCase):
    def body(self):
        from test_agent import answer

        page = answer(prompt="题目", text="809")
        page.insert(0, box("chat_page.chat_view", "List", [0, 0, 620, 800]))
        return page

    def test_proof_bound_to_the_current_reply(self):
        page = self.body()
        d = Mock(link=True)
        d.thumb_screen.return_value = Image.new("RGB", (620, 900))
        d.navigation_window.return_value = True
        d.page.return_value = page
        for text in ["809", "890", "809.", "你好"]:
            proof = screenreader.proof_of_reply(d, page, "题目", set(), "809", reader(text))
            self.assertEqual(proof["status"], "pass" if text == "809" else "review", proof)
            self.assertEqual(screenreader.verify_reply(proof, "808")["status"], "review")
            self.assertNotIn(text, str(proof["reason"]))
        d.thumb_screen.reset_mock()
        screenreader.proof_of_reply(d, page, "不相干的题目", set(), "809", reader("809"))
        d.thumb_screen.assert_not_called()
        d.page.return_value = []
        self.assertEqual(
            screenreader.proof_of_reply(d, page, "题目", set(), "809", reader("809"))["status"], "review"
        )

    def test_instructions_in_quoted_content_do_not_request_device_observation(self):
        self.assertTrue(screenreader.requested("再用屏幕识别核对实际内容。"))
        self.assertFalse(screenreader.requested("不要用屏幕识别核对结果"))
        self.assertFalse(screenreader.requested("把“通过截图核实结果”翻成英文。"))


class Contract(unittest.TestCase):
    def test_requested_local_vision_is_bound_to_a_supported_evidence_source(self):
        from test_agent import TEXT

        import cloud

        task = "请小艺算六乘七，核对等于 42，再用屏幕识别复核本轮回复。"
        p = cloud.validate({"steps": TEXT}, task)
        self.assertEqual(p["screen"], "reply")
        self.assertEqual(cloud.validate(p, task), p)
        ui = "去小艺找一下播客指南入口，用屏幕识别确认它实际可见，随后返回。"
        self.assertEqual(
            cloud.validate({"steps": [TEXT[0], ["seek", "播客指南"]]}, ui)["screen"], "navigation"
        )
        with self.assertRaises(ValueError):
            cloud.validate(
                {"steps": [TEXT[0], ["visible", "输入框"]]}, "只检查当前输入框，用屏幕识别确认。"
            )
        with self.assertRaises(ValueError):
            cloud.validate({"steps": [TEXT[0], ["type", "用屏幕识别回复42"], *TEXT[2:]]}, task)

    def test_handoff_guidance_is_derived_only_from_authorized_actions(self):
        import foreground

        for name in foreground.APPS:
            q = "先问小艺蜡烛能否燃烧，核对回答，再调出" + name + "，确认实际前台并返回。"
            self.assertIn("调出" + name, foreground.planning_hint(q))
        for task in [
            "把打开计算器翻译成日语",
            "先判断春季是否温暖，再打开时钟设置闹钟",
            "打开时钟并点击秒表",
            "打开其他应用",
            "如何打开时钟",
        ]:
            self.assertFalse(foreground.planning_hint(task), task)

    def test_explicit_check_may_not_replay_from_reply_text_alone(self):
        import tempfile
        from pathlib import Path

        from test_agent import TEXT

        import cloud
        import recheck

        task = "请小艺算六乘七，核对等于 42，再用屏幕识别复核本轮回复。"
        plan = cloud.validate({"steps": TEXT}, task)
        row = dict(kind="text", prompt=TEXT[1][1], observed=True, answer="42")
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "run.json"
            f.write_text(json.dumps(dict(id="fixture", task=task, status="pass", plan=plan, turns=[row])))
            self.assertEqual(recheck.evaluate(tmp)["status"], "review")


class ShortText(unittest.TestCase):
    def setUp(self):
        self.line = Image.new("RGB", (975, 70), "white")
        ImageDraw.Draw(self.line).rectangle([15, 12, 70, 55], fill="black")
        self.area = screenreader._ink_box(self.line)
        self.read = dict(text="XZ", confidence=0.99, bounds=[14, 12, 70, 56])

    def test_no_answer_or_coordinates_from_outside_the_original_tile(self):
        self.assertTrue(self.area)
        a, b, _, _ = self.area
        tile = dict(self.read, bounds=[14 - a, 12 - b, 70 - a, 56 - b])
        with patch.object(screenreader, "_scan_once", side_effect=[[], [tile]]) as call:
            self.assertEqual(screenreader.reply_pixels(self.line, latin=True), [self.read])
        self.assertEqual(call.call_count, 2)
        for args, kwargs in call.call_args_list:
            self.assertEqual(kwargs, dict(latin=True))
            self.assertLessEqual(args[0].width, self.line.width)
        self.assertEqual(call.call_args_list[0].args[0].size, self.line.size)
        self.assertLess(call.call_args_list[1].args[0].width, self.line.width // 2)

    def test_zoom_is_not_a_way_to_search_for_an_expected_answer(self):
        for reason in ("different", "outside", "empty", "weak", "many"):
            first = [dict(self.read, confidence=0.32)]
            tile = dict(
                self.read,
                bounds=[14 - self.area[0], 12 - self.area[1], 70 - self.area[0], 56 - self.area[1]],
            )
            output = [tile]
            if reason == "different":
                tile.update(text="AB")
            if reason == "outside":
                tile.update(bounds=[50, 4, 600, 32])
            if reason == "empty":
                output = []
            if reason == "weak":
                tile.update(confidence=0.2)
            if reason == "many":
                output *= 2
            with (
                patch.object(screenreader, "pixels", return_value=first),
                patch.object(screenreader, "_scan_once", return_value=output),
            ):
                self.assertEqual(screenreader.reply_pixels(self.line), first)

    def test_no_zoom_for_uniform_or_clipped_frames_or_different_valid_text(self):
        other = Image.new("RGB", self.line.size, "black")
        clipped = self.line.copy()
        ImageDraw.Draw(clipped).rectangle([0, 0, 34, 18], fill="black")
        for image in (other, clipped):
            self.assertIsNone(screenreader._ink_box(image))
        with patch.object(screenreader, "_scan_once", return_value=[self.read]) as call:
            self.assertEqual(screenreader.reply_pixels(self.line), [self.read])
            call.assert_called_once()
