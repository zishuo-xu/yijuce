"""One assessment may observe a moving reply twice, never resend or pick the nicer answer."""

from copy import deepcopy
from unittest import TestCase
from unittest.mock import Mock

from PIL import Image
from test_agent import answer
from test_agent_replay import box
from test_screen_reader import reader

import screenreader


def body(y=165, uid="one", text="713"):
    page = answer(prompt="题目", uuid=uid, text=text)
    page.insert(0, box("chat_page.chat_view", "List", [0, 0, 620, 800]))
    for row in page:
        row["hostWindowId"] = "window4"
    for row in page:
        if row.get("id") in ("stream_text_card.build.text", "a-" + uid):
            row["b"] = [40, y, 470, y + 76]
            row["_ancestors"] = (("Stack", "chat_view.build.chat_item_" + uid),)
    return page


def run(pages, scans, front=True):
    d = Mock(link=True)
    d.navigation_window.return_value = front
    d.page.side_effect = pages
    d.thumb_screen.side_effect = lambda: Image.new("RGB", (620, 900), "white")
    results = iter(scans)

    def oracle(im):
        result = next(results)
        return result(im) if callable(result) else result

    proof = screenreader.proof_of_reply(d, body(), "题目", set(), "713", oracle)
    d.tap.assert_not_called()
    d.ui.assert_not_called()
    return proof, d


class ReplyMotion(TestCase):
    def test_same_reply_moved_clear_first_crop_and_use_one_new_exposure(self):
        proof, d = run([body(203), body(203)], [reader("old region"), reader("713")])
        self.assertEqual(screenreader.verify_reply(proof, "713")["status"], "pass", proof)
        self.assertEqual(proof["captures"], 2)
        self.assertEqual(proof["observations"], ["moved", "agree"])
        self.assertNotIn("old region", str(proof))
        self.assertEqual(d.thumb_screen.call_count, 2)

    def test_missing_words_can_be_observed_once_more_on_the_same_card(self):
        proof, d = run([body(), body()], [[], reader("713")])
        self.assertEqual(proof["status"], "pass")
        self.assertEqual(proof["observations"], ["unreadable", "agree"])
        self.assertEqual(d.thumb_screen.call_count, 2)

    def test_an_actual_disagreement_is_never_voted_away(self):
        for scan in (reader("731"), reader("71"), reader("703", 0.4)):
            proof, d = run([body(), body()], [scan, reader("713")])
            self.assertEqual(proof["status"], "review")
            self.assertEqual(d.thumb_screen.call_count, 1)
            self.assertNotIn("731", str(proof))

    def test_reply_identity_window_and_content_are_checked_even_if_geometry_matches(self):
        copied = body()
        copied[1]["id"] = "human_text_card.build.text-replaced"
        host = body()
        for row in host:
            row["hostWindowId"] = "new"
        for page in (copied, host, body(uid="two"), body(203, "two"), body(text="内容已变化"), []):
            with self.subTest(n=len(page)):
                proof, d = run([page], [reader("713")])
                self.assertEqual(proof["status"], "review", proof)
                self.assertEqual(d.thumb_screen.call_count, 1)

    def test_repeated_motion_or_lost_focus_is_not_a_pass(self):
        proof, d = run([body(212), body(301)], [reader("713"), reader("713")])
        self.assertEqual(proof["status"], "review")
        self.assertEqual(d.thumb_screen.call_count, 2)
        proof, d = run([], [], front=False)
        self.assertEqual(proof["status"], "review")
        d.thumb_screen.assert_not_called()

    def test_no_same_card_with_a_draft_or_new_overlay(self):
        changed = deepcopy(body(202))
        changed.append(box("ScreenLockRootComponent", "Stack", [0, 0, 600, 900]))
        proof, d = run([changed], [reader("713")])
        self.assertEqual(proof["status"], "review")
        self.assertEqual(d.thumb_screen.call_count, 1)
