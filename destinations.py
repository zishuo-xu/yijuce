"""Read-only inspections of named Xiaoyi destinations.

The task supplies a destination and evidence, never taps. A live, app-owned
title can outlive or replace the initial chat shell. No interaction with the
contents, message history, editor or feature buttons is permitted here.
"""

from __future__ import annotations

import os
import re
import statistics
import time
from dataclasses import dataclass

import agentui
import surface
from device import APP, inside

# Bind only exact author-supplied names in unambiguous read-only commands.
_QUOTE = re.compile(r"「([^「」\n]{1,32})」|“([^“”\n]{1,32})”|『([^『』\n]{1,32})』|【([^【】\n]{1,32})】")
_START = re.compile(
    r"^(?:(?:请|帮我|麻烦|先|在小艺(?:里|中|内|里面)?|打开小艺|小艺里|然后|再)[，,。]?){0,6}"
    r"(?:(?:进入|打开|去到|切换到|到|去|前往)(?:一下)?(?:小艺(?:里|中|内|里面|的))?(?:的)?(?:智能体(?:中的|里|列表中的)?)?|在(?:智能体)?)"
    r"□(?:这个|的)?(?:智能体)?(?:的)?(?:页面|页|中|里|内|里面|后|以后|之后)?"
)
_LOOK = re.compile(
    r"[，,。；;]*(?:请|只|仅|并|先|然后|再|帮我|同时|进去后|进入后|只需|直接|在页面上){0,6}"
    r"(?:核对|确认|查看|验证|检查|看看|查找|观察|核实|看一看|看下)(?:一下)?"
    r"(?:页面|界面|页内|页面上|页上|是否|有无|有没有|可见|能否|看到|显示|包含|同时|出现|有|以下|这些|控件|入口|同屏|可以|看见|[：:]){0,10}"
    r"□(?:(?:[，,、和与及]|以及|还有|并且){0,3}□){0,3}"
    r"(?:是否|均|都|同时|可见|出现|同屏|存在|在同一页|在同一屏|显示|能看到|可用入口|这几个入口|入口|控件|在同一页面){0,8}"
    r"(?:[，,。；;]*(?:(?:最后|然后|并|再|随后|自动|完成后|之后|后|检查后|确认后){0,3}"
    r"(?:回到|返回)(?:小艺)?(?:的)?(?:普通对话|主对话|对话|聊天|对话页|原处|首页|聊天页)?"
    r"|(?:不|不要|别|无需)(?:发消息|发送消息|发送|操作开关|点按|点击|选图|生图|出图|改设置))){0,6}[。！!.]*$"
)
_BAD = re.compile(
    r"原文|比如|假如|如果|示例|不要进入|别进|跳过|模仿|讲解|解释|翻译这|如何|为什么|假设|否则|是否需要|不能进入|不要打开"
)
_FEATURE = re.compile(r"[\u3400-\u9fffa-zA-Z0-9 ·&_-]{1,24}")
_TITLE = re.compile(r"(?:^|[_.-])(?:[a-z]+_)*(?:page_?title|main_?title|titlebar|agent_?title)$", re.I)
_SENSITIVE = re.compile(
    r"历史|聊天记录|地址|密码|个人|账户|手机号|支付|口令|验证码|积分|联系人|昵称|私人|我的|关闭|确认|同意|许可|发消息|上传|发送|点击|打开|读取|调用|通知|删除|取消|订阅|清空|切换|添加"
)


def _labels(task):
    names = []

    def hide(m):
        names.append(next(x for x in m.groups() if x is not None))
        return "□"

    text = re.sub(r"\s+", "", _QUOTE.sub(hide, task))
    return text, names


