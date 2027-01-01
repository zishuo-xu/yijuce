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


class NestedQuestionHosts(unittest.TestCase):
    """A local search composer with the same visual affordance as a chat editor."""

    @staticmethod
    def host(prefix="tab"):
        names = ["chat_host_node.root", "chat_input.wrapper", "chat_input.text_input_box"]
        route = (("NavDestination", ""), ("Navigation", "inner"), ("NavDestination", ""))
        hosts = tuple(("Stack", key) for key in names)
        return [
            box("", "NavDestination", [1, 1, 721, 1082], bundleName=device.APP),
            box("", "NavDestination", [1, 1, 721, 1082], _ancestors=route[:2]),
            box("home_page_card_tabs", "Tabs", [4, 120, 708, 1081]),
            box("", "Text", [28, 130, 133, 158], "非目标内容"),
            *[box(key, "Stack", [27, 850, 695, 1060]) for key in names],
            box(
                prefix + "_global_keyboard_outer",
                "TextInput",
                [50, 900, 600, 958],
                focused="false",
                _ancestors=route + hosts,
            ),
        ]

    def test_identify_nested_function_but_never_export_its_content(self):
        import surface

        for name in ("library", "tool1", "nested_branch"):
            page = self.host(name)
            view = surface.project(page, ["非目标内容"])
            self.assertTrue(view.backable)
            self.assertFalse(view.hits or view.choices or view.labels or view.base or view.overlapping)
            self.assertNotIn("非目标内容", repr(view))

    def test_new_shell_start_and_deriving_next_action_from_each_page(self):
        from unittest.mock import patch

        from test_discovery import Lab, home

        for cover in ("bar", "home"):
            dock = self.host()
            sidebar = dock + drawer()[3:-1]
            section = (("Stack", "SideBarView"),)
            for n in sidebar[len(dock) + 1 :]:
                n["_ancestors"] = section
            primary = agentui.primary_entry(sidebar)
            self.assertIsNotNone(primary)
            primary["id"] = "row"
            lab = Lab(
                {"home": home(), "local": dock, "bar": sidebar}, {("bar", "row"): "home"}, where="home"
            )
            if cover == "bar":
                lab.stack.append("bar")
            lab.stack.append("local")
            with patch("navigator.time.sleep"):
                restored = device.Driver.chat(lab, initial=lab.page())
            self.assertTrue(device.by(restored, "id_text_input"))
            self.assertEqual(lab.actions, ["返回", "row"] if cover == "bar" else ["返回"])
            self.assertNotIn("非目标内容", str(lab.entry_recovery))

    def test_drafts_transitions_and_masquerading_controls_stay_untouched(self):
        from test_discovery import Lab

        import surface

        for fault in (
            "draft",
            "focus",
            "overlay",
            "mutation",
            "foreign",
            "sibling",
            "composite",
            "ambiguous",
        ):
            p = self.host()
            ed = p[-1]
            if fault == "draft":
                ed["text"] = "未完成"
            if fault == "focus":
                ed["focused"] = "true"
            if fault == "overlay":
                p.append(box("", "Dialog", [180, 510, 280, 680]))
            if fault == "mutation":
                p.append(box("send_hot_area", "Button", [180, 510, 280, 680]))
            if fault == "foreign":
                ed["owner"] = "alien"
            if fault == "sibling":
                ed["_ancestors"] = ed["_ancestors"][1:]
            if fault == "composite":
                ed["_ancestors"] += (("Row", "message_item"),)
            if fault == "ambiguous":
                p.append(ed.copy())
            self.assertFalse(surface.embedded_prompt(p))
            d = Lab({"home": p}, {})
            with self.assertRaises(RuntimeError):
                device.Driver.chat(d, initial=d.page())
            self.assertEqual(d.actions, [])

    def test_background_intersecting_sidebar_is_not_its_primary_entry(self):
        q = drawer()
        q[6]["_ancestors"] = (("Row", "elsewhere"),)
        self.assertIsNone(agentui.primary_entry(q))
        q = drawer()
        q.append(box("extra", "Switch", [20, 130, 55, 165]))
        self.assertIsNone(agentui.primary_entry(q))
