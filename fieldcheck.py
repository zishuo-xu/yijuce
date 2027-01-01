"""A read-only, session-scoped focus query for one ordinary empty editor.

An opaque RPC reference can identify a component for *reading* after focus.
It must never provide coordinates, perform an action, or prove a submission.
The final echo and submit control always come from a new full hierarchy.
"""

from __future__ import annotations

import os
import re
import time
from concurrent.futures import wait

import editor
import surface


class FieldProbe:
    def __init__(self):
        self.handle = None
        self.host = None
        self.used = False
        self.misses = 0
        self.defer = 0.105

    def begin(self, driver):
        """One lookup per connection. Nothing about the current page is assumed."""
        if self.used or not editor.permitted(driver):
            return
        self.used = True
        if not driver.navigation_window():
            return
        driver.check()
        start = time.monotonic()
        try:
            refs = driver.link.select(("id", "id_text_input"), ("inWindow", surface.APP), many=True)
        except RuntimeError:
            return
        finally:
            driver.probe_lookup_ms = round((time.monotonic() - start) * 1000)
        if (
            isinstance(refs, list)
            and len(refs) == 1
            and isinstance(refs[0], str)
            and re.fullmatch(r"Component#\d{1,15}", refs[0])
        ):
            self.handle = refs[0]

    def usable(self, driver, initial, first, transferred):
        if (
            self.handle is None
            or self.misses >= 2
            or not editor.permitted(driver)
            or first.get("focused") != "false"
            or not first.get("hostWindowId")
            or first.get("type") not in surface.EDITORS
            or (self.host is not None and str(first["hostWindowId"]) != self.host)
            or (not transferred and not driver.fresh_page(initial))
        ):
            return False
        if not transferred and not editor._project(initial):
            return False
        return True

    def read(self, driver, first, clipboard=None):
        """At most two observations for one touch. No retry of any input action."""
        # The IME and clipboard usually activate together. Use only time the
        # caller would already spend waiting for paste data to become ready.
        if clipboard is not None and not clipboard.done():
            wait((clipboard,), timeout=self.defer)
        start = time.monotonic()
        for attempt in range(2):
            reason, result = self._sample(driver, first)
            if result is not None:
                self.defer = max(0.060, self.defer - 0.010)
                return result
            key = "probe_" + reason
            setattr(driver, key, getattr(driver, key, 0) + 1)
            if (
                attempt
                or not self.handle
                or reason not in ("unfocused", "late")
                or not 0 <= time.monotonic() - start < 0.315
            ):
                break
            self.defer = min(0.260, self.defer + 0.060)
            driver.probe_rechecks = getattr(driver, "probe_rechecks", 0) + 1
            # The next RPC resolves live properties again. Never promote an
            # old focus sample merely because the foreground is right now.
        self.misses += 1
        return None

    def _sample(self, driver, first):
        driver.check()
        start = time.monotonic()
        try:
            item = driver.link.component(self.handle, "getAllProperties")
        except RuntimeError:
            self.handle = None
            return "lost", None
        finally:
            driver.probe_reads = getattr(driver, "probe_reads", 0) + 1
            driver.probe_ms = getattr(driver, "probe_ms", 0) + round((time.monotonic() - start) * 1000)
        driver.check()
        if not isinstance(item, dict) or item.get("id") != "id_text_input":
            self.handle = None
            return "lost", None
        host = item.get("hostWindowId")
        if (
            (host not in ("", None) and str(host) != str(first["hostWindowId"]))
            or item.get("bundleName") not in (None, "", surface.APP)
            or item.get("text") not in (None, "")
            or item.get("value")
            or item.get("enabled") in (False, "false")
            or item.get("visible") in (False, "false")
        ):
            self.handle = None
            raise RuntimeError("输入框内已有文字或所属窗口发生变化，未粘贴。")
        box = item.get("bounds")
        if (
            host in ("", None)
            or item.get("type") != first["type"]
            or item.get("text") != ""
            or str(item.get("enabled")).lower() != "true"
            or str(item.get("visible", True)).lower() != "true"
            or not isinstance(box, dict)
            or not all(type(box.get(k)) is int for k in ("left", "top", "right", "bottom"))
            or not 0 <= box["left"] < box["right"] <= 10000
            or not 0 <= box["top"] < box["bottom"] <= 10000
            or time.monotonic() - start > 0.48
        ):
            return "invalid", None
        if str(item.get("focused")).lower() != "true":
            return ("unfocused" if str(item.get("focused")).lower() == "false" else "invalid"), None
        self.host = str(host)
        before = time.monotonic()
        if not driver.navigation_window():
            raise RuntimeError("确认焦点时小艺已离开前台，未粘贴。")
        if not 0 <= time.monotonic() - before < 0.120:
            return "late", None
        driver.bound_host = self.host
        driver.fast_fields += 1
        driver.probe_matches = getattr(driver, "probe_matches", 0) + 1
        return None, [
            dict(
                id="id_text_input",
                text="",
                focused="true",
                owner=surface.APP,
                bundleName=surface.APP,
                hostWindowId=host,
                type=item["type"],
                b=[box[x] for x in ("left", "top", "right", "bottom")],
            )
        ]


def initialize(driver):
    if (
        getattr(driver, "allow_field_probe", False) is True
        and os.getenv("XY_DISABLE_FIELD_PROBE") != "1"
        and editor.permitted(driver)
    ):
        link = driver.link
        if getattr(link, "field_probe", None) is None:
            link.field_probe = FieldProbe()
        if isinstance(link.field_probe, FieldProbe):
            link.field_probe.begin(driver)


def candidate(driver, page, field, transferred):
    probe = getattr(driver.link, "field_probe", None)
    if (
        isinstance(probe, FieldProbe)
        and getattr(driver, "allow_field_probe", False) is True
        and os.getenv("XY_DISABLE_FIELD_PROBE") != "1"
        and probe.usable(driver, page, field, transferred)
    ):
        return probe
    return None


def check_echo(page, host, text):
    """A live full tree must confirm the field, the two send controls and the same window."""
    for name in ("id_text_input", "send_hot_area", "KeyBoard_arrow_up_circle"):
        hits = [n for n in page if n.get("id") == name]
        if len(hits) != 1 or hits[0] not in surface.owned(page) or surface.content(hits[0]):
            raise RuntimeError("输入回显或发送控件不唯一，未提交。")
        item = hits[0]
        if (
            str(item.get("hostWindowId")) != host
            or item.get("bundleName") not in ("", None, surface.APP)
            or item.get("enabled") in ("false", False)
            or (
                name == "id_text_input"
                and (item.get("text") != text or item.get("type") not in surface.EDITORS)
            )
        ):
            raise RuntimeError("输入回显与原窗口中的草稿不符，未提交。")
    if any(
        n.get("type") in surface.DIALOGS
        or n.get("id")
        in (
            "ScreenLockRootComponent",
            "SideBarView",
            "chat_page.content_view.plus",
            "summary_cell_image",
            "summary_cell_loading_progress",
        )
        for n in page
    ):
        raise RuntimeError("输入期间出现其他界面、弹窗或附件，未提交。")
