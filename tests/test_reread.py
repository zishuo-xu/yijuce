"""Recover a long response only when both ends agree in the same live card."""

from unittest import TestCase
from unittest.mock import Mock, patch

from test_continuity import ALT, ID, PROMPT, display

import continuity


def page(*, head=False):
    a = display("一段说明", question=head, top=175 if head else 100, complete=not head)
    for n in a:
        if n["id"] == continuity.STREAM:
            n["b"] = [30, 175 if head else 100, 590, 900]
    return a


@patch("time.sleep", lambda _: None)
class ReadBack(TestCase):
    def setUp(self):
        self.d = Mock()
        self.d.link = True
        self.d.navigation_window.return_value = True
        self.r = continuity.Receipt("Q", set())
        self.r.read(display("一段", complete=False))
        self.bottom = page()

    def test_completed_tail_then_head_of_same_card(self):
        self.d.page.side_effect = [self.bottom, page(head=True), page(head=True)]
        a, v = self.r.look_back(self.d, self.bottom)
        self.assertEqual(v, "一段说明")
        self.assertEqual(self.d.ui.call_count, 1)
        self.assertEqual(self.d.ui.call_args.args[0], "swipe")
        self.assertTrue(self.r.proof()["lookback"])
        self.assertFalse(self.r.detached)

    def test_reject_foreign_or_altered_or_unstable_head(self):
        for what in ["key", "text", "owner", "host", "question", "unstable", "blocked", "duplicate"]:
            with self.subTest(what):
                r = continuity.Receipt("Q", set())
                r.read(display("一段", complete=False))
                top = page(head=True)
                if what == "key":
                    top[3]["id"] = ALT
                if what == "text":
                    top[6]["text"] = "不同正文"
                if what == "owner":
                    top[2]["owner"] = "bad"
                if what == "host":
                    top[3]["hostWindowId"] = 5
                if what == "question":
                    top[2]["id"] = PROMPT + "-other"
                if what == "blocked":
                    top[0]["id"] = "SideBarView"
                if what == "duplicate":
                    top.insert(5, top[5].copy())
                self.d.page.side_effect = [
                    self.bottom,
                    top,
                    page(head=True) if what != "unstable" else display("篡改", complete=False),
                ]
                with self.assertRaises(RuntimeError):
                    r.look_back(self.d, self.bottom)

    def test_cannot_move_on_stale_or_unrelated_or_ambiguous_screen(self):
        for what in [
            "no proof",
            "old",
            "moving",
            "background",
            "draft",
            "feedback",
            "question",
            "other",
            "layer",
            "previous",
        ]:
            with self.subTest(what):
                self.setUp()
                if what == "no proof":
                    self.r = continuity.Receipt("Q", set())
                if what == "old":
                    self.r.old.add(ID)
                if what == "background":
                    self.d.navigation_window.return_value = False
                if what == "draft":
                    self.bottom[-1]["text"] = "正在编辑"
                if what == "feedback":
                    self.bottom = [n for n in self.bottom if n["id"] != continuity.DONE]
                if what == "question":
                    self.bottom = page(head=True)
                if what == "other":
                    self.bottom[2]["owner"] = "bad"
                if what == "layer":
                    self.bottom[0]["id"] = "SideBarView"
                if what == "previous":
                    self.r.invalidate()
                self.d.page.return_value = (
                    self.bottom if what != "moving" else display("文字变了", question=False)
                )
                with self.assertRaises(RuntimeError):
                    self.r.look_back(self.d, self.bottom)
                self.d.ui.assert_not_called()

    def test_send_recovers_cut_off_response_without_a_second_submission(self):

        from test_observation import Observing, current

        first = display("一段", complete=False)
        d = Observing([first, self.bottom, self.bottom, self.bottom, page(head=True), page(head=True)])
        d.link = True
        d.ui = Mock()
        d.navigation_window = Mock(return_value=True)
        with patch("device.time.sleep"), patch("device.time.monotonic", side_effect=range(120)):
            _, value, _, _ = d.send(current(), "Q", "text")
        self.assertEqual(value, "一段说明")
        self.assertEqual(d.taps, ["send_hot_area"])
        self.assertTrue(d.reply_evidence["lookback"])
        self.assertEqual(d.ui.call_count, 1)

    def test_late_footer_on_same_card_is_verified_even_with_question_offscreen(self):
        from test_observation import Observing, current

        head = page(head=True)
        bottom = page()
        d = Observing([head, head, head, bottom, bottom])
        d.link = True
        d.navigation_window = Mock(return_value=True)
        d.ui = Mock()
        with patch("device.time.monotonic", side_effect=range(0, 400, 3)):
            _, answer, _, _ = d.send(current(), "Q", "text")
        self.assertEqual(answer, "一段说明")
        self.assertEqual(d.taps, ["send_hot_area"])
        self.assertEqual(d.ui.call_count, 1)
        op, x, y, x2, y2, _ = d.ui.call_args.args
        self.assertTrue(op == "swipe" and x == x2 and 175 < y2 < y < 920)
        self.assertEqual(d.reply_evidence["direction"], "end")
        self.assertGreater(d.reply_evidence["scroll_seconds"], 0)
        self.assertEqual(d.reply_evidence["back_steps"], 1)

    def test_only_seek_hidden_footer_when_the_body_has_settled(self):
        head = page(head=True)
        self.assertFalse(self.r.needs_footer(head, 0))
        self.assertFalse(self.r.needs_footer(head, 0.7))
        head[6]["text"] += "。"
        self.assertFalse(self.r.needs_footer(head, 3.2))
        self.assertTrue(self.r.needs_footer(head, 6.3))
        for mismatch in ("above", "input", "overlay", "footer", "different", "lost", "other_question"):
            with self.subTest(mismatch):
                r = continuity.Receipt("Q", set())
                a = page(head=True)
                r.read(a)
                if mismatch == "above":
                    a[5]["b"][3] = 435
                if mismatch == "input":
                    a[-1]["text"] = "new"
                if mismatch == "overlay":
                    a[0]["id"] = "SideBarView"
                if mismatch == "footer":
                    a.insert(-2, page()[-3])
                if mismatch == "different":
                    a[3]["id"] = ALT
                if mismatch == "lost":
                    r.invalidate()
                if mismatch == "other_question":
                    a[2]["text"] = "Unknown"
                self.assertFalse(r.needs_footer(a, 3))
                self.assertFalse(r.needs_footer(a, 10))

    def test_footer_rejects_wrong_window_changed_text_unverified_and_frozen_motion(self):
        for fault in ("host", "unstable", "changed", "foreign", "no_progress", "older_prompt", "duplicate"):
            with self.subTest(fault):
                top = page(head=True)
                bottom = page()
                if fault == "host":
                    bottom[-3]["hostWindowId"] = 90
                if fault == "changed":
                    bottom[5]["text"] += "？"
                if fault == "foreign":
                    bottom[5]["owner"] = "other"
                if fault == "no_progress":
                    bottom = top
                if fault == "older_prompt":
                    bottom.insert(2, display("old")[2])
                    bottom[2]["id"] = "human_text_card.build.text-OTHER"
                if fault == "duplicate":
                    bottom.insert(-2, bottom[-3].copy())
                self.d.page.side_effect = [
                    top,
                    bottom,
                    display("变化", question=False) if fault == "unstable" else bottom,
                ]
                with self.assertRaises(RuntimeError):
                    self.r.look_forward(self.d, top)

    def test_foot_can_be_seen_on_a_second_safe_scroll(self):
        top = page(head=True)
        mid = page()
        mid.pop(-3)
        mid[4]["b"] = [30, 100, 590, 950]
        bottom = page()
        self.d.page.side_effect = [top, mid, mid, bottom, bottom]
        _, ans = self.r.look_forward(self.d, top)
        self.assertEqual(ans, "一段说明")
        self.assertEqual(self.d.ui.call_count, 2)
        self.assertEqual(self.r.proof()["back_steps"], 2)

    def test_lookback_uses_same_question_if_multiple_cards_above_it(self):
        top = page(head=True)
        top[2:2] = display("previous", card=ALT, complete=True)[2:-2]
        top[2]["id"] = "human_text_card.build.text-OLDER"
        top[2]["text"] = "older"
        self.d.page.side_effect = [self.bottom, top, top]
        self.assertEqual(self.r.look_back(self.d, self.bottom)[1], "一段说明")
