"""Account for requests at the transport boundary without retaining their contents.

An account subscription, model list-price estimate, and application points are
three different units. Never invent an invoice from a token count.
"""

from __future__ import annotations

import contextvars
import datetime
import threading
import time
from contextlib import contextmanager
from copy import deepcopy

_CURRENT = contextvars.ContextVar("model_meter", default=None)


def utc_day():
    return datetime.datetime.now(datetime.timezone.utc).date().isoformat()


def jev_rate(model, day):
    # Public USD/M input, Dec 2026 price card. Keep rates with the original record.
    if model == "jev-1.16.0" and "2026-12-16" <= day <= "2026-12-31":
        return 0.021
    if model in ("jev-1.16.0", "jev-1.14.0", "jev-1.13.0"):
        return 0.042
    return None


def count(n):
    return n if type(n) is int and 0 <= n < 10**10 else None


def dollars(value):
    return value if type(value) in (int, float) and 0 <= value < 1e6 else None


def summarize(events):
    providers = {}
    for row in events:
        provider = row["provider"]
        current = providers.setdefault(
            provider,
            dict(
                calls=0,
                errors=0,
                unmetered=0,
                seconds=0,
                input_tokens=0,
                output_tokens=0,
                cached_tokens=0,
                estimated_usd=0 if provider == "typesafe" else None,
                charged_usd=0,
                list_usd=0,
                allowance=0,
            ),
        )
        current["calls"] += 1
        current["errors"] += int(not row["ok"])
        current["seconds"] = round(current["seconds"] + row["seconds"], 4)
        if row.get("input_tokens") is None or row.get("output_tokens") is None:
            current["unmetered"] += 1
        for k in ("input_tokens", "output_tokens", "cached_tokens"):
            current[k] += row.get(k) or 0
        for field in ("estimated_usd", "charged_usd", "list_usd", "allowance"):
            if row.get(field) is None:
                current[field] = None
            elif current[field] is not None:
                current[field] = round(current[field] + row[field], 12)
    return dict(calls=len(events), providers=providers, events=events)


def combine(*summaries):
    return summarize([row for s in summaries if s for row in s.get("events", [])])


class Meter:
    def __init__(self):
        self._rows = []
        self._lock = threading.Lock()

    def call(self, phase, fn, *args, **kwargs):
        token = _CURRENT.set((self, phase))
        try:
            return fn(*args, **kwargs)
        finally:
            _CURRENT.reset(token)

    def add(self, row):
        with self._lock:
            self._rows.append(row.copy())

    def summary(self):
        with self._lock:
            return summarize(deepcopy(self._rows))


class Observation:
    def __init__(self, provider, model, phase):
        self.event = dict(phase=phase, provider=provider, model=model, day_utc=utc_day(), ok=False)

    def usage(self, raw):
        if not isinstance(raw, dict):
            return
        source = raw.get("prompt_tokens_details")
        cached = (
            source.get("cached_tokens") if isinstance(source, dict) else raw.get("prompt_cache_hit_tokens")
        )
        inp = count(raw.get("input_tokens", raw.get("prompt_tokens")))
        out = count(raw.get("output_tokens", raw.get("completion_tokens")))
        self.event.update(input_tokens=inp, output_tokens=out)
        cached = count(cached)
        if cached is not None and inp is not None and cached <= inp:
            self.event["cached_tokens"] = cached
        if self.event["provider"] == "opencode-go":
            receipt = raw.get("opencode")
            if isinstance(receipt, dict):
                src = receipt.get("billing_source")
                self.event.update(
                    charged_usd=dollars(raw.get("cost")),
                    list_usd=dollars(receipt.get("list_cost")),
                    allowance=dollars(receipt.get("allowance")),
                )
                if src in ("go", "go-plus", "go-teams", "free", "balance", "byok"):
                    self.event["billing_source"] = src
                if (src is not None and src not in ("go", "go-plus", "go-teams", "free")) or self.event[
                    "charged_usd"
                ]:
                    raise RuntimeError("OpenCode Go 未按订阅抵扣，请检查订阅额度及余额设置。已停止。")
        if self.event["provider"] == "typesafe":
            rate = jev_rate(self.event["model"], self.event["day_utc"])
            if rate is not None and inp is not None:
                self.event.update(input_usd_per_million=rate, estimated_usd=round(inp * rate / 1e6, 12))

    def note(self, outcome, confidence=None):
        if outcome in ("accepted", "escalated", "abstained", "probe", "blocked"):
            self.event["outcome"] = outcome
        if type(confidence) in (int, float) and 0 <= confidence <= 1:
            self.event["confidence"] = round(confidence, 5)


@contextmanager
def request(provider, model):
    meter, phase = _CURRENT.get() or (None, "other")
    obs = Observation(provider, model, phase)
    started = time.monotonic()
    try:
        yield obs
        obs.event["ok"] = True
    finally:
        if meter:
            obs.event["seconds"] = round(time.monotonic() - started, 4)
            meter.add(obs.event)


def describe(s):
    """Safe, compact cost disclosure. No text input or credentials."""
    if not s or not s.get("calls"):
        return ""
    words = []
    for provider, d in s["providers"].items():
        label = {"typesafe": "Jev", "opencode-go": "OpenCode Go", "custom": "自定义", "local": "本机"}.get(
            provider, "模型"
        )
        msg = f"{label} {d['calls']} 次，输入 {d['input_tokens']}，输出 {d['output_tokens']} tokens"
        if d["unmetered"]:
            msg += f"，其中 {d['unmetered']} 次用量不全"
        if provider == "typesafe" and d.get("estimated_usd") is not None:
            msg += f"，估算 US$ {d['estimated_usd']:.8f}"
        elif provider == "opencode-go":
            if d.get("allowance") is not None:
                msg += f"，订阅额度 {d['allowance']:.8f}"
            if d.get("list_usd") is not None:
                msg += f"，标价 US$ {d['list_usd']:.8f}"
            if d.get("charged_usd") is not None:
                msg += f"，另扣 US$ {d['charged_usd']:.8f}"
            else:
                msg += "，缺少完整计费回执"
        elif provider == "typesafe":
            msg += "，费用未知"
        if d["errors"]:
            msg += f"，{d['errors']} 次异常"
        words.append(msg)
    return "　/　".join(words)
