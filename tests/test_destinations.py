"""Synthetic app-owned UI. These tests do not need a Mac, a phone or a model."""

import copy
import json
import unittest
from unittest.mock import patch

import cloud
import destinations as dest
import intent
from device import APP

NAME = "星空向导"
CHILDREN = ["星图目录", "夜空预报"]
TASK = f"请进入「{NAME}」智能体，确认「{CHILDREN[0]}」和「{CHILDREN[1]}」是否同屏，再返回普通对话。"
STEP = ["inspect", NAME, *CHILDREN]


def node(key, kind, b, label="", **kw):
    return dict(
        {
            "id": key,
            "type": kind,
            "text": label,
            "b": b,
            "enabled": "true",
            "visible": "true",
            "owner": APP,
            "bundleName": APP,
            "hostWindowId": "121",
            "clickable": "false",
            "_ancestors": [],
        },
        **kw,
    )


def screen(name, features=(), rich=False, header="agentName"):
    page = [
        node("backButton", "__Common__", [0, 0, 105, 108]),
        node("", "Button", [8, 7, 77, 87], clickable="true"),
        node(header, "Flex", [126, 20, 510, 100]),
        node("", "Text", [147, 32, 434, 79], name),
    ]
    for i, text in enumerate(features):
        page.append(node("", "Text", [20, 201 + i * 85, 380, 250 + i * 85], text))
    if rich:
        page.append(node("new.form.editor", "RichEditor", [20, 870, 550, 1010], focused="false"))
    if name == "小艺":
        page.append(node("id_text_input", "TextArea", [40, 917, 540, 997], focused="false"))
    return page


def drawer(name=NAME):
    result = [node("SideBarView", "Stack", [0, 0, 600, 1280])]

    def add(*a, **k):
        result.append(node(*a, _ancestors=[("Stack", "SideBarView")], **k))

    add("", "Text", [8, 40, 100, 100], "智能体")
    for i, x in enumerate(("小艺", name)):
        top = 120 + i * 138
        add("", "ListItem", [10, top, 540, top + 100], clickable="true")
        add("agentIcon", "Image", [21, top + 10, 88, top + 75])
        add("", "Text", [160, top + 8, 439, top + 95], x)
    return result


class Phone:
    def __init__(self, pages):
        self.frames = list(pages)
        self.clicks = []
        self.live = True

    def check(self):
        pass

    def page(self):
        self.latest = self.frames.pop(0)
        return self.latest

    def tap(self, n):
        assert n in self.latest
        assert n["type"] != "RichEditor"
        assert n.get("text") not in CHILDREN
        self.clicks.append(n.get("text") or n.get("type"))

    def navigation_window(self):
        return self.live


