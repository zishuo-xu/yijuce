"""Single-use exchange adapter for a native field with automatic results.

Only built-in layout descriptors can supply the identifiers and selectors.
The exercise begins and ends at the same verified parent. A field may act
on paste, so the adapter has no retry action and no submit button fallback.
"""

from __future__ import annotations

import os
import shlex
import time

import destinations
import surface
import textpanel

_LAYOUTS = {(textpanel.NAME, textpanel.MODE): textpanel}
MISMATCH = "专用页面与原任务不符，不能替换为普通聊天。请明确页面、带引号的原文和目标语言。"


def plan(task):
    """One shared action contract for a text field with a live result.

    A layout identifies an exact source, output setting and user criterion.
    Only the engine owns the sequence, send budget, timing and evidence.
    """
    matches = [(key, args) for key, layout in _LAYOUTS.items() if (args := layout.resolve(task))]
    if len(matches) != 1:
        return None
    (name, mode), (source, setting, criterion) = matches[0]
    return dict(
        steps=[
            ["open", "小艺"],
            ["field", name, mode, setting],
            ["type", source],
            ["submit", "text"],
            ["verify", "semantic", criterion],
        ],
        panel=True,
        destination=name,
        uses_image=False,
        navigation=True,
        turns=1,
        prompt=source,
        mode="semantic",
        expect=criterion,
    )


def needs_source(task):
    """Reject incomplete input requests before involving a remote planner."""
    return any(layout.needs_source(task) for layout in _LAYOUTS.values())


def requested(task):
    return any(layout.requested(task) for layout in _LAYOUTS.values())


def scope(p):
    action = p["steps"][1]
    return ["inspect", *action[1:3]]


def verify(p, turn, journeys, recovery):
    """Bind both observations, the one authorised source, and return evidence."""
    if (
        not isinstance(p, dict)
        or not p.get("panel")
        or not isinstance(turn, dict)
        or not isinstance(journeys, list)
        or len(journeys) != 1
        or not isinstance(recovery, dict)
        or recovery.get("ok") is not True
        or recovery.get("action") != "field"
    ):
        return False
    action = p["steps"][1]
    layout = _LAYOUTS.get(tuple(action[1:3]))
    if not layout or destinations.evaluate(journeys[0], scope(p))["status"] != "pass":
        return False
    if (
        turn.get("prompt") != p["prompt"]
        or turn.get("kind") != "text"
        or turn.get("has_image") is not False
        or turn.get("observed") is not True
        or turn.get("submission") != "observed"
        or "wait" not in turn
        or not isinstance(turn.get("answer"), str)
        or not turn["answer"].strip()
    ):
        return False
    fact = turn.get("field_evidence")
    if not isinstance(fact, dict) or (
        fact.get("version") != 1
        or fact.get("field") != action[1:]
        or fact.get("source") != layout.INPUT_ID
        or fact.get("output") != layout.OUTPUT_ID
        or fact.get("parent") != journeys[0]["samples"][0]["surface"]
        or fact.get("was_empty") is not True
        or fact.get("auto") is not True
        or type(fact.get("pastes")) is not int
        or fact["pastes"] != 1
        or fact.get("returned") is not True
    ):
        return False
    observations = fact.get("samples")
    if not isinstance(observations, list) or len(observations) != 2:
        return False
    previous = None
    for sample in observations:
        if (
            not isinstance(sample, dict)
            or sample.get("active") is not True
            or sample.get("title") != layout.MODE
            or sample.get("input") != turn["prompt"]
            or sample.get("answer") != turn["answer"]
            or sample.get("locale") != action[3]
            or sample.get("same_host") is not True
            or type(sample.get("read")) is not int
            or not 1 <= sample["read"] <= 32
            or type(sample.get("ms")) is not int
            or not 0 <= sample["ms"] <= 15000
        ):
            return False
        if previous and (
            sample["read"] != previous["read"] + 1 or not 40 <= sample["ms"] - previous["ms"] <= 3000
        ):
            return False
        previous = sample
    return destinations.confirmed_resume(journeys[0], previous["ms"])


class Unavailable(RuntimeError):
    """No field action was issued and the original empty chat is restored."""


