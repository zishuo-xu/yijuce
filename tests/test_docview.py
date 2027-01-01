import copy
import unittest
from importlib.util import find_spec

from test_destinations import node
from test_material import pack
from test_native_fields import field, landing

import materials

SPEC = "支持 PDF、Word、PPT、Excel、TXT 等格式\n单文件最大支持 150 MB"


def parent():
    page = landing()
    page[5]["text"] = "文档翻译"
    page[6]["text"] = "论文 · 合同 · 报告"
    return page


def form():
    p = field()[:4]
    p[0]["text"] = "文档翻译"
    return p + [
        node("spec_description", "Text", [10, 230, 500, 328], SPEC),
        node("doc_text", "Text", [20, 367, 484, 403], "请选择文档"),
        node("", "Button", [20, 840, 570, 955], clickable="true", _ancestors=[("Row", "doc_bottom_bar")]),
        node(
            "",
            "Text",
            [100, 880, 256, 929],
            "选择文档",
            _ancestors=[("Row", "doc_bottom_bar"), ("Button", "")],
        ),
    ]


def result(name):
    p = form()[:6]
    p[5]["text"] = name
    p.extend(
        [
            node("doc_result_back_btn", "Button", [12, 6, 78, 59], clickable="true"),
            node("WpsComponentId", "XComponent", [0, 92, 600, 1050]),
            node("", "Button", [160, 893, 388, 1003], "下载", clickable="true"),
        ]
    )
    for i, label in enumerate(["原文", "译文", "对照"]):
        x = 140 + i * 123
        p.extend(
            [
                node("", "Button", [x, 2, x + 120, 90], clickable="true", selected=str(i == 1).lower()),
                node("", "Text", [x + 8, 14, x + 108, 67], label),
            ]
        )
    return p


class Surfaces(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(find_spec("docview"), "missing native observation adapter")
        import docview

        self.v = docview
        self.asset = materials.decode(pack())

    def test_card_proof_requires_unambiguous_target_inside_one_real_parent(self):
        card = parent()
        self.assertIs(self.v.tile(card), card[5])
        card[6]["text"] = "拍照翻译"
        self.assertIsNone(self.v.tile(card))
        other = parent()
        other[4]["clickable"] = "false"
        self.assertIsNone(self.v.tile(other))

    def test_picker_button_is_bound_to_title_and_supported_format(self):
        f = form()
        x = self.v.landing(f)
        self.assertIs(x.open_button, f[7])
        self.assertIs(x.back, f[3])
        self.assertEqual(x.spec, SPEC)
        for i, change in [
            (0, dict(text="文本翻译")),
            (2, dict(text="德语")),
            (7, dict(text="开始购买")),
            (4, dict(text="支持PPT")),
            (6, dict(_ancestors=[])),
            (3, dict(hint="同意")),
        ]:
            g = copy.deepcopy(f)
            g[i].update(change)
            candidate = self.v.landing(g)
            self.assertTrue(not candidate or not candidate.open_button, (i, change))

    def test_viewer_crop_follows_top_tabs_and_bottom_toolbar(self):
        p = result(self.asset.name)
        view = self.v.viewer(p, self.asset)
        self.assertEqual(view.box, (0, 67, 600, 893))
        self.assertIs(view.back, p[6])
        self.assertEqual(self.v.viewer(copy.deepcopy(p), self.asset).key, view.key)

    def test_source_can_be_detected_after_submission_but_target_must_be_bound(self):
        p = result(self.asset.name)
        p[1]["text"] = "英语"
        self.assertIsNotNone(self.v.viewer(p, self.asset))
        p[2]["text"] = "德语"
        self.assertIsNone(self.v.viewer(p, self.asset))
        p = result(self.asset.name)
        p[5]["hostWindowId"] = "another"
        self.assertIsNone(self.v.viewer(p, self.asset))
        p = result("other-" + self.asset.name)
        self.assertIsNone(self.v.viewer(p, self.asset))

    def test_underlying_buttons_cannot_supply_result_identity(self):
        for n, edit in [
            (5, dict(text="old.docx")),
            (6, dict(hint="发送")),
            (7, dict(id="wrong")),
            (11, dict(selected="false")),
            (9, dict(selected=True)),
            (12, dict(hostWindowId="other")),
        ]:
            p = result(self.asset.name)
            p[n].update(edit)
            self.assertIsNone(self.v.viewer(p, self.asset), n)
        self.assertIsNone(self.v.landing(result(self.asset.name)))
        self.assertIsNone(self.v.landing(form() + [node("myPhone", "Text", [2, 6, 222, 105], "我的手机")]))

    def test_privacy_and_paid_popups_block_any_navigation(self):
        for extra in [
            node("", "Dialog", [3, 45, 222, 165]),
            node("ScreenLockRootComponent", "Column", [1, 1, 100, 200]),
            node("", "Text", [1, 50, 100, 200], "本次将消耗3积分"),
        ]:
            with self.assertRaises(RuntimeError):
                self.v.guard(form() + [extra])
