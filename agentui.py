"""Locate an assistant by name and handle a changing RichEditor in the live chat."""

import os
import re
import shlex
import time

from device import APP, by, inside

COMPOSER = "visionStudio.imageStyleDialog.id_text_input"
FOCUSED = re.compile(r"photoStudio\.imageStyleDialog\.id_text_input\d*")


def owned(page):
    return [n for n in page if n.get("owner") == APP]


def one(items):
    return items[0] if len(items) == 1 else None


def on_agent(page, name):
    app = owned(page)
    title = one([n for n in app if n.get("id") == "agentName"])
    return bool(
        title
        and one(
            [
                n
                for n in app
                if n.get("type") == "Text" and n.get("text") == name and inside(n["b"], title["b"])
            ]
        )
    )


def agent_entry(page, name):
    app = owned(page)
    heads = [n for n in app if n.get("text") == "智能体" and n.get("type") == "Text"]
    rows = [
        n
        for n in app
        if n.get("type") == "ListItem"
        and n.get("clickable") == "true"
        and any(n["b"][1] >= h["b"][3] for h in heads)
    ]
    icons = [n for n in app if n.get("id") == "agentIcon"]
    names = [n for n in app if n.get("type") == "Text" and n.get("text") == name]
    return one(
        [
            n
            for n in names
            if any(
                inside(n["b"], r["b"]) and any(inside(icon["b"], r["b"]) for icon in icons) for r in rows
            )
        ]
    )


def field(page):
    return one(
        [
            n
            for n in owned(page)
            if n.get("type") == "RichEditor"
            and (n.get("id") == COMPOSER or FOCUSED.fullmatch(n.get("id", "")))
        ]
    )


def editing(page):
    ed = field(page)
    return ed if ed and ed.get("focused") == "true" and FOCUSED.fullmatch(ed.get("id", "")) else None


def has_attachment(page):
    app = owned(page)
    add = by(app, "send_area_add_button")
    if by(app, "summary_cell_image"):
        return True
    if add:
        strip = [
            n
            for n in app
            if n["type"] in ("Image", "CachedImage", "ImageSpan")
            and n["b"][1] >= add["b"][1]
            and n["b"][3] <= add["b"][3]
            and not inside(n["b"], add["b"])
        ]
        return bool(strip)
    return False


def send_button(page, prompt):
    app = owned(page)
    ed = editing(app)
    root = by(app, "ChatDialogPage_Panel_pushTalk")
    if (
        not ed
        or not root
        or not by(app, "send_area_add_button")
        or has_attachment(page)
        or ed["text"] != prompt
        or not inside(ed["b"], root["b"])
    ):
        return None
    return one(
        [
            n
            for n in app
            if n["type"] == "Stack"
            and n.get("clickable") == "true"
            and n.get("enabled") != "false"
            and n["b"][0] >= ed["b"][2]
            and inside(n["b"], root["b"])
        ]
    )


def primary_entry(page):
    """Resolve a single avatar-and-name row in the live sidebar, excluding chat text."""
    app = owned(page)
    bar = one([n for n in app if n.get("id") == "SideBarView"])
    if not bar:
        return None
    import surface

    # Hidden background rows can overlap the sidebar during animation.
    # Use ancestry whenever available. Never choose embedded message content.
    tree = any("_ancestors" in n for n in app)
    scoped = [
        n
        for n in surface.owned(app)
        if (not tree or any(k == "SideBarView" for _, k in n.get("_ancestors", ())))
        and inside(n["b"], bar["b"])
        and not surface.content(n)
    ]
    rows = [
        n
        for n in scoped
        if n.get("type") in ("ListItem", "Row")
        and n.get("clickable") == "true"
        and n.get("enabled") not in ("false", False)
    ]
    icons = [n for n in scoped if n.get("id") == "agentIcon"]
    labels = [n for n in scoped if n.get("type") == "Text" and n.get("text") == "小艺"]
    candidates = []
    for row in rows:

        def within(n):
            return inside(n["b"], row["b"])

        if sum(map(within, labels)) != 1 or sum(map(within, icons)) != 1:
            continue
        if any(
            within(n)
            and (
                n.get("type") in surface.MUTATING
                or (n.get("type") == "Text" and n.get("text") not in ("", "小艺"))
            )
            for n in scoped
        ):
            continue
        candidates.append(row)
    return one(candidates)


