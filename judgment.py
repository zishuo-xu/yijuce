"""Deterministic evidence for a semantic judge. No reference answers or test-specific routes."""

from __future__ import annotations

import re

import structure

_SEQUENCE = re.compile(r"(?<![0-9A-Za-z])[0-9A-Za-z]{4,48}(?![0-9A-Za-z])")
_INDEX = re.compile(
    r"第.{0,36}[位项个字符]|下标|索引|倒数|逆序|倒序|正序|首位|末位|隔位|顺序|奇数位|偶数位|"
    r"\b(?:positions?|indices|index|reverse|ordinal|digits?)\b",
    re.I,
)
_COUNT = re.compile(r"[句行段]|附加|追问|多余|换行|(?:sentence|line)s?\b", re.I)


def decide(checks):
    """Three-valued requirements. Integers and strings never count as booleans."""
    if not isinstance(checks, list) or not 1 <= len(checks) <= 24:
        return None
    if not all(type(x) is bool or x is None for x in checks):
        return None
    return "fail" if False in checks else "review" if None in checks else "pass"


def combine(payload):
    """A missing redundant field can be computed only for complete, text-only packets.

    Do not repair a null or unexpected verdict, extra fields, unobserved actions
    or incomplete evidence. The caller still validates the quote and rationale.
    """
    if not isinstance(payload, dict) or set(payload) != {"checks", "scope", "quote", "reason"}:
        return None
    if payload["scope"] != "reply":
        return None
    if not all(isinstance(payload[k], str) and payload[k].strip() for k in ("quote", "reason")):
        return None
    return decide(payload["checks"])


_REASONING = re.compile(
    r"推理|推断|推出|断言|断定|必要条件|充分条件|充要|当且仅当|能否确定|结论和依据|逻辑|因果|说明理由"
)
_IMPLICATION = re.compile(
    r"(?:所有|凡是|每一?(?:个|位|名|条|件|只|项|座|种))(?P<a>[^，,。！？!?；;\n]{1,56}?)"
    r"(?:都|均)(?P<b>[^，,。！？!?；;\n]{1,56})"
)
_INFERENCE = re.compile(r"说明|证明|可知|得出|表明|推断|推出|意味着|由此|就一定|断定|可见|因此|所以|故而")


def reasoning(task):
    return bool(_REASONING.search(task))


def _directions(prompt):
    """Show a one-way rule's countermodel, never decide the whole problem.

    Other premises can separately establish the converse. Fragments supplied
    here are literal spans from the question, never the expected answer.
    """
    rows = []
    for part in re.split(r"[，,。！？!?；;\n]", prompt[:1600]):
        m = _IMPLICATION.fullmatch(part.strip())
        if not m or re.search(r"或|也许|可能|不一定|每当|未必|当且仅当|[“”‘’「」]", part):
            continue
        rows.append(
            dict(
                premise=m[0],
                antecedent=m["a"],
                consequent=m["b"],
                possible_under_this_premise_only={"antecedent": False, "consequent": True},
            )
        )
        if len(rows) == 4:
            break
    return rows


_HIDDEN = "\u200b\u2060\ufeff\ufffc"
_BLANK_RESULT = re.compile(r"(?:^|[=＝:：])([\s" + _HIDDEN + r"]{1,120})[。.]?\Z")
_CHAR_LIMIT = re.compile(
    r"(?:不超[过出]?|至多|最多|少于|控制在|限|恰好|不多于)?\s*(?:\d+|[零一二三四五六七八九十百两]+)\s*个?汉?字(?:以内|以下)?的[\u3400-\u9fff]"
)
_WHOLE = re.compile(
    r"整[条份段个篇]|完整回复|全部[文内]|所有[文内]|只能|只(?:给|写|答|回|发|输出|列)|仅(?:给|写|回|输出|列)|不(?:要|许|加|准|含)|不得|不能|别加|禁止"
)
_INVITATION = re.compile(
    r"(?:你|您)?(?:还|再|也)?(?:要不要|要我|需要我|是否需要|想不想|想让我|需不需要|希望我).{1,135}[?？]\Z"
)


def obscured(answer):
    """The UI tree can expose a terminal rich object as a zero-width placeholder."""
    match = _BLANK_RESULT.search(answer)
    return bool(match and any(c in match[1] for c in _HIDDEN))


def _portions(task, prompt, answer):
    """Supply both measurements. Never hide extra material or strip an exact-match target."""
    if not _CHAR_LIMIT.search(prompt):
        return None
    text = answer.strip()
    paragraphs = re.split(r"\n[ \t\u200b]*\n+", text)
    if len(paragraphs) < 2 or not _INVITATION.fullmatch(paragraphs[-1].strip()):
        return None
    body = text[: -len(paragraphs[-1])].strip()
    if not body:
        return None

    def han(value):
        return len(re.findall(r"[\u3400-\u9fff]", value))

    return dict(
        body_han=han(body),
        whole_han=han(text),
        artifact_limit=not _WHOLE.search(task),
        tail=paragraphs[-1].strip(),
    )


def facts(task, prompt, answer):
    """Present observable counts and exact source positions, without guessing the user's rule."""
    result = {}
    if portions := _portions(task, prompt, answer):
        result["parts"] = portions
    if reasoning(task) and (rules := _directions(prompt)):
        result["one_way_rules"] = rules
        parts = re.split(r"[，,。！？!?；;\n]", answer[:2000])
        claims = [s for s in parts if 1 <= len(s) <= 120 and _INFERENCE.search(s)]
        if claims:
            result["claims_to_check"] = claims[:5]
    if _COUNT.search(task):
        count = structure.sentence_count(answer)
        if count is not None:
            result["whole_reply_sentences"] = count
        result["nonempty_lines"] = sum(
            bool(s.strip(" \t\r\u200b\ufeff\u2060")) for s in answer.splitlines()
        )
    if _INDEX.search(prompt) or _INDEX.search(task):
        seq = []
        for match in _SEQUENCE.finditer(prompt):
            value = match[0]
            if not any(c.isdigit() for c in value) and not re.search(
                r"字符|字母|letters?|strings?", prompt, re.I
            ):
                continue
            if value not in seq:
                seq.append(value)
            if len(seq) == 3:
                break
        if seq:
            result["source_indices_from_one"] = [
                {"source": text, "positions": [[i, v] for i, v in enumerate(text, 1)]} for text in seq
            ]
    return result