class Field:
    """Implements Exchange.fill/send. The app adapter provides no physical commands."""

    def __init__(self, driver, p):
        _, name, mode, self.language = p["steps"][1]
        self.layout = _LAYOUTS[(name, mode)]
        self.driver = driver
        self.prompt = p["prompt"]
        self.visit = destinations.Visit(driver, scope(p))
        self.used = False
        self.ready = None
        self.result = None
        self.last_click = 0
        self.paste_start = None
        self.evidence = dict(
            version=1,
            field=[name, mode, self.language],
            source=self.layout.INPUT_ID,
            output=self.layout.OUTPUT_ID,
            pastes=0,
            auto=True,
            was_empty=False,
            samples=[],
            returned=False,
        )

    def _guard(self):
        self.driver.check()
        if not self.driver.link or not self.driver.navigation_window():
            raise RuntimeError("未确认目标应用的活动窗口，已停止。")

    def _observe(self, *, empty=False):
        self.driver.check()
        page = self.driver.page()
        self._guard()
        # The expected source text is allowed only after our single paste.
        if any(n.get("type") in surface.DIALOGS or n.get("id") == "ScreenLockRootComponent" for n in page):
            raise RuntimeError("设备锁定或出现对话框，未操作。")
        if any(
            n.get("type") in ("Web", "WebView", "XComponent") and not surface.content_parent(n)
            for n in surface.owned(page)
        ):
            raise RuntimeError("出现未识别的嵌入内容，已停止。")
        items = destinations._owned(page)
        view = self.layout.snapshot(items, self.visit.host, self.language)
        if empty and (surface.blocked(page) or (view and (view.text or view.answer))):
            raise RuntimeError("页面已有输入、结果或附件，已保留现场。")
        if empty and view and not self.layout.back(items, self.visit.host):
            raise RuntimeError("未确认专用页面的返回控件，未粘贴。")
        return page, items, view

    def open(self, initial):
        if os.getenv("XY_DISABLE_PASTE") == "1" or not self.driver.link:
            raise RuntimeError("自动输入需要已启用的剪贴板和可核对窗口的快速连接。")
        self.visit.initial = initial
        page = self.visit.enter()
        if not self.visit.report["samples"] or not self.visit.view.hits or self.visit.view.title != "page":
            self.visit.finish()
            raise RuntimeError("未确认指定功能位于目标页面，未输入。")
        current = self.visit.view
        if not self.visit.controls.get("exit"):
            raise RuntimeError("原功能页缺少可核对的返回控件，未进入输入页面。")
        n = self.layout.tile(destinations._owned(page), current.host)
        if not n:
            n = self.visit.relocate(self.layout.tile)
        if not n:
            _, verdict, record = self.visit.finish()
            if record.get("restored") and verdict["status"] == "pass" and not self.used:
                raise Unavailable("多次观察仍没有唯一可操作的入口。未输入，已核对返回普通对话。")
            raise RuntimeError("目标功能缺少唯一可用的入口，未能确认返回。")
        self.evidence["parent"] = current.key
        self._guard()
        self.driver.tap(n)
        for _ in range(6):
            page, _, field = self._observe(empty=True)
            if field and field.focused:
                self.ready = field
                return page
        raise RuntimeError("未确认空白输入框、自动检测和目标语言，未更改选项或输入。")

    def fill(self, page, prompt, attachment=None):
        if (
            not self.ready
            or attachment is not None
            or prompt != self.prompt
            or self.used
            or os.getenv("XY_DISABLE_PASTE") == "1"
        ):
            raise RuntimeError("表单输入与已审核的原文不符。")
        _, _, second = self._observe(empty=True)
        if not second or second != self.ready:
            raise RuntimeError("焦点、目标语言或空白状态改变，未输入。")
        self.driver.check()
        if (
            "successfully"
            not in self.driver.shell("testhelper set-pastedata " + shlex.quote(prompt)).lower()
        ):
            raise RuntimeError("未能准备原文，未粘贴。")
        _, _, last = self._observe(empty=True)
        if last != second:
            raise RuntimeError("粘贴前页面已变化，未输入。")
        self.evidence["was_empty"] = True
        return last

    def send(self, draft, prompt, kind):
        if (
            self.used
            or kind != "text"
            or prompt != self.prompt
            or not self.evidence["was_empty"]
            or not draft
            or draft != self.ready
            or os.getenv("XY_DISABLE_PASTE") == "1"
        ):
            raise RuntimeError("输入授权或现场不匹配，未重复操作。")
        self.used = True
        self._guard()
        start = time.monotonic()
        self.evidence["pastes"] = 1
        self.paste_start = start
        try:
            self.driver.link.act("triggerCombineKeys", 2072, 2038)
        finally:
            self.last_click = time.monotonic() - start
        prior = None
        for index in range(1, 33):
            if time.monotonic() - start > 15:
                break
            page, _, view = self._observe()
            ms = round((time.monotonic() - start) * 1000)
            if ms > 15000:
                break
            if view and view.text and view.text != prompt:
                raise RuntimeError("实际回显与原文不一致，未重发。")
            if not view or view.text != prompt or not view.answer:
                prior = None
                time.sleep(0.065)
                continue
            sample = dict(
                active=True,
                title=self.layout.MODE,
                same_host=True,
                locale=view.language,
                input=view.text,
                answer=view.answer,
                read=index,
                ms=ms,
            )
            if prior and prior[0] == view and 40 <= ms - prior[1]["ms"] <= 3000:
                self.evidence["samples"] = [prior[1], sample]
                self.result = view
                return page, view.answer, time.monotonic() - start, None
            prior = view, sample
            time.sleep(0.045)
        raise RuntimeError("没有同时读到原文和稳定的独立结果，已停止，不再粘贴。")

    def restore(self):
        if not self.result or self.evidence["returned"]:
            raise RuntimeError("缺少本轮结果，未返回。")
        _, items, now = self._observe()
        button = self.layout.back(items, self.visit.host)
        if now != self.result or not button:
            raise RuntimeError("结果或返回控件改变，已保留现场。")
        self.driver.check()
        self.driver.tap(button)

        def departing(page):
            if any(
                n.get("type") in surface.DIALOGS or n.get("id") == "ScreenLockRootComponent" for n in page
            ):
                return False
            return (
                self.layout.snapshot(destinations._owned(page), self.visit.host, self.language)
                == self.result
            )

        self.visit.resume(departing)
        _, verdict, _ = self.visit.finish()
        if verdict["status"] != "pass":
            raise RuntimeError("未确认回到小艺普通对话。")
        self.evidence["returned"] = True
