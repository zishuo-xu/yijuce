"""Bind a generated image to a new user turn without selecting or opening it.

Only short-lived structural identifiers live on the driver. Reports store
a digest of the actual cropped preview, never the screen or an earlier chat.
"""

import hashlib
import time
from dataclasses import dataclass

import agentui
import quality
from device import APP, by, inside, result_node

HUMAN = "human_text_card.build.text"


@dataclass(frozen=True)
class Source:
    prompt: str
    previous: frozenset
    anchor: str
    image: str
    window: str
    kind: str


def checksum(path):
    with path.open("rb") as f:
        h = hashlib.sha256()
        for chunk in iter(lambda: f.read(131072), b""):
            h.update(chunk)
        return h.hexdigest()


def verified_turn(row, index):
    """A local preview cannot replace a missing same-window capture receipt."""
    proof = row.get("image_proof")
    digest = row.get("preview_sha256")
    return bool(
        index in (1, 2)
        and isinstance(digest, str)
        and len(digest) == 64
        and all(c in "0123456789abcdef" for c in digest)
        and isinstance(proof, dict)
        and proof.get("channel") == "chat"
        and proof.get("new_prompt") is True
        and proof.get("stable_preview") is True
        and proof.get("attachment") is False
        and type(proof.get("new_turn")) is int
        and proof["new_turn"] == index
        and proof.get("same_window") is True
        and proof.get("source_rechecked") is (index == 2)
        and type(proof.get("checks")) is int
        and proof["checks"] >= 3
    )


def ordinary(page, *, blank=True):
    app = agentui.owned(page)
    editor = agentui.one([n for n in app if n.get("id") == "id_text_input"])
    if not editor or (blank and editor.get("text") != "") or agentui.field(app):
        return None
    if by(app, "agentName") and not agentui.on_agent(app, "小艺"):
        return None
    if any(
        by(page, k)
        for k in (
            "ScreenLockRootComponent",
            "SideBarView",
            "chat_page.content_view.plus",
            "summary_cell_image",
            "summary_cell_loading_progress",
        )
    ):
        return None
    if blank and by(app, "send_hot_area"):
        return None
    return editor


def locate(page, prompt, old):
    app = agentui.owned(page)
    anchors = [
        n
        for n in app
        if n.get("id", "").startswith(HUMAN) and n.get("text") == prompt and n["id"] not in old
    ]
    if len(anchors) != 1 or agentui.anchor_id(app, prompt, old) != anchors[0]["id"]:
        return None
    items = agentui.tail(app, prompt, old)
    if not items or agentui.busy(items):
        return None
    if by(items, agentui.MEDIA):
        card = agentui.image_card(app, prompt, old)
        if not card or (card.get("id") and card["id"] in old):
            return None
        return card
    standard = result_node(app, prompt, old)
    if standard:
        return standard
    # Some builds expose no image resource ID. Require a native result boundary,
    # a settled charge, and exactly one large, new preview in the response.
    if not charge(items):
        return None
    candidates = []
    for n in items:
        name = n.get("id", "")
        if name.startswith(
            (
                "chat_item.build.quick_action_chips",
                "chat_item.build.Chips",
                "chat_page.bottom_bar",
                "id_text_input",
            )
        ):
            break
        if n.get("type") not in ("Image", "CachedImage") or (name and name in old):
            continue
        x, y, right, bottom = n["b"]
        if min(right - x, bottom - y) >= 180:
            candidates.append(n)
    return agentui.one(candidates)


def source(page, prompt, old):
    node = locate(page, prompt, old)
    editor = ordinary(page)
    if not node or not editor:
        return None
    return Source(
        prompt,
        frozenset(old),
        agentui.anchor_id(page, prompt, old),
        node.get("id", ""),
        str(editor.get("hostWindowId", "")),
        node.get("type", ""),
    )


def matches(mark, page):
    return mark is not None and source(page, mark.prompt, mark.previous) == mark


def charge(items):
    # Only actual debits from this response, never the displayed price estimate.
    return next(
        (m.group(0) for n in reversed(items) if (m := agentui.RECEIPT.search(n.get("text", "")))), None
    )


def before_type(d, page):
    editor = ordinary(page)
    if not editor or not d.link or not d.navigation_window():
        raise RuntimeError("未确认小艺普通对话空输入框，未输入图片请求。")
    mark = getattr(d, "plain_source", None)
    if getattr(d, "plain_sent", 0):
        if not matches(mark, page):
            raise RuntimeError("首图已不在原对话中或消息标识变化，未填写追问。")
        d.log("首条指令、结果卡和普通对话窗口一致，直接输入追问。")
    d.plain_window = str(editor.get("hostWindowId", ""))
    # The keyboard can hide the previous question or its image.
    d.plain_seen = {n["id"] for n in agentui.owned(page) if n.get("id")}
    d.plain_prepared = True


