"""One controller, several environments. No scripted model output for device actions."""

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image
from test_destinations import drawer, screen
from test_docview import form, parent, result
from test_material import GOAL, READ, pack
from test_native_fields import Simulated
from test_readback import row
from test_selectors import folder, picker

import agency
import cloud
import engine
import materials
import readback
import recheck

OUTPUT = [
    row("印刷通知", 8, 16),
    row("11:45 集合。", 12, 54, 175),
    row("品名", 8, 110),
    row("数量", 220, 110),
    row("墨水", 8, 151),
    row("9", 220, 151),
    row("编号 FT-AZ49。", 16, 235, 240),
]


class Phone(Simulated):
    def __init__(self, fault=None):
        super().__init__(fault)
        self.asset = materials.decode(pack())
        self.sends = 0
        self.grabs = 0
        self.reads = 0
        self.imports = 0
        self.content = None
        self.overrides = set()
        self.screen_reader = True

    def shell(self, *args):
        if args[0] == "sha256sum":
            return self.content + "  " + self.asset.remote
        if args[0].startswith("if [ -e "):
            return "missing" if not self.content else "exists"
        raise AssertionError(args)

    def call(self, *args):
        if args[:2] != ("file", "send") or args[3] != self.asset.remote:
            raise AssertionError("unscoped import")
        self.imports += 1
        self.content = hashlib.sha256(Path(args[2]).read_bytes()).hexdigest()

    def tap(self, n):
        t = n.get("text") or n.get("id") or n["type"]
        if t == "完成":
            self.sends += 1
            if self.fault == "lost-ack":
                raise TimeoutError("lost")
        self.touches.append(t)
        mode = "files" if self.fault == "already-here" else "root"
        edges = {
            ("home", "Button"): "list",
            ("list", "小艺翻译"): "parent",
            ("parent", "文档翻译"): "form",
            ("form", "选择文档"): mode,
            ("root", "下载"): "files",
            ("files", "Checkbox"): "chosen",
            ("chosen", "完成"): "out",
            ("out", "doc_result_back_btn"): "form",
            ("form", "Button"): "parent",
            ("parent", "Button"): "return",
            ("return", "ListItem"): "home",
        }
        self.state = edges[(self.state, t)]
        if self.fault == "file-replaced" and self.state == "chosen":
            self.content = "1" * 64

    def page(self):
        self.reads += 1
        if self.state == "parent" and self.fault == "slow-parent":
            import time

            time.sleep(0.048)
        if self.state == "parent" and self.fault == "lost-ownership" and self.reads > 4:
            self.window = False
        if self.state == "home":
            return screen("小艺")
        if self.state in ("list", "return"):
            return drawer("小艺翻译")
        if self.state == "parent":
            return parent()
        f = form()
        if self.state == "form":
            if self.fault == "wrong-language":
                f[2]["text"] = "德语"
            if self.fault == "popup":
                f[4]["type"] = "Dialog"
            if self.fault == "fee":
                f[4]["text"] = "开通会员"
            if self.fault == "drift" and self.content and "moved" not in self.overrides:
                f[7]["b"][0] += 4
                self.overrides.add("moved")
            return f
        if self.state in ("root", "files", "chosen"):
            sheet = folder() if self.state == "root" else picker(self.asset.name, self.state == "chosen")
            for item in sheet:
                item["hostWindowId"] = "143"
            return f + sheet
        if self.state == "out":
            return result(self.asset.name)
        raise AssertionError(self.state)

    def screen(self):
        self.grabs += 1
        return Image.new("RGB", (600, 1132), "white")


