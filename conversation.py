"""Trusted per-run preparation, outside the model's vocabulary and the saved case format."""

import re
import time

from device import APP, bundle, by, inside

ACTIONS = {"clear_context": "清除上下文", "delete_history": "删除对话记录"}
PROMPTS = {
    "clear_context": ("清除上下文", "清空上下文", "清除当前对话上下文"),
    "delete_history": (
        "删除对话记录",
        "删除全部对话记录",
        "删除所有对话记录",
        "删除当前对话记录",
        "删除与小艺的对话记录",
    ),
}
ALLOWED = {
    "clear_context": ("确定", "确认", "清除", "清除上下文"),
    "delete_history": ("确定", "确认", "删除", "删除对话记录"),
}
SUCCESS = {
    "clear_context": ("清除上下文成功", "上下文已清除", "已清除上下文", "上下文清除成功", "已清空上下文"),
    "delete_history": (
        "删除对话记录成功",
        "对话记录已删除",
        "已删除对话记录",
        "对话记录删除成功",
        "暂无对话记录",
    ),
}


def options(body):
    """Only explicit operator settings on the execution request can opt in."""
    for key in (*ACTIONS, "confirm_delete_history"):
        if key in body and type(body[key]) is not bool:
            raise ValueError("会话准备选项须为布尔值。")
    if body.get("delete_history") and body.get("confirm_delete_history") is not True:
        raise ValueError("删除小艺对话记录可能无法恢复，请在本次执行中单独确认。")
    return {k: True for k in ACTIONS if body.get(k)}


def _one(items):
    return items[0] if len(items) == 1 else None


def _app(n):
    return n.get("owner") == APP and n.get("enabled") not in (False, "false")


def _clickable(n):
    return _app(n) and n.get("clickable") in ("true", True) and n.get("type") == "Button"


def _text(a, s):
    return [n for n in a if _app(n) and n.get("type") == "Text" and n.get("text") == s]


def _ready(a):
    box = by(a, "id_text_input")
    return (
        bundle(a, APP)
        and box
        and _app(box)
        and not box.get("text")
        and not any(
            by(a, k)
            for k in (
                "send_hot_area",
                "summary_cell_image",
                "summary_cell_loading_progress",
                "chat_page.content_view.plus",
                "ScreenLockRootComponent",
            )
        )
    )


def menu_button(a):
    """Identify the menu by parent, sibling and role, never by a remembered tap position."""
    if not _ready(a) or not by(a, "ChatTitleBar"):
        return None
    row = _one([n for n in a if _app(n) and n.get("id") == "ChatTitleMenu" and n.get("type") == "Row"])
    if not row or not inside(row["b"], by(a, "ChatTitleBar")["b"]):
        return None
    children = sorted((n for n in a if _clickable(n) and inside(n["b"], row["b"])), key=lambda n: n["b"][0])
    if len(children) != 3 or children[1].get("id") != "title_bar.broadcastType.icon":
        return None
    if children[-1].get("id") not in ("", None, "MoreMenu") or children[-1].get("text"):
        return None
    if not (children[0]["b"][2] <= children[1]["b"][0] and children[1]["b"][2] <= children[2]["b"][0]):
        return None
    return children[-1]


def _panel(a):
    return (
        bundle(a, APP)
        and by(a, "HdsTitleBar")
        and by(a, "MoreMenu")
        and not by(a, "id_text_input")
        and sum(bool(_text(a, s)) for s in ("创建新话题", "搜索对话记录", "授权管理", "唤醒与对话")) >= 2
    )


def setting(a, action):
    if not _panel(a) or any(n.get("type") in ("Dialog", "AlertDialog", "CustomDialog") for n in a):
        return None
    name = _one(_text(a, ACTIONS[action]))
    if not name:
        return None
    scroll = _one(
        [n for n in a if _app(n) and n.get("type") in ("Scroll", "List") and inside(name["b"], n["b"])]
    )
    if not scroll:
        return None
    target = _one(
        [n for n in a if _clickable(n) and inside(name["b"], n["b"]) and inside(n["b"], scroll["b"])]
    )
    if not target or any(
        m is not name and m.get("type") == "Text" and m.get("text") and inside(m["b"], target["b"])
        for m in a
    ):
        return None
    return target


