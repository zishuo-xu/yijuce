"""Bounded, read-only convergence. No UI vocabulary or retry of a side effect."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any


class Unstable(RuntimeError):
    """The available reads cannot certify a postcondition."""


@dataclass(frozen=True)
class Reading:
    token: Any
    value: Any
    ms: int


def collect(read, identify, check, *, within, attempts, consecutive=2, gap=0.045, first_delay=0):
    """Return evidence from an uninterrupted suffix of independent readings.

    A missing token breaks the suffix. A changed token starts a new one.
    The adapter raises on an unsafe state. No operation is retried on error.
    """
    if (
        not 1 <= consecutive <= attempts <= 64
        or not 0 < within <= 30
        or not 0 <= gap <= 1
        or not 0 <= first_delay <= 1
    ):
        raise ValueError("观察预算无效。")
    seen = []
    start = time.monotonic()
    for index in range(attempts):
        check()
        delay = gap if index else first_delay
        if time.monotonic() + delay - start > within:
            break
        if delay:
            time.sleep(delay)
            check()
        value = read()
        key = identify(value)
        elapsed = time.monotonic() - start
        check()
        if not 0 <= elapsed <= within:
            break
        if key is None or seen and key != seen[-1].token:
            seen.clear()
        if key is not None:
            seen.append(Reading(key, value, round(elapsed * 1000)))
            if len(seen) == consecutive:
                return tuple(seen)
    raise Unstable("在限定的观察次数内未取得一致证据。")