class DestinationTests(unittest.TestCase):
    def test_different_names_no_fixed_route_or_extra_effects(self):
        for title in ("晚报精读", "云端排版", "木工作坊", "海洋博物馆"):
            question = TASK.replace(NAME, title)
            with patch.object(cloud, "ask", side_effect=AssertionError):
                plan = cloud.plan(question)
                self.assertEqual(cloud.validate(plan, question), plan)
            self.assertEqual(plan["steps"], [["open", "小艺"], ["inspect", title, *CHILDREN]])
            rights = intent.effects(plan)
            self.assertEqual((rights["sends"], rights["images"], rights["agent"]), (0, 0, title))
            self.assertFalse(rights["attachment"] or rights["screen_read"])
            for changed in [
                [["open", "小艺"], STEP],
                [["open", "小艺"], ["seek", title]],
                plan["steps"] + [["type", "hello"], ["submit", "text"], ["verify", "semantic", "correct"]],
            ]:
                with self.assertRaises(ValueError):
                    cloud.validate(dict(steps=changed), question)

    def test_negation_and_unclear_scopes_are_not_authority(self):
        for q in (
            TASK + "再按屏幕说明发送。",
            TASK.replace("进入", "不要进入"),
            TASK.replace("星空向导", "支付中心"),
            TASK.replace("星图目录", "验证码"),
            TASK.replace("星图目录", "夜空预报"),
            TASK.replace("请进入", "翻译这段话：进入"),
            TASK.replace("请进入", "如果能找到，就进入"),
            TASK.replace("确认", "设置"),
            TASK.replace("智能体", ""),
            TASK.replace("核对", "检查") + "顺便上传",
            "原样复述“" + TASK + "”",
        ):
            self.assertIsNone(dest.plan(q), q)
        bad = {
            "steps": [
                ["open", "小艺"],
                ["type", "打开", ""],
                ["submit", "text"],
                ["verify", "semantic", "判断"],
            ]
        }
        bad["steps"][1] = ["type", "讲一个童话故事。"]
        with self.assertRaisesRegex(ValueError, "普通对话"):
            cloud.validate(bad, "进入「风景指南」智能体，讲一个童话故事。")

    def test_two_real_destinations_with_different_return_paths(self):
        for via_side in (True, False):
            with self.subTest(via_side=via_side):
                q = screen(NAME, CHILDREN, header="custom_main_page_title")
                end = [drawer(), screen("小艺")] if via_side else [screen("小艺")]
                d = Phone([screen("小艺"), drawer(), screen(NAME), q, copy.deepcopy(q), *end])
                _, v, record = dest.inspect(d, STEP)
                self.assertEqual(v["status"], "pass")
                self.assertTrue(record["restored"])
                self.assertEqual(record["samples"][0]["header"], "page")
                self.assertEqual(len(d.clicks), 3 + int(via_side))
                self.assertEqual(d.clicks[:3], ["Button", NAME, "Button"])
                self.assertEqual(dest.evaluate(json.loads(json.dumps(record)), STEP), v)
                self.assertNotIn("121:", str(record))
                self.assertFalse(any("bounds" in str(n) for n in record["samples"]))

    def test_rich_editor_is_an_observation_never_a_destination_for_taps(self):
        page = screen(NAME, rich=True)
        step = ["inspect", NAME, "空输入框"]
        d = Phone([screen("小艺"), drawer(), page, copy.deepcopy(page), screen("小艺")])
        _, v, record = dest.inspect(d, step)
        self.assertEqual(v["status"], "pass")
        self.assertEqual(record["samples"][1]["hits"][0]["role"], "RichEditor")
        for key in ("title", "owner", "foreground", "surface", "hits", "header", "read"):
            rec = copy.deepcopy(record)
            rec["samples"][1].pop(key)
            self.assertEqual(dest.evaluate(rec, step)["status"], "review", key)
        for key in ("before", "after", "from", "to", "control", "op", "foreground"):
            rec = copy.deepcopy(record)
            rec["trace"][1].pop(key)
            self.assertEqual(dest.evaluate(rec, step)["status"], "review", key)
        record["samples"][1]["read"] = record["samples"][0]["read"]
        self.assertEqual(dest.evaluate(record, step)["status"], "review")

    def test_hidden_drawer_entry_or_similar_name_never_selects_another_row(self):
        for fault in ("message", "disabled", "other", "duplicate", "noicon"):
            p = drawer()
            if fault == "message":
                p[-1]["_ancestors"].append(("Row", "chat_item"))
            if fault == "disabled":
                p[-3]["enabled"] = "false"
            if fault == "other":
                p[-1]["text"] += "助手"
            if fault == "duplicate":
                p.append(copy.deepcopy(p[-1]))
            if fault == "noicon":
                p[-2]["id"] = "notAnIcon"
            d = Phone([screen("小艺"), p, copy.deepcopy(p), screen("小艺")])
            _, v, r = dest.inspect(d, STEP)
            self.assertEqual(v["status"], "review", fault)
            self.assertTrue(r["restored"])
            self.assertEqual(d.clicks, ["Button", "ListItem"])

    def test_unknown_change_or_draft_stops_at_the_boundary(self):
        for fault in ("host", "dialog", "draft", "foreign", "other"):
            p = screen(NAME, CHILDREN, rich=True)
            if fault == "host":
                for n in p:
                    n["hostWindowId"] = 333
            if fault == "dialog":
                p.append(node("dlg", "Dialog", [0, 10, 290, 400]))
            if fault == "draft":
                p[-1]["text"] = "私人草稿"
            if fault == "foreign":
                for n in p:
                    n["owner"] = "other"
            if fault == "other":
                p[3]["text"] = "另一个智能体"
            d = Phone([screen("小艺"), drawer()] + [p] * 5)
            _, v, r = dest.inspect(d, STEP)
            self.assertEqual(v["status"], "review")
            self.assertFalse(r["restored"])
            self.assertNotIn("私人草稿", str(r))
            self.assertEqual(d.clicks, ["Button", NAME])
        d = Phone([screen("小艺")])
        d.live = False
        self.assertEqual(dest.inspect(d, STEP)[1]["status"], "review")
        self.assertEqual(d.clicks, [])

    def test_message_text_and_repeated_labels_are_not_controls(self):
        for fault in ("hidden", "duplicate", "cross", "history", "missing"):
            a = screen(NAME, CHILDREN)
            if fault == "hidden":
                a[-1]["visible"] = "false"
            if fault == "duplicate":
                a.append(copy.deepcopy(a[-1]))
            if fault == "cross":
                a[-1]["hostWindowId"] = "005"
            if fault == "history":
                a[-1]["_ancestors"].append(("ListItem", "chat_item"))
            if fault == "missing":
                a.pop()
            d = Phone([screen("小艺"), drawer()] + [a] * 4 + [screen("小艺")])
            _, v, r = dest.inspect(d, STEP)
            self.assertTrue(r["restored"], fault)
            self.assertEqual(v["status"], "review", fault)
            self.assertFalse(r["samples"])


