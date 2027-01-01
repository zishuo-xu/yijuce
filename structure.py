"""Reject only proven violations of explicit, whole-answer contracts.

No expected content comes from the planner. Valid structure cannot prove
meaning. Examples, ambiguous scopes and unsupported forms go to the grader.
"""

from __future__ import annotations

import json
import math
import re

import output_rules

_NUM = {c: i + 1 for i, c in enumerate("一二三四五六七八九十")}
_NUM["两"] = 2
_SPLIT = re.compile(r"[^，,。！!？?；;：:\n]+")
_COUNT = re.compile(
    r"^\s*(?:(?:请让小艺|请小艺|让小艺|请你|请它|请|务必|必须|严格|要求|最终|本轮|整个|完整|验收时要求)\s*){0,5}"
    r"(?:(?:只|仅)(?:能|可|需|准|允许)?(?:给出|给|返回|回复|输出|回答|写出|写|答)|"
    r"(?:答复|回复|回答|输出|结果)(?:必须|严格|恰好|正好)?(?:只有|只能有|仅有|限于|仅限|为|是)|"
    r"(?:只|仅)?(?:用|以))\s*(?P<n>[1-9一二两三四五六七八九十])\s*(?P<unit>行|句话|句)"
    r"(?=\s*(?:$|概括|总结|复述|回复|说明|回答|作答|介绍|解释|描述|归纳|写出|给出|表达|呈现|概述|展示|转述|讲清|阐述|文字$))"
)
# A directive may scope the whole output through a quoted transformation.
# Only a single source followed by an explicit count qualifies. Treat the
# quoted payload as data, even when it contains competing instructions.
_TRANSFORM = re.compile(
    r"^\s*(?:(?:请|帮我|麻烦|小艺|让小艺|要求小艺|请你|为我)\s*){0,4}"
    r"(?:把|将)\s*□{3,1202}\s*(?P<rule>(?:改写|重写|缩写|精简|概括|压缩|改|写|整理|翻译|译|润色)"
    r"(?:为|成)\s*(?P<n>[1-9一二两三四五六七八九十])\s*(?P<unit>句话|句|行))"
    r"(?:[\u3400-\u9fff]{0,24}(?:请求|提醒|问候|问候语|通知|邀请|文案|话|答复|回复|表达|句子|短句|句|口号|说明|文字|标题|译文|祝福|祝福语|留言|评论|简介|建议|介绍|摘要|总结))?\s*$"
)
_EXTRA = re.compile(
    r"还[需应要得]|另[加写有给附]|并(?:附|加|给|答|写|列|补|作|出|说明|解释)|除此|以及|再(?:请|用|加|写|给|提|说|向|列|解释|说明|输出|补充|回答|问|附)|"
    r"然后|接着|分别|多[种个条版]|每[句行条]|各[写自给]|附[上带加]|允许|不限|任选|至少|至多|[两二三四五六七八九十\d]+(?:份|个版本|种|版)|或|例[子如]"
)
_KEY = re.compile(
    r"(?:唯一(?:的)?(?:字段|属性|键名|键)(?:为|是)?\s*|"
    r"(?:对象|回复|结果)(?:必须|中|里)?(?:只能有|只有|仅有|只允许有|仅允许有|仅包含|只能包含|只包含)\s*)"
    r"(?P<key>[A-Za-z_][A-Za-z0-9_]{0,59})(?![A-Za-z0-9_.-])"
)
_KIND = re.compile(
    r"^\s*(?:这?一(?:个|项)(?:字段|属性|键))?\s*(?:的?值)?(?:必须|应该|应当|应|需|须)?(?:是|为)\s*"
    r"(?:一个|一组|合法的?|有效的?|JSON\s*){0,3}(?P<type>整数|布尔值|布尔型|字符串|对象|数组|数字|数值)"
    r"(?=\s*(?:$|[，,。!！?？;；:\n]))"
)
_OPT = re.compile(
    r"可选|可以|允许不|不(?:要求|需要|必|用|必然|一定|应当|能|得|可|要)|(?:避免|别|无须|无需|未)只|例如|例句|示例|任选|或|如果|否则|假如|假设|分别|每[个段条句项]|最[少多]|至少|至多|可用|建议|不超过|后的解释"
)
_TYPES = {
    "整数": (int,),
    "布尔值": (bool,),
    "布尔型": (bool,),
    "字符串": (str,),
    "数组": (list,),
    "对象": (dict,),
    "数字": (float, int),
    "数值": (float, int),
}
_END = re.compile(r"[。？！!?]+")
_PAIRED = re.compile(
    r'“[^“”\n]*”|「[^「」\n]*」|『[^『』\n]*』|‘[^‘’\n]*’|"[^"\n]*"|（[^（）\n]*）|\([^()\n]*\)'
)


