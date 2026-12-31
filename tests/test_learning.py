import json
import tempfile
import unittest
from pathlib import Path

from test_agent import node

import device
import learning


class ExperienceTests(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root = Path(t.name)
        self.bank = learning.Bank(self.root)

    def test_prefers_verified_selector_but_forgets_it_on_interface_change(self):
        page = [node("private-random-id", "private text", description="赞", hint="秘密信息")]
        pick = self.bank.observe(page, "赞")
        self.assertEqual(pick, page)
        self.assertEqual(learning.Bank(self.root).preferred(page), "description")
        fresh = [node("somethingelse", "赞")]
        self.assertEqual(self.bank.observe(fresh, "赞"), fresh)
        self.assertEqual(self.bank.preferred(fresh), "text")
        leak = self.bank.path.read_text()
        for forbidden in ["private", "秘密信息", "赞", "somethingelse", "[10, 50", "owner"]:
            self.assertNotIn(forbidden, leak)
        self.assertIsNone(self.bank.preferred(fresh + [node("ChatTitleBar")]))

    def test_ambiguous_foreign_or_injected_selector_never_steers_a_click(self):
        foreign = node("bad", "OK", owner="other.app")
        a = [node("one", "OK"), node("two", hint="OK"), foreign]
        self.assertEqual(len(self.bank.observe(a, "OK")), 2)
        self.assertIsNone(self.bank.preferred(a))
        self.assertEqual(self.bank.observe([foreign], "OK"), [])
        self.assertFalse(self.bank.path.exists())

    def test_wait_budget_adapts_only_after_evidence_and_is_bounded(self):
        self.assertEqual(self.bank.interval("image", 0), 0.48)
        for _ in range(4):
            self.bank.record("image", 25)
        self.assertGreater(self.bank.interval("image", 1), 0.48)
        self.assertLessEqual(self.bank.interval("image", 1), 1.2)
        self.assertLess(self.bank.interval("image", 24), 0.48)
        self.assertEqual(self.bank.interval("text", 1), 0.18)
        self.assertLessEqual(self.bank.interval("image", 149), 1.0)
        self.bank.set_enabled(False)
        self.assertEqual(self.bank.interval("image", 1), 0.48)
        self.bank.clear()
        self.assertFalse(self.bank.snapshot()["enabled"])
        self.assertFalse(self.bank.snapshot()["waits"])
        self.bank.record("image", 5)
        self.assertFalse(self.bank.snapshot()["waits"])

    def test_malformed_cache_does_not_interrupt_a_run(self):
        self.bank.path.write_text("{bad data")
        self.assertEqual(self.bank.interval("text", 1), 0.18)
        self.assertEqual(len(self.bank.observe([node("a", "test")], "test")), 1)

    def test_feedback_records_are_separate_and_exclude_unreviewed(self):
        rid = "20260101-120101-ab12ab12"
        d = self.root / rid
        d.mkdir()
        f = d / "run.json"
        first = json.dumps(dict(status="fail", id=rid, task="never copy me"))
        f.write_text(first)
        self.assertEqual(self.bank.summary()["eligible"], 0)
        self.bank.label(rid, "pass")
        self.assertEqual(self.bank.summary()["false_fail"], 1)
        self.assertEqual(f.read_text(), first)
        self.assertNotIn("never copy me", (d / "reference.json").read_text())
        with self.assertRaises(ValueError):
            self.bank.label("../tmp", "fail")
        self.bank.label(rid, "uncertain")
        self.assertEqual(self.bank.summary()["eligible"], 0)
        with self.assertRaises(ValueError):
            self.bank.label(rid, "fake")

    def test_alias_matches_current_controls(self):
        page = [node("id_text_input"), node("", text="输入框"), node("plus.sub_item.text", text="照片")]
        for c in ["输入框", "照片", "添加附件", "发送按钮"]:
            self.assertEqual(self.bank.observe(page, c), device.controls(page, c))
