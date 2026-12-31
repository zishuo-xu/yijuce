"""Image-to-image context in ordinary chat. No model, device or real photos."""

import json
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from PIL import ImageOps
from test_agent import Stub, node
from test_quality_ext import patchwork

import agentui
import cloud
import device
import engine
import recheck

ART = "绘制一幅彩色山间小屋风景。"
CHANGE = "把上一张图上下翻转，其他不变。"
TASK = f"在小艺普通对话中先说“{ART}”生成图片，出图后直接输入“{CHANGE}”，验证是否接续编辑。"
STEPS = [
    ["open", "小艺"],
    ["type", ART],
    ["submit", "image"],
    ["verify", "generated", "得到本轮新图"],
    ["type", CHANGE, "出图后直接输入"],
    ["submit", "image"],
    ["verify", "vflip", "上下翻转且保留内容"],
]


def record(p=ART, uid="new", image="n1"):
    return [
        node("agentName", ty="Flex"),
        node("", "小艺"),
        node("human_text_card.build.text-" + uid, p),
        node("chat_item.build.feedback_card"),
        node("ImageKnifePro_" + image, ty="Image") | {"b": [5, 50, 505, 550]},
        node("", "共生成1张图片，实际消耗4积分"),
        node("id_text_input", hostWindowId="42"),
    ]


class Plan(unittest.TestCase):
    def test_no_routing_by_substring(self):
        result = cloud.validate({"steps": STEPS}, TASK)
        self.assertNotIn("agent", result)
        self.assertEqual(
            (result["context_image"], result["turns"], result["images"], result["uses_image"]),
            (True, 2, 2, False),
        )
        self.assertEqual(cloud.validate(result, TASK), result)
        with patch("cloud.ask", return_value={"steps": STEPS}):
            self.assertEqual(cloud.plan(TASK), result)

    def test_image_intent_and_agent_scope_are_independent(self):
        for task in (
            "帮我验证小艺中生成图片后，直接输入修图语料。是否可以接续编辑的能力",
            "让小艺画一幅雪景，出图后直接输入把上张图调亮，核对效果。",
            "普通对话里先生成一幅海报，再发一句将它翻转，验证接续。",
        ):
            self.assertTrue(cloud.requires_image_pair(task), task)
        for task in (
            "解释一下图片生成后如何继续编辑，不要生成图片。",
            "让小艺画一张图，只问这张图的颜色，不要求修改。",
            "只生成一张图，不要继续编辑。",
            "把‘生成图片后继续编辑’翻译成英语",
        ):
            self.assertFalse(cloud.requires_image_pair(task), task)

    def test_no_partial_plan_or_implicit_spending(self):
        single = STEPS[:3] + [["verify", "review", "新图"]]
        for fragment, task in [
            (STEPS[:1] + [["attach"]] + STEPS[1:], TASK),
            (STEPS[:4] + [["tap", "继续编辑"]] + STEPS[4:], TASK + "不点继续编辑"),
            (STEPS[:4] + [["back"]] + STEPS[4:], TASK),
            (single, TASK),
            (STEPS[:4] + [["attach"]] + STEPS[4:], TASK),
            (STEPS[:4] + STEPS[4:6] + STEPS[4:], TASK),
            (STEPS, TASK.replace("普通对话", "修图智能体")),
            (STEPS, "普通对话里出图后直接输入问题描述，不要求修改"),
            (
                STEPS[:4]
                + [["type", CHANGE, "出图后直接输入"], ["submit", "text"], ["verify", "semantic", "文字"]],
                TASK,
            ),
        ]:
            with self.subTest(fragment=fragment, task=task), self.assertRaises(ValueError):
                cloud.validate({"steps": fragment}, task)

    def test_quotation_is_still_an_ordinary_text_task(self):
        result = cloud.validate(
            {
                "steps": [
                    ["open", "小艺"],
                    ["type", "用英文翻译这个短语"],
                    ["submit", "text"],
                    ["verify", "semantic", "意思正确"],
                ]
            },
            "把‘生成图片后继续编辑’翻译成英语",
        )
        self.assertEqual(result["turns"], 1)