def same_window(d, page, *, blank=True):
    editor = ordinary(page, blank=blank)
    return bool(editor and str(editor.get("hostWindowId", "")) == d.plain_window)


def send(d, page, prompt):
    d.require_draft(page, prompt)
    box = by(page, "send_hot_area")
    count = getattr(d, "plain_sent", 0)
    if (
        count not in (0, 1)
        or not getattr(d, "plain_prepared", False)
        or not same_window(d, page, blank=False)
        or not box
        or box.get("owner") != APP
        or not d.navigation_window()
    ):
        raise RuntimeError("发送前未确认同一个普通对话和无附件的指令。")
    old = d.plain_seen | {n["id"] for n in agentui.owned(page) if n.get("id")}
    mark = getattr(d, "plain_source", None)
    if count:
        if not mark or mark.anchor not in old:
            raise RuntimeError("缺少上一轮生成图的来源，未发送。")
        newest = [n["id"] for n in agentui.owned(page) if n.get("id", "").startswith(HUMAN)]
        if newest and newest[-1] != mark.anchor:
            raise RuntimeError("输入期间出现不同的对话轮次，未发送。")
    d.check()
    d.plain_prepared = False
    d.image_proof = None
    d.no_image = None
    d.plain_sent = count + 1
    d.log("在小艺普通对话内发送文字，等待本轮新图")
    start = time.monotonic()
    d.tap(box)
    d.last_click = time.monotonic() - start
    return observe(d, prompt, old, start)


def observe(d, prompt, old, start):
    previous = None
    declined = None
    missing = first_text = clipped_at = None
    shifted = False
    while time.monotonic() - start < 150:
        d.check()
        page = d.page()
        now = time.monotonic()
        if not same_window(d, page):
            # During generation some versions hide the keyboard controls.
            previous = None
            if not d.navigation_window() or agentui.field(page) or by(page, "ScreenLockRootComponent"):
                if missing is None:
                    missing = now
                elif now - missing >= 4:
                    raise RuntimeError("未确认小艺普通对话仍在前台，停止等待，不会重发。")
            else:
                missing = None
            time.sleep(0.19)
            continue
        missing = None
        row = locate(page, prompt, old)
        items = agentui.tail(page, prompt, old)
        if row:
            current = source(page, prompt, old)
            key = (current, tuple(row["b"]))
            if d.frame_clipped(page, row["b"]):
                previous = None
                if clipped_at is None:
                    clipped_at = now
                elif now - clipped_at >= 2.4:
                    if shifted or not d.navigation_window():
                        raise RuntimeError("生成图仍被裁切或界面变化，未把局部画面当作原图。")
                    view = by(page, "chat_page.chat_view")["b"]
                    x = (view[0] + view[2]) // 2
                    h = view[3] - view[1]
                    y1, y2 = (view[1] + int(h * p) for p in (0.64, 0.44))
                    if row["b"][1] <= view[1] + 1:
                        y1, y2 = y2, y1
                    d.ui("swipe", x, y1, x, y2, 1500)
                    shifted = True
                    clipped_at = None
                time.sleep(0.2)
                continue
            if current and key == previous:
                if not d.navigation_window():
                    raise RuntimeError("取图时小艺失去前台。")
                snap = d.screen()
                try:
                    after = d.page()
                    ref = locate(after, prompt, old)
                    if (
                        not ref
                        or not matches(current, after)
                        or ref["b"] != row["b"]
                        or d.frame_clipped(after, ref["b"])
                        or not inside(ref["b"], [0, 0, *snap.size])
                        or not d.navigation_window()
                    ):
                        previous = None
                        continue
                    image = snap.crop(ref["b"])
                finally:
                    snap.close()
                if not quality.has_detail(image):
                    image.close()
                    previous = None
                    time.sleep(0.35)
                    continue
                d.image_proof = dict(
                    channel="chat",
                    new_prompt=True,
                    stable_preview=True,
                    attachment=False,
                    new_turn=d.plain_sent,
                    same_window=True,
                    source_rechecked=d.plain_sent == 2,
                    checks=3,
                    scrolled=shifted,
                )
                d.plain_source = current
                return after, image, time.monotonic() - start, charge(agentui.tail(after, prompt, old))
            previous = key
        else:
            previous = None
            response = agentui.declined(items)
            if response and response == declined and first_text is not None and now - first_text >= 5:
                d.no_image = response
                return page, None, now - start, charge(items)
            if response != declined:
                declined = response
                first_text = now
        bank = getattr(d, "experience", None)
        time.sleep(0.15 if row else bank.interval("image", now - start) if bank else 0.42)
    raise RuntimeError("未取得可对应本轮指令的完整图片，未自动重发。")