def sentence_count(answer):
    """Conservative boundaries. Avoid splitting abbreviations, quotes and decimals."""
    if (
        not answer
        or len(answer) > 8192
        or any(s in answer for s in ("…", "~~~", chr(96) * 3, "<br", "http://", "https://"))
    ):
        return None
    reduced = _PAIRED.sub("内文", answer.strip())
    if re.search(r"[“”‘’「」『』()（）\[\]{}\"]|(?<!\d)\.|\.(?!\d)", reduced):
        return None
    pieces = [s.strip() for s in _END.split(reduced) if s.strip()]
    if not pieces or any(not re.search(r"[a-zA-Z0-9\u3400-\u9fff]", s) or "\n" in s for s in pieces):
        return None
    return len(pieces)


def _failure(kind, source, detail):
    return dict(kind=kind, source=source, ok=False, label=detail, detail=detail)


def _count_rule(goal):
    restrictions = []
    first = _SPLIT.match(goal)
    if first and (change := _TRANSFORM.fullmatch(first[0])):
        tail = goal[first.end() :]
        if not (
            _OPT.search(first[0])
            or _EXTRA.search(goal)
            or re.search(
                r"另|同时|先|各|还可|接下|额外|补充|附言|再加|还需|两版|(?:多|几)条|写出|写下|给出|列出|添加|解释原因|阐述|提供|多写|自由发挥",
                tail,
            )
        ):
            value = change["n"]
            n = int(value) if value.isdigit() else _NUM[value]
            restrictions.append((change["rule"], n, change["unit"] == "行"))
    for part in _SPLIT.finditer(goal):
        clause = part[0]
        m = _COUNT.match(clause)
        if not m or _OPT.search(clause):
            continue
        prefix = goal[: part.start()]
        if re.search(
            r"例如|可选|举例|^例$|允许|示例|分(?:别|段|成)|第[一二三四1-4][段部条]|先.{1,60}[，,。]", prefix
        ):
            continue
        if re.search(
            r"(?:然后|并且|再|接着|附上|额外|补充|以外|另写|另外|还要|每一|各自|同时|也要|也需|并(?:列出|给出|说明|写|解释|附|提供|输出))",
            goal[part.start() + m.end() :],
        ):
            continue
        value = m["n"]
        n = int(value) if value.isdigit() else _NUM[value]
        restrictions.append((m[0].strip(), n, m["unit"] == "行"))
    return restrictions[0] if len(restrictions) == 1 else None


def _object_rule(goal, answer):
    if not re.search("JSON", goal, re.I) or not answer.lstrip().startswith("{") or _OPT.search(goal):
        return None
    found = list(_KEY.finditer(goal))
    if len(found) != 1:
        return None
    m = found[0]
    prefix = goal[: m.start()]
    if re.search(
        r"输入(?:中|的)?|给定|原始|原来|原有|新增|添加|素材|举例|假定|(?:下列|以下)(?:的)?\s*(?:JSON|对象)|原对象|嵌套|子对象",
        goal,
    ):
        return None
    if not re.search(
        r"(?:返回|给出?|答复|输出|回复|整理为|转(?:换|化)?为|写成|生成|结果|答案|验收|必须|要求)[^。！？]{0,42}JSON|^\s*JSON\s*对象",
        prefix + m[0],
        re.I,
    ):
        return None
    if re.search(
        r"(?:是否有|有无|有没有|举例|示例|例如|讨论|介绍|解释|比较|分析|没有|不含|不得有|不包含|新增|删除|移除|排除|不应有|不再有|不以|不是)\s*$",
        prefix,
    ):
        return None
    tail = goal[m.end() :]
    if re.match(r"\s*(?:和|与|以及|、|，还有|/|的子字段)", tail):
        return None
    try:
        obj = json.loads(
            answer, object_pairs_hook=output_rules._unique, parse_constant=output_rules._invalid
        )
    except (ValueError, RecursionError, OverflowError):
        return None
    if not isinstance(obj, dict):
        return None
    name = m["key"]
    if set(obj) != {name}:
        return _failure("keys", m[0], f"要求仅有字段 {name}，实际字段集合不符。")
    kind = _KIND.match(tail)
    if not kind:
        return None
    value = obj[name]
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if type(value) not in _TYPES[kind["type"]]:
        return _failure("value_type", m[0] + kind[0], f"字段 {name} 的 JSON 类型不符合要求。")
    return None


