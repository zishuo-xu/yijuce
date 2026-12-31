"""Simulate control trees and run the real driver with no device or model."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import ImageOps
from test_agent import node
from test_context_image import ASK, EDIT, PLAN, TASK
from test_quality_ext import patchwork

import agentui
import batches
import device
import engine
import recheck


def box(name, kind, coords, text="", **extra):
    return {**node(name, text, kind, **extra), "b": coords}


def title():
    return [box("agentName", "Flex", [10, 5, 540, 75]), box("", "Text", [30, 10, 190, 53], "小艺修图")]


def media(index, prompt, image):
    w, h = image.size
    result = [0, 0, w, h]
    return [
        node("human_text_card.build.text" + str(index), prompt),
        node("chat_item.build.stream_text_card"),
        node("", "明白了，我会为您创作。"),
        node(agentui.BILL),
        node("billing_tips_text", "本次已消耗 2 积分"),
        box(agentui.MEDIA, "__Common__", result),
        box("", "Image", result),
        node("chat_item.build.ChipsEventCard"),
        node("", "继续问"),
    ]


class Socket:
    def __init__(self, driver):
        self.driver = driver

    def act(self, method, *args):
        assert (method, args) == ("triggerCombineKeys", (2072, 2038))
        assert self.driver.edit
        self.driver.text = self.driver.clipboard


class OfflineDriver(device.Driver):
    """Fixture states only. Navigation, text verification, waits and clicks run as in production."""

    images = None
    prompts = (ASK, EDIT)
    cards = staticmethod(media)

    def __init__(self, log, check):
        self.log, self.check = log, check
        self.edit = False
        self.text = self.clipboard = ""
        self.sent = []
        self.taps = []
        self.replies = 0

    def focused_app(self):
        return "小艺"

    def connect(self):
        self.link = Socket(self)

    def close(self):
        self.link = None
        return True

    def warmup(self):
        pass

    def shell(self, command):
        import shlex

        parts = shlex.split(command)
        assert parts[:2] == ["testhelper", "set-pastedata"] and len(parts) == 3
        self.clipboard = parts[-1]
        return "successfully"

    def tap(self, n):
        if n["id"] == agentui.COMPOSER and not self.edit:
            self.edit = True
            self.taps.append("input")
            return
        assert n["id"] == "submit-fixture" and self.edit
        assert self.text == self.prompts[len(self.sent)]
        self.sent.append(self.text)
        self.taps.append("send")
        self.edit = False
        self.text = ""
        self.replies = 0

    def page(self):
        head = title()
        if self.edit:
            return head + [
                box("ChatDialogPage_Panel_pushTalk", "Stack", [10, 730, 600, 950]),
                box("send_area_add_button", "Row", [16, 740, 89, 800]),
                box(
                    "photoStudio.imageStyleDialog.id_text_input1",
                    "RichEditor",
                    [92, 820, 460, 920],
                    self.text,
                    focused="true",
                ),
                box("submit-fixture", "Stack", [480, 835, 585, 920], clickable="true"),
            ]
        content = []
        if self.sent:
            self.replies += 1
            n = len(self.sent)
            if n > 1:
                content = self.cards(1, self.sent[0], self.images[0])
            if self.replies <= 3:
                content += [
                    node("human_text_card.build.text" + str(n), self.sent[-1]),
                    node("chat_item.build.stream_text_card"),
                    node("", "我会为您创作，请稍候。"),
                    node("streamTextCard.build.thumbsup.button"),
                    node(agentui.BILL),
                    node("billing_tips_text", "每生成一张图消耗 2 积分"),
                ]
            elif self.replies == 4:
                content += self.cards(n, self.sent[-1], self.images[n - 1]) + [
                    node("chat_page.stop_aigc_button.stack")
                ]
            else:
                content += self.cards(n, self.sent[-1], self.images[n - 1])
        return (
            head
            + content
            + [
                box("chat_page.bottom_bar_overlay", "Stack", [0, 700, 720, 1000]),
                box(agentui.COMPOSER, "RichEditor", [30, 800, 690, 955]),
            ]
        )

    def screen(self):
        assert self.replies >= 6
        return self.images[len(self.sent) - 1].copy()


def replay(folder, driver, task, plan):
    drivers = []

    def factory(*args):
        instance = driver(*args)
        drivers.append(instance)
        return instance

    with (
        patch.object(engine, "REPORTS", folder),
        patch.object(engine, "SAMPLES", folder / "samples"),
        patch("device.hdc", side_effect=AssertionError),
        patch("cloud.ask", side_effect=AssertionError),
        patch("agentui.time.sleep", return_value=None),
    ):
        r = engine.Runner(driver_factory=factory, planner_fn=lambda *args: plan)
        uid = r.start(dict(task=task, execute=True))
        r.worker.join(4)
        assert r.active is None
        path = folder / uid
        return drivers[0], json.loads((path / "run.json").read_text()), recheck.evaluate(path)


class StudioRegression(unittest.TestCase):
    def test_text_first_then_late_media_two_payments_no_result_tap(self):
        src = patchwork()

        class Local(OfflineDriver):
            images = (src, ImageOps.grayscale(src).convert("RGB"))

        with tempfile.TemporaryDirectory() as folder:
            d, j, v = replay(Path(folder), Local, TASK, {"steps": PLAN})
        self.assertEqual(j["status"], "pass", j["reason"])
        self.assertEqual(v["status"], "pass")
        self.assertEqual(d.sent, [ASK, EDIT])
        self.assertEqual(d.taps, ["input", "send", "input", "send"])
        self.assertEqual(batches.measure(j)["credits"], 4)
        self.assertTrue(all(t["image_proof"]["attachment"] is False for t in j["turns"]))
        self.assertEqual(j["turns"][1]["source_turn"], 1)
        self.assertTrue(j["released"])

    def test_same_picture_returned_without_processing_is_not_a_pass(self):
        src = patchwork()

        class Unchanged(OfflineDriver):
            images = (src, src)

        with tempfile.TemporaryDirectory() as folder:
            d, j, v = replay(Path(folder), Unchanged, TASK, {"steps": PLAN})
        self.assertEqual((j["status"], v["status"]), ("fail", "fail"))
        self.assertEqual(d.taps, ["input", "send", "input", "send"])
