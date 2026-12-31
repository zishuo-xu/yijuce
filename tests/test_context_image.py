"""Verify that a generated result is the next turn's reference, with no reattachment."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import ImageOps
from test_agent import Stub, node
from test_quality_ext import patchwork

import batches
import cloud
import device
import engine
import recheck

TASK = "去小艺修图智能体，先生成一张彩色图片，生成后直接追问把刚才的图片变成黑白，保留构图，检查是否接续了上图。"
ASK = "请生成一张彩色静物图。"
EDIT = "把刚才的图片变成黑白，保留构图。"
PLAN = [
    ["open", "小艺"],
    ["agent", "小艺修图"],
    ["type", ASK],
    ["submit", "image"],
    ["verify", "generated", "一张新图"],
    ["type", EDIT, "生成后直接追问"],
    ["submit", "image"],
    ["verify", "gray", "保留构图且转为黑白"],
]


class ContextPlan(unittest.TestCase):
    def test_two_image_replies_without_attachment_are_not_an_upload(self):
        plan = cloud.validate({"steps": PLAN}, TASK)
        self.assertFalse(plan["uses_image"])
        self.assertEqual((plan["turns"], plan["agent"], plan["images"]), (2, "小艺修图", 2))
        self.assertEqual(cloud.validate(plan, TASK), plan)

    def test_no_extra_spend_or_unrequested_agent(self):
        for data, task in [
            (PLAN, TASK.replace("小艺修图", "其他")),
            (PLAN, "去小艺修图智能体，生成后直接追问今天星期几"),
            (PLAN[0:1] + PLAN[2:], TASK),
            (PLAN[:5] + [["attach"]] + PLAN[5:], TASK),
            (PLAN[:4] + [["verify", "gray", "黑白"]] + PLAN[5:], TASK),
            (PLAN[:5] + [["tap", "继续编辑"]] + PLAN[5:], TASK + "不点继续编辑"),
            (PLAN[:5] + PLAN[5:] + PLAN[5:], TASK),
            (PLAN[:4] + PLAN[5:], TASK),
            (PLAN[:5], TASK),
            (
                PLAN[:5]
                + [["type", EDIT, "生成后直接追问"], ["submit", "text"], ["verify", "semantic", "已处理"]],
                TASK,
            ),
        ]:
            with self.subTest(plan=data, task=task), self.assertRaises(ValueError):
                cloud.validate({"steps": data}, task)

    def test_no_generated_marker_for_unverified_single_turn_content(self):
        with self.assertRaises(ValueError):
            cloud.validate({"steps": PLAN[:5]}, "用小艺修图智能体生成一张猫，检查有两只猫。")

    def test_context_plan_no_double_charge_after_guess(self):
        with patch("cloud.ask", return_value={"steps": PLAN}):
            with self.assertRaises(ValueError):
                cloud.plan("小艺修图，生成后直接追问图片内容，不要求修改。")


class ContextFlow(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for attr in ("SAMPLES", "REPORTS"):
            cm = patch.object(engine, attr, Path(tmp.name) / attr)
            cm.start()
            self.addCleanup(cm.stop)

    def test_retrieval_budget_local_recheck_and_no_source_substitution(self):
        sent = []

        class Generated(Stub):
            def agent_home(self):
                return ["小艺"]

            def select_agent(self, a, name):
                self.agent = name
                return self.page()

            def fill(self, a, prompt, src=None):
                assert self.agent == "小艺修图" and src is None
                return [prompt]

            def send(self, a, prompt, kind):
                sent.append(prompt)
                ref = patchwork()
                return (
                    self.page(),
                    (ref if len(sent) == 1 else ImageOps.grayscale(ref).convert("RGB")),
                    0.01,
                    "实际消耗2积分",
                )

        r = engine.Runner(driver_factory=Generated, planner_fn=lambda *x: {"steps": PLAN})
        uid = r.batches.start(dict(cases=[TASK], execute=True, max_images=1))
        r.batches.worker.join(2)
        self.assertEqual(r.batches.get(uid)["status"], "error")
        self.assertFalse(sent)
        uid = r.batches.start(dict(cases=[TASK], execute=True, max_images=2))
        r.batches.worker.join(3)
        b = r.batches.get(uid)
        self.assertEqual(b["status"], "pass", b)
        self.assertEqual(b["summary"]["credits"], 4)
        self.assertEqual(sent, [ASK, EDIT])
        folder = engine.REPORTS / b["items"][0]["id"]
        j = json.loads((folder / "run.json").read_text())
        self.assertTrue((folder / "generated.png").exists())
        self.assertFalse((folder / "input.png").exists())
        self.assertEqual(j["turns"][1]["source_turn"], 1)
        self.assertFalse(any(t["has_image"] for t in j["turns"]))
        self.assertEqual(recheck.evaluate(folder)["status"], "pass")
        self.assertIn("首轮生成", (folder / "report.html").read_text())
        (folder / "generated.png").unlink()
        self.assertEqual(recheck.evaluate(folder)["status"], "review")


class AgentControls(unittest.TestCase):
    def test_agent_title_not_suggested_chip_or_history_item(self):
        import agentui

        target = "小艺修图"

        def box(id, name, ty, b):
            return {**node(id, name, ty), "b": b}

        title = box("agentName", "", "Flex", [30, 20, 430, 90])
        header = box("", target, "Text", [31, 27, 159, 68])
        chip = box("", target, "Text", [110, 800, 237, 850])
        icon = box("agentIcon", "", "Image", [25, 350, 75, 397])
        row = box("", "", "ListItem", [0, 321, 600, 419])
        row.update(clickable="true")
        entry = box("", target, "Text", [105, 337, 247, 400])
        group = box("", "智能体", "Text", [33, 265, 158, 304])
        self.assertFalse(agentui.on_agent([title, chip], target))
        self.assertTrue(agentui.on_agent([header, title, chip], target))
        self.assertFalse(agentui.agent_entry([chip, group, entry, row], target))
        self.assertEqual(agentui.agent_entry([chip, group, row, icon, entry], target), entry)
        self.assertFalse(agentui.agent_entry([group, row, icon, entry, entry], target))

    def test_rich_editor_requires_exact_empty_attachment_panel_and_owned_send(self):
        import agentui

        panel = {**node("ChatDialogPage_Panel_pushTalk", ty="Stack"), "b": [10, 50, 500, 150]}
        ed = {
            **node("photoStudio.imageStyleDialog.id_text_input0", ASK, "RichEditor", focused="true"),
            "b": [90, 65, 380, 133],
        }
        send = {**node(ty="Stack", clickable="true"), "b": [397, 60, 487, 144]}
        add = {**node("send_area_add_button", ty="Row"), "b": [20, 10, 40, 39]}
        page = [panel, ed, send, add]
        self.assertEqual(agentui.send_button(page, ASK), send)
        self.assertIsNone(agentui.send_button(page, "其他"))
        self.assertIsNone(agentui.send_button(page + [send], ASK))
        self.assertIsNone(agentui.send_button(page[:-1] + [node("summary_cell_image")], ASK))
        self.assertIsNone(agentui.send_button([panel, ed, {**send, "owner": "foreign"}, add], ASK))


class ResultCards(unittest.TestCase):
    def test_match_only_the_current_new_agent_image(self):
        import agentui

        begin = node("human_text_card.build.text1", ASK)
        end = node("streamTextCard.build.thumbsup.button")
        im = {**node(ty="Image"), "b": [65, 490, 1100, 1525]}
        card = {**node("chat_item.build.vision_studio_media_result_card", ty="__Common__"), "b": im["b"]}
        paid = node("billing_tips_text", "本次已消耗 4 积分")
        prompt = node("", "我会为您创作一张静物图。")
        self.assertFalse(agentui.complete([prompt, end, node("", "每生成一张图消耗 4 积分")]))
        self.assertIsNone(agentui.declined([prompt, end]))
        self.assertIsNotNone(agentui.declined([node("", "请先上传一张图片，然后再处理。"), end]))
        self.assertIsNone(agentui.receipt([node("billing_tips_text", "每生成一张图消耗 4 积分")]))
        self.assertEqual(agentui.receipt([paid]), paid["text"])
        for nodes, expected in [
            ([begin, end, paid, card, im], im),
            ([begin, im, end], None),
            ([begin, im], None),
            ([im, begin, end], None),
            ([begin, paid, card, im, im, end], None),
            ([begin, paid, card, {**im, "owner": "foreign"}, end], None),
            ([begin, paid, card, im, node("chat_page.stop_aigc_button.area")], None),
            ([begin, paid, card, im, end, node("human_text_card.build.text2", EDIT)], None),
        ]:
            with self.subTest(nodes=len(nodes)):
                self.assertEqual(agentui.image_card(nodes, ASK, set()), expected)
        self.assertIsNone(agentui.image_card([begin, paid, card, im, end], ASK, {begin["id"]}))

    def test_charge_receipts_count_only_real_turns(self):
        run = dict(
            status="pass",
            timing={},
            turns=[dict(cost="本次已消耗 4 积分"), dict(cost="实际消耗 3 积分")],
            cost="本次已消耗 4 积分、实际消耗 3 积分、每生成一张图消耗 4 积分",
        )
        self.assertEqual(batches.measure(run)["credits"], 7)

    def test_changed_agent_or_attachment_stops_before_send(self):
        from unittest.mock import Mock

        import agentui

        driver = Mock()
        with self.assertRaises(RuntimeError):
            agentui.send(driver, [node("agentName")], ASK, "小艺修图")
        driver.tap.assert_not_called()


class Continuity(unittest.TestCase):
    def test_inspect_both_added_and_missing_detail_beyond_global_brightness(self):
        import quality

        a = patchwork()
        b = ImageOps.grayscale(a).convert("RGB")
        self.assertEqual(quality.continuity(a, b)["status"], "pass")
        c = b.copy()
        c.paste("white", (41, 53, 107, 157))
        self.assertGreater(quality.analyze(a, c, "gray")["metrics"]["correlation"], 0.8)
        self.assertEqual(quality.continuity(a, c)["status"], "review")
        self.assertEqual(quality.continuity(c, b)["status"], "review")
        final, info = recheck.image_check(a, c, "成黑白，保持构图", "gray", EDIT, chained=True)
        self.assertEqual(final["status"], "review")
        self.assertIn("continuity", info)
        original, _ = recheck.image_check(a, a, "成黑白", "gray", EDIT, chained=True)
        self.assertEqual(original["status"], "fail")

    def test_missing_image_details_and_changed_layout_require_review(self):
        from PIL import Image

        import quality

        blank = Image.new("RGB", (450, 450), "white")
        self.assertEqual(quality.continuity(blank, blank)["status"], "review")
        self.assertEqual(quality.continuity(patchwork(), ImageOps.mirror(patchwork()))["status"], "review")

    def test_reject_text_output_in_studio_even_if_fixture_is_mislabeled(self):
        with self.assertRaises(ValueError):
            cloud.validate({"steps": PLAN[:3] + [["submit", "text"], ["verify", "semantic", "检查"]]}, TASK)


class EvidenceSafety(unittest.TestCase):
    def test_single_generation_routes_to_content_review_in_one_query(self):
        with patch("cloud.ask", return_value={"steps": PLAN[:5]}) as ask:
            task = "用小艺修图智能体生成一张花园的照片，检查主题。"
            p = cloud.plan(task)
            self.assertEqual((p["mode"], p["images"], p["context_image"]), ("review", 1, False))
            self.assertIn("花园", p["expect"])
            ask.assert_called_once()

    def test_user_explicitly_requests_a_pair_cannot_be_silently_reduced(self):
        single = PLAN[:4] + [["verify", "review", "主图内容"]]
        with self.assertRaises(ValueError):
            cloud.validate({"steps": single}, TASK)

    def test_prior_preview_and_user_id_must_survive_until_the_followup(self):
        import agentui

        d = device.Driver.__new__(device.Driver)
        d.agent = "小艺修图"
        d.source_marker = (ASK, set(), "human_text_card.build.textCURRENT")
        d.log = lambda s: None
        im = {**node(ty="Image"), "b": [70, 600, 680, 1210]}
        card = {**node(agentui.MEDIA, ty="__Common__"), "b": im["b"]}
        page = [
            node("human_text_card.build.textOTHER", ASK),
            node("billing_tips_text", "本次已消耗 4 积分"),
            card,
            im,
        ]
        with patch("agentui.fill", return_value=[]) as fill:
            with self.assertRaises(RuntimeError):
                d.fill(page, EDIT)
            fill.assert_not_called()
            page[0]["id"] = "human_text_card.build.textCURRENT"
            d.fill(page, EDIT)
            fill.assert_called_once()

    def test_no_edit_after_blank_preview(self):
        from PIL import Image

        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        sent = []

        class Blank(Stub):
            def agent_home(self):
                return ["小艺"]

            def select_agent(self, a, name):
                return self.page()

            def fill(self, a, prompt, src=None):
                return [prompt]

            def send(self, a, prompt, kind):
                sent.append(prompt)
                return self.page(), Image.new("RGB", (350, 350), "gray"), 0.1, None

        with patch.object(engine, "REPORTS", Path(temp.name) / "reports"):
            r = engine.Runner(driver_factory=Blank, planner_fn=lambda *x: {"steps": PLAN})
            uid = r.start({"task": TASK, "execute": True})
            r.worker.join(4)
            job = json.loads((engine.REPORTS / uid / "run.json").read_text())
            self.assertEqual(sent, [ASK])
            self.assertEqual(job["status"], "review")
            self.assertEqual(recheck.evaluate(engine.REPORTS / uid)["status"], "review")
