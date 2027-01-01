"""Passive roles for the native document panel. No navigation sequence lives here."""

from __future__ import annotations

import re
from dataclasses import dataclass

import destinations as dest
import surface
import textpanel
from agentui import one
from device import inside
from nativegoals import DOC, LANG, NAME

_BLOCK = re.compile(
    r"权限申请|需要您同意|是否允许|同意并|授予|付费|支付|开通会员|消耗.{0,6}积分|扣除|立即购买|订阅服务|充值|免费试用|登录账号"
)


def guard(page):
    if any(n.get("type") in surface.DIALOGS or n.get("id") == "ScreenLockRootComponent" for n in page):
        raise RuntimeError("锁屏或出现弹窗，未授权后续操作。")
    if any(
        _BLOCK.search(value)
        for n in page
        if not surface.content(n)
        for k in surface.FIELDS
        if isinstance(value := n.get(k), str)
    ):
        raise RuntimeError("可能需要权限、登录或付费，已停在当前页面。")


def tile(page):
    view, ctrl = dest.observe(page, NAME, [DOC])
    if not view or view.kind != "target" or not view.hits or not ctrl.get("exit"):
        return None
    n = dest._owned(page)
    label = one([x for x in n if x.get("text") == DOC and dest._host(x) == view.host and dest._enabled(x)])
    if not label:
        return None
    parent = one(
        [
            x
            for x in n
            if dest._host(x) == view.host
            and surface.yes(x.get("clickable"))
            and inside(label["b"], x["b"])
            and x.get("type") in ("Stack", "Button", "Row", "Column", "Flex")
        ]
    )

    def caption(s):
        return s in {DOC, "论文 · 合同 · 报告"} or bool(
            re.fullmatch(r"(?:Word|PDF|PPT|Excel|TXT|[、， ·]){1,16}", s, re.I)
        )

    if not parent or not surface.unambiguous_action(n, parent, caption, target=label):
        return None
    return label


def title(items):
    return one(
        [
            n
            for n in items
            if n.get("type") == "Text"
            and n.get("text") == DOC
            and textpanel.under(n, "TranslateTitleComponent")
        ]
    )


def languages(items):
    def values(key):
        return [
            x["text"]
            for x in items
            if x.get("type") == "Text" and x.get("text") and textpanel.under(x, key)
        ]

    return values("origin_language_selector"), values("language_selector.build.select_target")


def bound(items):
    return bool(title(items) and languages(items) == (["自动检测"], [LANG]))


def sheet(items):
    return any(
        n.get("id") == "myPhone"
        or (n.get("id") == "top_title" and n.get("text") == "下载")
        or (n.get("id") or "").startswith("file_item_picker")
        for n in items
    )


@dataclass(frozen=True)
class Landing:
    key: str
    spec: str
    back: dict
    open_button: dict | None


def landing(page):
    n = dest._owned(page)
    if (
        not bound(n)
        or sheet(n)
        or any(x.get("id") in {"doc_result_back_btn", "WpsComponentId"} for x in page)
    ):
        return None
    host = dest._host(title(n))
    back = textpanel.back(n, host)
    if not host or not back:
        return None
    d = one([x for x in n if x.get("id") == "spec_description"])
    spec = (d.get("text") or "") if d else ""
    if not re.fullmatch(r"[\w\s、，,。 ·().（）/]{1,220}", spec) or not re.search(r"支持|格式", spec):
        spec = ""
    item = one([x for x in n if x.get("text") == "选择文档" and dest._host(x) == host])
    parent = one(
        [
            x
            for x in n
            if item
            and dest._host(x) == host
            and inside(item["b"], x["b"])
            and surface.yes(x.get("clickable"))
            and textpanel.under(x, "doc_bottom_bar")
        ]
    )
    if (
        not parent
        or "word" not in spec.lower()
        or not any(x.get("id") == "doc_text" and "选择" in (x.get("text") or "") for x in n)
        or any(x.get("type") in surface.MUTATING | surface.EDITORS for x in n)
        or not surface.unambiguous_action(n, parent, lambda t: t == "选择文档", target=item)
    ):
        item = None
    return Landing(surface.key_for([host, spec, back["b"], item and item["b"]]), spec, back, item)


@dataclass(frozen=True)
class Viewer:
    key: str
    box: tuple
    back: dict


def viewer(page, asset):
    n = dest._owned(page)
    header = title(n)
    source, target = languages(n)
    if not header or source not in (["自动检测"], ["英语"], ["英文"]) or target != [LANG] or sheet(n):
        return None
    back = one(
        [
            x
            for x in n
            if x.get("id") == "doc_result_back_btn" and dest._enabled(x) and surface.yes(x.get("clickable"))
        ]
    )
    doc = one(
        [
            x
            for x in n
            if x.get("id") == "doc_text"
            and re.search(
                r"(?<![a-zA-Z0-9_.-])" + re.escape(asset.name) + r"(?![a-zA-Z0-9_.-])", x.get("text") or ""
            )
        ]
    )
    view = one(
        [
            x
            for x in surface.owned(page)
            if x.get("type") == "XComponent" and x.get("id") == "WpsComponentId"
        ]
    )
    bottom = one([x for x in n if x.get("type") == "Button" and x.get("text") == "下载"])
    if not back or not doc or not view or not bottom:
        return None
    host = dest._host(back)
    tabs = [
        one([x for x in n if x.get("type") == "Text" and x.get("text") == s])
        for s in ("原文", "译文", "对照")
    ]
    if not host or not all(tabs) or any(dest._host(z) != host for z in [*tabs, view, bottom, doc, header]):
        return None
    selected = [
        s["text"]
        for s in tabs
        if one(
            [
                x
                for x in n
                if x.get("type") == "Button" and surface.yes(x.get("selected")) and inside(s["b"], x["b"])
            ]
        )
    ]
    group = [x for x in n if inside(x["b"], back["b"]) and dest._host(x) == host]
    if selected != ["译文"] or not surface.clear_return(group, back):
        return None
    x_min, t, r, b = view["b"]
    box = (x_min, max(back["b"][3], *(s["b"][3] for s in tabs)), r, bottom["b"][1])
    if r - x_min <= 500 or box[3] <= box[1] or x_min != 0:
        return None
    return Viewer(surface.key_for([host, asset.sha, box, back["b"], doc["text"]]), box, back)