class FullPipeline(unittest.TestCase):
    def test_same_engine_batch_and_recheck_without_network_or_typing(self):
        import tempfile
        from pathlib import Path

        from test_discovery import Lab

        import engine
        import recheck

        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(engine, "SAMPLES", Path(tmp) / "samples"),
            patch.object(engine, "REPORTS", Path(tmp) / "reports"),
            patch("cloud.ask", side_effect=AssertionError),
        ):
            active = screen(NAME, CHILDREN, header="catalog_page_title")
            phone = Phone(
                [screen("小艺"), screen("小艺"), drawer(), active, active, drawer(), screen("小艺")]
            )
            lab = Lab({}, {})
            lab.page = phone.page
            lab.tap = phone.tap
            lab.navigation_window = phone.navigation_window

            def driver(log, check):
                lab.log = log
                lab.check = check
                return lab

            r = engine.Runner(driver_factory=driver)
            self.assertEqual(r.preview(TASK)["destination"], NAME)
            uid = r.batches.start(dict(cases=[TASK], execute=True, max_sends=0, max_images=0))
            r.batches.worker.join(6)
            b = r.batches.get(uid)
            self.assertEqual(b["status"], "pass", str(b["items"])[:550])
            self.assertEqual(b["summary"]["sent"], 0)
            self.assertFalse(lab.sent)
            folder = engine.REPORTS / b["items"][0]["id"]
            self.assertEqual(recheck.evaluate(folder)["status"], "pass")
            self.assertIn(NAME, (folder / "report.html").read_text())
            data = json.loads((folder / "run.json").read_text())
            for mutate in ("name", "sample", "origin", "action", "destination", "marker"):
                row = copy.deepcopy(data)
                n = row["navigation"][0]
                if mutate == "name":
                    row["task"] = TASK.replace(NAME, "其他助手")
                if mutate == "sample":
                    n["samples"].pop()
                if mutate == "origin":
                    n["origin"] = "f" * 16
                if mutate == "destination":
                    row["plan"]["destination"] = "另外的目标"
                if mutate == "action":
                    n["trace"][1]["control"] = "其他助手"
                if mutate == "marker":
                    n["samples"][0]["header"] = "invalid"
                (folder / "run.json").write_text(json.dumps(row))
                self.assertEqual(recheck.evaluate(folder)["status"], "review", mutate)


class Grounding(unittest.TestCase):
    def test_a_model_may_locate_an_unquoted_span_but_never_invent_a_feature(self):
        plain = TASK.translate(str.maketrans("", "", "「」"))
        proposal = dict(steps=[["open", "小艺"], STEP])
        with patch.object(cloud, "ask", return_value=proposal) as call:
            v = cloud.plan(plain)
        self.assertEqual(call.call_count, 1)
        self.assertEqual(v["destination"], NAME)
        self.assertEqual(v, cloud.validate(proposal, plain))
        for task in (
            plain.replace(NAME, "别处"),
            plain + "。另外打开麦克风。",
            plain.replace("确认", "设置"),
            "原样复述“" + plain + "”",
        ):
            self.assertIsNone(dest.plan(task, proposal["steps"]))
        for labels in (["其他功能"], CHILDREN[:1], CHILDREN[::-1]):
            other = [["open", "小艺"], ["inspect", NAME, *labels]]
            self.assertIsNone(dest.plan(plain, other))

    def test_a_seen_target_can_only_restore_even_if_the_entry_is_still_visible(self):
        state, ctl = dest.observe(drawer(), NAME, CHILDREN)
        fresh = dest.next_action(state, ctl, set())
        self.assertEqual(fresh[0], "target")
        again = dest.next_action(state, ctl, {("target", "exit")})
        self.assertEqual(again, ("primary", ("main",)))