def goal(task):
    """Only fully specified inspections compile locally. Ambiguity cannot authorize entry."""
    if not isinstance(task, str) or not 1 <= len(task) <= 1200 or "智能体" not in task or "□" in task:
        return None
    text, names = _labels(task)
    if (
        not 2 <= len(names) <= 5
        or len(set(names)) != len(names)
        or "智能体" not in text
        or _BAD.search(text)
        or _SENSITIVE.search(names[0])
        or not surface.allowed_name(names[0])
        or names[0] == "小艺"
        or any(not _FEATURE.fullmatch(x) or x.strip() != x or _SENSITIVE.search(x) for x in names[1:])
    ):
        return None
    top = _START.match(text)
    if not top or "智能体" not in top[0] or not _LOOK.fullmatch(text[top.end() :]):
        return None
    return ["inspect", *names]


HINT = (
    "若用户明确要求进入某个智能体并只读核对其页面，请仅提取原文中的名称，"
    "给出 open、inspect 两步。inspect 第二项为智能体全名，不含类别后缀，"
    "后续各项为用户要核对的控件名称，按原文顺序。禁止把要查的内容发到普通对话或点功能。"
)


def _ground(task, steps):
    """Use a model's span proposal only if removing those spans leaves the same read-only intent."""
    if (
        not isinstance(task, str)
        or "智能体" not in task
        or not isinstance(steps, list)
        or len(steps) != 2
        or steps[0] != ["open", "小艺"]
        or not isinstance(steps[1], list)
        or not 3 <= len(steps[1]) <= 6
        or steps[1][0] != "inspect"
        or "□" in task
    ):
        return None
    pos = 0
    parts = []
    quoted = [m.span() for m in _QUOTE.finditer(task)]
    for name in steps[1][1:]:
        if not isinstance(name, str) or not _FEATURE.fullmatch(name) or task.count(name) != 1:
            return None
        a = task.find(name, pos)
        if a < 0:
            return None
        b = a + len(name)
        if (a - 1, b + 1) in quoted:
            a, b = a - 1, b + 1
        elif any(lft < b and rgt > a for lft, rgt in quoted):
            return None
        parts.extend((task[pos:a], "「" + name + "」"))
        pos = b
    candidate = goal("".join(parts) + task[pos:])
    return candidate if candidate == steps[1] else None


def plan(task, steps=None):
    step = goal(task) or _ground(task, steps)
    if step:
        return dict(
            steps=[["open", "小艺"], step],
            uses_image=False,
            turns=0,
            navigation=True,
            destination=step[1],
            prompt=task,
            mode="inspect",
            expect=step[-1],
        )


_ENTRY = re.compile(
    r"(?:进入|打开|前往|使用|切换到|去到|去|到|通过|用|让|在)"
    r"(?:一下)?(?:小艺(?:的|里|中|内|里面))?(?:名为|叫做)?"
    r"(?P<name>□|[\u3400-\u9fffA-Za-z·&_-]{2,24}?)(?:这个|的)?智能体"
    r"|(?:进入|打开|前往|使用|切换到|去到|去|到|通过|用|让|在)智能体"
    r"(?:中(?:的)?|里(?:的)?|内的)?(?P<after>□|[\u3400-\u9fffA-Za-z·&_-]{2,24})"
)
_DISCOVER = re.compile(
    r"找到|找出|查找|看见|看到|看看|查看|看一下|显示|有没有|是否|可见|核对|确认|验证|检查|搜索|存在|包含|几个"
)
_NON_COMMAND = re.compile(r"(?:如何|举例|请问|不要|不能|不用|无需|并非|别|不必|不|翻译这段[：:]?)$")


def requests_entry(task):
    """Guard the requested scope even if the model suggests an ordinary UI check.

    This is a veto, never permission to enter. A quoted instruction, discovery
    of a menu label and actually using the named destination are distinct.
    """
    if not isinstance(task, str) or "智能体" not in task:
        return False
    text, _ = _labels(task)
    for m in _ENTRY.finditer(text):
        if _NON_COMMAND.search(text[: m.start()]):
            continue
        name = m["name"] or m["after"]
        if (
            name == "小艺"
            or _DISCOVER.search(name)
            or re.search(r"如何|不要|无需|不用|不能|不必|别进", name)
        ):
            continue
        if m["after"] and re.match("列表|入口|菜单|目录|侧栏|分类|中心|名称|页面", name):
            continue
        if name != "□" and text[m.end() :].startswith(("列表", "入口", "菜单", "目录", "侧栏")):
            continue
        return True
    return False


