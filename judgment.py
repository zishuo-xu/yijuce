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


def facts(task, prompt, answer):
    """Present observable counts and exact source positions, without guessing the user's rule."""
    result = {}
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