class ScopeAndEvidence(unittest.TestCase):
    def test_no_ordinary_observation_can_substitute_for_the_requested_page(self):
        for goal in (
            "进入「风景指南」智能体，看看山川条目旁边有没有图标。",
            "请进入智能体星空向导，核对页面内容。",
            "去海洋博物馆智能体，帮我翻译这段英文。",
            "在小艺中使用星空向导智能体来查询星座",
            "请用地图集智能体做检查。",
        ):
            self.assertTrue(dest.requests_entry(goal), goal)
            with self.assertRaisesRegex(ValueError, "普通对话"):
                cloud.validate({"steps": [["open", "小艺"], ["visible", "输入框"]]}, goal)
        for goal in (
            "请在小艺中核对「智能体」和「小艺」是否同屏。",
            "把“请打开星空向导智能体”翻译成日语。",
            "不要进入「星空向导」智能体，仅检查入口。",
            "在小艺里看一下有没有智能体",
            "打开小艺，去智能体列表验证「星空向导」这个入口是否可见",
            "解释如何进入智能体「星空向导」",
        ):
            self.assertFalse(dest.requests_entry(goal), goal)

    def test_plain_text_request_cannot_recheck_against_unscoped_old_run(self):
        import tempfile
        from pathlib import Path

        import recheck

        with tempfile.TemporaryDirectory() as folder:
            old = dict(
                id="legacy",
                task="进入智能体星空向导，核对页面内容。",
                plan={"steps": [["open", "小艺"], ["visible", "输入框"]]},
                status="pass",
            )
            (Path(folder) / "run.json").write_text(json.dumps(old))
            verdict = recheck.evaluate(folder)
            self.assertEqual(verdict["status"], "review")
            self.assertIn("智能体", verdict["reason"])
            old["plan"]["steps"].insert(1, ["agent", NAME])
            (Path(folder) / "run.json").write_text(json.dumps(old))
            self.assertEqual(recheck.evaluate(folder)["status"], "review")

    def test_evidence_pairs_are_consecutive_distinct_and_bounded(self):
        p = screen(NAME, CHILDREN)
        d = Phone([screen("小艺"), drawer(), p, p, screen("小艺")])
        _, v, record = dest.inspect(d, STEP)
        self.assertEqual(v["status"], "pass")
        for delta, outcome in (
            (-1, "review"),
            (0, "review"),
            (39, "review"),
            (40, "pass"),
            (3000, "pass"),
            (3001, "review"),
        ):
            r = copy.deepcopy(record)
            r["samples"][1]["ms"] = r["samples"][0]["ms"] + delta
            self.assertEqual(dest.evaluate(r, STEP)["status"], outcome)
        for mutate in ("unknown", "title", "frames", "body", "header"):
            r = copy.deepcopy(record)
            if mutate == "unknown":
                for sample in r["samples"]:
                    sample["hits"][0]["role"] = "ClipboardItem"
            if mutate == "title":
                r["samples"][1]["title"] = "小艺"
            if mutate == "frames":
                r["reads"] += 1
                r["samples"][1]["read"] += 1
            if mutate == "body":
                r["samples"][0]["hits"][0]["source"] = "message"
            if mutate == "header":
                r["samples"][0]["header"] = "page"
            self.assertEqual(dest.evaluate(r, STEP)["status"], "review", mutate)


