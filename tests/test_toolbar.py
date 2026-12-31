"""Only a freshly observed, stable public toolbar may seed the next search."""

import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock

from test_conversation import chat, control
from test_discovery import Lab, fresh, pick

import navigator
import toolbar


def clean():
    p = chat()
    for x in p:
        x["hostWindowId"] = 17
    return p


class Transfer(unittest.TestCase):
    def setUp(self):
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.addCleanup(self.pool.shutdown)
        self.step = ["seek", "发现更多"]
        self.hint = navigator.Ranking(self.step, self.pool, pick("更多菜单"), navigator.Memory())
        p = clean()
        self.assertTrue(self.hint.offer(p))
        self.hint.future.result(2)
        self.d = Lab({"home": p, "end": fresh(["发现更多"])}, {("home", "更多菜单"): "end"})
        self.d.tap = lambda n: (self.d.actions.append("更多菜单"), self.d.stack.append("end"))
        self.d.link = SimpleNamespace(observation=object())
        self.d.navigation_window = Mock(return_value=True)
        self.d.fast_observe = True

    def capture(self, before=None, after=None):
        token = toolbar.Transfer(self.hint)
        for a in (before or clean(), after or clean()):
            self.d._frame = (a, time.monotonic())
            token.observe(self.d, a)
            self.d.link.observation = object()
        self.d.link.observation = token.serial
        return token

    def test_only_a_one_use_non_evidential_start(self):
        n = navigator.Navigator(
            self.d, choose=Mock(side_effect=AssertionError), book=self.hint.book, ranking=self.hint
        )
        token = self.capture()
        projected = token.take(self.d, self.hint, self.step)
        self.assertIsNotNone(projected)
        self.assertIsNone(token.take(self.d, self.hint, self.step))
        _, v, r = n.seek(projected, self.step)
        self.assertEqual(v["status"], "pass", r)
        self.assertEqual(len(r["samples"]), 2)
        self.assertTrue(r["toolbar_start"])
        self.assertTrue(r["restored"])
        self.assertGreaterEqual(r["reads"], 3)
        self.assertEqual(self.d.actions, ["更多菜单", "返回"])

    def test_any_drift_rejects_the_shortcut(self):
        for mode in (
            "age",
            "link",
            "hint",
            "step",
            "window",
            "overlap",
            "edit",
            "signal",
            "control",
            "one",
            "direct",
            "epoch",
        ):
            a = clean()
            if mode == "window":
                for n in a:
                    n["hostWindowId"] = 18
            elif mode == "overlap":
                a.extend([control(kind="NavDestination"), control(kind="NavDestination")])
            elif mode == "edit":
                a[3]["text"] = "private draft"
            elif mode == "control":
                a[-1]["b"][0] += 2
            elif mode == "direct":
                a.append(control("nav.text", "发现更多"))
            token = self.capture(clean(), a)
            if mode == "age":
                token.at -= 0.21
            if mode == "link":
                self.d.link = SimpleNamespace(observation=object())
            if mode == "signal":
                self.d.link.observation = object()
            if mode == "one":
                token = toolbar.Transfer(self.hint)
                self.d._frame = (a, time.monotonic())
                token.observe(self.d, a)
            if mode == "epoch":
                self.hint.book.clear()
            with self.subTest(mode=mode):
                self.assertIsNone(
                    token.take(
                        self.d,
                        None if mode == "hint" else self.hint,
                        ["seek", "发现"] if mode == "step" else self.step,
                    )
                )

    def test_foreground_loss_is_not_a_tap(self):
        n = navigator.Navigator(
            self.d, choose=Mock(side_effect=AssertionError), book=self.hint.book, ranking=self.hint
        )
        provisional = self.capture().take(self.d, self.hint, self.step)
        self.d.navigation_window.return_value = False
        _, v, r = n.seek(provisional, self.step)
        self.assertEqual(v["status"], "review")
        self.assertFalse(self.d.actions)

    def test_transfer_contains_no_answer_pixels_draft_or_original_objects(self):
        a = clean()
        a.append(control("stream_text_card.build.text", "sensitive-chat-content", box=[15, 220, 380, 330]))
        a[-1]["_ancestors"] = (("Scroll", "chat_page.chat_view"),)
        ticket = self.capture(a, deepcopy(a))
        provisional = ticket.take(self.d, self.hint, self.step)
        self.assertIsNotNone(provisional)
        self.assertNotIn("sensitive-chat", str(provisional))
        self.assertFalse(provisional.view.hits)
        self.assertTrue(all(c.node is not n for n in a for c in provisional.view.choices))

    def test_expired_before_use_is_reobserved_before_any_gesture(self):
        n = navigator.Navigator(
            self.d, choose=Mock(side_effect=AssertionError), book=self.hint.book, ranking=self.hint
        )
        entry = self.capture().take(self.d, self.hint, self.step)
        entry.at -= 0.2
        self.d.pages["home"] = clean()[:-1]
        _, v, r = n.seek(entry, self.step)
        self.assertNotEqual(v["status"], "pass")
        self.assertFalse(self.d.actions)