def to_primary(d, page):
    """From an identified specialist, restore the main conversation without touching its contents."""

    def safe(a):
        editor = field(a)
        if (
            not d.link
            or not on_agent(a, "小艺修图")
            or not editor
            or editor.get("text")
            or editing(a)
            or has_attachment(a)
            or d.focused_app() != "小艺"
            or d.active_app() != "小艺"
        ):
            raise RuntimeError("无法安全切换对话。请核对智能体、草稿、附件和前台窗口。")

    def arrived(a):
        return on_agent(a, "小艺") and by(owned(a), "id_text_input") and not by(owned(a), "SideBarView")

    safe(page)
    if not by(owned(page), "SideBarView"):
        d.log("从已确认的智能体返回小艺入口")
        d.ui("keyEvent", "Back")
        page = d.until(
            lambda a: arrived(a) or primary_entry(a), "返回后未确认普通对话或侧栏入口，未继续。", 5
        )
        if arrived(page):
            return page
        safe(page)
    row = primary_entry(page)
    if not row:
        raise RuntimeError("未在侧栏中确认唯一的小艺主入口，未点击。")
    d.log("从侧栏选择小艺主对话")
    d.tap(row)
    return d.until(arrived, "未确认小艺主对话标题和输入框。", 5)


def select(d, page, name):
    if not on_agent(page, name):
        if not agent_entry(page, name):
            if (
                not on_agent(page, "小艺")
                or not by(page, "id_text_input")
                or by(page, "id_text_input").get("text")
                or by(page, "send_hot_area")
                or by(page, "summary_cell_image")
            ):
                raise RuntimeError("未确认小艺的空白输入框，已保留现场。")
            back = by(owned(page), "backButton")
            menu = one(
                [
                    n
                    for n in owned(page)
                    if n["type"] == "Button"
                    and n.get("clickable") == "true"
                    and back
                    and inside(n["b"], back["b"])
                ]
            )
            if not menu:
                raise RuntimeError("未确认小艺智能体侧栏入口。")
            d.tap(menu)
            page = d.until(lambda a: agent_entry(a, name), "没有找到唯一的智能体列表项。", 4)
        d.tap(agent_entry(page, name))
        page = d.until(lambda a: on_agent(a, name) and field(a), "未确认智能体标题和输入框。", 7)
    ed = field(page)
    if not ed or ed["text"] or has_attachment(page):
        raise RuntimeError("智能体输入框有草稿、附图或状态不明确，未继续。")
    d.log("已核对会话标题 · " + name)
    return page


def fill(d, page, prompt, name):
    if os.getenv("XY_DISABLE_PASTE") == "1":
        raise RuntimeError("已禁用剪贴板输入。当前智能体没有已验证的其他输入方式，未填写或发送。")
    if not on_agent(page, name) or not field(page) or field(page)["text"] or has_attachment(page):
        raise RuntimeError("智能体窗口、草稿或附件状态发生变化。")
    # The full-screen composer hides old messages, so remember their IDs first.
    d.previous_user_ids = {
        n["id"] for n in owned(page) if n.get("id", "").startswith("human_text_card.build.text")
    }
    if not editing(page):
        d.tap(field(page))
        page = d.until(lambda a: on_agent(a, name) and editing(a), "未确认智能体编辑区域。", 5)
    ed = editing(page)
    if (
        ed["text"]
        or has_attachment(page)
        or not by(owned(page), "send_area_add_button")
        or d.focused_app() != "小艺"
    ):
        raise RuntimeError("智能体输入框已有内容或未确认无附件，停止填写。")
    d.log("仅输入文字，核对智能体与原话")
    d.check()
    if "successfully" not in d.shell("testhelper set-pastedata " + shlex.quote(prompt)).lower():
        raise RuntimeError("无法准备输入，未粘贴或发送。")
    d.check()
    d.link.act("triggerCombineKeys", 2072, 2038)
    return d.until(
        lambda a: on_agent(a, name) and send_button(a, prompt),
        "智能体指令或发送控件未通过核对，未发送。",
        5,
    )


def anchor_id(page, prompt, old):
    # Studio Image nodes can have an empty id. Bind to the unique user turn.
    anchors = [n for n in owned(page) if n.get("id", "").startswith("human_text_card.build.text")]
    if not anchors:
        return None
    n = anchors[-1]
    if n.get("text") == prompt and n["id"] not in old:
        return n["id"]
    return None


def tail(page, prompt, old):
    from device import turn_tail

    return turn_tail(owned(page), prompt, old)


MEDIA = "chat_item.build.vision_studio_media_result_card"
BILL = "chat_item.build.vision_studio_billing_tips_card"
RECEIPT = re.compile(r"(?:本次已消耗|实际消耗|已消耗)\s*\d+\s*积分")


