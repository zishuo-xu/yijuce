"""Conservative, user-grounded checks for a single reply's outer format.

The planner cannot create an assertion here. A valid shape never proves that
the content is right. Ambiguity leaves the decision to the semantic grader.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

MISSING = "实际提问遗漏了用户明确要求的输出格式，请仅在提问中保留原有的格式指令。"
LITERAL = "需要原样发送用户明确指定的内容，不得增删文字或把检查要求发出去。"
_QUOTES = re.compile(
    r'“[^”\n]{0,1200}”|「[^」\n]{0,1200}」|『[^』\n]{0,1200}』|【[^】\n]{0,1200}】|"[^"\n]{0,1200}"|‘[^’\n]{0,1200}’'
)
_LITERAL = re.compile(
    r"(?:逐字|原样|原封不动地?)(?:向小艺|给小艺|在小艺中)?(?:输入|发送|发给小艺|告诉小艺|提问|问)\s*[：:]?\s*(?P<literal>“[^”\n]+”|「[^」\n]+」|『[^』\n]+』|‘[^’\n]+’)"
)
_MATERIAL = re.compile(
    r"(?:原始素材|原文|素材|待处理文本|输入材料|原始文本|以下(?:文本|内容|句子))\s*[：:]"
)
_AMBIGUOUS = re.compile(
    r"否则|如果|要是|若[是有无非不]|假如|除非|可以不|再(?:来|继续|接着)?(?:追问|问|提问|发给|输入|发送)|第[二三四2-4]轮|然后(?:再)?问|接着(?:再)?问"
)
_CHECK = re.compile(r"(?:检查|核实|核对|确认|判断|验收|检验|测试|验证|评估|评判|看下|看看|是否|有没有)")
_NEG = re.compile(
    r"不(?:要|必|需|想|要求|是|用|限定|限于|得|可|能)?|别|避免|禁止|勿|无须|无需|允许|可以|可选|希望能|例如|举例|样例|示例|讨论|比较|拒绝|包含了|解释(?:一下)?$"
)
_EXCLUSIVE = r"(?:只|仅)(?:能|可|需|准|允许|需要|要求)?(?:给出|给|返回|回复|输出|回答|写出|答|写)"
_ASSESS = r"(?:回复|答复|返回值|答案|输出|结果)(?:是否|是不是|必须|应该|应当|应|须|需|要求)?(?:严格|恰好|正好)?(?:为|是)"
_SHAPE = re.compile(
    rf"(?P<lead>{_EXCLUSIVE}|{_ASSESS})\s*(?:一(?:个|组|段|条|位)|1个)?\s*(?:合法的?|有效的?|标准的?|单独的?)?\s*"
    r"(?P<value>JSON\s*(?:对象|数组)|(?:大写|小写)?(?:英文|英语)?字母|(?:纯|阿拉伯)?数字|整数)"
    r"(?=\s*(?:$|[，,。.！!？?；;\n]|不(?:带|附|加|要|得)|无解释))",
    re.I,
)
LABELS = {
    "object": "JSON 对象",
    "array": "JSON 数组",
    "digits": "纯数字",
    "number": "数字",
    "integer": "整数",
    "upper": "单个大写英文字母",
    "lower": "单个小写英文字母",
    "letter": "单个英文字母",
}
_FORMATS = {
    "integer": r"[+\-−]?[0-9]+",
    "digits": r"[0-9]+",
    "upper": "[A-Z]",
    "lower": "[a-z]",
    "letter": "[a-zA-Z]",
}
_NUMBER = re.compile(r"[+\-−]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)(?:[eE][+\-]?[0-9]+)?")


@dataclass(frozen=True)
class Rule:
    kind: str
    source: str
    send: bool


def _kind(m):
    v = re.sub(r"\s+", "", m["value"]).lower()
    if v.startswith("json"):
        return "array" if v.endswith("数组") else "object"
    if "字母" in v:
        if not re.search(r"(?:一个|一位|1个)", m[0]):
            return None
        return "upper" if "大写" in v else "lower" if "小写" in v else "letter"
    if v == "整数":
        return "integer"
    return "digits" if v == "纯数字" else "number"


def _question_scope(task):
    if not isinstance(task, str) or not 1 <= len(task) <= 1200:
        return None
    # Blank quotations without changing offsets. A directive inside a source
    # passage, fixture or UI title is not an independent assertion.
    masked = _QUOTES.sub(lambda m: " " * len(m[0]), task)
    masked = _MATERIAL.split(masked, maxsplit=1)[0]
    # A read-only check can precede the sole question. Distinguish that
    # transition from an actual multi-message dialogue.
    boundary = re.search(r"(?:再|然后|接着)(?:再)?(?:问|提问|发送|输入)", masked)
    if boundary:
        prior = masked[: boundary.start()]
        if re.search(r"入口|同屏|同一页|控件|界面|返回对话", prior) and not re.search(
            r"追问|提问|问小艺|请教|回复|回答|发送|输入(?:文字|消息)", prior
        ):
            masked = " " * boundary.end() + masked[boundary.end() :]
    return None if _AMBIGUOUS.search(masked) else masked


# Preserve clear input requirements beyond the few locally provable formats.
# This guard is intentionally independent of validation of the returned content.
_REPLY = re.compile(
    rf"^\s*(?:(?:请|并|要求|请它|让小艺|请小艺|务必|严格)\s*){{0,3}}"
    rf"{_EXCLUSIVE}\s*(?P<what>[^。！？；，,;!?\n]{{1,80}}?)\s*$"
)
_ALTERNATIVE = re.compile(
    r"或者?|任选|也可|不必|如果|否则|可选|示例|举例|是否|能否|怎么|如何|为什么|"
    r"(?:然后|接着|再)(?:发|问|点|选择|输入)|(?:核对|验收|验证|检查|确认)(?:一下)?(?:对|答|结|是|有|其|内|回)"
)


def reply_clause(task):
    """Return only a stand-alone, positive, exclusive reply instruction.

    It is an input-fidelity requirement. It grants no new action and cannot
    decide the verdict. Quotes, material, optional phrasing and multiple
    competing instructions are left to the planner.
    """
    masked = _question_scope(task)
    if not masked:
        return None
    found = []
    for part in re.finditer(r"[^，,。！!？?；;\n]+", masked):
        original = task[part.start() : part.end()]
        if original != part[0]:
            continue
        m = _REPLY.fullmatch(original)
        if m and not _ALTERNATIVE.search(m["what"]):
            value = re.sub(r"\s+", "", m["what"])
            if value:
                found.append(value)
    return found[0] if len(found) == 1 else None


def format_rule(task):
    masked = _question_scope(task)
    if not masked:
        return None
    found = []
    for match in _SHAPE.finditer(masked):
        prefix = masked[: match.start()]
        clause = re.split(r"[，,。！？!?；;\n]", prefix)[-1]
        if _NEG.search(clause):
            continue
        kind = _kind(match)
        if not kind:
            continue
        checking = bool(_CHECK.search(clause) or re.search("是否|是不是", match["lead"]))
        if not (
            checking
            or re.match(_EXCLUSIVE, match["lead"])
            or re.search("必须|严格|应该|应|须|需|要求", match["lead"])
        ):
            continue
        source = task[match.start() : match.end()]
        if _QUOTES.search(source):
            continue
        found.append(Rule(kind, source, not checking))
    if not found or len({r.kind for r in found}) > 1:
        return None
    return next((r for r in found if r.send), found[0])


def literal(task):
    pattern = _LITERAL.search(task)
    if pattern and any(m.start() <= pattern.start() < m.end() for m in _QUOTES.finditer(task)):
        return None
    if pattern and not _NEG.search(re.split(r"[，,。！？!?；;\n]", task[: pattern.start()])[-1]):
        return pattern["literal"][1:-1]
    return None


def verify_input(task, prompt):
    verbatim = literal(task)
    if verbatim is not None:
        if prompt != verbatim:
            raise ValueError(LITERAL)
        return
    requested = format_rule(task)
    if not requested:
        clause = reply_clause(task)
        if clause and reply_clause(prompt) != clause:
            raise ValueError(MISSING)
        return
    if not requested.send:
        return
    got = format_rule(prompt)
    if (
        not got
        or not got.send
        or got.kind != requested.kind
        and not (got.kind == "digits" and requested.kind == "number")
    ):
        raise ValueError(MISSING)


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("重复键")
        result[key] = value
    return result


def _invalid(_):
    raise ValueError("非法常量")


def check(rule, answer):
    if not rule or len(answer) > 65536:
        return None
    kind = rule.kind
    value = answer.strip(" \n\r\t")
    if kind in ("object", "array"):
        try:
            parsed = json.loads(
                value, object_pairs_hook=_unique, parse_constant=_invalid, parse_int=str, parse_float=str
            )
        except RecursionError:
            return None
        except ValueError:
            ok = False
        else:
            ok = isinstance(parsed, list if kind == "array" else dict)
    elif kind == "number":
        # Decimal points, negative numbers and exponents are numbers. Leave
        # locale-specific notation, units with symbols, etc. to semantic review.
        ok = bool(_NUMBER.fullmatch(value))
        if (
            not ok
            and re.fullmatch(r"[\d+\-−., eE%％/，٫\u00a0\u202f]+", value)
            and not re.search(r"\d \d", value)
        ):
            return None
    else:
        ok = bool(re.fullmatch(_FORMATS[kind], value))
    label = LABELS[kind]
    if kind in {"upper", "lower", "letter"} and not re.search("英文|英语", rule.source):
        label = label.replace("英文", "")
        # A bare request for one letter does not specify an alphabet.
        # Delegate non-ASCII answers, including decomposed accents, to the grader.
        if not value.isascii():
            return None
    return dict(kind=kind, source=rule.source, ok=ok, label=label)


def rejection(result, answer):
    detail = "完整回复不符合「" + result["source"] + "」的要求。"
    if result["kind"] in ("object", "array"):
        detail += "应能直接解析为单个" + result["label"] + "，不接受附文、围栏、重复键或非法常量。"
    detail += result.get("detail", "")
    return dict(status="fail", reason=detail, quote=answer[:500], format_check=result, requirements=[False])


def explicit_reference(task, mode, value):
    """Literal matching needs a named reference, not a word somewhere in the input."""
    if not isinstance(value, str) or not value or value not in task:
        return False
    # The answer may have been quoted by the tester. It may not be a prefix
    # of a different number or just one of the choices in the question.
    if mode == "contains":
        lead = r"(?:包含|含有|包括|带有|出现|提到)(?:着|了|过)?"
    elif mode == "exact":
        lead = (
            r"(?:(?:期望(?:值|答案)?|预期(?:值|答案)?|参考(?:值|答案)|标准答案|正确答案|答案|结果|回复|输出|回答)"
            r"(?:应当|必须|应|需|须|是否|要求)?(?:完全|严格|精确|正好|恰好|仅|只)?(?:等于|是|为|匹配|[:：=])|"
            r"(?:精确匹配|完全匹配|严格匹配)|" + _EXCLUSIVE + r")"
        )
    else:
        return False
    spans = list(_QUOTES.finditer(task))
    masked = _QUOTES.sub(lambda m: " " * len(m[0]), task)
    material = _MATERIAL.search(masked)
    as_format = _SHAPE.fullmatch("只输出" + value.strip())
    quoted = (
        r"[\s：:‘“『【「\"']*(?P<literal>" + re.escape(value) + r")(?=$|[”’」』】\"'\s。，,！!？?；;、])"
    )
    for hit in re.finditer(lead + quoted, task):
        if material and hit.start() >= material.start():
            break
        if any(q.start() <= hit.start() < q.end() for q in spans):
            continue
        # A format name by itself is a type restriction. Only an explicitly
        # quoted name may serve as a literal reference to that very word.
        if as_format and not re.search(r"[‘“『【「\"']\s*$", task[: hit.start("literal")]):
            continue
        before = re.split(r"[。；;，,！？!?\n]", masked[: hit.start()])[-1]
        # Do not convert a conditional, an example or a negative requirement
        # into an unconditional positive assertion, even with extra spacing.
        before = re.sub(r"\s+", "", before)
        if _NEG.search(before) or re.search(r"未|假如|如果|假设|若|要是|倘若|除非|否则|无须|莫", before):
            continue
        if re.match(r"[’”」』】\"']*\s*(?:或|还是|、|以及|和|并且|且)", task[hit.end() :]):
            continue
        return True
    return False