@dataclass(frozen=True)
class Screen:
    kind: str
    host: str
    key: str
    hits: tuple = ()
    title: str = ""


def _enabled(n):
    return n.get("enabled") not in (False, "false") and n.get("visible") not in (False, "false")


def _host(n):
    return str(n.get("hostWindowId") or "")


def _owned(page):
    return [
        n for n in surface.owned(page) if not surface.content(n) and n.get("bundleName") in (None, "", APP)
    ]


def _back(items, host):
    shell = agentui.one([n for n in items if n.get("id") == "backButton" and _host(n) == host])
    return shell and agentui.one(
        [
            n
            for n in items
            if n.get("type") == "Button"
            and _host(n) == host
            and _enabled(n)
            and surface.yes(n.get("clickable"))
            and inside(n["b"], shell["b"])
        ]
    )


def _titles(items, name):
    found = []
    for node in items:
        key = node.get("id") or ""
        if not (key == "agentName" or _TITLE.search(key)) or not _host(node):
            continue
        lines = [
            n
            for n in items
            if n.get("type") == "Text"
            and n.get("text") == name
            and _host(n) == _host(node)
            and inside(n["b"], node["b"])
        ]
        if len(lines) == 1:
            found.append((node, "chat" if key == "agentName" else "page"))
    return agentui.one(found)


def _row(items, name):
    """Positive proof of an avatar and unique label together in the live drawer."""
    sidebar = agentui.one([n for n in items if n.get("id") == "SideBarView"])
    if not sidebar or not _host(sidebar):
        return None

    def member(n):
        return (
            any(k == "SideBarView" for _, k in n.get("_ancestors", ()))
            and inside(n["b"], sidebar["b"])
            and _host(n) == _host(sidebar)
        )

    scoped = [n for n in items if member(n)]
    entry = agentui.agent_entry(scoped, name)
    if not entry or entry not in scoped or not _enabled(entry):
        return None
    rows = []
    for row in scoped:
        if (
            row.get("type") != "ListItem"
            or not _enabled(row)
            or not surface.yes(row.get("clickable"))
            or not inside(entry["b"], row["b"])
        ):
            continue
        children = [n for n in scoped if n is not row and inside(n["b"], row["b"])]
        if (
            sum(n.get("id") == "agentIcon" for n in children) == 1
            and [n for n in children if n.get("type") == "Text" and n.get("text")] == [entry]
            and not any(
                n.get("type") in surface.MUTATING | surface.EDITORS
                or (surface.yes(n.get("clickable")) and n is not entry)
                for n in children
            )
        ):
            rows.append(row)
    return entry if len(rows) == 1 else None


def _facts(items, host, labels):
    hits = []
    for label in labels:
        possible = []
        for n in items:
            if _host(n) != host or not _enabled(n):
                continue
            if label in ("输入框", "空输入框", "文本输入框"):
                if (
                    n.get("type") in surface.EDITORS | {"RichEditor"}
                    and re.search(r"(?:text_input|input|editor)", n.get("id") or "", re.I)
                    and n.get("text") == ""
                    and not n.get("value")
                    and not surface.yes(n.get("focused"))
                ):
                    possible.append((n, "editor"))
            elif n.get("type") in ("Text", "Span", "Button") and n.get("text") == label:
                possible.append((n, "label"))
        held = agentui.one(possible)
        if not held:
            return ()
        n, way = held
        hits.append((label, way, n["type"], tuple(n["b"])))
    return tuple(hits)


