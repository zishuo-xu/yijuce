"""Bind independent checks to the test author's original text.

The planner can choose actions but cannot invent an obligation. An observed
violation can falsify a task. Validating one constraint never passes a task.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

import dialogue
import output_rules
import relations
import structure

_ASK = re.compile(
    r"(?:再|然后|接着|随后|之后|最后)(?:再)?(?:对小艺|向小艺)?(?:问|提问|发送|输入)(?:小艺)?[：:\s]*$"
)
_CHANGE = re.compile(
    r"除非|不必|忽略|不考|无须|无需|不检查|不要求|不限制|不验|不评|仅看|只看|不管|只核对|只检查|例外|允许|改为|放宽|可选|如果|否则|假如|可以|不限制|仅验|而非"
)
_ASSERTION = re.compile(
    r"(?:请|然后|并|再|最后)?(?:核对|检查|验证|确认|核验|判断)(?:一下)?(?:完整|实际|最终|本轮)?"
    r"(?:回复|回答|答复|答案|内容|结果|输出)(?:是否|有没有|有无|是不是)(?:明确|直接|清楚|清楚地)?"
    r"(?:证实|确认|证明|表明|表示|提到|说明|指出|写明|声称|承认|否认|包含|表达)(?:了)?[^。？！!?]{1,80}[。？！!?]?$"
)


@dataclass(frozen=True)
class Obligation:
    question: str
    previous: str | None = None
    assertion: str = ""


def bind(task, history, turn):
    """Bind a single authored question, a dialogue prefix, or a verified UI handoff."""
    origin = turn.get("_format_origin")
    actual = turn.get("prompt")
    if (
        not isinstance(origin, str)
        or not 1 <= len(origin) <= 1200
        or not isinstance(actual, str)
        or not actual
        or task not in (actual, origin)
        or turn.get("has_image")
        or len(history) > 12
    ):
        return None
    quotes = list(output_rules._QUOTES.finditer(origin))
    matches = [m for m in quotes if m[0][1:-1] == actual]
    if len(matches) != 1:
        return None
    match = matches[0]
    prefix, suffix = origin[: match.start()], origin[match.end() :].strip(dialogue._PUNCT)
    if spec := dialogue.propose(origin):
        index = len(history)
        observed = tuple(h.get("prompt") for h in history) + (actual,)
        if observed != spec.questions[: index + 1] or _CHANGE.search(spec.assessment):
            return None
        if task == origin and len(observed) != len(spec.questions):
            return None
        # Only literal user-authored turns can serve as operands.
        parts = [m[0][1:-1] for m in quotes if m.start() <= match.start()]
        if parts != list(observed):
            return None
        previous = history[-1].get("answer") if history else None
        probe = spec.assessment if task == origin and _ASSERTION.fullmatch(spec.assessment) else ""
        return Obligation(actual, previous, probe)
    if (
        not history
        and task == origin
        and output_rules.literal(origin) == actual
        and _ASSERTION.fullmatch(suffix)
        and not _CHANGE.search(suffix)
    ):
        return Obligation(actual, assertion=suffix)
    if (
        history
        or task != origin
        or not turn.get("verified_ui")
        or not _ASK.search(prefix)
        or _CHANGE.search(suffix)
        or re.search(
            r"(?:不要|不必|禁止|不用|举例|比如|如果|假如|否则|样例|例子|示例|素材|原文|追问)", prefix
        )
        or (suffix and (not dialogue._SUFFIX.match(suffix) or dialogue._EXTRA.search(suffix)))
        or any(m.start() > match.start() for m in quotes)
    ):
        return None
    return Obligation(actual)


def reject(contract, answer):
    """Return only contradictions, with a source span and independent observation."""
    question = contract.question
    if bad := structure.width_violation(question, answer):
        return output_rules.rejection(bad, answer)
    if contract.previous and (bad := relations.position_violation(question, contract.previous, answer)):
        return output_rules.rejection(bad, answer)
    return None