class Binding(unittest.TestCase):
    def test_missing_old_ambiguous_unfinished_and_foreign_cards(self):
        import imagechain

        a = record()
        self.assertIsNotNone(imagechain.locate(a, ART, set()))
        for page, old in [
            (a, {a[2]["id"]}),
            (a, {a[4]["id"]}),
            (a + [node("human_text_card.build.text-x", "其他问题")], set()),
            (a + [node("chat_page.stop_aigc_button0")], set()),
            (a[:4] + [a[4] | {"owner": "other"}] + a[5:], set()),
            (a[:4] + [a[4], a[4]] + a[5:], set()),
            (a[:4] + a[5:], set()),
            (a[:3] + [a[2]] + a[3:], set()),
        ]:
            self.assertIsNone(imagechain.locate(page, ART, old))

    def test_revalidate_the_same_origin_before_followup(self):
        import imagechain

        first = record()
        mark = imagechain.source(first, ART, set())
        self.assertTrue(imagechain.matches(mark, deepcopy(first)))
        for other in [
            record(uid="switched"),
            record(image="switched"),
            record(p="other"),
            first[:-1] + [node("id_text_input", hostWindowId="99")],
            first + [node("summary_cell_image")],
            first + [node("SideBarView")],
            first + [node("ScreenLockRootComponent")],
        ]:
            self.assertFalse(imagechain.matches(mark, other))

    def test_editor_with_a_draft_cannot_be_reused(self):
        import imagechain

        first = record()
        mark = imagechain.source(first, ART, set())
        self.assertFalse(
            imagechain.matches(mark, first[:-1] + [node("id_text_input", "untouched", hostWindowId="42")])
        )

    def test_studio_style_card_in_plain_chat_needs_the_native_receipt(self):
        import imagechain

        page = record()
        page[4]["id"] = ""
        page[4:4] = [node(agentui.MEDIA, ty="__Common__") | {"b": [0, 40, 510, 600]}]
        page[6] = node("billing_tips_text", "本次已消耗 4 积分")
        self.assertTrue(imagechain.locate(page, ART, set()))
        page[6] = node("unrelated", "图片")
        self.assertFalse(imagechain.locate(page, ART, set()))


def receipt(i):
    return dict(
        channel="chat",
        new_prompt=True,
        stable_preview=True,
        attachment=False,
        new_turn=i,
        same_window=True,
        source_rechecked=i == 2,
        checks=3,
        scrolled=False,
    )