def receipt(items):
    return next(
        (
            m.group(0)
            for n in items
            if n.get("id") == "billing_tips_text" and (m := RECEIPT.search(n.get("text", "")))
        ),
        None,
    )


def busy(items):
    return any(n.get("id", "").startswith("chat_page.stop_aigc_button") for n in items)


def complete(items):
    # Feedback buttons belong to the *preamble*, not to the image job.
    return (
        not busy(items)
        and any(n.get("id") == MEDIA for n in items)
        and bool(receipt(items) or any(n.get("id") == "chat_item.build.ChipsEventCard" for n in items))
    )


def declined(items):
    ids = {n.get("id") for n in items}
    if (
        busy(items)
        or ids.intersection({BILL, MEDIA})
        or not ids.intersection({"streamTextCard.build.thumbsup.button", "chat_item.build.feedback_card"})
    ):
        return None
    for n in items:
        if n.get("id") in (
            "chat_page.bottom_bar_overlay",
            "chat_item.build.ChipsEventCard",
            "chat_item.build.ChipsTextCard",
        ):
            break
        text = n.get("text", "")
        if n.get("type") == "Text" and re.search(
            r"请(?:您)?(?:先)?(?:上传|提供|选择).{0,9}(?:图片|照片|原图)|(?:无法|不能|暂不支持)(?:为您|为你)?(?:生成|编辑|修改|处理|识别)|(?:图片生成|生成图片|图片编辑|修图)失败|积分不足",
            text,
        ):
            return text[:220]
    return None


def image_card(page, prompt, old):
    items = tail(page, prompt, old)
    if not complete(items):
        return None
    stop = next(
        (i for i, n in enumerate(items) if n.get("id") == "chat_page.bottom_bar_overlay"), len(items)
    )
    items = items[:stop]
    card = one([n for n in items if n.get("id") == MEDIA])
    if not card:
        return None
    candidates = []
    for n in items[items.index(card) + 1 :]:
        if n.get("type") not in ("Image", "CachedImage"):
            continue
        x, y, r, b = n["b"]
        if min(r - x, b - y) >= 180 and inside(n["b"], card["b"]):
            candidates.append(n)
    return one(candidates)


def send(d, page, prompt, name):
    button = send_button(page, prompt)
    if not on_agent(page, name) or not button or d.focused_app() != "小艺":
        raise RuntimeError("智能体标题或待发送内容不符，未发送。")
    old = {n["id"] for n in owned(page) if n.get("id")} | getattr(d, "previous_user_ids", set())
    d.log("发送至当前智能体，等待本轮新图片")
    start = time.monotonic()
    d.tap(button)
    d.last_click = time.monotonic() - start
    d.no_image = None
    d.image_proof = None
    stable = None
    away = None
    previous_text = None
    first_text = 0
    while time.monotonic() - start < 150:
        d.check()
        page = d.page()
        now = time.monotonic()
        if not on_agent(page, name):
            if away is None:
                away = now
            if now - away > 4:
                raise RuntimeError("未确认仍在同一智能体对话，已停止且不会重发。")
            time.sleep(0.2)
            continue
        away = None
        row = image_card(page, prompt, old)
        items = tail(page, prompt, old)
        if row:
            x, y, r, b = row["b"]
            header = by(owned(page), "ChatTitleBar")
            bar = by(owned(page), "chat_page.bottom_bar_overlay")
            unclear = (header and y < header["b"][3] - 5) or (bar and b > bar["b"][1] + 5)
            uid = anchor_id(page, prompt, old)
            key = (uid, row["id"], row["b"])
            if uid and key == stable and not unclear:
                snap = d.screen()
                current = d.page()
                match = image_card(current, prompt, old)
                if (
                    match
                    and on_agent(current, name)
                    and anchor_id(current, prompt, old) == uid
                    and match["b"] == row["b"]
                    and match["id"] == row["id"]
                    and inside(row["b"], [0, 0, *snap.size])
                ):
                    d.image_proof = dict(agent=name, new_prompt=True, stable_preview=True, attachment=False)
                    d.source_marker = (prompt, old, uid)
                    return current, snap.crop(row["b"]), time.monotonic() - start, receipt(items)
            stable = key
        else:
            stable = None
            response = declined(items)
            if response and response == previous_text and now - first_text >= 5:
                d.no_image = response
                return page, None, time.monotonic() - start, None
            if response != previous_text:
                previous_text = response
                first_text = now
        bank = getattr(d, "experience", None)
        time.sleep(bank.interval("image", now - start) if bank and not row else (0.24 if row else 0.42))
    raise RuntimeError("未取得与本轮输入对应的完整图片，未重新发送。")
