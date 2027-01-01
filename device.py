import json
import os
import pathlib
import re
import shlex
import shutil
import subprocess
import tempfile
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

from PIL import Image

import foreground
import localprofile
from link import BusyDevice, Link
from quality import same_thumb

ROOT = pathlib.Path(__file__).resolve().parent


def binary():
    for file in [
        os.getenv("HDC_PATH"),
        ROOT / "tools/hdc",
        shutil.which("hdc"),
        *pathlib.Path("/Applications").glob("DevEco*app/Contents/sdk/default/*/toolchains/hdc"),
    ]:
        if file and os.path.isfile(file) and os.access(file, os.X_OK):
            return str(file)
    raise RuntimeError("未找到 hdc，可通过 HDC_PATH 指定 DevEco SDK 中的 hdc。")


def hdc(*args, timeout=12):
    try:
        r = subprocess.run([binary(), *map(str, args)], capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise RuntimeError("HDC 通信超时，请检查手机授权。") from None
    s = r.stdout.decode(errors="replace").strip()
    if r.returncode or "[Fail]" in s or "[Error]" in s:
        raise RuntimeError("HDC 执行失败，请检查 HDC 连接、手机调试授权和屏幕状态。")
    return s


def target():
    wanted = os.getenv("XY_HDC_TARGET") or (localprofile.load() or {}).get("target")
    if wanted:
        value = localprofile.remote(wanted)
        lines = [line.split() for line in hdc("list", "targets", "-v").splitlines()]
        matches = [row for row in lines if row[:3] == [value, "TCP", "Connected"]]
        if len(matches) != 1:
            raise RuntimeError("指定的远程 HDC 设备未连接，未切换到其他设备。")
        return value
    ids = [
        v.strip()
        for v in hdc("list", "targets").splitlines()
        if v.strip() and not v.startswith("[") and " " not in v.strip()
    ]
    if len(ids) != 1:
        raise RuntimeError("请只连接一台已解锁并允许调试的手机，或明确指定远程 HDC 设备。")
    return ids[0]


class Phone:
    def __init__(self):
        self.id = target()

    def call(self, *args):
        return hdc("-t", self.id, *args)

    def shell(self, *args):
        return self.call("shell", *args)

    def ui(self, *args):
        return self.shell("uitest", "uiInput", *args)

    def click(self, b):
        x, y, r, d = b
        if not 0 <= x < r <= 10000 or not 0 <= y < d <= 10000:
            raise RuntimeError("控件坐标无效。")
        self.ui("click", (x + r) // 2, (y + d) // 2)

    def fetch(self, mode, ext, out):
        remote = "/data/local/tmp/xy_" + uuid.uuid4().hex + ext
        try:
            self.shell("uitest", mode, "-p", remote)
            self.call("file", "recv", remote, str(out))
            if not out.is_file() or not out.stat().st_size:
                raise RuntimeError("手机未提供可用的界面数据。")
        finally:
            try:
                self.shell("rm", "-f", remote)
            except RuntimeError:
                pass

    def tree(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = pathlib.Path(tmp) / "layout.json"
            self.fetch("dumpLayout", ".json", f)
            return json.loads(f.read_bytes())

    def capture(self, path):
        self.fetch("screenCap", ".png", path)


def nodes(tree, owner="", ancestors=()):
    if isinstance(tree, list):
        for c in tree:
            yield from nodes(c, owner, ancestors)
    elif isinstance(tree, dict):
        a = tree.get("attributes") or {}
        owner = a.get("bundleName") or owner
        b = list(map(int, re.findall(r"-?\d+", str(a.get("bounds", "")))))
        if len(b) == 4 and b[0] < b[2] and b[1] < b[3] and str(a.get("visible", "true")).lower() != "false":
            yield {**a, "b": b, "owner": owner, "_ancestors": ancestors}
        # Keep containment locally. Text nested inside a message must never
        # masquerade as a system control even if its own resource ID is empty.
        role = (str(a.get("type", "")), str(a.get("id", "")))
        yield from nodes(tree.get("children", []), owner, (*ancestors, role))


APP = "com.huawei.hmos.vassistant"
FILES = "com.huawei.hmos.files"


def by(a, k):
    return next((n for n in a if n.get("id") == k), None)


def label(a, k):
    return next((n for n in a if n.get("text") == k), None)


def bundle(a, k):
    return any(n.get("bundleName") == k for n in a)


def inside(inner, outer):
    x, y, r, d = inner
    left, top, right, bottom = outer
    return left <= x < r <= right and top <= y < d <= bottom


def selected(a):
    return [
        n
        for n in a
        if n["type"] == "Checkbox"
        and n.get("checked") == "true"
        and n.get("id", "").startswith("Selector_")
    ]


def match_photo(a, name):
    photos = [
        n for n in a if n["type"] == "CachedImage" and n.get("id", "").split("?")[0].endswith("/" + name)
    ]
    if len(photos) != 1:
        raise RuntimeError("当前照片页未找到唯一同名样图，请将对应照片放在最近一屏。")
    checks = [
        n
        for n in a
        if n["type"] == "Checkbox" and inside(n["b"], photos[0]["b"]) and n["id"].startswith("Selector_")
    ]
    if len(checks) != 1:
        raise RuntimeError("无法确定照片勾选框。")
    return photos[0], checks[0]


def result_node(a, prompt, old):
    # Only consider a new response card under this exact submitted turn.
    marks = [
        i
        for i, n in enumerate(a)
        if n["id"].startswith("human_text_card.build.text") and n["text"] == prompt and n["id"] not in old
    ]
    if not marks:
        return None
    tail = a[marks[-1] + 1 :]
    if any(n["id"].startswith("human_text_card.build.text") for n in tail):
        return None
    if not any(
        n["text"] == "已完成" or "实际消耗" in n["text"] or n["id"] == "chat_item.build.feedback_card"
        for n in tail
    ):
        return None
    candidates = [
        n
        for n in tail
        if n["type"] == "Image"
        and n["id"].startswith("ImageKnifePro_")
        and n["id"] not in old
        and min(n["b"][2] - n["b"][0], n["b"][3] - n["b"][1]) >= 180
    ]
    return candidates[0] if len(candidates) == 1 else None


def turn_tail(a, prompt, old):
    anchors = [
        i
        for i, n in enumerate(a)
        if n["id"].startswith("human_text_card.build.text") and n["text"] == prompt and n["id"] not in old
    ]
    if not anchors:
        return []
    tail = a[anchors[-1] + 1 :]
    if any(n["id"].startswith("human_text_card.build.text") for n in tail):
        return []
    return tail


def reply_text(a, prompt, old):
    """Read the current assistant answer only. Exclude header, chips and suggestions."""
    return reply_body(turn_tail(a, prompt, old), old)


def reply_body(tail, old, *, completed=True):
    if not tail or (completed and not any(n["id"] == "chat_item.build.feedback_card" for n in tail)):
        return None
    collecting = False
    parts = []
    bounds = None
    for n in tail:
        key = n["id"]
        if key in (
            "chat_item.build.ChipsTextCard",
            "chat_item.build.feedback_card",
            "chat_page.bottom_bar_overlay",
        ):
            break
        if key.startswith("chat_view.build.chat_item_"):
            collecting = False
        if key == "stream_text_card.build.text":
            collecting = True
            bounds = n["b"]
        if not collecting or n.get("owner") not in ("", None, APP):
            continue
        if (
            n["type"] in ("Text", "Span", "RichText")
            and n["text"].strip()
            and (not bounds or inside(n["b"], bounds))
        ):
            if key in old and key:
                continue
            parts.append(n["text"].strip())
    if not parts:
        return None
    return "\n".join(parts)


def controls(a, target, *, fields=("text", "accessibilityText", "description", "hint")):
    aliases = {"输入框": "id_text_input", "添加附件": "KeyBoard_plus_circle", "发送按钮": "send_hot_area"}

    import surface

    def matches(n):
        if (
            n.get("owner") not in (None, "", APP)
            or surface.content(n)
            or n.get("visible") in ("false", False)
        ):
            return False
        if target in aliases:
            return n["id"] == aliases[target]
        if target == "照片":
            return n["id"] == "plus.sub_item.text" and n["text"] == target
        return any(n.get(field) == target for field in fields) and n["type"] not in (
            "TextArea",
            "TextInput",
        )

    return [n for n in a if matches(n)]


class Driver(Phone):
    share_connection = True

    def __init__(self, log, check):
        super().__init__()
        self.log = log
        self.check = check
        from learning import Bank

        self.experience = Bank(ROOT / "reports")
        import screenreader

        self.screen_reader = screenreader.Reader() if screenreader.available() else None
        self.lookahead = None
        self.screen_reply = False
        self.screen_proof = None
        self.fast_fields = 0
        self.fresh_focus = 0
        self.full_focus = 0
        self.paste_delays = self.focus_repeats = self.echo_repeats = 0
        self.next_field = self.editor_seed = None
        self._frame = None
        self.fast_observe = os.getenv("XY_DISABLE_FAST_OBSERVE") != "1"

    link = None

    def connect(self):
        if not hasattr(self, "id"):
            return
        candidate = Link(self)
        try:
            self.link = candidate.open()
        except BusyDevice:
            raise
        except (OSError, RuntimeError, ValueError, EOFError):
            if not candidate.close():
                self.link = candidate
                raise RuntimeError("快速连接初始化失败，资源释放未确认，已停止。") from None
            self.link = None

    def warmup(self, *, field_only=False):
        # Open the accessibility connection while the planner runs. The result
        # may seed an empty composer, but never a send or a gallery selection.
        self.seed = None
        self.launch_search = False
        if not self.link:
            return
        try:
            keys = "SideBarView|id_text_input|KeyBoard_plus_circle|summary_cell_image|send_hot_area|chat_page.content_view.plus|KeyBoard_arrow_up_circle|summary_cell_loading_progress"
            # After focus, only the editor is needed. Keep every blocking control
            # in the query so an attachment, draft, or overlay forces a full read.
            if field_only:
                keys = keys.replace("|KeyBoard_plus_circle|", "|")
            sel = self.link.call("On.id", "On#seed", ["^(" + keys + ")$", 4])
            sel = self.link.call("On.inWindow", sel, [APP])
            refs = self.link.act("findComponents", sel)
            if refs and len(refs) == (1 if field_only else 2):
                self.seed = (time.monotonic(), refs, field_only)
            elif not refs:
                self.launch_search = True
        except RuntimeError:
            self.seed = None

    def empty_composer(self):
        seed = getattr(self, "seed", None)
        self.seed = None
        if not seed or time.monotonic() - seed[0] > 0.4:
            return None
        page = []
        for ref in seed[1]:
            try:
                n = self.link.component(ref, "getAllProperties")
            except RuntimeError:
                return None
            if (
                not isinstance(n, dict)
                or n.get("id") not in ("id_text_input", "KeyBoard_plus_circle")
                or n.get("enabled") in ("false", False)
                or n.get("visible") in ("false", False)
                or n.get("bundleName") not in (None, "", APP)
                or not isinstance(n.get("bounds"), dict)
                or not all(type(n["bounds"].get(k)) is int for k in ("left", "top", "right", "bottom"))
            ):
                return None
            b = n["bounds"]
            if not (0 <= b["left"] < b["right"] <= 10000 and 0 <= b["top"] < b["bottom"] <= 10000):
                return None
            page.append(
                {**n, "owner": APP, "bundleName": APP, "b": [b["left"], b["top"], b["right"], b["bottom"]]}
            )
        if (
            len({n.get("hostWindowId") for n in page}) != 1
            or any(n.get("hostWindowId") is None for n in page)
            or not by(page, "id_text_input")
            or by(page, "id_text_input").get("text") != ""
            or (not (len(seed) > 2 and seed[2]) and not by(page, "KeyBoard_plus_circle"))
        ):
            return None
        return page

    def close(self):
        if self.link:
            link = self.link
            self.link = None
            return link.close()
        return True

    def ui(self, *args):
        self._frame = None
        self.check()
        if not self.link:
            return super().ui(*args)
        op, *argv = args
        if op == "click":
            return self.link.touch(*argv)
        if op == "inputText":
            return self.link.act("inputText", dict(x=argv[0], y=argv[1]), argv[2])
        if op == "keyEvent" and argv[0] in ("Back", "Home"):
            return self.link.act("press" + argv[0])
        if op == "swipe":
            return self.link.act("swipe", *argv)
        return super().ui(*args)

    def page(self):
        self.check()
        self._frame = None
        if self.link:
            page = list(nodes(self.link.tree()))
            if getattr(self, "fast_observe", False):
                self._frame = (page, time.monotonic())
            return page
        return list(nodes(self.tree()))

    def fresh_page(self, page):
        stamp = getattr(self, "_frame", None)
        return bool(stamp and stamp[0] is page and 0 <= time.monotonic() - stamp[1] < 0.090)

    def prime_route(self, page, hint):
        """Speculate only on public control names in a new, empty, foreground chat."""
        import surface

        if (
            not self.fast_observe
            or not self.link
            or hint is None
            or hint.offered
            or not self.fresh_page(page)
            or surface.blocked(page)
            or (self.experience and not self.experience.snapshot()["enabled"])
        ):
            return False
        self.check()
        if not self.navigation_window():
            return False
        return hint.offer(page)

    def next_composer(self):
        """Obtain a new editor after a reply. Never reuse a pre-judgement frame."""
        if self.link and getattr(self, "fast_observe", False) and not getattr(self, "agent", None):
            import sensing

            if sensing.slow_reads(self.link) or sensing.prefer_layout(self.link, after_focus=False):
                return self.page()
            self.warmup()
            fields = self.empty_composer()
            if fields:
                if not self.navigation_window():
                    raise RuntimeError("追问前未确认前台为小艺，已停止。")
                self.fast_fields += 1
                return fields
        return self.page()

    def composer_probe(self):
        """Never authorize sending with a selector. Check only an empty, focused field."""
        if not self.link or not getattr(self, "fast_observe", False):
            return None
        self.warmup(field_only=True)
        page = self.empty_composer()
        if not page:
            return None
        if not self.navigation_window():
            raise RuntimeError("无法确认小艺拥有当前输入窗口，未继续粘贴。")
        editor = by(page, "id_text_input")
        if not editor or editor.get("focused") != "true" or editor.get("text") != "":
            return None
        self.fast_fields += 1
        return page

    def until(self, condition, msg, seconds=9):
        end = time.monotonic() + seconds
        while True:
            a = self.page()
            if condition(a):
                return a
            if time.monotonic() > end:
                raise RuntimeError(msg)
            if not self.link:
                time.sleep(0.15)

    def tap(self, n):
        self.check()
        if not n or n.get("enabled") == "false":
            raise RuntimeError("所需控件不可用，已停止。")
        self.click(n["b"])

    def screen(self):
        self.check()
        with tempfile.TemporaryDirectory() as tmp:
            f = pathlib.Path(tmp) / "screen.png"
            self.capture(f)
            with Image.open(f) as im:
                return im.convert("RGB")

    def import_sample(self, name, src):
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}\.(?:png|jpg|jpeg)", name):
            raise ValueError("测试图文件名不符合要求。")
        if "find 1 result" in self.shell("mediatool", "query", name, "-u"):
            return
        self.log("正在导入专用样图")
        path = "/storage/media/100/local/files/Docs/Download/" + name
        if "exists" in self.shell("test -e " + path + " && echo exists"):
            raise RuntimeError("下载目录中已有同名文件，未覆盖。请将它保存至图库或更换样图文件名。")
        self.call("file", "send", str(ROOT / "samples" / name), path)
        self.shell("aa", "start", "-a", "EntryAbility", "-b", FILES)
        time.sleep(0.5)
        a = self.page()
        if not bundle(a, FILES):
            raise RuntimeError("文件管理未打开。")
        if not by(a, "top_title") or by(a, "top_title")["text"] != "下载":
            if not label(a, "下载"):
                raise RuntimeError("请在文件管理中打开下载目录并将样图保存至图库。")
            self.tap(label(a, "下载"))
            a = self.until(
                lambda x: by(x, "top_title") and by(x, "top_title")["text"] == "下载", "未打开下载目录。"
            )

        def item(page):
            return next(
                (
                    n
                    for n in page
                    if n.get("id", "").split("?")[0].endswith("/Download/" + name) and n["type"] == "Column"
                ),
                None,
            )

        if not item(a):
            self.tap(label(a, "图片"))
        a = self.until(item, "未找到导入的样图。")
        b = item(a)["b"]
        if same_thumb(src, self.screen().crop(b)) > 28:
            raise RuntimeError("文件预览不一致，已停止导入。")
        self.check()
        self.ui("longClick", (b[0] + b[2]) // 2, (b[1] + b[3]) // 2)
        a = self.until(
            lambda x: by(x, "LONG_PRESS_FILE_MENU10") and label(x, "分享"), "未找到文件分享菜单。"
        )
        self.tap(by(a, "LONG_PRESS_FILE_MENU10"))
        a = self.until(
            lambda x: label(x, "保存至图库") and any("分享 1 项" == n["text"] for n in x),
            "未找到单张保存入口。",
        )
        self.tap(label(a, "保存至图库"))
        time.sleep(0.6)
        if "find 1 result" not in self.shell("mediatool", "query", name, "-u"):
            raise RuntimeError("尚未确认照片入库。")

    def launcher(self):
        # Locate a single live system thumbnail or launcher icon, never a
        # position learned from a previous run. Ambiguity takes the tree path.
        if not self.link or not getattr(self, "launch_search", False):
            return
        self.launch_search = False
        pattern = (
            r"^(Snapshot_" + re.escape(APP) + r"_[0-9]+|AppIcon_Image_" + re.escape(APP) + r"\.launcher.*)$"
        )
        try:
            sel = self.link.call("On.id", "On#seed", [pattern, 4])
            refs = self.link.act("findComponents", sel)
            if not refs or len(refs) != 1:
                return
            prop = self.link.component(refs[0], "getAllProperties")
        except RuntimeError:
            return
        if (
            not isinstance(prop, dict)
            or prop.get("type") != "Image"
            or not re.fullmatch(pattern, prop["id"])
        ):
            return
        b = prop["bounds"]
        if b["left"] <= 0 or b["right"] - b["left"] < 64:
            return
        self.log("从最近任务直接进入小艺" if prop["id"].startswith("Snapshot_") else "从桌面启动小艺")
        self.just_launched = True
        self.click([b["left"], b["top"], b["right"], b["bottom"]])
        import agentui
        import surface

        return self.until(
            lambda a: (
                bundle(a, APP)
                and (
                    by(a, "id_text_input") or agentui.on_agent(a, "小艺修图") or surface.embedded_prompt(a)
                )
            ),
            "未进入小艺输入界面。",
            6,
        )

    def agent_home(self):
        if not self.link:
            raise RuntimeError("智能体富文本输入需要 Hypium RPC 支持。")
        focus = self.focused_app()
        if focus == "桌面":
            return self.chat()
        if focus != "小艺":
            raise RuntimeError("请从小艺或带有小艺图标的桌面开始。")
        return self.page()

    def select_agent(self, page, name):
        import agentui

        page = agentui.select(self, page, name)
        self.agent = name
        return page

    def chat(self, initial=None, quick=True):
        self.log("定位小艺对话")
        if initial is None and quick and self.link:
            import fieldcheck

            fieldcheck.initialize(self)
        a = (
            initial
            if initial is not None
            else ((self.empty_composer() if quick else None) or self.launcher() or self.page())
        )

        import agentui
        import surface

        def in_chat(page):
            return bundle(page, APP) and by(page, "id_text_input")

        def known_page(page):
            return (
                in_chat(page)
                or agentui.on_agent(page, "小艺修图")
                or (self.link and surface.embedded_prompt(page))
            )

        def icon(page):
            return next(
                (
                    i
                    for i in page
                    if i.get("id", "").startswith("AppIcon_Image_com.huawei.hmos.vassistant.launcher")
                    and i["type"] == "Image"
                ),
                None,
            )

        def recent(page):
            return by(page, "SCBScenePanelCanvas") and (
                by(page, "RecentClearAllView_Stack_deleteFull")
                or any(n.get("id", "").startswith("RecentTitleView_Row_") for n in page)
            )

        if (
            self.link
            and bundle(a, APP)
            and not agentui.on_agent(a, "小艺修图")
            and (not in_chat(a) or by(a, "SideBarView") or by(a, "chat_page.content_view.plus"))
        ):
            from navigator import return_to_chat

            a = return_to_chat(self, a)
        backed = False
        homed = False
        for _ in range(3):
            if known_page(a):
                break
            if icon(a):
                self.log("从桌面启动小艺")
                self.tap(icon(a))
                a = self.until(known_page, "未进入小艺文字对话。")
                break
            if recent(a) and not backed:
                cards = [
                    n
                    for n in a
                    if n["type"] == "Image"
                    and re.fullmatch("Snapshot_" + re.escape(APP) + "_[0-9]+", n["id"])
                    and n["b"][0] > 0
                ]
                if len(cards) == 1 and by(a, "RecentTitleView_Row_" + APP):
                    self.log("从最近任务直接进入小艺")
                    self.tap(cards[0])
                    a = self.until(known_page, "未进入小艺输入界面。", 6)
                    break
                self.log("检测到最近任务页，自动返回")
                self.check()
                self.ui("keyEvent", "Back")
                backed = True
            elif not homed:
                self.log("返回桌面查找小艺")
                self.check()
                self.ui("keyEvent", "Home")
                homed = True
            else:
                break
            if not self.link:
                time.sleep(0.45)
            a = self.page()
        if agentui.on_agent(a, "小艺修图"):
            a = agentui.to_primary(self, a)
        elif (
            self.link
            and bundle(a, APP)
            and (by(a, "SideBarView") or by(a, "chat_page.content_view.plus") or surface.embedded_prompt(a))
        ):
            from navigator import return_to_chat

            a = return_to_chat(self, a)
        if not in_chat(a) or by(a, "SideBarView"):
            raise RuntimeError("请解锁手机并打开小艺文字对话，或停在有小艺图标的桌面。")
        if (
            by(a, "id_text_input")["text"]
            or by(a, "summary_cell_image")
            or by(a, "send_hot_area")
            or label(a, "所有照片")
        ):
            raise RuntimeError("检测到未处理的草稿、附件或选图页，已保留现场。请先返回空输入框。")
        return a

    def reset_conversation(self, a, action):
        from conversation import reset

        return reset(self, a, action)

    def find_controls(self, a, target):
        bank = getattr(self, "experience", None)
        return bank.observe(a, target) if bank else controls(a, target)

    def navigate(self, a, op, target=None):
        if not bundle(a, APP):
            raise RuntimeError("当前窗口不属于小艺。")
        if op in ("visible", "absent"):
            # Retry a transient miss once. Absence needs a second observation.
            found = bool(self.find_controls(a, target))
            if not found:
                a = self.page()
                if not bundle(a, APP):
                    raise RuntimeError("界面已切换，不能判断目标。")
                found = bool(self.find_controls(a, target))
            status = "pass" if found == (op == "visible") else "fail"
            return a, dict(
                status=status,
                reason="小艺当前界面" + ("可见" if found else "未找到") + "「" + target + "」。",
            )
        if op == "tap":
            matches = self.find_controls(a, target)
            if not matches:
                a = self.until(
                    lambda x: bundle(x, APP) and self.find_controls(x, target), "未找到指定控件。", 2
                )
                matches = self.find_controls(a, target)
            if len(matches) != 1:
                raise RuntimeError("存在多个同名控件，未点击。")
            node = matches[0]
            if target not in ("添加附件", "输入框") and (
                node.get("clickable") != "true"
                or not node["id"]
                or node["id"].startswith(
                    ("stream", "human_", "chat_view.build", "ImageKnifePro", "send_hot", "KeyBoard_arrow")
                )
            ):
                raise RuntimeError("无法确定为普通可点击控件。")
            self.tap(node)
        elif op == "back":
            if (
                not by(a, "chat_page.content_view.plus")
                and by(a, "id_text_input")
                and by(a, "id_text_input").get("focused") != "true"
            ):
                raise RuntimeError("已到小艺主对话页，未退出应用。")
            panel = bool(by(a, "chat_page.content_view.plus"))
            self.ui("keyEvent", "Back")
            if panel:
                a = self.until(
                    lambda z: (
                        bundle(z, APP)
                        and not by(z, "chat_page.content_view.plus")
                        and by(z, "id_text_input")
                    ),
                    "附件面板没有关闭。",
                    4,
                )
                return a, None
        elif op == "swipe":
            n = by(a, "chat_page.chat_view")
            if not n:
                raise RuntimeError("未找到可滚动的对话区域。")
            x, y, r, b = n["b"]
            mid = (x + r) // 2
            v = y + (b - y) * 3 // 10
            w = y + (b - y) * 7 // 10
            if target == "down":
                v, w = w, v
            self.ui("swipe", mid, w, mid, v, 2800)
        else:
            raise ValueError("没有此界面操作。")
        a = self.page()
        if not bundle(a, APP):
            raise RuntimeError("已离开小艺，停止操作。")
        return a, None

    def attach(self, a, name, src):
        self.log("选择照片并核对文件名")

        def photo(x):
            return next((n for n in x if n["id"] == "plus.sub_item.text" and n["text"] == "照片"), None)

        entry = None
        if not photo(a):
            self.tap(by(a, "KeyBoard_plus_circle"))
            if self.link and not getattr(self, "just_launched", False):
                entry = self.link.select(("id", "plus.sub_item.text"), ("text", "照片"))
            if not entry:
                a = self.until(photo, "未找到照片入口。")
        if entry:
            self.check()
            self.link.component(entry, "click")
        else:
            self.tap(photo(a))
        if self.link:
            time.sleep(0.266)
        a = self.until(
            lambda x: (
                label(x, "所有照片")
                and any(
                    n["type"] == "CachedImage" and n["id"].split("?")[0].endswith("/" + name) for n in x
                )
            ),
            "未在当前照片页找到匹配样图，请检查权限和最近照片。",
            4,
        )
        if selected(a):
            raise RuntimeError("照片页已有选择，已停止。")
        tile, box = match_photo(a, name)
        self.tap(box)
        verified = False
        if self.link:
            # Exactly one match for the control nested under this file. The
            # picker was empty and the composer must also contain one image.
            checked = self.link.select(
                ("type", "Checkbox"), ("id", box["id"]), ("checked", True), many=True
            )
            verified = len(checked or []) == 1
        if verified and len([n for n in a if n["text"] == "完成"]) == 1:
            self.check()
            self.click(label(a, "完成")["b"])
        else:
            a = self.until(lambda x: len(selected(x)) > 0, "未能勾选样图。")
            if len(selected(a)) != 1 or selected(a)[0]["id"] != match_photo(a, name)[1]["id"]:
                raise RuntimeError("勾选状态不匹配。")
            self.tap(label(a, "完成"))
        self.selected_at = time.monotonic()
        if self.link:
            time.sleep(0.275)
        a = self.until(
            lambda x: by(x, "summary_cell_image") and by(x, "id_text_input") and not label(x, "所有照片"),
            "附件没有加载完成。",
            16,
        )
        if not bundle(a, APP) or by(a, "id_text_input")["text"]:
            raise RuntimeError("输入框发生变化。")
        return a

    def acquire_composer(self, initial, with_image, *, clipboard=None):
        """One focus correction is safe only on a freshly verified, empty input."""

        def field(page):
            fields = [n for n in page if n.get("id") == "id_text_input"]
            if (
                not bundle(page, APP)
                or len(fields) != 1
                or fields[0].get("owner") != APP
                or fields[0].get("text") != ""
                or bool(by(page, "summary_cell_image")) != with_image
                or fields[0].get("enabled") in ("false", False)
                or fields[0].get("visible") in ("false", False)
                or (
                    not with_image
                    and any(
                        by(page, k)
                        for k in (
                            "send_hot_area",
                            "ScreenLockRootComponent",
                            "SideBarView",
                            "chat_page.content_view.plus",
                            "summary_cell_loading_progress",
                        )
                    )
                )
            ):
                raise RuntimeError("输入框、草稿或附件状态发生变化，未粘贴。")
            return fields[0]

        import sensing

        staged = getattr(self, "editor_seed", None)
        self.editor_seed = None
        if (
            staged
            and initial is staged[0]
            and (
                not self.link
                or getattr(self.link, "observation", None) is not staged[2]
                or not 0 <= time.monotonic() - staged[1] < 0.090
            )
        ):
            initial = self.page()
            if not self.navigation_window():
                raise RuntimeError("输入前窗口已改变，未继续。")
        first = field(initial)
        touched = first.get("focused") != "true"
        accelerated = self.link and not with_image and getattr(self, "fast_observe", False)

        def same_host(live):
            if first.get("hostWindowId") not in (None, "") and str(first["hostWindowId"]) != str(
                live.get("hostWindowId")
            ):
                raise RuntimeError("聚焦前后输入窗口已变化，未粘贴。")

        if touched:
            import fieldcheck

            track = bool(staged and initial is staged[0])
            probe = fieldcheck.candidate(self, initial, first, track) if accelerated else None
            self.tap(first)
            if probe:
                confirmed = probe.read(self, first, clipboard)
                if confirmed:
                    return confirmed
        if accelerated:
            if not touched and first.get("hostWindowId") not in (None, "") and self.fresh_page(initial):
                # Full layouts only. A stale seed, hand-off or UI action invalidates it.
                before = time.monotonic()
                if not self.navigation_window():
                    raise RuntimeError("输入窗口不再属于小艺，未粘贴。")
                quick = time.monotonic() - before < 0.12
                self._frame = None
                if quick:
                    self.fresh_focus += 1
                    return initial
            if not sensing.prefer_layout(self.link, after_focus=touched):
                check = self.composer_probe()
                if check:
                    same_host(field(check))
                    return check
        start = time.monotonic()
        corrected = False
        while True:
            page = self.page()
            live = field(page)
            if accelerated:
                same_host(live)
            if live.get("focused") == "true":
                if accelerated:
                    if not self.navigation_window():
                        raise RuntimeError("聚焦时小艺失去前台，未粘贴。")
                    self.full_focus += 1
                return page
            self.focus_repeats = getattr(self, "focus_repeats", 0) + 1
            elapsed = time.monotonic() - start
            if elapsed > 3:
                raise RuntimeError("未确认输入框焦点，未发送。")
            if not corrected and elapsed >= 0.75:
                if self.focused_app() != foreground.SOURCE:
                    raise RuntimeError("小艺已不在前台，未重新对焦。")
                self.log("输入框尚未获焦，已重新核对空白输入框，仅重试对焦")
                self.tap(live)
                corrected = True
            time.sleep(0.05)

    def fill(self, a, prompt, src=None):
        if getattr(self, "agent", None):
            import agentui

            if src is not None:
                raise RuntimeError("本轮仅允许文字，不添加附件。")
            if getattr(self, "source_marker", None):
                previous, old, uid = self.source_marker
                prior = agentui.image_card(a, previous, old)
                if not prior or agentui.anchor_id(a, previous, old) != uid:
                    raise RuntimeError("首轮生成图已不在当前会话，未发送追问。")
                self.log("已再次确认上一轮生成图仍在本对话中，不点击图片或重新选图")
            return agentui.fill(self, a, prompt, self.agent)
        if getattr(self, "plain_chain", False):
            import imagechain

            if src is not None:
                raise RuntimeError("对话接续禁止重新选图。")
            imagechain.before_type(self, a)
        self.expected_aspect = src.width / src.height if src is not None else None
        self.log("填写指令并复核输入" + ("与附件" if src else ""))
        if not bundle(a, APP) or not by(a, "id_text_input") or by(a, "id_text_input")["text"]:
            raise RuntimeError("没有找到空白输入框。")
        if bool(by(a, "summary_cell_image")) != bool(src):
            raise RuntimeError("附件状态发生变化，已停止。")
        x, y, r, d = by(a, "id_text_input")["b"]
        self.check()
        self.bound_host = None
        adapt = False
        if self.link and os.getenv("XY_DISABLE_PASTE") != "1":
            # HarmonyOS 7 testhelper. Never read the user's clipboard.
            with ThreadPoolExecutor(max_workers=1) as pool:
                written = pool.submit(self.shell, "testhelper set-pastedata " + shlex.quote(prompt))
                a = self.acquire_composer(a, src is not None, clipboard=written)
                try:
                    pasted = "successfully" in written.result().lower()
                except RuntimeError:
                    pasted = False
            self.check()
            if pasted:
                self.link.act("triggerCombineKeys", 2072, 2038)
                if src is None and getattr(self, "fast_observe", False):
                    import sensing

                    delay = sensing.settle(self.link, "paste")
                    adapt = True
                    self.paste_delays = getattr(self, "paste_delays", 0) + round(delay * 1000)
                    if delay:
                        time.sleep(delay)
                        self.check()
            else:
                x, y, r, d = by(a, "id_text_input")["b"]
                self.ui("inputText", (x + r) // 2, (y + d) // 2, prompt)
        else:
            self.ui("inputText", (x + r) // 2, (y + d) // 2, prompt if self.link else shlex.quote(prompt))

        reads = 0

        def ready(x):
            nonlocal reads
            reads += 1
            field = by(x, "id_text_input")
            return (
                bundle(x, APP)
                and field
                and field["text"] == prompt
                and by(x, "send_hot_area")
                and by(x, "KeyBoard_arrow_up_circle")
                and len([n for n in x if n["id"] == "summary_cell_image"]) == int(src is not None)
                and not by(x, "summary_cell_loading_progress")
            )

        if src is None:
            result = self.until(ready, "文字未通过校验，已停在发送前。")
            if adapt:
                self.echo_repeats = getattr(self, "echo_repeats", 0) + max(0, reads - 1)
                sensing.paste_result(self.link, reads > 1)
            if self.bound_host:
                import fieldcheck

                fieldcheck.check_echo(result, self.bound_host, prompt)
            if self.link and getattr(self, "fast_observe", False) and not self.navigation_window():
                raise RuntimeError("输入后小艺不再是活动窗口，未提交。")
            return result
        if self.link:
            time.sleep(0.10)
        end = time.monotonic() + 14
        waiting = None
        with ThreadPoolExecutor(max_workers=1) as pool:
            # Match each preview to a layout from the same observation. While
            # the upload spinner persists, observe again without retyping.
            while True:
                pending = pool.submit(self.thumb_screen)
                a = self.page()
                im = pending.result()
                if ready(a):
                    break
                if (
                    waiting is None
                    and by(a, "summary_cell_loading_progress")
                    and by(a, "id_text_input")
                    and by(a, "id_text_input")["text"] == prompt
                ):
                    waiting = time.monotonic()
                if time.monotonic() > end:
                    raise RuntimeError("文字或附件未通过校验，已停在发送前。")
                self.check()
        b = by(a, "summary_cell_image")["b"]
        err = same_thumb(src, im.crop(b))
        if err > 26:
            # Retry only the observation, never the keystroke or send.
            with ThreadPoolExecutor(max_workers=1) as pool:
                pending = pool.submit(self.thumb_screen)
                a = self.until(ready, "发送前附件发生变化。")
                err = same_thumb(src, pending.result().crop(by(a, "summary_cell_image")["b"]))
        if err > 26:
            raise RuntimeError("附件预览和样图不符，已停在发送前。")
        self.upload_tail = round(time.monotonic() - waiting, 3) if waiting else 0
        self.log(f"附件已核对，缩略图平均偏差 {err}")
        return a

    def _read_preview(self, remote):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "preview.jpeg"
            self.shell("snapshot_display", "-f", remote)
            self.call("file", "recv", remote, str(path))
            with Image.open(path) as im:
                return im.convert("RGB")

    def _erase_preview(self, remote):
        # This is a separate HDC command. Never use the Hypium socket here.
        try:
            if self.shell(f"rm -f {shlex.quote(remote)} && echo cleaned").strip() == "cleaned":
                self.link.used_preview = False
        except (OSError, RuntimeError):
            # close() includes one last cleanup for this session's file.
            pass

    def thumb_screen(self):
        if not self.link:
            return self.screen()
        self.check()
        remote = self.link.remote + ".jpeg"
        self.link.used_preview = True
        try:
            return self._read_preview(remote)
        except InterruptedError:
            raise
        except (OSError, RuntimeError):
            return self.screen()
        finally:
            self._erase_preview(remote)

    def still(self):
        import singleframe

        port = getattr(self.link, "port", None)
        if (
            not isinstance(port, str)
            or getattr(self.link, "no_still", False) is True
            or os.getenv("XY_DISABLE_FRAME") == "1"
        ):
            return None
        self.check()
        try:
            dims = self.link.act("getDisplaySize")
            if not isinstance(dims, dict) or dims.get("displayId", 0) != 0:
                return None
            started = time.monotonic()
            image = singleframe.read(port, (dims.get("x"), dims.get("y")))
            stats = getattr(self.link, "stats", None)
            if isinstance(stats, dict):
                stats.setdefault("singleFrame", []).append(round(time.monotonic() - started, 4))
            return image
        except (InterruptedError, singleframe.StopError):
            raise
        except (OSError, ValueError, EOFError, RuntimeError):
            # Quarantine this optional transport for the rest of the connection.
            self.link.no_still = True
            return None

    def checked_capture(self, analyze, after):
        """Bracket one exposure with fresh observations, serialising all socket use.

        The precondition belongs to the caller. Only local work and erasing the
        temporary file may overlap the postcondition. Neither can move the phone.
        The executor joins on cancellation and before a second exposure.
        """
        if not self.link or not self.fast_observe:
            return analyze(self.thumb_screen()), after()
        self.check()
        still = self.still()
        if still is not None:
            with still, ThreadPoolExecutor(max_workers=1) as workers:
                self.check()
                task = workers.submit(analyze, still)
                observed = after()
                result = task.result()
                self.check()
                return result, observed
        self.check()
        remote = self.link.remote + ".jpeg"
        self.link.used_preview = True
        with ThreadPoolExecutor(max_workers=2) as workers:
            try:
                try:
                    image = self._read_preview(remote)
                except InterruptedError:
                    raise
                except (OSError, RuntimeError):
                    image = self.screen()
            finally:
                workers.submit(self._erase_preview, remote)
            self.check()
            finding = workers.submit(analyze, image)
            del image
            confirmed = after()
            result = finding.result()
            self.check()
            return result, confirmed

    @staticmethod
    def frame_clipped(page, bounds):
        viewport = by(page, "chat_page.chat_view")
        if not viewport:
            return False
        x, y, r, b = bounds
        left, top, right, bottom = viewport["b"]
        return y <= top + 1 or b >= bottom - 1 or x < left or r > right

    def take_owner(self, page):
        """Consume the just-finished foreground check, once, without another device call."""
        ticket = getattr(self, "_owner", None)
        self._owner = None
        return bool(
            ticket
            and self.link
            and ticket[0] is self._frame
            and ticket[0][0] is page
            and self.fresh_page(page)
            and ticket[1] is getattr(self.link, "observation", None)
            and 0 <= time.monotonic() - ticket[2] < 0.012
        )

    def navigation_window(self):
        """Resolve one live window and recheck both properties on that very reference."""
        self._owner = None
        self.check()
        if not self.link:
            return False
        try:
            w = self.link.act("findWindow", {"bundleName": APP, "focused": True, "actived": True})
            valid = bool(
                isinstance(w, str)
                and w.startswith("UiWindow#")
                and self.link.call("UiWindow.getBundleName", w, []) == APP
                and self.link.call("UiWindow.isFocused", w, []) is True
                and self.link.call("UiWindow.isActived", w, []) is True
            )
            stamp = getattr(self, "_frame", None)
            serial = getattr(self.link, "observation", None)
            if valid and serial is not None and stamp and self.fresh_page(stamp[0]):
                self._owner = (stamp, serial, time.monotonic())
            return valid
        except RuntimeError:
            return False

    def focused_app(self):
        self.check()
        return foreground.focus(self.link)

    def active_app(self):
        self.check()
        return foreground.active(self.link)

    def preflight_state(self):
        current = self.focused_app() if self.link else foreground.UNKNOWN
        if current == foreground.UNKNOWN:
            raise RuntimeError(
                "无法读取焦点窗口，已在操作前停止。前台核验需要支持 UiWindow 的 Hypium RPC 组件。"
            )
        if current not in (foreground.SOURCE, foreground.HOME):
            raise RuntimeError("请从小艺或有小艺图标的桌面开始，已保留当前应用。")

    def return_from_home(self):
        # Only one current launcher icon, not recent app thumbnails or a guessed coordinate.
        if self.focused_app() != foreground.HOME:
            return False
        page = self.page()
        icons = [
            n
            for n in page
            if n.get("type") == "Image"
            and n.get("id", "").startswith("AppIcon_Image_" + APP + ".launcher")
            and n["b"][0] >= 0
        ]
        if len(icons) != 1 or self.focused_app() != foreground.HOME:
            return False
        self.tap(icons[0])
        end = time.monotonic() + 4
        while time.monotonic() < end:
            name = self.focused_app()
            if name == foreground.SOURCE:
                return True
            if name not in (foreground.HOME, foreground.UNKNOWN):
                break
            time.sleep(0.15)
        return False

    def restore_state(self, data):
        return foreground.restore(self, data)

    def send_state(self, a, prompt, target):
        if (
            foreground.command_target(prompt) != target
            or target not in foreground.APPS
            or by(a, "summary_cell_image")
            or len([n for n in a if n.get("id") == "send_hot_area"]) != 1
        ):
            raise RuntimeError("应用切换指令或发送条件发生变化，未发送。")
        self.require_draft(a, prompt)
        self.log("通过小艺发送一次，核对前台应用，不读取目标页面内容")
        before = self.focused_app()
        if before != foreground.SOURCE:
            raise RuntimeError("无法确认小艺拥有焦点，未发送。")
        begin = time.monotonic()
        self.tap(by(a, "send_hot_area"))
        self.last_click = time.monotonic() - begin
        return foreground.observe(self, target, before, begin), time.monotonic() - begin

    @staticmethod
    def require_draft(a, prompt):
        if (
            not bundle(a, APP)
            or not by(a, "id_text_input")
            or by(a, "id_text_input")["text"] != prompt
            or not by(a, "KeyBoard_arrow_up_circle")
            or by(a, "summary_cell_loading_progress")
        ):
            raise RuntimeError("发送前状态不匹配，已停止。")

    def send(self, a, prompt, kind):
        if getattr(self, "agent", None):
            import agentui

            if kind != "image":
                raise RuntimeError("该智能体目前仅支持图片结果。")
            return agentui.send(self, a, prompt, self.agent)
        if getattr(self, "plain_chain", False):
            import imagechain

            if kind != "image":
                raise RuntimeError("对话接续需要验证实际返回图片。")
            return imagechain.send(self, a, prompt)
        self.require_draft(a, prompt)
        old = {i["id"] for i in a if i.get("id")}
        self.log("发送至小艺，等待本轮" + ("图片" if kind == "image" else "回复"))
        begin = time.monotonic()
        self.tap(by(a, "send_hot_area"))
        self.last_click = time.monotonic() - begin
        deadline = begin + (150 if kind == "image" else 85)
        from continuity import Receipt

        receipt = Receipt(prompt, old) if kind == "text" else None
        field_offer = getattr(self, "next_field", None) if kind == "text" else None
        grading_ticket = getattr(self, "grading_ticket", None) if receipt else None
        self.reply_evidence = None
        previous = None
        away_since = None
        incomplete_since = None
        moved = False
        while time.monotonic() < deadline:
            a = self.page()
            if not bundle(a, APP):
                if field_offer:
                    field_offer.invalidate()
                # An IME/drawer animation can obscure the tree briefly.
                # Only re-observe here. No taps, navigation or speculative sends.
                previous = None
                if receipt:
                    receipt.invalidate()
                if grading_ticket:
                    grading_ticket.revoke()
                if away_since is None:
                    away_since = time.monotonic()
                    self.log("暂时未读取到小艺窗口，仅重新观察，不重复发送。")
                elif time.monotonic() - away_since >= 5:
                    raise RuntimeError("持续未读取到小艺窗口，未自动重发。")
                time.sleep(0.24)
                continue
            away_since = None
            if kind == "text":
                text = receipt.read(a)
                if grading_ticket:
                    self.check()
                    grading_ticket.observe(receipt, a, text)
                # The streaming toolbar is transient. Only rank from a complete
                # response in this task. Earlier turns can provide the first clean frame.
                hint = getattr(self, "lookahead", None)
                if hint is not None and text and not receipt.detached:
                    self.check()
                    hint.offer(a)
                    if hint.offered:
                        self.lookahead = None
                self.reply_evidence = receipt.proof()
                if field_offer:
                    if text and not receipt.detached:
                        if text != previous:
                            field_offer.invalidate()
                        field_offer.observe(self, a)
                    else:
                        field_offer.invalidate()
                ticket = getattr(self, "next_toolbar", None)
                if ticket is not None:
                    if text and not receipt.detached and not getattr(self, "screen_reply", False):
                        ticket.observe(self, a)
                    else:
                        ticket.last = None
                if text and text == previous:
                    if receipt.detached:
                        if not self.link or not self.navigation_window():
                            raise RuntimeError("问题已离开视口且无法确认小艺前台，未采信回复。")
                        self.log("已用同一回复卡的连续观测确认本轮正文。")
                    elapsed = time.monotonic() - begin
                    if getattr(self, "screen_reply", False):
                        import screenreader

                        self.screen_proof = screenreader.proof_of_reply(
                            self, a, prompt, old, text, receipt=receipt if receipt.detached else None
                        )
                        if field_offer and self.screen_proof.get("status") == "pass" and self._frame:
                            # OCR already required an independent, same-host post-capture tree.
                            field_offer.observe(self, self._frame[0], guarded=True)
                    return a, text, elapsed, None
                if not text:
                    now = time.monotonic()
                    unbound = receipt.stranded(a, now)
                    allowed = (
                        receipt.link
                        and not receipt.disabled
                        and self.link
                        and not getattr(self, "screen_reply", False)
                    )
                    if allowed and (unbound or receipt.needs_footer(a, now)):
                        recover = receipt.look_back if unbound else receipt.look_forward
                        self.log(
                            "问题已移出屏幕，回看首尾。"
                            if unbound
                            else "正文已稳定，向下核对本轮完成标记。"
                        )
                        try:
                            a, text = recover(self, a)
                        finally:
                            self.reply_evidence = receipt.proof()
                        return a, text, time.monotonic() - begin, None
                    if unbound:
                        raise RuntimeError(
                            "回复已完成但无法与当轮问题可靠关联，未将旧内容判为新答案，未重发。"
                        )
                previous = text
            else:
                n = result_node(a, prompt, old)
                if n:
                    x, y, r, bottom = n["b"]
                    ratio = getattr(self, "expected_aspect", None)
                    mismatch = ratio and abs((r - x) / (bottom - y) / ratio - 1) > 0.07
                    clipped = self.frame_clipped(a, n["b"])
                    if mismatch or clipped:
                        if incomplete_since is None:
                            incomplete_since = time.monotonic()
                            self.log("结果框可能仍在展开，等待完整预览。")
                        if time.monotonic() - incomplete_since < 2.4:
                            time.sleep(0.2)
                            continue
                        if clipped:
                            if moved:
                                raise RuntimeError("结果仍被视口裁切，未把局部图当作完整图片。")
                            # Only scroll within a verified response, never touch the result.
                            viewport = by(a, "chat_page.chat_view")["b"]
                            mid = (viewport[0] + viewport[2]) // 2
                            h = viewport[3] - viewport[1]
                            start = viewport[1] + int(0.64 * h)
                            end = viewport[1] + int(0.44 * h)
                            if y <= viewport[1] + 1:
                                start, end = end, start
                            self.ui("swipe", mid, start, mid, end, 1500)
                            moved = True
                            incomplete_since = None
                            time.sleep(0.5)
                            continue
                    elapsed = time.monotonic() - begin
                    with ThreadPoolExecutor(max_workers=1) as pool:
                        pending = pool.submit(self.screen)
                        b = self.page()
                        snap = pending.result()
                    current = result_node(b, prompt, old)
                    if (
                        not bundle(b, APP)
                        or not current
                        or current["b"] != n["b"]
                        or current["id"] != n["id"]
                        or self.frame_clipped(b, n["b"])
                        or not inside(n["b"], [0, 0, *snap.size])
                    ):
                        continue
                    tail = turn_tail(b, prompt, old)
                    cost = next(
                        (
                            m.group(0)
                            for i in reversed(tail)
                            if (m := re.search(r"实际消耗\s*\d+\s*积分", i["text"]))
                        ),
                        None,
                    )
                    return b, snap.crop(n["b"]), elapsed, cost
            if self.link and kind == "text" and previous:
                continue
            elapsed = time.monotonic() - begin
            bank = getattr(self, "experience", None)
            interval = (
                bank.interval(kind, elapsed)
                if bank
                else (0.18 if kind == "text" else 0.48 if elapsed < 45 else 1)
            )
            if kind == "text" and self.link and getattr(self, "fast_observe", False):
                import sensing

                interval = sensing.cadence(self.link, interval)
            time.sleep(interval)
        raise RuntimeError("未能确认本轮完整" + ("回复" if kind == "text" else "图片") + "，未自动重发。")
