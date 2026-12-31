"""Use the same destination with different starting pages. No coordinates are remembered."""

import unittest
from unittest.mock import Mock

from test_agent_replay import box, title

import agentui
import device


def chat(text=""):
    a = title()
    a[1]["text"] = "小艺"
    return a + [box("id_text_input", "TextInput", [35, 620, 541, 720], text, bundleName=device.APP)]


def studio(text=""):
    return title() + [box(agentui.COMPOSER, "RichEditor", [20, 581, 430, 655], text, bundleName=device.APP)]


def drawer(offset=0):
    return studio() + [
        box("SideBarView", "Stack", [0, 10, 610, 900]),
        box("", "ListItem", [0, 90 + offset, 610, 212 + offset], clickable="true"),
        box("agentIcon", "Image", [10, 100 + offset, 70, 160 + offset]),
        box("", "Text", [85, 109 + offset, 199, 170 + offset], "小艺"),
        box("", "Text", [40, 380, 200, 480], "小艺"),
    ]


def driver(*observations):
    d = device.Driver.__new__(device.Driver)
    d.link = True
    d.check = Mock()
    d.log = Mock()
    d.ui = Mock()
    d.tap = Mock()
    d.focused_app = Mock(return_value="小艺")
    d.active_app = Mock(return_value="小艺")
    pages = iter(observations)

    def until(when, message, seconds):
        p = next(pages)
        if not when(p):
            raise RuntimeError(message)
        return p

    d.until = until
    return d


class CrossPage(unittest.TestCase):
    def test_existing_main_composer_is_zero_action(self):
        d = driver()
        self.assertEqual(d.chat(initial=chat()), chat())
        d.tap.assert_not_called()
        d.ui.assert_not_called()

    def test_side_bar_or_agent_can_lead_to_the_same_goal(self):
        for offset in (0, 140):
            q = drawer(offset)
            for page, nexts, backs in [(studio(), [q, chat()], 1), (q, [chat()], 0)]:
                d = driver(*nexts)
                self.assertEqual(d.chat(initial=page), chat())
                self.assertEqual(d.ui.call_count, backs)
                if backs:
                    d.ui.assert_called_once_with("keyEvent", "Back")
                d.tap.assert_called_once_with(q[4])

    def test_never_navigate_away_from_draft_or_ambiguous_destination(self):
        for page in (
            studio("旧草稿"),
            studio() + [box("summary_cell_image", "Image", [1, 2, 3, 4])],
            drawer() + [drawer(300)[4], drawer(300)[5], drawer(300)[6]],
            drawer()[:-3],
            studio() + [box("SideBarView", "Stack", [2, 2, 78, 90])],
        ):
            d = driver()
            with self.assertRaises(RuntimeError):
                d.chat(initial=page)
            d.tap.assert_not_called()
            d.ui.assert_not_called()

    def test_lost_focus_or_draft_on_arrival_is_not_usable(self):
        d = driver()
        d.active_app.return_value = "其他应用"
        with self.assertRaises(RuntimeError):
            d.chat(initial=drawer())
        d.tap.assert_not_called()
        d = driver(chat("未发送的草稿"))
        with self.assertRaisesRegex(RuntimeError, "草稿"):
            d.chat(initial=drawer())
