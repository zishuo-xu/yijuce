"""Trusted layout and wording for Xiaoyi's native text translation surface.

This adapter describes the app's roles. It receives no coordinates and has
no connection to the phone. The shared field driver owns every interaction.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

import surface
from agentui import one
from device import inside

NAME = "小艺翻译"
MODE = "文本翻译"
INPUT_ID = "text_input_area"
OUTPUT_ID = "text_area"
_SOURCE = "自动检测"
_TARGETS = {
    "中文": "中文 (简体)",
    "简体中文": "中文 (简体)",
    "中文简体": "中文 (简体)",
    "英语": "英语",
    "英文": "英语",
    "德语": "德语",
    "泰语": "泰语",
    "法语": "法语",
    "日语": "日语",
    "韩语": "韩语",
    "西班牙语": "西班牙语",
    "俄语": "俄语",
    "意大利语": "意大利语",
    "葡萄牙语": "葡萄牙语",
}
_TARGETS.update({x: x for x in ("英语 (美国)", "英语 (英国)", "中文 (繁体)")})
_PAIRS = re.compile(r'「([^「」\n]+)」|“([^“”\n]+)”|『([^『』\n]+)』|"([^"\n]+)"|‘([^‘’\n]+)’')
_TARGET_PATTERN = "|".join(map(re.escape, sorted(_TARGETS, key=len, reverse=True)))
_VERB = r"(?:翻译成|翻译为|译成|译为|翻成|翻译到)"
_REQUEST = re.compile(r"小艺翻译(?:.{0,24}文本翻译|智能体|(?:里面|里|中|内)(?=[，,：:请把将输入翻译□]))")
_CONTEXT = (
    rf"^(?:请|帮我|麻烦|先|在小艺里|在小艺中|打开小艺|使用|用|打开|进入|去|在|到|，|,){{0,7}}"
    rf"(?:智能体)?{NAME}"
    # Omitting the mode is valid only for an explicit in-app destination.
    rf"(?:(?:智能体)?(?:里面|中|里|内|的|，|,|用|使用|进入|打开|选择|切到){{0,5}}{MODE}"
    rf"|智能体|里面|中|里|内)"
    rf"(?:里面|中|里|内|页面|功能|，|,|请|帮我|把|将|输入|以下|这句|这句话|原文|：|:){{0,8}}"
)
_END = r"(?=[，,。；;！!]|并|然后|再|核对|验证|检查|确认|$)"
_ENTRY = re.compile(
    rf"{_CONTEXT}□[，,。]?(?:将其|把它|请|并|再)?{_VERB}"
    rf"(?P<target>{_TARGET_PATTERN}){_END}"
)
_TARGET_FIRST = re.compile(
    rf"{_CONTEXT}{_VERB}(?P<target>{_TARGET_PATTERN})[，,:：]?(?:原文(?:为|是)?[：:]?)?□{_END}"
)
_ASSERT = re.compile(
    r"(?:并|然后|再|请|同时)?(?:核对|确认|验证|判断|验收|检查|核验)(?P<what>[^。；;！？!?]{1,120})"
)
_CLOSE = re.compile(
    r"(?:[，,。；;]*(?:再|最后|然后|并|完成后)?(?:返回|回到)(?:小艺)?(?:普通对话|主对话|对话))?[。！!]*$"
)
_EXTRA = re.compile(
    r"切换|修改|设置|发送|提交|粘贴|打开|清空|清除|删除|点击|点开|选图|附图|截屏|识屏|进入|朗读|播放|麦克风|语音|历史|收件|提醒|不要验|无需验|如果|假如|或者|否则|□|不(?:需|用|要)?返回"
)
_UNSAFE = re.compile(
    r"[\x00-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2066-\u2069]|密码|验证码|口令|https?://|\b(?:sk-|ghp_)\w{10,}",
    re.I,
)


def _unquoted(text):
    return _PAIRS.sub(lambda m: m[0][1:-1] if m[0][1:-1] in (NAME, MODE) else "□", text)


def requested(text):
    if not isinstance(text, str):
        return False
    # Quoted examples in ordinary questions never grant authority to open a mode.
    return bool(_REQUEST.search(re.sub(r"\s+", "", _unquoted(text))))


def needs_source(task):
    if not requested(task):
        return False
    return bool(re.search(_VERB, _unquoted(task)) or _UNSAFE.search(task))


def resolve(task):
    """Bind the exact source and direction. No model-generated input can enter a form."""
    if not isinstance(task, str) or not 1 <= len(task) <= 1200 or "□" in task or not requested(task):
        return None
    sources = []

    def mark(m):
        word = m[0][1:-1]
        if word in (NAME, MODE) and not sources:
            return word
        sources.append(word)
        return "□"

    shell = _PAIRS.sub(mark, task)
    compact = re.sub(r"\s+", "", shell).replace("英语(", "英语 (").replace("中文(", "中文 (")
    match = _ENTRY.match(compact) or _TARGET_FIRST.match(compact)
    if not match or len(sources) != 1:
        return None
    source = sources[0]
    if not source.strip() or source.strip() != source or len(source) > 360 or _UNSAFE.search(source):
        return None
    direction = match["target"]
    ending = compact[match.end() :]
    closing = _CLOSE.search(ending)
    if not closing or re.search(r"(?:不|别|无需|不用|禁止|不必|不要)(?:再|自动)?(?:返回|回到)", ending):
        return None
    clause = ending[: closing.start()].strip("，,。；;!！")
    if clause and (not _ASSERT.fullmatch(clause) or _EXTRA.search(clause)):
        return None
    criterion = f"结合原文，核对译文是否准确、完整，目标语言为{direction}。"
    if clause:
        criterion += clause + "。"
    return source, _TARGETS[direction], criterion


def under(n, key):
    return any(tag == key for _, tag in n.get("_ancestors", ()))


def in_host(n, host):
    return str(n.get("hostWindowId") or "") == host


def live(n):
    return n.get("enabled") not in (False, "false") and n.get("visible") not in (False, "false")


def tile(items, host):
    """Select only the label inside its sole actionable tile, ignoring floating shortcuts."""
    label = one(
        [
            n
            for n in items
            if n.get("type") == "Text" and n.get("text") == MODE and in_host(n, host) and live(n)
        ]
    )
    if not label:
        return None
    parents = [
        n
        for n in items
        if n.get("type") in ("Stack", "Button", "Row", "Column", "Flex")
        and live(n)
        and surface.yes(n.get("clickable"))
        and in_host(n, host)
        and inside(label["b"], n["b"])
    ]
    parent = one(parents)
    if not parent or not any(t == parent["type"] for t, k in label.get("_ancestors", ())):
        return None
    group = [n for n in items if inside(n["b"], parent["b"])]
    if not 1 <= sum(bool(x.get("text")) for x in group) <= 2:
        return None
    for x in group:
        if (
            x.get("type") in surface.MUTATING | surface.EDITORS
            or not in_host(x, host)
            or (x is not parent and surface.yes(x.get("clickable")))
            or any(x.get(k) and x[k] != MODE for k in ("accessibilityText", "description", "hint"))
        ):
            return None
    return label


@dataclass(frozen=True)
class View:
    host: str
    language: str
    text: str
    answer: str | None
    focused: bool
    bounds: tuple
    output_bounds: tuple


def snapshot(items, host, language):
    """Never treat a draft echo, dictionary chip, prompt label or loading text as the result."""
    f = one([n for n in items if n.get("type") in surface.EDITORS])
    if (
        not f
        or not in_host(f, host)
        or not live(f)
        or f["type"] != "TextArea"
        or f.get("id") != INPUT_ID
        or not under(f, "text_input_area_flex")
        or not under(f, "text_translate_page_grid")
        or f.get("value")
    ):
        return None

    def labels(role):
        return [
            n["text"]
            for n in items
            if n.get("type") == "Text" and n.get("text") and under(n, role) and in_host(n, host) and live(n)
        ]

    heading = [
        n
        for n in items
        if n.get("type") == "Text"
        and n.get("text") == MODE
        and under(n, "TranslateTitleComponent")
        and in_host(n, host)
        and live(n)
    ]
    if not one(heading) or labels("language_selector.build.select_target") != [language]:
        return None
    if any(
        n.get("id") in ("SideBarView", "send_hot_area", "id_text_input", "summary_cell_image")
        for n in items
    ):
        return None
    text = f.get("text")
    if not isinstance(text, str) or (not text and labels("origin_language_selector") != [_SOURCE]):
        return None
    if any(
        n.get("type") in ("LoadingProgress", "Progress", "BusyIndicator")
        and under(n, "text_translate_page_grid")
        for n in items
    ):
        return None
    matches = [n for n in items if n.get("id") == OUTPUT_ID]
    if len(matches) > 1:
        return None
    answer = None
    box = ()
    if matches:
        result = matches[0]
        if (
            result.get("type") != "Text"
            or not in_host(result, host)
            or not live(result)
            or not under(result, "text_area_column")
            or not under(result, "text_translate_page_grid")
        ):
            return None
        value = result.get("text")
        if not isinstance(value, str) or len(value) > 2200 or _UNSAFE.search(value):
            return None
        if value.strip():
            answer = value
            box = tuple(result["b"])
    return View(host, language, text, answer, surface.yes(f.get("focused")), tuple(f["b"]), box)


def back(items, host):
    return one(
        [
            n
            for n in items
            if n.get("type") == "Button"
            and under(n, "back_button")
            and not n.get("text")
            and live(n)
            and in_host(n, host)
            and surface.yes(n.get("clickable"))
        ]
    )
