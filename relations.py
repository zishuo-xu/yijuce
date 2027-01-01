"""Measure relations on two task-local answers without declaring either correct.

All observations are computed from the actual answers. The planner supplies
neither a program to run nor a reference output. Unknown encodings are skipped.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from fractions import Fraction

import structure

_NUMBER = re.compile(r"[+-]?(?:\d{1,48}(?:\.\d{1,32})?|\.\d{1,32})", re.ASCII)


def _unique(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError
        obj[key] = value
    return obj


def _illegal(_):
    raise ValueError


def _parse(text):
    if not text or text[0] not in "[{":
        return None

    def number(s):
        if not _NUMBER.fullmatch(s):
            raise ValueError
        return Fraction(s)

    try:
        return json.loads(
            text, object_pairs_hook=_unique, parse_int=number, parse_float=number, parse_constant=_illegal
        )
    except (ValueError, RecursionError):
        return None


def _typed(value):
    """Do not let Python conflate true with 1 or false with zero."""
    if isinstance(value, dict):
        return ("object", tuple(sorted((k, _typed(v)) for k, v in value.items())))
    if isinstance(value, list):
        return ("array", tuple(_typed(v) for v in value))
    return (type(value).__name__, value)


def measure(previous, current):
    if any(not isinstance(x, str) or not x.strip() or len(x) > 8192 for x in (previous, current)):
        return {}
    before, after = previous.strip(), current.strip()
    result = {"same_trimmed_text": before == after}
    if _NUMBER.fullmatch(before) and _NUMBER.fullmatch(after):
        x, y = Fraction(before), Fraction(after)
        result.update(delta=str(y - x), ratio=str(y / x) if x else None)
    if len(before) == len(after) and len(before) <= 160:
        result["same_characters_including_counts"] = Counter(before) == Counter(after)
        result["reversed_text"] = before[::-1] == after
    if positions := removed_positions(before, after):
        result["removed_positions_1based"] = positions
    a, b = _parse(before), _parse(after)
    if isinstance(a, (dict, list)) and type(b) is type(a):
        try:
            left, right = _typed(a), _typed(b)
        except RecursionError:
            return result
        result["same_json"] = left == right
        if isinstance(a, list):
            result["same_json_items_including_counts"] = Counter(left[1]) == Counter(right[1])
        else:
            x, y = dict(left[1]), dict(right[1])
            result.update(
                keys_added=len(y.keys() - x.keys()),
                keys_removed=len(x.keys() - y.keys()),
                changed_values=sum(x[k] != y[k] for k in x.keys() & y.keys()),
            )
    return result


# Only a small, closed sub-language of position-preserving operations can
# disprove a requirement. Unknown operations still get measured differences.
_TOKEN = re.compile(r"[A-Za-z0-9]{1,64}")
_DROP = re.compile(
    r"(?:请|再|请再)?(?:在|从|把|将)?(?:刚才|上次|上一(?:轮|条|个|步)|前一(?:轮|条|个|步))"
    r"(?:给出|输出|得到|返回)?的?(?:结果|答案|回复|字符串|序列|输出|字符|数字|编号|回答)"
    r"(?:中|里|上|当中|的)?(?:把|将)?(?:去掉|删掉|移除|删除|去除|删去|拿掉|剔除)"
    r"(?P<where>(?:最)?中间(?:的)?(?:那)?一|正中(?:间)?(?:的)?一|首|头一|末|最后一|(?:倒数)?第(?:[1-9][0-9]?|[一二两三四五六七八九十]))"
    r"(?:位(?:数字|字母|字符)?|个(?:数字|字符|字母)|字符|字母)"
    r"(?:[，,。；;]?(?:(?:其余|剩下|其他)(?:的)?(?:字符|位|数字|字母)?(?:保持)?(?:原有|原来|原)?顺序(?:不变|保留)?|保持(?:其他|其余)?(?:字符)?(?:原有|原来|原)?顺序(?:不变)?|其他不变))?"
)


def removed_positions(before, after):
    """All positions explaining this edit, including duplicates. Never pick one arbitrarily."""
    if len(before) != len(after) + 1 or not _TOKEN.fullmatch(before) or not _TOKEN.fullmatch(after):
        return []
    return [i + 1 for i in range(len(before)) if before[:i] + before[i + 1 :] == after]


def position_violation(question, previous, answer):
    if not all(isinstance(x, str) and 1 <= len(x) <= 1200 for x in (question, previous, answer)):
        return None
    before, after = previous.strip(), answer.strip()
    if not _TOKEN.fullmatch(before) or not _TOKEN.fullmatch(after) or len(before) < 2:
        return None
    action = question.strip().rstrip("。.!！")
    if spec := structure.fixed_width(question):
        source, n, kind = spec
        if (
            n != len(before) - 1
            or not action.endswith(source)
            or not re.fullmatch(structure._WIDTH_TYPES[kind] + "+", before)
        ):
            return None
        action = action[: -len(source)].rstrip("，,；;。 ")
    if not (match := _DROP.fullmatch(action)):
        return None
    where = match["where"]
    size = len(before)
    if "中" in where:
        if not size % 2:
            return None
        index = size // 2 + 1
    elif where in ("首", "头一"):
        index = 1
    elif where in ("末", "最后一"):
        index = size
    else:
        raw = where.split("第")[-1]
        ordinal = int(raw) if raw.isascii() else structure._NUM[raw]
        index = size - ordinal + 1 if where.startswith("倒数") else ordinal
    if not 1 <= index <= size or index in removed_positions(before, after):
        return None
    return dict(
        kind="position",
        source=action,
        ok=False,
        label="顺序与位置",
        detail=f"上轮共 {size} 位，从左第 {index} 位是「{before[index - 1]}」。本轮结果与只移除该位不符。",
        index_1based=index,
        observed_positions=removed_positions(before, after),
    )