def observe(page, name, labels):
    """No screen text beyond requested public labels and no coordinates survive projection in reports."""
    if not isinstance(page, list) or surface.blocked(page):
        return None, None
    items = _owned(page)
    if any(
        n.get("type") in surface.EDITORS | {"RichEditor"}
        and (n.get("text") or n.get("value") or surface.yes(n.get("focused")))
        for n in items
    ):
        return None, None
    bars = [n for n in items if n.get("id") == "SideBarView"]
    if len(bars) > 1:
        return None, None
    if bars:
        bar = bars[0]
        root = agentui.primary_entry(page)
        if not root or root not in items or not _host(bar) or _host(root) != _host(bar):
            return None, None
        row = _row(items, name)
        key = surface.key_for(["sidebar", _host(bar), bool(row), root["b"], row["b"] if row else None])
        return Screen("sidebar", _host(bar), key), dict(primary=root, target=row)
    primary = _titles(items, "小艺")
    target = _titles(items, name)
    if primary and target:
        return None, None
    if not primary and not target:
        return None, None
    header, via = primary or target
    host = _host(header)
    button = _back(items, host)
    if primary:
        entries = [
            n
            for n in items
            if n.get("id") == "id_text_input" and n.get("text") == "" and _host(n) == host and _enabled(n)
        ]
        if len(entries) != 1 or not button:
            return None, None
        return Screen("main", host, surface.key_for(["main", host, header["b"], button["b"]])), dict(
            menu=button
        )
    if not surface.clear_return(items, button):
        button = None
    hits = _facts(items, host, labels)
    fingerprint = surface.key_for([name, via, host, header["b"], hits])
    return Screen("target", host, fingerprint, hits, via), dict(exit=button)


# Each transition has one declarative outcome, one live control and a bounded
# number of observations. Transient surfaces never grant another action.
_EDGES = {
    ("main", "sidebar"): ("menu", "enter", "智能体侧栏"),
    ("sidebar", "target"): ("target", "enter", None),
    ("target", "sidebar"): ("exit", "restore", "返回"),
    ("target", "main"): ("exit", "restore", "返回"),
    ("sidebar", "main"): ("primary", "restore", "小艺"),
}


def next_action(view, controls, visited):
    """Select only an observed control. Derive postconditions from the transition model."""
    if view.kind == "main" and visited:
        return None
    candidates = {}
    for (source, after), (action, op, _) in _EDGES.items():
        if source != view.kind or not controls.get(action) or (source, action) in visited:
            continue
        if op == "enter" and any(origin == "target" for origin, _ in visited):
            continue
        candidates.setdefault((op, action), []).append(after)
    # Prefer the requested destination when it is verifiable. Otherwise the
    # only permitted effect is to undo our last navigation, never try a peer.
    for goal in ("enter", "restore"):
        valid = [(action, tuple(expected)) for (op, action), expected in candidates.items() if op == goal]
        if len(valid) == 1:
            return valid[0]
    raise RuntimeError("当前页没有唯一、可验证的下一步，未执行。")


