"""Account for requests at the transport boundary without retaining their contents.

An account subscription, model list-price estimate, and application points are
three different units. Never invent an invoice from a token count.
"""

from __future__ import annotations

import contextvars
import datetime
import threading
import time
import urllib.error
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


# Only elapsed durations and counts leave memory. Per-request intervals use
# one local monotonic clock and must not be joined across process lifetimes.
PHASES = {
    "plan": "单项规划",
    "plan_group": "合并规划",
    "route": "选路",
    "judge": "文字验收",
    "vision": "图片验收",
    "probe": "连接测试",
    "other": "其他",
}


def overlap_stats(intervals):
    changes = {}
    for start, end in intervals:
        if end <= start:
            continue
        changes[start] = changes.get(start, 0) + 1
        changes[end] = changes.get(end, 0) - 1
    active = 0.0
    previous = peak = current = 0
    for when in sorted(changes):
        if current:
            active += when - previous
        current += changes[when]
        peak = max(peak, current)
        previous = when
    return dict(active_seconds=round(active, 4), peak_parallel=peak)


def summarize(events, intervals=None):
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
    result = dict(calls=len(events), providers=providers, events=events)
    if events:
        phases = {}
        for row in events:
            name = row.get("phase")
            key = name if name in PHASES else "other"
            phases[key] = phases.get(key, 0) + 1
        result["by_phase"] = phases
        if intervals is not None and len(intervals) == len(events):
            result.update(overlap_stats(intervals))
    return result


def combine(*summaries):
    events = []
    intervals = []
    for source in summaries:
        if isinstance(source, Meter):
            rows, windows = source.snapshot()
            events.extend(rows)
            intervals.extend(windows)
        elif source:
            events.extend(source.get("events", []))
    return summarize(events, intervals)


class Access:
    """A terminal denial applies only to this batch. Never persist provider bodies."""

    def __init__(self):
        self._denied = None
        self._lock = threading.Lock()

    def record(self, status):
        if status in (401, 403):
            with self._lock:
                self._denied = self._denied or status

    def check(self):
        with self._lock:
            if self._denied:
                raise RuntimeError(
                    f"模型返回 HTTP {self._denied}，本批停止发起新请求。请检查密钥和上游授权。"
                )


class Meter:
    def __init__(self, *, access=None):
        self.access = access
        self._rows = []
        self._intervals = []
        self._lock = threading.Lock()

    def call(self, phase, fn, *args, **kwargs):
        token = _CURRENT.set((self, phase))
        try:
            return fn(*args, **kwargs)
        finally:
            _CURRENT.reset(token)

    def add(self, row, interval=None):
        with self._lock:
            self._rows.append(row.copy())
            if interval is not None:
                self._intervals.append(interval)

    def snapshot(self):
        with self._lock:
            return deepcopy(self._rows), self._intervals.copy()

    def summary(self):
        return summarize(*self.snapshot())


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


def timed_out(exc):
    return isinstance(exc, TimeoutError) or (
        isinstance(exc, urllib.error.URLError) and isinstance(exc.reason, TimeoutError)
    )


@contextmanager
def request(provider, model):
    meter, phase = _CURRENT.get() or (None, "other")
    if meter and meter.access:
        meter.access.check()
    obs = Observation(provider, model, phase)
    started = time.monotonic()
    try:
        yield obs
        obs.event["ok"] = True
    except urllib.error.HTTPError as exc:
        if type(exc.code) is int and 400 <= exc.code <= 599:
            obs.event["http_status"] = exc.code
            if meter and meter.access:
                meter.access.record(exc.code)
        raise
    except OSError as exc:
        if timed_out(exc):
            obs.event["error_kind"] = "timeout"
        raise
    finally:
        if meter:
            finished = time.monotonic()
            obs.event["seconds"] = round(finished - started, 4)
            meter.add(obs.event, (started, finished))


def describe(s):
    """Safe, compact cost disclosure. No text input or credentials."""
    if not s or not s.get("calls"):
        return ""
    words = []
    phases = s.get("by_phase", {})
    parts = [f"{label} {phases[k]} 次" for k, label in PHASES.items() if phases.get(k)]
    if "active_seconds" in s:
        parts.append(f"请求用时 {s['active_seconds']:.2f} 秒（并发去重）")
    if parts:
        words.append("，".join(parts))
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
