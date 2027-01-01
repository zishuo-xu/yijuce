"""Bind a user goal to a capability and evidence, never a list of taps.

Execution authority for a document is supplied separately at run time. No
browser content, model suggestion or saved case can grant that authority.
"""

from __future__ import annotations

import re

import textpanel

DOC = "文档翻译"
NAME = textpanel.NAME
LANG = "中文 (简体)"
FORMAT = re.compile(
    r"(?<![A-Za-z])(?:Word|Excel|PDF|PPT|TXT|CSV|RTF|EPUB|ODT|HTML|Markdown|XML|JSON)(?![A-Za-z])", re.I
)
_FORBIDDEN = re.compile(
    r"权限|支付|购买|收费|扣费|扣款|订阅|积分|充值|登录|分享|改设置|修改设置|转发|发给|发送|删除|清空|清除|导出|保存|"
    r"下载|剪贴板|通讯录|私人|隐私|账号|密码|验证码|截图发|邮箱|聊天记录|切换语言|麦克风|摄像|拍照|语音|"
    r"多份|两份|两次|再次|重发|重试|重复提交|(?:不要|禁止|不必|不用|别|无需|不许)(?:去|进入|在|上传|提交|翻译|使用|打开|操作)|"
    r"改成|设置为|https?://|file:|[\\/]|[\x00-\x1f]|[.](?:docx?|pdf|pptx?|xlsx?)\b",
    re.I,
)
_NOT = (
    "仅能在指定的小艺翻译页面核对公开的格式说明，或提交一份本次明确提供的 Word 样文档并核对简体中文结果。"
)


def project(task):
    if not isinstance(task, str):
        return ""

    def public(m):
        s = m[0][1:-1]
        return s if s in {NAME, DOC} or FORMAT.fullmatch(s) else "□"

    return re.sub(r"\s+", "", textpanel._PAIRS.sub(public, task))


def requested(task):
    s = project(task)
    return NAME in s and (
        DOC in s
        or re.search(
            r"(?:翻译|译成|译为).{0,12}(?:文档|Word)|(?:文档|Word).{0,14}(?:译成|译为|翻译)", s, re.I
        )
    )


def contract(task, raw=None):
    if not requested(task):
        return None
    s = project(task)
    if (
        _FORBIDDEN.search(s)
        or "□" in s
        or len(s) > 560
        or not re.match(
            r"^(?:(?:帮我|请|麻烦|先|在小艺里|打开小艺，|去到|使用|用|前往|进入|打开|去|到|在|智能体|[，,]){0,9})小艺翻译",
            s,
        )
    ):
        raise ValueError(_NOT)
    if re.search(r"翻译(?:成|为|到)|译[成为到]|翻成|目标语言", s) and re.search(
        r"(?:翻译成|翻译到|翻译为|译[成到为]|翻成|目标语言(?:为|是)?)(?!简体中文|中文(?:简体)?(?![（(]繁体))",
        s,
    ):
        raise ValueError(_NOT)
    formats = list(dict.fromkeys(FORMAT.findall(s)))
    spec = bool(
        re.search(
            r"(?:是否|能否|有没有|查看|核对|检查|列出|确认|说明|格式).{0,12}(?:支持|格式|声明)|支持.{0,18}(?:格式|吗)",
            s,
        )
    )
    if spec:
        if (
            not formats
            or "支持" not in s
            or re.search(r"不支持|翻成|译成|译为|上传|提交|把这|并翻译|或|任选|至少一个", s)
        ):
            raise ValueError(_NOT)
    elif re.search(
        r"只读|只看|只查|是否有|有没有|入口|哪些|不提交|不上传|请问|在哪里|介绍|怎么|如何|支持|功能列表|繁体",
        s,
    ):
        raise ValueError(_NOT)
    elif (
        DOC not in s and not re.search(r"(?:文档|Word)(?:翻译|翻|译)(?:成|为|到)(?:简体)?中文", s, re.I)
    ) or not re.search(r"验证|测试|测一下|检查|翻译成|翻成|译成|译为|核对|提交|翻译这|翻译一下|翻译样", s):
        raise ValueError(_NOT)
    steps = [["open", "小艺"], ["objective", NAME, DOC]]
    if not spec:
        steps.append(["submit", "document"])
    kind = "formats" if spec else "document"
    steps.append(["verify", kind, task])
    if raw is not None and (raw.get("steps") != steps or raw.get("scope") not in (None, "native")):
        raise ValueError(_NOT)
    return dict(
        steps=steps,
        scope="native",
        native=True,
        destination=NAME,
        turns=int(not spec),
        uses_image=False,
        navigation=True,
        mode=kind,
        formats=formats if spec else [],
        screen=None if spec else "document",
        prompt=DOC,
        expect=task,
    )