def evaluate(record, step):
    """Re-evaluate route and stable observations without trusting the recorded verdict."""
    unsure = dict(status="review", reason="缺少连续的标题、目标控件或返回证据。")
    if (
        not isinstance(step, list)
        or not 3 <= len(step) <= 6
        or step[0] != "inspect"
        or not all(isinstance(s, str) and s.strip() for s in step)
        or not isinstance(record, dict)
        or record.get("version") != 2
        or record.get("note")
        or record.get("method") != "destination"
        or record.get("inside") != step[1]
        or record.get("aim") != step[2:]
        or record.get("restored") is not True
        or type(record.get("reads")) is not int
        or not isinstance(record.get("trace"), list)
        or not 1 <= len(record["trace"]) <= len(_EDGES)
        or not len(record["trace"]) + 2 <= record["reads"] <= 15
        or not isinstance(record.get("samples"), list)
        or len(record["samples"]) != 2
    ):
        return unsure
    key = record.get("origin")
    if not isinstance(key, str) or not re.fullmatch("[0-9a-f]{16}", key):
        return unsure
    current = "main"
    used = set()
    expected = None
    arrived = 0
    for index, transition in enumerate(record["trace"], start=1):
        if not isinstance(transition, dict):
            return unsure
        state = transition.get("to")
        if not isinstance(state, str) or (edge := _EDGES.get((current, state))) is None:
            return unsure
        action, op, control = edge
        after = transition.get("after")
        if (
            (current, action) in used
            or op != ("restore" if expected else "enter")
            or transition.get("before") != key
            or not isinstance(after, str)
            or not re.fullmatch("[0-9a-f]{16}", after)
            or after == key
            or transition.get("op") != op
            or transition.get("control") != (control or step[1])
            or transition.get("from") != current
            or transition.get("foreground") is not True
        ):
            return unsure
        used.add((current, action))
        current = state
        key = after
        if state == "target":
            expected = key
            arrived = index
    if not expected or current != "main" or key != record.get("end") or key != record.get("origin"):
        return unsure
    previous = arrived
    last_target_read = record["reads"] - (len(record["trace"]) - arrived)
    previous_ms = None
    first = None
    for sample in record["samples"]:
        if (
            not isinstance(sample, dict)
            or sample.get("owner") != "小艺"
            or sample.get("surface") != expected
            or sample.get("title") != step[1]
            or sample.get("header") not in ("page", "chat")
            or sample.get("foreground") is not True
            or type(sample.get("read")) is not int
            or not previous < sample["read"] <= last_target_read
            or type(sample.get("ms")) is not int
            or not 0 <= sample["ms"] <= 16000
            or (
                previous_ms is not None
                and (sample["read"] != previous + 1 or not 40 <= sample["ms"] - previous_ms <= 3000)
            )
        ):
            return unsure
        previous = sample["read"]
        previous_ms = sample["ms"]
        hits = sample.get("hits")
        if not isinstance(hits, list) or len(hits) != len(step) - 2:
            return unsure
        for hit, label in zip(hits, step[2:], strict=True):
            if not isinstance(hit, dict) or hit.get("label") != label:
                return unsure
            edit = label in ("输入框", "空输入框", "文本输入框")
            roles = surface.EDITORS | {"RichEditor"} if edit else ("Text", "Button", "Span")
            if (
                hit.get("source") != ("editor" if edit else "label")
                or not isinstance(hit.get("role"), str)
                or hit.get("role") not in roles
            ):
                return unsure
        evidence = (sample["header"], hits)
        if first and first != evidence:
            return unsure
        first = evidence
    return dict(
        status="pass",
        reason=f"已进入「{step[1]}」，连续两次核对标题和{'、'.join(step[2:])}，并确认回到小艺普通对话。",
    )


def confirmed_resume(record, result_ms):
    """After evaluate(), check the excursion really came back to its parent."""
    samples = record.get("resumed")
    if (
        not isinstance(samples, list)
        or len(samples) != 2
        or type(record.get("elapsed_ms")) is not int
        or type(result_ms) is not int
        or result_ms < 0
    ):
        return False
    arrived = record["samples"][-1]
    first, second = samples
    restore = sum(item["op"] == "restore" for item in record["trace"])
    for sample in samples:
        if (
            not isinstance(sample, dict)
            or sample.get("header") != "page"
            or sample.get("foreground") is not True
            or any(sample.get(k) != arrived[k] for k in ("title", "surface", "hits", "owner", "header"))
            or type(sample.get("read")) is not int
            or type(sample.get("ms")) is not int
            or not arrived["read"] < sample["read"] <= record["reads"] - restore
            or not arrived["ms"] + result_ms - 1 <= sample["ms"] <= record["elapsed_ms"]
        ):
            return False
    return second["read"] == first["read"] + 1 and 40 <= second["ms"] - first["ms"] <= 3000


@dataclass(frozen=True)
class Opening:
    """Only the public, empty home menu survives an immediate batch boundary."""

    state: Screen
    button: dict
    serial: object
    captured: float


def _eligible(driver):
    book = getattr(driver, "experience", None)
    return (
        getattr(driver, "fast_observe", False) is True
        and driver.link
        and not getattr(driver.link, "suspended", False)
        and os.getenv("XY_DISABLE_TOOLBAR") != "1"
        and (not book or book.snapshot()["enabled"])
    )