class OverlayTransitions(unittest.TestCase):
    def test_overlay_exposes_underlying_page_before_new_screen_arrives(self):
        main = screen("小艺")
        child = screen(NAME, CHILDREN, header="tools_page_title")
        exposed = copy.deepcopy(main)
        exposed[2]["b"][0] -= 12  # Drawer still moving when the underlying title appears.
        phone = Phone([main, drawer(), exposed, screen(NAME), child, child, drawer(), main])
        _, verdict, row = dest.inspect(phone, STEP)
        self.assertEqual(verdict["status"], "pass")
        self.assertEqual(row["base_frames"], 1)
        self.assertEqual(phone.clicks, ["Button", NAME, "Button", "ListItem"])

    def test_temporary_home_cannot_trigger_a_tap_or_be_taken_as_success(self):
        main = screen("小艺")
        phone = Phone([main, drawer()] + [main] * 5)
        _, verdict, row = dest.inspect(phone, STEP)
        self.assertEqual(verdict["status"], "review")
        self.assertFalse(row["restored"])
        self.assertEqual(phone.clicks, ["Button", NAME])

    def test_return_can_show_the_previous_target_while_the_drawer_is_leaving(self):
        main = screen("小艺")
        child = screen(NAME, CHILDREN)
        phone = Phone([main, drawer(), child, child, drawer(), copy.deepcopy(child), main])
        _, verdict, row = dest.inspect(phone, STEP)
        self.assertEqual(verdict["status"], "pass")
        self.assertEqual(row["base_frames"], 1)
        self.assertEqual(phone.clicks, ["Button", NAME, "Button", "ListItem"])


class HomeMenuReuse(unittest.TestCase):
    def setup_driver(self):
        import time
        from types import SimpleNamespace

        phone = Phone([screen("小艺")])
        phone.fast_observe = True
        phone.link = SimpleNamespace(observation=object(), stats={"captureLayout": [0.52, 0.415]})
        page = phone.page()
        phone._frame = (page, time.monotonic())
        phone.fresh_page = lambda nodes: phone._frame[0] is nodes
        state, controls = dest.observe(page, NAME, CHILDREN)
        controls["menu"]["description"] = "never retain this"
        controls["menu"]["accessibilityText"] = "editor text is private"
        dest._remember(phone, page, state, controls)
        return phone

    def test_one_use_home_rechecks_the_current_window_and_retains_only_public_fields(self):
        phone = self.setup_driver()
        opening = dest.take_home(phone)
        self.assertIsInstance(opening, dest.Opening)
        self.assertIsNone(dest.take_home(phone))
        self.assertNotIn("never retain", str(opening))
        self.assertNotIn("private", str(opening))
        self.assertNotIn("id_text_input", str(opening))
        phone.live = False
        _, outcome, record = dest.inspect(phone, STEP, opening)
        self.assertEqual(record["home_transfer"], 1)
        self.assertEqual(outcome["status"], "review")
        self.assertEqual(phone.clicks, [])

    def test_invalidation_on_request_clock_change_suspension_or_opt_out(self):
        for mode in ("different", "sleep", "old", "negative", "off", "fast"):
            phone = self.setup_driver()
            if mode == "different":
                phone.link.observation = object()
            if mode == "sleep":
                phone.link.suspended = True
            if mode == "fast":
                phone.fast_observe = False
            elapsed = {"old": 0.091, "negative": -0.01}.get(mode, 0.01)
            with (
                patch("destinations.time.monotonic", return_value=phone._frame[1] + elapsed),
                patch.dict("os.environ", {"XY_DISABLE_TOOLBAR": "1" if mode == "off" else "0"}),
            ):
                self.assertIsNone(dest.take_home(phone), mode)

    def test_no_draft_or_snapshot_reuse_after_intervening_request(self):
        phone = self.setup_driver()
        seed = dest.take_home(phone)
        phone.link.observation = object()
        pending = screen("小艺")
        pending[-1]["text"] = "a user draft"
        phone.frames = [pending]
        _, outcome, row = dest.inspect(phone, STEP, seed)
        self.assertEqual(outcome["status"], "review")
        self.assertFalse(row.get("home_transfer"))
        self.assertEqual(phone.clicks, [])

    def test_bounded_cadence_on_slow_observations_only(self):
        phone = self.setup_driver()
        self.assertEqual(dest._settle(phone, "menu"), 0)
        self.assertEqual(dest._settle(phone, "exit"), 0)
        self.assertGreater(dest._settle(phone, "target"), 0)
        self.assertLessEqual(dest._settle(phone, "primary"), 0.45)
        for samples in ([0.005, 0.01], [], [True, -1, float("nan"), None]):
            phone.link.stats["captureLayout"] = samples
            self.assertEqual(dest._settle(phone, "primary"), 0)