class NativeLoop(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        for name in ("REPORTS", "SAMPLES"):
            ctx = patch.object(engine, name, Path(self.temp.name) / name)
            ctx.start()
            self.addCleanup(ctx.stop)
        self.phone = Phone()

        def adapter(log, check):
            self.phone.log, self.phone.check = log, check
            return self.phone

        self.runner = engine.Runner(driver_factory=adapter)
        self.addCleanup(self.runner.shutdown)
        self.requests = []

        def ask(system, data, *args, **kw):
            self.requests.append((system, data))
            if system == agency.DECIDE:
                return {"pick": 1}
            if system == readback.COMPARE:
                return {"map": [1, 2, 3, 4, 5], "issues": []}
            raise AssertionError("unexpected model tool")

        for ctx in [
            patch.object(cloud, "ask", side_effect=ask),
            patch("screenreader.available", return_value=True),
            patch("screenreader._scan_once", return_value=OUTPUT),
        ]:
            ctx.start()
            self.addCleanup(ctx.stop)

    def task(self, task=GOAL, fault=None):
        self.phone = Phone(fault)
        request = dict(task=task, execute=True)
        if task == GOAL:
            request["document"] = pack()
            self.phone.asset = materials.decode(request["document"])
        key = self.runner.start(request)
        self.runner.worker.join(10)
        self.assertIsNone(self.runner.active)
        self.folder = engine.REPORTS / key
        return json.loads((self.folder / "run.json").read_text())

    def test_model_and_live_tools_bind_one_submission_then_restore(self):
        r = self.task()
        self.assertEqual(r["status"], "pass", r.get("reason"))
        self.assertEqual(self.phone.state, "home")
        self.assertEqual(self.phone.sends, 1)
        self.assertEqual(self.phone.imports, 1)
        self.assertGreaterEqual(self.phone.grabs, 2)
        self.assertTrue(r["recovery"]["ok"])
        self.assertTrue(r["loop"]["completed"])
        self.assertIn("deliver", r["loop"]["issued"])
        self.assertTrue(any(event["source"] == "model" for event in r["loop"]["trace"]))
        self.assertNotIn("无关样本", str(self.requests) + str(r))
        self.assertNotIn("UEsDB", str(r))
        self.assertEqual(r["turns"][0]["kind"], "document")
        self.assertEqual(recheck.evaluate(self.folder, semantic=False)["status"], "review")
        self.assertEqual(recheck.evaluate(self.folder, semantic=True)["status"], "pass")
        r["turns"][0]["answer"] = "伪造译文"
        (self.folder / "run.json").write_text(json.dumps(r))
        self.assertEqual(recheck.evaluate(self.folder, semantic=True)["status"], "review")

    def test_refuses_replay_without_return_or_persisted_evidence(self):
        import nativework

        r = self.task()
        r["navigation"][0].pop("resumed")
        self.assertEqual(nativework.evaluate(r, self.folder)["status"], "review")
        self.assertIn("返回", nativework.evaluate(r, self.folder)["reason"])
        r = self.task()
        (self.folder / "document.png").unlink()
        self.assertEqual(nativework.evaluate(r, self.folder)["status"], "review")

    def test_report_shows_bounded_tools_and_returned_evidence(self):
        import reporting

        r = self.task()
        r["native_evidence"]["original"][0] = "<script>private()</script>"
        rendered = reporting.route_html(r)
        self.assertIn("本机取证", rendered)
        self.assertIn("模型选择", rendered)
        self.assertIn("勾选", rendered)
        self.assertNotIn("<script>private()", rendered)
        self.assertNotIn("无关样本", rendered)

    def test_direct_folder_does_not_replay_a_browse_step(self):
        r = self.task(fault="already-here")
        self.assertEqual(r["status"], "pass", r.get("reason"))
        self.assertNotIn("下载", self.phone.touches)
        self.assertEqual(self.phone.sends, 1)

    def test_formats_have_no_file_grant_and_return_after_collection(self):
        for task, want in [(READ, "pass"), (READ.replace("PPT", "EPUB"), "fail")]:
            r = self.task(task)
            self.assertEqual(r["status"], want, r.get("reason"))
            self.assertEqual(self.phone.sends + self.phone.imports + self.phone.grabs, 0)
            self.assertEqual(self.phone.state, "home")
            self.assertEqual(recheck.evaluate(self.folder)["status"], want)

    def test_single_use_candidates_reduce_layout_reads_without_reusing_touches(self):
        for task in [READ, GOAL]:
            with patch.dict("os.environ", {"XY_DISABLE_FRAME_REUSE": "1"}):
                slow = self.task(task, "slow-parent")
                ref = self.phone.reads
                taps = self.phone.touches
            with patch.dict("os.environ", {"XY_DISABLE_FRAME_REUSE": "0"}):
                fast = self.task(task, "slow-parent")
            self.assertEqual((slow["status"], fast["status"]), ("pass", "pass"))
            self.assertEqual(taps, self.phone.touches)
            self.assertLessEqual(self.phone.reads, ref - 3)
            self.assertEqual(fast["navigation"][0]["shared_resume"], 2)
            self.assertTrue(fast["native_evidence"]["proposals_reused"] >= 1)

    def test_fresh_owner_is_still_required_after_stable_arrival(self):
        r = self.task(READ, "lost-ownership")
        self.assertEqual(r["status"], "error")
        self.assertEqual(self.phone.touches, ["Button", "小艺翻译"])

    def test_missing_or_unrelated_attachment_never_contacts_phone(self):
        for values in [
            dict(task=GOAL),
            dict(task=READ, document=pack()),
            dict(task="问小艺“hi”", document=pack()),
            dict(task=GOAL, document=pack(), clear_context=True),
        ]:
            with self.assertRaises(ValueError):
                self.runner.start(dict(values, execute=True))
            self.assertFalse(self.phone.touches)

    def test_denied_or_moved_input_never_submits_another_file(self):
        for kind in ("fee", "popup", "file-replaced", "wrong-language"):
            with self.subTest(fault=kind):
                r = self.task(fault=kind)
                self.assertIn(r["status"], ("error", "review"))
                self.assertEqual(self.phone.sends, 0)

    def test_acknowledgement_loss_never_repeats_upload(self):
        r = self.task(fault="lost-ack")
        self.assertEqual(self.phone.sends, 1)
        self.assertEqual(r["turns"][0]["submission"], "unknown")
        self.assertEqual(r["outcome"]["kind"], "unconfirmed")
        self.assertFalse(r["recovery"]["ok"])

    def test_batch_budget_rejects_a_document_before_entering_picker(self):
        for budget in (0, 1):
            encoded = pack()
            self.phone.asset = materials.decode(encoded)
            uid = self.runner.batches.start(
                dict(cases=[READ, GOAL], max_images=0, max_sends=budget, document=encoded, execute=True)
            )
            self.runner.batches.worker.join(12)
            result = self.runner.batches.get(uid)
            self.assertEqual(result["status"], "pass" if budget else "error", result.get("reason"))
            self.assertNotIn(encoded, json.dumps(result))
            self.assertEqual(self.phone.sends, budget)
            if not budget:
                self.assertFalse(self.phone.touches)

    def test_attachment_in_saved_case_does_not_supply_permission(self):
        with self.assertRaises(ValueError):
            self.runner.batches.start(dict(cases=[dict(task=GOAL, document=pack())], execute=True))
        with self.assertRaises(ValueError):
            self.runner.batches.start(dict(cases=[GOAL, GOAL], document=pack(), execute=True))
        self.assertEqual(self.phone.imports, 0)
