import base64
import hashlib
import io
import unittest
import zipfile
from html import escape
from importlib.util import find_spec

import cloud
import intent

GOAL = "去小艺翻译，验证文档翻译，把给定的 Word 译成简体中文，检查日期、数量和金额，最后返回普通对话。"
READ = "进入小艺翻译的文档翻译页面，只读核对是否支持 Word、PDF 和 PPT，返回普通对话。"
SAMPLE = ["Printing notice", "Meet at 11:45.", ["Item", "Units"], ["Ink", "9"], "Code FT-AZ49."]


def pack(blocks=None, extra=None):
    out = io.BytesIO()

    def para(s):
        return "<w:p><w:r><w:t>" + escape(s) + "</w:t></w:r></w:p>"

    parts = []
    for row in blocks or SAMPLE:
        parts.append(
            para(row)
            if isinstance(row, str)
            else "<w:tbl><w:tr>" + "".join("<w:tc>" + para(v) + "</w:tc>" for v in row) + "</w:tr></w:tbl>"
        )
    with zipfile.ZipFile(out, "w") as z:
        z.writestr(
            "[Content_Types].xml",
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>',
        )
        z.writestr(
            "_rels/.rels",
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>',
        )
        z.writestr(
            "word/document.xml",
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
            + "".join(parts)
            + "</w:body></w:document>",
        )
        for k, v in (extra or {}).items():
            z.writestr(k, v)
    return base64.b64encode(out.getvalue()).decode()


class Materials(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(find_spec("materials"), "no scoped attachment loader")
        import materials

        self.m = materials

    def test_approved_data_keeps_row_and_paragraph_ownership(self):
        data = pack()
        asset = self.m.decode(data)
        self.assertEqual(asset.rows, SAMPLE)
        self.assertEqual(asset.sha, hashlib.sha256(base64.b64decode(data)).hexdigest())
        self.assertEqual(asset.raw, base64.b64decode(data))
        self.assertRegex(asset.name, r"^[a-zA-Z0-9_-]{8,35}\.docx$")
        self.assertNotIn("FT-AZ49", asset.name)

    def test_rejects_unscoped_paths_non_documents_active_content_and_large_inputs(self):
        for value in [
            False,
            123,
            {},
            "/tmp/abc.docx",
            None,
            "invalid",
            pack([" " * 15]),
            pack(["a" * 2000]),
            pack(extra={"word/vbaProject.bin": "VBA"}),
            pack(extra={"../output": "x"}),
            pack(
                extra={
                    "word/_rels/document.xml.rels": '<Relationships><Relationship TargetMode="External" Target="https://example.com"/></Relationships>'
                }
            ),
            pack(extra={"word/header1.xml": "<p>outside</p>"}),
            pack(extra={"word/embeddings/m.bin": "x"}),
            pack(extra={"word/media/photo.png": "x"}),
        ]:
            with self.subTest(t=str(value)[:10]), self.assertRaises(ValueError):
                self.m.decode(value)

    def test_fresh_output_is_named_and_bound_to_an_actual_object(self):
        d = self.m.decode(pack())
        self.assertFalse(self.m.verify_remote(lambda *args: "wrong", d))
        self.assertFalse(self.m.verify_remote(lambda *args: d.sha + "  /other", d))
        self.assertTrue(self.m.verify_remote(lambda *args: d.sha + "  " + d.remote, d))

    def test_lifecycle_reuses_only_byte_identical_remote_copy(self):
        d = self.m.decode(pack())

        class Phone:
            def __init__(self):
                self.remote = None
                self.writes = 0

            def check(self):
                pass

            def navigation_window(self):
                return True

            def shell(self, *args):
                if args[0] == "sha256sum":
                    return self.remote + "  " + d.remote
                return "missing" if self.remote is None else "exists"

            def call(self, kind, op, path, remote):
                from pathlib import Path

                self.remote = hashlib.sha256(Path(path).read_bytes()).hexdigest()
                self.writes += 1

        phone = Phone()
        self.m.stage(phone, d)
        self.m.stage(phone, d)
        self.assertEqual(phone.writes, 1)
        phone.remote = "0" * 64
        with self.assertRaises(RuntimeError):
            self.m.stage(phone, d)
        self.assertEqual(phone.writes, 1)


class Scope(unittest.TestCase):
    def test_document_contract_records_one_effect_and_no_chat_message(self):
        for task in [
            GOAL,
            "去「小艺翻译」里验证文档翻译的功能。",
            "在小艺翻译里，用文档翻译把这份样文档翻成中文。",
            "用小艺翻译把这份 Word 译为中文，核对时间和路线。",
            "请去小艺翻译把提供的文档译成简体中文。",
        ]:
            with self.subTest(task=task):
                plan = cloud.plan(task, api={"provider": "disabled"})
                self.assertEqual(plan["turns"], 1)
                self.assertEqual(plan, cloud.validate(plan, task))
                self.assertTrue(intent.effects(plan)["document"])
                self.assertEqual(intent.describe(plan)["messages"], [])
                self.assertEqual(intent.effects(plan)["sends"], 1)
                self.assertFalse(plan["uses_image"])

    def test_read_only_spec_never_acquires_a_file(self):
        p = cloud.plan(READ, api={"provider": "disabled"})
        self.assertEqual(p["turns"], 0)
        self.assertEqual(p["formats"], ["Word", "PDF", "PPT"])
        self.assertFalse(intent.effects(p).get("document"))
        self.assertEqual(p, cloud.validate(p, READ))
        with self.assertRaises(ValueError):
            cloud.validate({**p, "steps": [*p["steps"], ["submit", "document"]]}, READ)

    def test_task_cannot_be_reinterpreted_or_leak_content_into_chat(self):
        for task in [GOAL, "不要去小艺翻译验证文档翻译。", "先去小艺翻译把文档翻译成英语。", READ]:
            with self.assertRaises(ValueError):
                cloud.validate(
                    {
                        "steps": [
                            ["open", "小艺"],
                            ["type", "替我翻译"],
                            ["submit", "text"],
                            ["verify", "semantic", "翻译结果"],
                        ]
                    },
                    task,
                )
        for task in [
            GOAL + "并分享给别人。",
            GOAL + "然后改设置。",
            GOAL.replace("简体中文", "日文"),
            "小艺翻译的文档翻译只看入口，不要提交。",
        ]:
            with self.assertRaises(ValueError):
                cloud.plan(task, api={"provider": "disabled"})