class Flow(unittest.TestCase):
    def test_plain_driver_stays_in_chat_and_never_uploads(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(engine, "REPORTS", Path(tmp)):
            sent = []

            class Plain(Stub):
                def fill(self, a, prompt, src=None):
                    assert src is None
                    return [prompt]

                def send(self, a, prompt, kind):
                    assert kind == "image"
                    sent.append(prompt)
                    self.image_proof = receipt(len(sent))
                    p = patchwork()
                    return self.page(), p if len(sent) == 1 else ImageOps.flip(p), 0.02, "实际消耗2积分"

            r = engine.Runner(driver_factory=Plain, planner_fn=lambda *a: {"steps": STEPS})
            key = r.batches.start(dict(cases=[TASK], max_images=2, max_sends=2, execute=True))
            r.batches.worker.join(3)
            b = r.batches.get(key)
            self.assertEqual(b["status"], "pass", b)
            self.assertEqual(sent, [ART, CHANGE])
            folder = Path(tmp, b["items"][0]["id"])
            saved = json.loads((folder / "run.json").read_text())
            self.assertEqual(saved["turns"][1]["source_turn"], 1)
            self.assertTrue(all(not x["has_image"] for x in saved["turns"]))
            self.assertEqual(saved["continuity"]["status"], "pass")
            self.assertEqual(recheck.evaluate(folder)["status"], "pass")
            for i, key, value in (
                (0, "same_window", False),
                (0, "new_turn", True),
                (0, "new_prompt", False),
                (1, "attachment", True),
                (1, "stable_preview", False),
                (1, "source_rechecked", False),
                (1, "checks", 1),
            ):
                bad = deepcopy(saved)
                bad["turns"][i]["image_proof"][key] = value
                (folder / "run.json").write_text(json.dumps(bad))
                with self.subTest(i=i, field=key):
                    self.assertEqual(recheck.evaluate(folder)["status"], "review")
            for i, key in ((0, "image_proof"), (1, "image_proof"), (1, "preview_sha256")):
                bad = deepcopy(saved)
                bad["turns"][i].pop(key)
                (folder / "run.json").write_text(json.dumps(bad))
                self.assertEqual(recheck.evaluate(folder)["status"], "review")
            (folder / "run.json").write_text(json.dumps(saved))
            ImageOps.mirror(patchwork()).save(folder / "generated.png")
            self.assertEqual(recheck.evaluate(folder)["status"], "review")

    def test_unverified_source_stops_before_spending_on_an_edit(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(engine, "REPORTS", Path(tmp)):
            sent = []

            class NoReceipt(Stub):
                def fill(self, a, prompt, src=None):
                    assert src is None
                    return [prompt]

                def send(self, a, prompt, kind):
                    sent.append(prompt)
                    return self.page(), patchwork(), 0.02, ""

            r = engine.Runner(driver_factory=NoReceipt, planner_fn=lambda *a: {"steps": STEPS})
            key = r.batches.start(dict(cases=[TASK], max_images=2, max_sends=2, execute=True))
            r.batches.worker.join(3)
            self.assertEqual(r.batches.get(key)["status"], "review")
            self.assertEqual(sent, [ART])

    def test_aligned_geometry_against_replacement(self):
        p = patchwork()
        good = ImageOps.flip(p)
        v, record = recheck.image_check(p, good, "上下翻转", "vflip", CHANGE, chained=True)
        self.assertEqual(v["status"], "pass")
        self.assertEqual(record["continuity"]["retained"], 1)
        cut = good.copy()
        cut.paste("white", (41, 53, 107, 157))
        v, record = recheck.image_check(p, cut, "上下翻转", "vflip", CHANGE, chained=True)
        self.assertNotEqual(v["status"], "pass")
        self.assertEqual(record["continuity"]["status"], "review")


class EndToEnd(unittest.TestCase):
    def test_driver_only_touches_editor_and_send_and_never_repeats(self):
        from types import SimpleNamespace

        from test_bench import REF

        class Plain(device.Driver):
            share_connection = False

            def __init__(self, log, check):
                self.log = log
                self.check = check
                self.text = ""
                self.focused = False
                self.pending = []
                self.link = SimpleNamespace(act=self.press, stats={})
                self.fast_observe = False

            def warmup(self):
                pass

            def close(self):
                return True

            def shell(self, *args):
                import shlex

                helper, action, self.prepared = shlex.split(args[0])
                assert (helper, action) == ("testhelper", "set-pastedata")
                return "successfully"

            def tap(self, n):
                touches.append(n["id"])
                if n["id"] == "id_text_input" and not self.focused and not self.text:
                    self.focused = True
                elif n["id"] == "send_hot_area" and self.focused and self.text:
                    self.pending.append(self.text)
                    self.text = ""
                    self.focused = False
                else:
                    raise AssertionError(n["id"])

            def press(self, *args):
                assert self.focused and not self.text and args == ("triggerCombineKeys", 2072, 2038)
                self.text = self.prepared

            def page(self):
                k = len(self.pending)
                a = [node(bundleName=device.APP)]
                if k:
                    a += record(self.pending[-1], str(k), "img" + str(k))[:-1]
                a.append(
                    node(
                        "id_text_input",
                        self.text,
                        hostWindowId="42",
                        focused="true" if self.focused else "false",
                    )
                )
                if self.text:
                    a.extend([node("send_hot_area"), node("KeyBoard_arrow_up_circle")])
                return a

            def navigation_window(self):
                return True

            def screen(self):
                from PIL import Image

                p = REF.resize((500, 500))
                im = Image.new("RGB", (560, 620))
                im.paste(p if len(self.pending) == 1 else ImageOps.flip(p), (5, 50))
                return im

        touches = []
        with tempfile.TemporaryDirectory() as tmp, patch.object(engine, "REPORTS", Path(tmp)):
            r = engine.Runner(driver_factory=Plain, planner_fn=lambda *a: {"steps": STEPS})
            key = r.batches.start(dict(cases=[TASK], max_images=2, max_sends=2, execute=True))
            r.batches.worker.join(4)
            b = r.batches.get(key)
            self.assertEqual(b["status"], "pass", b)
            saved = json.loads(Path(tmp, b["items"][0]["id"], "run.json").read_text())
            self.assertEqual([x["prompt"] for x in saved["turns"]], [ART, CHANGE])
            self.assertTrue(saved["turns"][1]["image_proof"]["source_rechecked"])
            self.assertEqual(touches, ["id_text_input", "send_hot_area"] * 2)
            self.assertEqual(b["summary"]["credits"], 8)
