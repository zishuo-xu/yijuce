"""Bindings between explicit, quoted user alternatives and a conditional follow-up.

The model never supplies candidate text. Only explicitly semantic conditions can
use a grounded model decision. Literal conditions retain exact comparison.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

MISSING = "条件追问需要在首个问题验收后保留一次 choose，不能预选、跳过或依次发送候选。"
INVALID = "请用引号分别写明条件和追问，统一采用完整回复或明确的语义条件。"
HINT = """
用户给出了条件追问。分支文本由本地从用户原话绑定。先完成普通提问，用 verify semantic 仅核对该轮的回答。
紧接着只输出一个 ["choose"] 占位，它替代这一轮的 type，后跟 ["submit","text"] 和 ["verify","semantic","按实际选中的问题独立验收"]。
不要预测选择，不要把条件或追问选项写入第一问，不要分别发送。choose 不接受任何参数。"""
_QUOTES = re.compile(r'“([^“”\n]+)”|「([^「」\n]+)」|『([^『』\n]+)』|‘([^‘’\n]+)’|"([^"\n]+)"')
_WHEN = r"(?:如果|假如|若是|若|当(?!前|天|地|年|日|然|代|做|作)|要是)"
_VERB = r"(?:追问|再问|接着问|再发(?:送)?|继续问|再输入)"
# Tokenize the user's quoted literals before looking for binding words. It
# keeps instructions inside a source passage out of the control language.
_CLAUSE = re.compile(
    _WHEN
    + r"\s*(?:(?:小艺|它|对方|上(?:一|个)?轮|第[一二三123]轮|前一轮|得到|看到|收到|的|给出的|只|仅|完整|恰好|正好|严格|选择|选|答复|回复|回答|答案|答|结果|输出|返回|内容|为|是|等于|了|\s){0,14})"
    r"(?P<meaning>(?:意思|语义|含义|表达|表示|意指)(?:的)?(?:是|为)?)?\s*[：:]?\s*\x01(\d+)\x02\s*(?:时)?[，,、]?\s*(?:请|就|则|再|然后|接着|向它|向小艺|继续|直接|逐字|原样|\s){0,8}"
    + _VERB
    + r"\s*[：:]?\s*\x01(\d+)\x02"
)
_POSSIBLE = re.compile(_WHEN + r"[^。！？；\n]{0,72}" + _VERB)
_DECLINE = r"(?:不要|不得|不许|无需|禁止|不用|别|不必|不再|不)(?:再|继续)?(?:发送|进行)?" + _VERB
_NO_FALLBACK = re.compile(
    r"(?:否则|其他情况|其余情况|不匹配时|未匹配时|未命中时|没有匹配时)\s*[，,]?\s*"
    r"(?:(?:请|就|则)?(?:停止|结束|停下)(?:执行)?[，,、]?\s*)?" + _DECLINE + r"\s*[。.!！]?\s*$"
)


@dataclass(frozen=True)
class Case:
    when: str
    message: str
    source: str
    meaning: bool = False


def parse(task: str) -> tuple[Case, ...]:
    if not isinstance(task, str) or not re.search(_WHEN, task) or not re.search(_VERB, task):
        return ()
    if "\x01" in task or "\x02" in task:
        raise ValueError(INVALID)
    literals = []

    def mask(m):
        literals.append(m)
        return f"\x01{len(literals) - 1}\x02"

    masked = _QUOTES.sub(mask, task)
    # Do not reinterpret a conditional in material being translated, discussed
    # or quoted as permission to send a follow-up.
    if not _POSSIBLE.search(masked):
        return ()
    bound = list(_CLAUSE.finditer(masked))
    rest = _CLAUSE.sub(" ", masked)
    # A user can explicitly decline any fallback. Remove only complete negative
    # instructions. A quoted payload or another action still fails closed.
    rest = _NO_FALLBACK.sub(" ", rest)
    if (
        not 1 <= len(bound) <= 4
        or _POSSIBLE.search(rest)
        or re.search(r"(?:否则|其他情况|其余情况|不匹配时|未匹配时)[^。；;\n]*" + _VERB, rest)
        or re.search(_VERB + r"\s*[：:]?\s*\x01", rest)
        or re.search(_DECLINE, rest)
    ):
        raise ValueError(INVALID)
    options = []
    for m in bound:
        index, follow = map(int, m.groups()[1:])
        a, b = literals[index], literals[follow]
        key = next(x for x in a.groups() if x is not None)
        text = next(x for x in b.groups() if x is not None)
        # Convert a masked offset back to the source without searching by text.
        prefix = masked[: m.start()]
        if re.search(r"(?:不要|禁止|别|不许|不用|不能|不得|无需|不必|不准|而非|不要在|避免)\s*$", prefix):
            raise ValueError(INVALID)
        if (
            follow != index + 1
            or len(key) > 120
            or key != key.strip()
            or len(text) > 500
            or text != text.strip()
            or any(ord(c) < 32 for c in key + text)
        ):
            raise ValueError(INVALID)
        origin = a.start() - len(masked[m.start() : m.start(2) - 1])
        options.append(Case(key, text, task[origin : b.end()], bool(m.group("meaning"))))
    if len({x.meaning for x in options}) != 1:
        raise ValueError(INVALID)
    if len({case.when for case in options}) != len(options):
        raise ValueError("条件重复，无法唯一选择下一问。")
    return tuple(options)


def without_stop(suffix):
    """Strip only the recognized terminal no-match stop clause."""
    return _NO_FALLBACK.sub("", suffix)


def step_for(options):
    return ["choose", *(part for c in options for part in (c.when, c.message))]


def bind(raw, task, options, validate):
    """Validate every possible route using the ordinary irreversible-action gates."""
    steps = raw.get("steps")
    if not isinstance(steps, list) or not all(
        isinstance(s, list) and s and all(isinstance(x, str) for x in s) for s in steps
    ):
        raise ValueError(MISSING)
    indices = [i for i, s in enumerate(steps) if s[0] == "choose"]
    if len(indices) != 1 or not options:
        raise ValueError(MISSING)
    at = indices[0]
    step = step_for(options)
    if (
        steps[at] not in (["choose"], step)
        or at < 4
        or at != len(steps) - 3
        or steps[at - 2] != ["submit", "text"]
        or steps[at - 1][:2] != ["verify", "semantic"]
        or steps[-2] != ["submit", "text"]
        or steps[-1][:2] != ["verify", "semantic"]
        or any(
            s[0]
            not in ("open", "type", "submit", "verify", "choose", "seek", "inspect", "visible", "absent")
            for s in steps
        )
        or any(s[0] == "submit" and s != ["submit", "text"] for s in steps)
        or any(s[0] == "verify" and s[1:2] != ["semantic"] for s in steps)
        or sum(s[0] == "type" for s in steps) != 1
    ):
        raise ValueError(MISSING)
    first = next(s for s in steps if s[0] == "type")
    if len(first) != 2 or any(c.message in first[1] or c.source in first[1] for c in options):
        raise ValueError(MISSING)
    # A bound no-match clause can only stop execution. The ordinary no-send
    # guard still sees the full request except for this exact terminal clause.
    scope = _NO_FALLBACK.sub("", task)
    for c in options:
        version = [*steps[:at], ["type", c.message, c.source], *steps[at + 1 :]]
        plan = validate({**raw, "steps": version}, task, message_scope=scope)
    # The unbound marker is never persisted. Even the option order is committed.
    plan.update(steps=[*steps[:at], step, *steps[at + 1 :]], conditional=True)
    if options[0].meaning:
        plan["semantic_choice"] = True
    return plan


def describe(step, *, meaning=False):
    return [{"meaning" if meaning else "equals": a, "message": b} for a, b in zip(step[1::2], step[2::2])]