def _remember(driver, page, view, controls):
    if (
        not _eligible(driver)
        or view.kind != "main"
        or not callable(getattr(driver, "fresh_page", None))
        or not driver.fresh_page(page)
        or not getattr(driver, "_frame", None)
    ):
        return
    button = controls.get("menu")
    serial = getattr(driver.link, "observation", None)
    if not button or button.get("text") or serial is None or _host(button) != view.host:
        return
    # Avoid retaining the hierarchy, account labels, history or target text.
    public = {
        k: button.get(k) for k in ("type", "clickable", "visible", "enabled", "owner", "hostWindowId")
    }
    public["b"] = list(button["b"])
    driver.link.home_menu = Opening(view, public, serial, driver._frame[1])


def take_home(driver):
    if not _eligible(driver):
        return None
    opening = getattr(driver.link, "home_menu", None)
    driver.link.home_menu = None
    if (
        isinstance(opening, Opening)
        and opening.serial is getattr(driver.link, "observation", None)
        and 0 <= time.monotonic() - opening.captured < 0.090
    ):
        return opening
    return None


def _settle(driver, action):
    """Only schedule a first observation. An elapsed timer never authorizes a tap."""
    if action not in ("target", "primary") or not _eligible(driver):
        return 0
    stats = getattr(driver.link, "stats", None)
    series = stats.get("captureLayout") if isinstance(stats, dict) else None
    if not isinstance(series, list):
        return 0
    recent = [x for x in series[-6:] if type(x) in (float, int) and 0 < x < 5]
    if not recent or statistics.median(recent) < 0.16:
        return 0
    typical = statistics.median(recent)
    # Both selections dismiss a drawer. A premature full observation may
    # spend its entire budget waiting for the departing view to be released.
    return min(0.45, typical * 1.7)


