"""Fresh state is the sole source of coordinates. Fixtures contain decoys."""

import unittest
from importlib.util import find_spec

from test_destinations import node
from test_material import pack

import materials


def folder():
    return [
        node("myPhone", "Text", [12, 36, 122, 95], "我的手机"),
        node("", "Row", [20, 285, 520, 369], "下载", clickable="true"),
        node("", "Text", [92, 294, 265, 345], "下载", _ancestors=[("List", ""), ("Row", "")]),
    ]


def picker(name, chosen=False):
    url = "file://docs/storage/Users/currentUser/Download/" + name
    a = "true" if chosen else "false"
    item = "file_item_picker" + url + "FileSourceView"
    parents = [("List", ""), ("ListItem", item)]
    ns = [
        node("top_title", "Text", [121, 2, 250, 64], "下载"),
        node(item, "ListItem", [5, 246, 540, 348], clickable="true"),
        node(url + "Icon", "Row", [16, 250, 70, 332], _ancestors=parents),
        node("", "Text", [83, 275, 417, 329], name, _ancestors=parents),
        node("", "Checkbox", [453, 266, 513, 330], _ancestors=parents, checked=a, clickable="true"),
        node("", "Button", [330, 910, 515, 995], enabled=a, clickable="true"),
        node("", "Text", [396, 932, 472, 969], "完成", enabled=a),
        node("", "Text", [83, 416, 425, 465], "无关样本.docx"),
    ]
    if chosen:
        ns.extend(
            [
                node("", "Text", [10, 902, 202, 993], "已选 1/1"),
                node("", "Checkbox", [5, 700, 65, 766], checked="true", clickable="true"),
            ]
        )
    return ns


class FileSelection(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(find_spec("filepicker"), "no scoped selection primitive")
        import filepicker

        self.p = filepicker
        self.file = materials.decode(pack())

    def test_valid_group_checkbox_does_not_inflate_actual_file_count(self):
        for checked in (False, True):
            ns = picker(self.file.name, checked)
            selected = self.p.bind(ns, self.file)
            self.assertEqual(selected.checked, checked)
            self.assertIs(selected.node, ns[6 if checked else 4])
            self.assertNotIn("无关", str(selected.key))

    def test_folder_identity_requires_literal_label_and_unique_host(self):
        ns = folder()
        self.assertIs(self.p.downloads(ns), ns[1])
        self.assertIsNone(self.p.downloads(ns[1:]))
        ns[2]["text"] = "下载管理"
        self.assertIsNone(self.p.downloads(ns))

    def test_forged_or_partial_selection_never_returns_a_target(self):
        for pos, edit in [
            (0, dict(text="文档")),
            (1, dict(id="file_item_picker/OTHER/".lower())),
            (2, dict(id="file://docs/OtherIcon")),
            (3, dict(text=self.file.name + ".bak")),
            (4, dict(hostWindowId="901")),
            (4, dict(enabled="false")),
            (5, dict(enabled="false")),
            (6, dict(text="确定")),
            (8, dict(text="已选 2/2")),
        ]:
            ns = picker(self.file.name, True)
            ns[pos].update(edit)
            with self.subTest(pos=pos):
                self.assertIsNone(self.p.bind(ns, self.file))

    def test_duplicates_overlays_and_preselected_other_rows(self):
        for extra in [3, 4, 6, 8, "decor", "action", "floating"]:
            ns = picker(self.file.name, True)
            if extra == "decor":
                ns.append(node("", "Text", [355, 912, 460, 935], "分享"))
            elif extra == "action":
                ns.append(node("", "Switch", [166, 301, 240, 332]))
            elif extra == "floating":
                ns.append(node("", "Button", [407, 921, 580, 1005], clickable="true"))
            else:
                ns.append(dict(ns[extra]))
            with self.subTest(extra=extra):
                self.assertIsNone(self.p.bind(ns, self.file))

    def test_overlapping_action_in_the_same_window_is_not_a_separate_sheet(self):
        ns = picker(self.file.name, True)
        ns.append(node("", "Button", [20, 840, 570, 955], clickable="true"))
        self.assertIsNone(self.p.bind(ns, self.file))

    def test_same_name_wrong_directory_or_checked_neighbour_is_not_consent(self):
        ns = picker(self.file.name)
        ns[1]["id"] = ns[1]["id"].replace("/Download/", "/Documents/")
        self.assertIsNone(self.p.bind(ns, self.file))
        ns = picker(self.file.name)
        ns.append(
            node("", "Checkbox", [66, 650, 126, 730], checked="true", _ancestors=[("ListItem", "wrong")])
        )
        self.assertIsNone(self.p.bind(ns, self.file))
