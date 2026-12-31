"""An empty, live composer can bridge two adjacent items of a serial batch.

Only the editor and the attachment control survive a read. No previous message,
driver, UI tree or submission control is transferred. The hand-off locates the
field for a focus request. Verified focus, paste and full echo are still required.
"""

from __future__ import annotations

import os
import time

import agentui
import surface

FRESH = 0.090
PUBLIC = ("id_text_input", "KeyBoard_plus_circle")


def accepts(job, plan):
    steps = plan.get("steps", ())
    return bool(
        len(steps) >= 4
        and steps[0] == ["open", "小艺"]
        and steps[1][0] == "type"
        and steps[2] == ["submit", "text"]
        and not any(plan.get(k) for k in ("navigation", "scope", "uses_image", "context_image", "agent"))
        and not any(
            job.get(k)
            for k in ("conversation", "visual_requested", "auto_import", "demonstration", "sample")
        )
    )


def permitted(driver):
    history = getattr(driver, "experience", None)
    return bool(
        driver.link
        and getattr(driver, "fast_observe", False) is True
        and os.getenv("XY_DISABLE_EDITOR_TRANSFER") != "1"
        and not getattr(driver, "agent", None)
        and (not history or history.snapshot()["enabled"])
    )


def _project(page):
    if any(n.get("id") == "agentName" for n in page) and not agentui.on_agent(page, "小艺"):
        return None
    if surface.blocked(page) or any(
        n.get("id")
        in ("SideBarView", "chat_page.content_view.plus", "photoStudio.imageStyleDialog.id_text_input")
        for n in page
    ):
        return None
    view = surface.project(page, ())
    if not view.base or view.overlapping or view.backable:
        return None
    result = []
    hosts = set()
    for name in PUBLIC:
        rows = [n for n in page if n.get("id") == name]
        if len(rows) != 1:
            return None
        n = rows[0]
        if (
            n not in surface.owned(page)
            or surface.content(n)
            or n.get("bundleName") not in ("", None, surface.APP)
            or not n.get("hostWindowId")
            or n.get("text") != ""
            or n.get("value")
            or n.get("enabled") in ("false", False)
            or n.get("visible") in ("false", False)
        ):
            return None
        if name == PUBLIC[0] and (
            n.get("type") not in surface.EDITORS or n.get("focused") not in ("false", "true")
        ):
            return None
        hosts.add(str(n["hostWindowId"]))
        fields = {
            k: n[k]
            for k in ("id", "type", "hostWindowId", "focused", "visible", "enabled")
            if k in n and type(n[k]) in (int, bool, str)
        }
        fields.update(text="", owner=surface.APP, bundleName=surface.APP, b=list(n["b"]))
        result.append(fields)
    return result if len(hosts) == 1 else None


class Transfer:
    def __init__(self):
        self.invalidate()

    def invalidate(self):
        self.last = None
        self.serial = None
        self.stable = False
        self.at = 0.0
        self.link_id = None

    def observe(self, d, page, *, guarded=False):
        stamp = getattr(d, "_frame", None)
        serial = getattr(d.link, "observation", None)
        if not (
            serial is not None and stamp and stamp[0] is page and 0 <= time.monotonic() - stamp[1] < FRESH
        ):
            self.invalidate()
            return
        cur = _project(page)
        self.stable = bool(
            cur and cur == self.last and self.link_id == id(d.link) and serial is not self.serial
        )
        # A post-capture UI tree can already have a just-finished window
        # receipt. Only that bound, one-use receipt can refresh the clock.
        confirmed = bool(guarded and cur and self.stable and d.take_owner(page))
        self.at = time.monotonic() if confirmed else stamp[1]
        self.serial = serial
        self.link_id = id(d.link)
        self.last = cur

    def take(self, d):
        seed, stable, stamp, serial, link_id = self.last, self.stable, self.at, self.serial, self.link_id
        self.invalidate()
        if not (
            seed
            and stable
            and permitted(d)
            and id(d.link) == link_id
            and getattr(d.link, "observation", None) is serial
        ):
            return None
        start = time.monotonic()
        if not 0 <= start - stamp < FRESH:
            return None
        d.check()
        if not d.navigation_window():
            raise RuntimeError("接续输入前小艺已失去前台，未操作输入框。")
        end = time.monotonic()
        if not 0 <= end - start < 0.120:
            return None
        d._frame = None
        d.editor_seed = (seed, end, getattr(d.link, "observation", None))
        d.editor_transfer = {
            "age_ms": round((start - stamp) * 1000, 2),
            "guard_ms": round((end - start) * 1000, 2),
        }
        return seed