# A positive, stand-alone *final* output contract. Count glyphs only for
# alphabets where a character is unambiguous. Keep source material, ranges,
# examples, optional forms and mixed formats in the semantic path.
_WIDTH = re.compile(
    r"(?:请|务必|最终|严格|本轮|要求|请你){0,3}(?:只|仅)(?:能|准|需|可)?"
    r"(?P<verb>给出|输出|回复|写出|返回|回答|给|写|答|用|以)\s*"
    r"(?P<n>[1-9][0-9]?|[一二两三四五六七八九十])\s*(?:个|位)\s*"
    r"(?P<kind>(?:阿拉伯|纯)?数字|(?:大写|小写)?(?:英文|英语)字母|汉字)"
    r"(?P<target>(?:表示|给出|写出|作答|回答|输出|回复|呈现|显示|返回)(?:[\u3400-\u9fff]{0,8})?)?"
)
_WIDTH_TYPES = {
    "数字": r"[0-9]",
    "英文字母": r"[A-Za-z]",
    "大写英文字母": r"[A-Z]",
    "小写英文字母": r"[a-z]",
    "汉字": r"[\u3400-\u4dbf\u4e00-\u9fff]",
}


def fixed_width(goal):
    if not isinstance(goal, str) or not 1 <= len(goal) <= 1200:
        return None
    masked = output_rules._QUOTES.sub(lambda m: "□" * len(m[0]), goal)
    if (
        _OPT.search(masked)
        or _EXTRA.search(masked)
        or output_rules._MATERIAL.search(masked)
        or re.search(
            r"比如|例句|先给|多行|翻译这|格式示范|假如|要是|条件是|要不要|不应|假定|第[二三四2-4]轮|再问|追问|可以|也要|另给|而且|分别",
            masked,
        )
    ):
        return None
    clause = re.split(r"[，,。！？!?；;\n]", masked.strip().rstrip("。.!！ \t"))[-1].strip()
    match = _WIDTH.fullmatch(clause)
    if not match or clause not in goal:
        return None
    target = match["target"] or ""
    if (match["verb"] in ("用", "以")) != bool(target) or re.search(
        r"以及|附|加|然后|并|再|如何|的|为例|其中|不|每|各|前缀|后缀|部分|第|和|与|可", target
    ):
        return None
    raw = match["n"]
    n = int(raw) if raw.isascii() else _NUM[raw]
    kind = match["kind"].replace("阿拉伯", "").replace("纯", "").replace("英语", "英文")
    if kind not in _WIDTH_TYPES or n > 64:
        return None
    return clause, n, kind


def width_violation(goal, answer):
    rule = fixed_width(goal)
    if not rule or not isinstance(answer, str) or not 1 <= len(answer) <= 65536:
        return None
    source, n, kind = rule
    value = answer.strip()
    if re.fullmatch(_WIDTH_TYPES[kind] + "{" + str(n) + "}", value):
        return None
    # Delegate alternative decimal scripts and uncommon Han characters.
    if (
        kind == "数字"
        and not value.isascii()
        and (value.isdecimal() or re.fullmatch(r"[〇零一二三四五六七八九十百千万两]+", value))
    ):
        return None
    if kind == "汉字" and any(ord(c) > 0xFFFF or 0xF900 <= ord(c) <= 0xFAFF for c in value):
        return None
    return _failure("width", source, f"整条回复只能包含 {n} 个{kind}，实收 {len(value)} 个字符。")


def violation(task, answer):
    if (
        not isinstance(task, str)
        or not 1 <= len(task) <= 1200
        or not isinstance(answer, str)
        or not 1 <= len(answer) <= 65536
    ):
        return None
    # Blank quotations without fusing separate clauses.
    masked = output_rules._QUOTES.sub(lambda m: "□" * len(m[0]), task)
    masked = output_rules._MATERIAL.split(masked, maxsplit=1)[0]
    if re.search(r"比如|示例|例如|如果|否则|假如|任选|可选|要是|只需复述原文|逐句翻译|每条要求", masked):
        return None
    if invalid := width_violation(task, answer):
        return invalid
    rule = _count_rule(masked)
    if rule:
        source, n, lines = rule
        num = sum(bool(s.strip()) for s in answer.splitlines()) if lines else sentence_count(answer)
        if num is not None and num != n and source in task:
            unit = "个非空行" if lines else "句"
            return _failure(
                "lines" if lines else "sentences",
                source,
                f"完整答复要求 {n} {unit}，实际识别为 {num} {unit}。",
            )
    result = _object_rule(masked, answer)
    return result if result and result["source"] in task else None
