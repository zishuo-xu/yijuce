"""A streaming card may outlive the visible question. Old cards must stay unrelated."""

import unittest
from unittest.mock import Mock, patch

from test_agent import node
from test_observation import Observing, current

import continuity
import device

ID = "chat_view.build.chat_item_d49c5784-0b93-4be1-82f0-715905bfa3cc"
ALT = "chat_view.build.chat_item_2a86c930-65d6-4e73-b633-a66a782ea280"
PROMPT = "human_text_card.build.text-CURRENT"


def display(content="一段说明", *, question=True, card=ID, complete=True, host=32, top=174, ancestor=None):
    def owned(key="", text="", ty="__Common__", bounds=(50, 190, 570, 410), **kw):
        return dict(node(key, text, ty=ty, hostWindowId=host, **kw), b=list(bounds))

    return [
        owned("window", bundleName=device.APP, bounds=(0, 0, 620, 1240)),
        owned("chat_page.chat_view", bounds=(0, 100, 620, 1110)),
        *([owned(PROMPT, "Q", ty="Text", bounds=(30, 105, 510, 149))] if question else []),
        owned(card, bounds=(30, top, 590, 822)),
        owned("chat_item.build.stream_text_card", bounds=(30, top, 590, 500)),
        owned(
            "stream_text_card.build.text",
            bounds=(30, top, 590, 495),
            _ancestors=(("__Common__", ancestor or card),),
        ),
        owned("", content, ty="Text", bounds=(70, 202, 480, 259)),
        *(
            [owned("chat_view.build.chat_item_extra"), owned("chat_item.build.feedback_card")]
            if complete
            else []
        ),
        owned("chat_page.bottom_bar_overlay", bounds=(0, 920, 620, 1240)),
        owned("id_text_input", ty="TextArea", bounds=(70, 1000, 520, 1140)),
    ]


class Continuity(unittest.TestCase):
    def test_detached_requires_a_prior_link_to_this_turn_and_a_visible_complete_body(self):
        t = continuity.Receipt("Q", set())
        self.assertIsNone(t.read(display(question=False)))
        self.assertIsNone(t.read(display("一段", complete=False)))
        self.assertEqual(t.read(display(question=False)), "一段说明")
        self.assertTrue(t.detached)
        self.assertTrue(t.proof()["linked"])
        self.assertNotIn(ID, str(t.proof()))
        self.assertNotIn("一段说明", str(t.proof()))

    def test_reject_old_replaced_ambiguous_clipped_or_foreign_cards(self):
        for kind in (
            "old",
            "oldPrompt",
            "foreign",
            "clipped",
            "other",
            "newer",
            "changed_host",
            "no_id",
            "different_ancestor",
            "duplicate",
            "truncated",
            "missing_parent",
            "no_feedback",
            "cross_layer",
        ):
            with self.subTest(kind=kind):
                old = {"old": {ID}, "oldPrompt": {PROMPT}}.get(kind, set())
                t = continuity.Receipt("Q", old)
                t.read(display("一段文字" if kind == "truncated" else "一段", complete=False))
                later = display(question=False)
                if kind == "foreign":
                    later[3]["owner"] = "wrong"
                if kind == "clipped":
                    later = display(question=False, top=100)
                if kind == "other":
                    later = display(question=False, card=ALT)
                if kind == "newer":
                    later.insert(6, node("human_text_card.build.text-next", "Z"))
                if kind == "changed_host":
                    later = display(question=False, host=64)
                if kind == "no_id":
                    later[2]["id"] = "chat_view.build.chat_item_"
                if kind == "different_ancestor":
                    later = display(question=False, ancestor=ALT)
                if kind == "duplicate":
                    later.insert(3, later[2].copy())
                if kind == "missing_parent":
                    later.pop(2)
                if kind == "no_feedback":
                    later = display(question=False, complete=False)
                if kind == "cross_layer":
                    later.insert(-2, node("SideBarView"))
                self.assertIsNone(t.read(later))

    def test_foreground_loss_or_conflicting_prompt_breaks_a_detached_chain(self):
        for change in ("gap", "prompt", "stale"):
            t = continuity.Receipt("Q", set())
            t.read(display("一段", complete=False))
            if change == "gap":
                t.invalidate()
            if change == "prompt":
                other = display()
                other[2].update(id="human_text_card.build.text-other", text="Other")
                self.assertIsNone(t.read(other))
            if change == "stale":
                self.assertIsNone(t.read(display(question=False, card=ALT)))
            self.assertIsNone(t.read(display(question=False)))

    def test_stable_detached_answer_is_waited_for_and_sent_only_once(self):
        first = display("一段", complete=False)
        final = display(question=False)
        d = Observing([first, final, final])
        d.link = True
        d.navigation_window = Mock(return_value=True)
        with patch("device.time.sleep"):
            _, s, _, _ = d.send(current(), "Q", "text")
        self.assertEqual(s, "一段说明")
        self.assertEqual(d.reads, 3)
        self.assertEqual(d.taps, ["send_hot_area"])
        self.assertTrue(d.reply_evidence["detached"])
        d.navigation_window.assert_called()

    def test_visible_body_can_be_screen_checked_after_the_question_scrolls_away(self):
        from PIL import Image

        import screenreader

        t = continuity.Receipt("Q", set())
        t.read(display("一段", complete=False))
        page = display(question=False)
        value = t.read(page)
        d = Mock()
        d.thumb_screen.return_value = Image.new("RGB", (620, 1240))
        d.page.return_value = page

        def scan(im):
            return [dict(text="一段说明", confidence=0.95, bounds=[12, 38, 190, 87])]

        proof = screenreader.proof_of_reply(d, page, "Q", set(), value, scan, receipt=t)
        self.assertEqual(proof["status"], "pass")
        d.page.return_value = display(question=False, card=ALT)
        proof = screenreader.proof_of_reply(d, page, "Q", set(), value, scan, receipt=t)
        self.assertEqual(proof["status"], "review")

    def test_short_circuit_only_for_stable_and_observed_unbound_result(self):
        t = continuity.Receipt("Q", set())
        page = display(question=False)
        self.assertFalse(t.stranded(page, 0))
        self.assertFalse(t.stranded(page, 4))
        t.read(display("一段", complete=False))
        self.assertFalse(t.stranded(page, 5))
        different = display("变化中", question=False)
        self.assertFalse(t.stranded(different, 7.8))
        self.assertFalse(t.stranded(different, 9.1))
        self.assertTrue(t.stranded(different, 11))
        self.assertFalse(t.stranded(display(question=False, complete=False), 20))

    def test_new_human_card_after_anchor_cannot_be_used(self):
        t = continuity.Receipt("Q", set())
        t.read(display("一段", complete=False))
        after = display(question=False)
        after.append(node("human_text_card.build.text-r", "another person"))
        self.assertIsNone(t.read(after))

    def test_fixed_id_and_wrong_prompt_cannot_start_detached_evidence(self):
        t = continuity.Receipt("Q", set())
        self.assertIsNone(t.read(display("一段", card="chat_view.build.chat_item_foo", complete=False)))
        self.assertIsNone(t.read(display(question=False, card="chat_view.build.chat_item_foo")))
        t = continuity.Receipt("Q", set())
        wrong = display("一段", complete=False)
        wrong[2]["text"] = "not my question"
        self.assertIsNone(t.read(wrong))
        self.assertIsNone(t.read(display(question=False)))