def confirmation(a, action):
    if not bundle(a, APP):
        return None
    dialog = _one([n for n in a if _app(n) and n.get("type") in ("Dialog", "AlertDialog", "CustomDialog")])
    if not dialog:
        return None
    children = [n for n in a if _app(n) and inside(n["b"], dialog["b"])]
    texts = [
        n.get("text", "").strip() for n in children if n.get("type") in ("Text", "Button") and n.get("text")
    ]
    if not any(t == "取消" for t in texts):
        return None
    if any(
        re.search(
            r"账户|账号|所有设备|其他设备|其它设备|云端|跨设备|全部应用|记忆|支付|授权|权限|退出|同步删除",
            t,
        )
        for t in texts
    ):
        return None
    prompts = [
        re.sub(r"(吗|么)?[？?。]?$", "", re.sub(r"^(是否|确定|确认|要不要)(要|将)?", "", t)) for t in texts
    ]
    if not any(t in PROMPTS[action] for t in prompts):
        return None
    if action == "clear_context" and any(
        re.search(r"删除|清空.*记录", x) and not re.search(r"不[会将]?删除", x) for x in texts
    ):
        return None
    buttons = [n for n in children if _clickable(n)]

    def has(n, words):
        return n.get("text") in words or any(
            t.get("type") == "Text" and t.get("text") in words and inside(t["b"], n["b"]) for t in children
        )

    if len(buttons) != 2 or len([b for b in buttons if has(b, ("取消",))]) != 1:
        return None
    return _one([b for b in buttons if has(b, ALLOWED[action]) and not has(b, ("取消",))])


def _notice(a, action):
    return any(
        n.get("owner") == APP
        and n.get("text", "").strip("。！! ") in SUCCESS[action]
        and (
            n.get("type") in ("Toast", "Text")
            and not str(n.get("id", "")).startswith(("human_", "stream", "chat_item"))
        )
        for n in a
    )


def _has_dialog(a):
    return any(n.get("type") in ("Dialog", "AlertDialog", "CustomDialog") for n in a)


def _messages(a):
    return any(
        str(n.get("id", "")).startswith(
            (
                "human_text_card.",
                "chat_item.build.stream_text",
                "image_upload_card.",
                "chat_item.build.feedback",
            )
        )
        for n in a
    )


def _scroll(d, a):
    scroll = _one(
        [n for n in a if _app(n) and n.get("type") in ("Scroll", "List") and n["b"][3] - n["b"][1] > 450]
    )
    if not scroll or not _panel(a):
        raise RuntimeError("无法唯一定位小艺设置列表，未执行清理。")
    x, y, r, b = scroll["b"]
    mid = (x + r) // 2
    d.ui("swipe", mid, y + (b - y) * 8 // 10, mid, y + (b - y) * 21 // 100, 2400)
    time.sleep(0.28)
    return d.until(lambda page: _panel(page), "小艺设置列表已切换，未执行清理。", 3)


def reset(d, a, action):
    name = ACTIONS[action]
    button = menu_button(a)
    if not button:
        raise RuntimeError("无法确认小艺标题菜单或存在草稿，已停止。")
    had_messages = _messages(a)
    d.check()
    d.tap(button)
    a = d.until(_panel, "未能核对小艺信息页，未执行清理。", 4)
    for _ in range(2):
        if setting(a, action):
            break
        if _text(a, name):
            break
        a = _scroll(d, a)
    target = setting(a, action)
    if not target:
        raise RuntimeError("无法唯一确认「" + name + "」入口，未点击。")
    # Re-read just before the irreversible boundary and reject stale or moving rows.
    fresh = d.page()
    latest = setting(fresh, action)
    if not latest or latest["b"] != target["b"] or _notice(fresh, action):
        raise RuntimeError("会话操作入口尚未稳定，未点击。")
    d.check()
    d.log("已核对小艺原生入口 · " + name)
    d.tap(latest)

    def changed(z):
        return bundle(z, APP) and (_has_dialog(z) or _notice(z, action) or _ready(z))

    a = d.until(changed, "未能确认「" + name + "」的结果，不重复点击，停止本次测试。", 4)
    if _has_dialog(a):
        yes = confirmation(a, action)
        if not yes:
            raise RuntimeError("确认框范围或文案不明，未点击确认，未发送测试。")
        more = d.page()
        now = confirmation(more, action)
        if not now or now["b"] != yes["b"]:
            raise RuntimeError("确认按钮已变化，未点击确认。")
        d.check()
        d.tap(now)
        a = d.until(
            lambda z: (
                bundle(z, APP) and not _has_dialog(z) and (_notice(z, action) or _ready(z) or _panel(z))
            ),
            "无法确认会话操作完成，停止本次测试。",
            4,
        )
    proof = _notice(a, action)
    if _panel(a):
        d.ui("keyEvent", "Back")
        a = d.until(_ready, "未能回到小艺空输入框，未发送测试。", 4)
    if not _ready(a):
        a = d.until(_ready, "未能回到小艺输入页，已停止。", 4)
    stable = d.page()
    if not _ready(stable) or _has_dialog(stable):
        raise RuntimeError("小艺对话未稳定，未发送测试。")
    if action == "delete_history" and had_messages and not _messages(a) and not _messages(stable):
        proof = True
    if not (proof or _notice(stable, action)):
        raise RuntimeError("无法证实「" + name + "」已完成。操作可能已生效，未自动重试，未发送测试。")
    return stable
