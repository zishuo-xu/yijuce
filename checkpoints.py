"""Live control assertions scoped to one window, with replayable positive and negative evidence."""

from __future__ import annotations

import re

import observations
import surface

OPS = frozenset(("visible", "absent"))
KEY = re.compile("[0-9a-f]{16}")


def evaluate(record, step):
    unknown = dict(status="review", reason="当前界面缺少同一窗口的两次一致观察。")
    if not isinstance(record, dict) or record.get("step") != step or len(step) != 2 or step[0] not in OPS:
        return unknown
    rows = record.get("samples")
    if not isinstance(rows, list) or len(rows) != 2:
        return unknown
    for sample in rows:
        if (
            not isinstance(sample, dict)
            or type(sample.get("ms")) is not int
            or not 0 <= sample["ms"] <= 3600
            or type(sample.get("found")) is not bool
            or sample.get("owned") is not True
            or not isinstance(sample.get("signature"), str)
            or not KEY.fullmatch(sample["signature"])
        ):
            return unknown
    a, b = rows
    if not 40 <= b["ms"] - a["ms"] <= 2500 or a["signature"] != b["signature"] or a["found"] != b["found"]:
        return unknown
    return dict(
        status="pass" if a["found"] == (step[0] == "visible") else "fail",
        reason="同一窗口两次" + ("看见" if a["found"] else "未见") + "「" + step[1] + "」。仅核对本页。",
    )


def capture(driver, page, steps):
    """Use the same pair only for a consecutive set of assertion-only tools."""
    if not steps or any(s[0] not in OPS or len(s) != 2 for s in steps):
        raise ValueError("控件检查中含有其他操作。")
    initial = page if driver.fresh_page(page) else None

    def read():
        nonlocal initial
        value = initial if initial is not None else driver.page()
        initial = None
        return value

    def identify(value):
        if not driver.navigation_window():
            raise RuntimeError("控件检查期间目标窗口已变化，未继续。")
        reason = surface.blocked(value)
        if reason:
            raise RuntimeError(reason)
        view = surface.project(value, [step[1] for step in steps])
        if view.overlapping:
            return None
        own = surface.owned(value)
        # Only one host, and no underlay behind a drawer or an attachment sheet.
        hosts = {str(n["hostWindowId"]) for n in own if n.get("hostWindowId") not in (None, "")}
        if len(hosts) != 1:
            return None
        # Require both an accessible role in the projected foreground and a
        # matching local locator. Content, overlays and foreign nodes count as neither.
        flags = []
        for op, label in steps:
            projected = label in view.hits
            located = bool(driver.find_controls(own, label))
            if projected != located:
                return None
            flags.append(projected)
        return surface.key_for([view.key, sorted(hosts)]), tuple(flags)

    try:
        pair = observations.collect(read, identify, driver.check, within=3.6, attempts=4)
    except observations.Unstable:
        return None, [dict(step=s, samples=[]) for s in steps]
    return pair[-1].value, [
        dict(
            step=step,
            samples=[dict(ms=f.ms, signature=f.token[0], found=f.token[1][i], owned=True) for f in pair],
        )
        for i, step in enumerate(steps)
    ]
