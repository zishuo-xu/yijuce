"""Project only an explicitly named, hash-verified download from a system sheet.

A filename match alone is not a selector. Require a picker URI, its title and
icon, a checkbox in the same list item, and a separate selection counter.
"""

from __future__ import annotations

import urllib.parse
from dataclasses import dataclass

import surface
from agentui import one
from destinations import _enabled, _host
from device import inside


def _uri(node):
    return urllib.parse.unquote(node.get("id") or "").split("?", 1)[0]


def _near(items, parent, target):
    box = parent["b"]
    x_min, t, r, b = target["b"]
    x, y = (x_min + r) // 2, (t + b) // 2
    for n in items:
        if _host(n) != _host(parent):
            continue
        a, c, u, v = n["b"]
        if inside(n["b"], box) or (a <= x < u and c <= y < v and not inside(box, n["b"])):
            yield n


def downloads(items):
    if not any(n.get("id") == "myPhone" and n.get("text") == "我的手机" for n in items):
        return None
    row = one(
        [
            n
            for n in items
            if n.get("type") == "Row"
            and n.get("text") == "下载"
            and surface.yes(n.get("clickable"))
            and _enabled(n)
        ]
    )
    if not row or not _host(row):
        return None
    label = one(
        [
            n
            for n in items
            if n.get("type") == "Text"
            and n.get("text") == "下载"
            and _enabled(n)
            and inside(n["b"], row["b"])
            and _host(n) == _host(row)
            and any(role == "List" for role, _ in n.get("_ancestors", ()))
        ]
    )
    if label and surface.unambiguous_action(list(_near(items, row, row)), row, lambda t: t == "下载"):
        return row
    return None


@dataclass(frozen=True)
class Selection:
    node: dict
    key: str
    checked: bool


def bind(items, asset):
    name = asset.name
    top = one([n for n in items if n.get("id") == "top_title" and n.get("text") == "下载"])
    label = one([n for n in items if n.get("type") == "Text" and n.get("text") == name])
    uri = "file://docs/storage/Users/currentUser/Download/" + name
    row = one(
        [
            n
            for n in items
            if n.get("type") == "ListItem" and _uri(n) == "file_item_picker" + uri + "FileSourceView"
        ]
    )
    if (
        not top
        or not row
        or not label
        or not inside(label["b"], row["b"])
        or not _host(top)
        or not _enabled(label)
        or not _enabled(row)
        or not surface.yes(row.get("clickable"))
    ):
        return None
    host = _host(top)
    sub = [n for n in items if _host(n) == host and inside(n["b"], row["b"])]
    mark = one(
        [n for n in sub if n.get("type") == "Checkbox" and surface.yes(n.get("clickable")) and _enabled(n)]
    )
    if (
        not mark
        or _host(row) != host
        or _host(label) != host
        or not one([n for n in sub if n.get("type") == "Row" and _uri(n) == uri + "Icon"])
        or any(n.get("type") in {"Button", "Radio", "Switch", "Toggle"} for n in sub)
    ):
        return None
    left, top_y, right, bottom = mark["b"]
    x, y = (left + right) // 2, (top_y + bottom) // 2
    for n in items:
        if n is mark or n is row or _host(n) != host:
            continue
        x_min, t, r, b = n["b"]
        if (
            x_min <= x < r
            and t <= y < b
            and surface.yes(n.get("clickable"))
            and not inside(mark["b"], n["b"])
        ):
            return None
    checked = surface.yes(mark.get("checked"))
    active = [n for n in items if n.get("type") == "Checkbox" and surface.yes(n.get("checked"))]
    rows = [n for n in active if any(t == "ListItem" for t, _ in n.get("_ancestors", ()))]
    if checked:
        if rows != [mark] or not one(
            [n for n in items if n.get("text") == "已选 1/1" and _host(n) == host]
        ):
            return None
    elif active:
        return None
    labels = {"完成", "完成(1)", "完成（1）"}
    title = one([n for n in items if n.get("type") == "Text" and n.get("text") in labels])
    if not title:
        return None
    action = one(
        [n for n in items if n.get("type") == "Button" and inside(title["b"], n["b"]) and _host(n) == host]
    )
    if not action or _enabled(action) != checked:
        return None
    if checked:
        outer = one(
            [
                n
                for n in items
                if _host(n) == host
                and n.get("type") in ("Button", "Row")
                and _enabled(n)
                and surface.yes(n.get("clickable"))
                and inside(action["b"], n["b"])
            ]
        )
        if not outer or not surface.unambiguous_action(
            list(_near(items, outer, title)), outer, labels.__contains__, target=title
        ):
            return None
    if any(n.get("text") and n["text"] not in labels | {"1"} for n in items if inside(n["b"], action["b"])):
        return None
    key = surface.key_for([host, asset.sha, checked, row["b"], mark["b"], action["b"], title["b"]])
    return Selection(title if checked else mark, key, checked)