class Visit:
    """A bounded excursion. A caller can pause on a verified destination.

    Only the current page may provide a control. A nested operation must
    return to the verified parent and present it again before we can leave.
    """

    def __init__(self, driver, step, initial=None):
        self.driver, self.step, self.initial = driver, step, initial
        self.name, self.labels = step[1], step[2:]
        self.start = time.monotonic()
        self.deadline = self.start + 16
        self.report = dict(
            version=2,
            method="destination",
            inside=self.name,
            aim=self.labels,
            reads=0,
            decisions=0,
            decision_ms=0,
            samples=[],
            trace=[],
            restored=False,
            resampled=0,
        )
        self.last_page = self.host = self.view = self.controls = None
        self.visited = set()

    def _read(self, departing=None):
        if self.report["reads"] >= 15 or time.monotonic() >= self.deadline:
            raise RuntimeError("等待目标页面超时，未重复点击。")
        self.driver.check()
        reusable = bool(
            not self.report["reads"]
            and isinstance(self.initial, list)
            and callable(getattr(self.driver, "fresh_page", None))
            and self.driver.fresh_page(self.initial)
        )
        if reusable:
            self.report["shared_reads"] = 1
        if (
            not self.report["reads"]
            and isinstance(self.initial, Opening)
            and (
                _eligible(self.driver)
                and getattr(self.driver.link, "observation", None) is self.initial.serial
                and 0 <= time.monotonic() - self.initial.captured < 0.090
            )
        ):
            self.report["shared_reads"] = self.report["home_transfer"] = 1
            view, controls = self.initial.state, {"menu": self.initial.button}
        else:
            self.last_page = self.initial if reusable else self.driver.page()
            view, controls = observe(self.last_page, self.name, self.labels)
        self.report["reads"] += 1
        if not self.driver.navigation_window():
            raise RuntimeError("小艺不再是活动窗口，已停止。")
        if not view:
            if reason := surface.blocked(self.last_page):
                # A committed result may still be visible as its window closes.
                # It is never an actionable page or counted as a parent sample.
                if departing is None or not departing(self.last_page):
                    raise RuntimeError(reason)
        elif self.host is not None and view.host != self.host:
            raise RuntimeError("页面所属窗口已改变，未继续。")
        return view, controls

    def _sample(self, view):
        return dict(
            owner="小艺",
            title=self.name,
            surface=view.key,
            header=view.title,
            foreground=True,
            read=self.report["reads"],
            ms=round((time.monotonic() - self.start) * 1000),
            hits=[dict(label=label, source=source, role=role) for label, source, role, _ in view.hits],
        )

    def _change(self, before, controls, action, targets):
        btn = controls.get(action)
        if not btn or not _enabled(btn):
            raise RuntimeError("未定位到唯一可用的导航控件，未点击。")
        self.driver.check()
        self.driver.tap(btn)
        if delay := _settle(self.driver, action):
            time.sleep(delay)
            self.report["settle_ms"] = self.report.get("settle_ms", 0) + round(delay * 1000)
        candidate = None
        for _ in range(5):
            if candidate and candidate[1] is not None and not delay:
                remaining = 0.045 - (time.monotonic() - self.start - candidate[1]["ms"] / 1000)
                if remaining > 0:
                    time.sleep(min(remaining, 0.045))
            view, choices = self._read()
            if view and view.kind in targets:
                if view.kind == "target":
                    now = self._sample(view)
                    if candidate and candidate[0] == view and now["ms"] - candidate[1]["ms"] < 40:
                        candidate = (view, now)
                        delay = 0
                        self.report["resampled"] += 1
                        continue
                    if not candidate or candidate[0] != view:
                        if candidate:
                            self.report["resampled"] += 1
                        candidate = (view, now)
                        continue
                    if not view.hits and self.report["resampled"] < 2:
                        self.report["resampled"] += 1
                        candidate = (view, now)
                        continue
                    if view.hits:
                        self.report["samples"] = [candidate[1], now]
                elif (
                    view.kind == "sidebar"
                    and action == "menu"
                    and not choices.get("target")
                    and not candidate
                ):
                    candidate = (view, None)
                    continue
                edge, op, label = _EDGES[(before.kind, view.kind)]
                if edge != action:
                    raise RuntimeError("页面变化与导航意图不符。")
                self.report["trace"].append(
                    {
                        "op": op,
                        "before": before.key,
                        "after": view.key,
                        "control": label or self.name,
                        "from": before.kind,
                        "to": view.kind,
                        "via": "当前控件",
                        "foreground": True,
                    }
                )
                return view, choices
            candidate = None
            self.report["resampled"] += 1
            if view and view.kind != before.kind:
                # An overlay can close a frame before the destination mounts.
                # Await the outstanding effect without acting on the exposed base.
                if before.kind == "sidebar" and view.kind in ("main", "target"):
                    self.report["base_frames"] = self.report.get("base_frames", 0) + 1
                    continue
                raise RuntimeError("出现意料之外的页面，未继续操作。")
        raise RuntimeError("未确认页面跳转，未重复点击。")

    def _advance(self):
        choice = next_action(self.view, self.controls, self.visited)
        if not choice:
            return False
        action, targets = choice
        if action == "primary" and not any(origin == "target" for origin, _ in self.visited):
            self.report["note"] = "当前侧栏没有唯一匹配的智能体，未打开其他入口。"
        self.visited.add((self.view.kind, action))
        self.view, self.controls = self._change(self.view, self.controls, action, targets)
        return True

    def enter(self):
        if self.report["reads"]:
            raise RuntimeError("已尝试进入目标，未重复操作。")
        self.view, self.controls = self._read()
        self.initial = None
        if not self.view or self.view.kind != "main":
            raise RuntimeError("请从小艺普通对话的空输入框开始。")
        self.host = self.view.host
        self.report["origin"] = self.view.key
        while self.view.kind != "target" and self._advance():
            pass
        if not self.report["samples"] and "note" not in self.report:
            self.report["note"] = "已进入指定智能体，但没有连续两次读到全部目标控件。"
        return self.last_page

    def relocate(self, resolve):
        """Recover a transiently hidden affordance without reissuing entry.

        The caller has seen two samples of the destination but found no
        unambiguous action. Only a consecutive stable pair may recover it.
        """
        wanted = self.view
        if not wanted or wanted.kind != "target" or not self.report["samples"]:
            raise RuntimeError("缺少已确认的目标页，未重新取控件。")
        last = None
        for _ in range(3):
            self.driver.check()
            time.sleep(0.045)
            current, controls = self._read()
            self.report["resampled"] += 1
            if current != wanted or not controls.get("exit"):
                raise RuntimeError("重新观察时原页面或返回控件已变化，未继续。")
            self.view, self.controls = current, controls
            found = resolve(_owned(self.last_page), current.host)
            if found and last and found["b"] == last["b"] and _host(found) == _host(last):
                self.report["relocated"] = True
                return found
            last = found
        return None

    def _accept_pair(self, recent, wanted):
        """Consume a pair of consecutive, live reads from the child controller.

        No cached proposal, pixels, model data, or serialized report can
        substitute for either foreground-checked hierarchy.
        """
        if len(recent) != 2 or self.report["reads"] > 11:
            return False
        (first, t1), (second, t2) = recent
        if first is second or not 0.041 <= t2 - t1 <= 2.999 or not 0 <= time.monotonic() - t2 < 0.090:
            return False
        for page in (first, second):
            view, controls = observe(page, self.name, self.labels)
            if view != wanted or view.host != self.host or not controls.get("exit"):
                return False
        self.driver.check()
        if not self.driver.navigation_window():
            raise RuntimeError("返回前窗口发生变化，未操作。")
        samples = []
        for stamp in (t1, t2):
            self.report["reads"] += 1
            samples.append(dict(self._sample(wanted), ms=round((stamp - self.start) * 1000)))
        self.report.update(resumed=samples, shared_resume=2)
        self.last_page, self.view, self.controls = second, view, controls
        return True

    def resume(self, departing=None, *, recent=()):
        """After a nested page, only the exact live parent can authorize returning."""
        wanted = self.view
        self.controls = None
        self.deadline = time.monotonic() + 7
        if not wanted or wanted.kind != "target" or not self.report["samples"]:
            raise RuntimeError("没有已确认的目标页面，已停止。")
        if recent and self._accept_pair(recent, wanted):
            return
        prior = None
        for _ in range(5):
            if prior:
                remaining = 0.045 - (time.monotonic() - self.start - prior["ms"] / 1000)
                if remaining > 0:
                    time.sleep(min(remaining, 0.045))
            current, controls = self._read(departing)
            if current and current != wanted:
                raise RuntimeError("返回时没有确认原来的目标页，未继续。")
            sample = self._sample(current) if current else None
            if prior and sample and 40 <= sample["ms"] - prior["ms"] <= 3000:
                self.report["resumed"] = [prior, sample]
                self.view, self.controls = current, controls
                return
            prior = sample
        raise RuntimeError("无法连续确认来源页，未继续返回。")

    def finish(self):
        while self._advance():
            pass
        self.report.update(
            end=self.view.key, restored=self.view.kind == "main" and self.view.key == self.report["origin"]
        )
        self.report["elapsed_ms"] = round((time.monotonic() - self.start) * 1000)
        verdict = evaluate(self.report, self.step)
        if self.report.get("note"):
            verdict = dict(status="review", reason=self.report["note"])
        if verdict["status"] == "pass":
            _remember(self.driver, self.last_page, self.view, self.controls)
        return self.last_page, verdict, self.report


def inspect(driver, step, initial=None):
    """The inspection path has no mechanism for typing or invoking a feature."""
    visit = Visit(driver, step, initial)
    try:
        visit.enter()
        return visit.finish()
    except RuntimeError as exc:
        visit.report["note"] = str(exc)[:220]
        visit.report["elapsed_ms"] = round((time.monotonic() - visit.start) * 1000)
        return visit.last_page, dict(status="review", reason=visit.report["note"]), visit.report
