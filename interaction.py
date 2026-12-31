"""One validated message, at most one submission, one scoped observation.

Only the owner of a device session supplies the adapter and the current view.
This layer has no model, planner, UI selectors, business scenarios or verdicts.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Any, Literal


@dataclass(frozen=True)
class Message:
    text: str
    expect: Literal["text", "image", "state"]
    target: str | None = None
    screen: bool = False

    def __post_init__(self):
        if not isinstance(self.text, str) or not self.text.strip():
            raise ValueError("缺少要发送的文字。")
        if self.expect not in ("text", "image", "state"):
            raise ValueError("不支持的观察类型。")
        if self.expect == "state":
            if not isinstance(self.target, str) or not self.target.strip():
                raise ValueError("缺少要核对的前台应用。")
        elif self.target is not None:
            raise ValueError("只可为前台核对指定目标应用。")
        if type(self.screen) is not bool or (self.screen and self.expect != "text"):
            raise ValueError("文字识屏标记无效。")


@dataclass(frozen=True)
class Observation:
    page: Any
    value: Any
    seconds: float
    click: float
    cost: str | None = None


class Exchange:
    """A single-use operation. prepare and submit are split only for timing and cancellation."""

    def __init__(self, driver, message: Message):
        self._driver = driver
        self.message = message
        self._lock = threading.Lock()
        self._stage = "new"
        self._draft = None
        self.receipt = {"prompt": message.text, "kind": message.expect}

    def _claim(self, expected, stage):
        with self._lock:
            if self._stage != expected:
                raise RuntimeError("操作已开始或状态不符，未重复执行。")
            self._stage = stage

    def prepare(self, page, *, previous_kind=None, attachment=None, allow_fast_read=True):
        self._claim("new", "preparing")
        d = self._driver
        self.receipt["has_image"] = attachment is not None
        if not page or (previous_kind and attachment is None):
            followup = getattr(d, "next_composer", None)
            if previous_kind == "text" and attachment is None and allow_fast_read and callable(followup):
                page = followup()
            else:
                page = d.page()
        self._draft = d.fill(page, self.message.text, attachment)
        self._claim("preparing", "prepared")

    def submit(self) -> Observation:
        self._claim("prepared", "submitting")
        d, m, r = self._driver, self.message, self.receipt
        # Reserve before the adapter can issue an irreversible action. Lack of
        # evidence is not evidence that sending failed, even after a timeout.
        r["submission"] = "unknown"
        try:
            if m.expect == "state":
                r["foreground"], elapsed = d.send_state(self._draft, m.text, m.target)
                page = value = cost = None
            else:
                if m.screen:
                    d.screen_reply, d.screen_proof = True, None
                if m.expect == "text" and isinstance(getattr(d, "reply_evidence", None), dict):
                    d.reply_evidence = None
                try:
                    page, value, elapsed, cost = d.send(self._draft, m.text, m.expect)
                finally:
                    if m.expect == "text" and isinstance(getattr(d, "reply_evidence", None), dict):
                        r["reply_evidence"] = d.reply_evidence
                if m.screen:
                    r["screen_proof"] = getattr(d, "screen_proof", None) or {}
            observation = Observation(page, value, elapsed, getattr(d, "last_click", 0), cost)
            r.update(submission="observed", observed=True)
            return observation
        finally:
            self._draft = None
            self._claim("submitting", "closed")

    def run(self, page, **options) -> Observation:
        self.prepare(page, **options)
        return self.submit()
