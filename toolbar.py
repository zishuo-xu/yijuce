"""A one-use navigation precondition for an uninterrupted serial batch.

Only two identical public toolbar projections after a complete reply qualify.
They never supply a target hit or sample. Old, unresolved, or changed state
requires a new tree. No driver, screenshot or transcript is retained.
"""

import os
import time
from dataclasses import dataclass

import editor
import surface

FRESH = 0.090


@dataclass
class Opening:
    view: surface.Snapshot
    at: float
    serial: object
    empty_input: bool = False


def _project(page, hint):
    if surface.blocked(page):
        return None
    view = surface.project(page, hint.targets, hint.inside)
    if not view.base or view.hits or view.overlapping or view.backable or not view.choices:
        return None
    choices = []
    windows = set()
    for option in view.choices:
        n = option.node
        if option.family not in ("标题栏", "输入栏") or n.get("_pixels") is not None or n.get("text"):
            return None
        if not n.get("hostWindowId") or not n.get("owner") == surface.APP:
            return None
        windows.add(str(n["hostWindowId"]))
        allow = {"type", "id", "hostWindowId", "enabled", "clickable", "visible", "owner"}
        fields = {k: v for k, v in n.items() if k in allow and type(v) in (str, int, bool)}
        fields["b"] = list(n["b"])
        choices.append(surface.Choice(option.name, option.family, fields, option.overlay))
    if len(windows) != 1:
        return None
    return surface.Snapshot(view.key, True, view.kind, {}, choices, False, None, frozenset())


class Transfer:
    def __init__(self, hint):
        self.hint = hint
        self.last = self.serial = self.composer = None
        self.empty_input = False
        self.at = 0
        self.stable = False

    def observe(self, d, page):
        serial = getattr(d.link, "observation", None)
        stamp = getattr(d, "_frame", None)
        current = None
        if serial is not None and stamp and stamp[0] is page and 0 <= time.monotonic() - stamp[1] < FRESH:
            current = _project(page, self.hint)
        self.stable = bool(current and current == self.last and self.serial is not serial)
        fields = editor._project(page) if current and editor.permitted(d) else None
        self.empty_input = bool(
            self.stable
            and fields
            and fields == self.composer
            and fields[0].get("focused") == "false"
            and all(
                str(n.get("hostWindowId")) == str(fields[0]["hostWindowId"])
                for n in (c.node for c in current.choices)
            )
        )
        self.composer = fields
        self.last = current
        self.serial = serial
        self.at = stamp[1] if current else 0

    def take(self, d, hint, step):
        last = self.last
        self.last = self.composer = None
        if (
            not last
            or not self.stable
            or not d.link
            or not getattr(d, "fast_observe", False)
            or hint is not self.hint
            or hint.epoch != hint.book.epoch
            or step != (["inspect", hint.inside, *hint.targets] if hint.inside else ["seek", *hint.targets])
            or getattr(d.link, "observation", None) is not self.serial
            or not 0 <= time.monotonic() - self.at < FRESH
            or os.getenv("XY_DISABLE_TOOLBAR") == "1"
        ):
            return None
        if hint.future is None:
            if not hint.offered or not hint.locally_ranked(last):
                return None
        elif not hint.future.done():
            return None
        return Opening(last, self.at, self.serial, self.empty_input and editor.permitted(d))
