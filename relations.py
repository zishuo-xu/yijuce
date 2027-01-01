"""Measure relations on two task-local answers without declaring either correct.

All observations are computed from the actual answers. The planner supplies
neither a program to run nor a reference output. Unknown encodings are skipped.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from fractions import Fraction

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
