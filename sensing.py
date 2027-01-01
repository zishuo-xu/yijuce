"""Per-run RPC counters. Never attach payloads, names, bounds or device ids."""

from __future__ import annotations

import math
import statistics


def record_elapsed(record, process_seconds, wall_seconds):
    """Keep both clocks. A sleep or a clock adjustment can separate them.

    The wall observation is diagnostic only. It must never make a stale
    observation fresh, extend an action deadline or authorize a retry.
    """
    record.pop("clock_gap", None)
    record.pop("wall_seconds", None)
    if not all(type(x) in (int, float) and math.isfinite(x) for x in (process_seconds, wall_seconds)):
        return
    if wall_seconds >= 0:
        record["wall_seconds"] = round(wall_seconds, 3)
    difference = wall_seconds - process_seconds
    if abs(difference) >= 1:
        record["clock_gap"] = round(difference, 3)


def prefer_layout(link, *, after_focus):
    """Choose an observation, never an action, using this connection only.

    A selector may synchronise with the keyboard animation. A fast full
    capture is more predictable immediately after a focus change.
    """
    stats = getattr(link, "stats", None)
    if not isinstance(stats, dict):
        return False

    def typical(key):
        values = stats.get(key)
        if not isinstance(values, list):
            return None
        numbers = [v for v in values[-5:] if type(v) in (float, int) and math.isfinite(v) and 0 < v <= 30]
        return statistics.median(numbers) if len(numbers) >= 2 else None

    layout = typical("captureLayout")
    if layout is None:
        reads = stats.get("captureLayout")
        return bool(
            after_focus
            and isinstance(reads, list)
            and len(reads) == 1
            and type(reads[0]) in (int, float)
            and 0.12 < reads[0] <= 1.10
        )
    if after_focus and layout <= 0.60:
        return True
    find = typical("Driver.findComponents")
    if find is None:
        return bool(after_focus and layout <= 1.10)
    return find + (typical("Component.getAllProperties") or 0) > layout * 1.15


class Meter:
    def __init__(self, driver):
        self.driver = driver
        self.stats = getattr(driver.link, "stats", None)
        if not isinstance(self.stats, dict):
            self.stats = {}
        self.start = {k: len(v) for k, v in self.stats.items() if isinstance(v, list)}

    def summary(self, job):
        layout = []
        queries = []
        components = []
        windows = []
        for key, seq in self.stats.items():
            if not isinstance(seq, list):
                continue
            reads = seq[self.start.get(key, 0) :]
            if key == "captureLayout":
                layout += reads
            elif key in ("Driver.findComponent", "Driver.findComponents"):
                queries += reads
            elif key.startswith("Component.get"):
                components += reads
            elif key == "Driver.findWindow" or key.startswith("UiWindow."):
                windows += reads
        nav = job.get("navigation", [])
        screens = [s for n in nav for s in n.get("screens", [])]
        screens.extend(t["screen_proof"] for t in job.get("turns", []) if t.get("screen_proof"))
        return dict(
            layouts=len(layout),
            layout_ms=round(sum(layout) * 1000),
            queries=len(queries),
            query_ms=round(sum(queries + components) * 1000),
            window_ms=round(sum(windows) * 1000),
            fast_fields=getattr(self.driver, "fast_fields", 0),
            full_focus=getattr(self.driver, "full_focus", 0),
            probe_lookup_ms=getattr(self.driver, "probe_lookup_ms", 0),
            probe_ms=getattr(self.driver, "probe_ms", 0),
            probe_reads=getattr(self.driver, "probe_reads", 0),
            probe_matches=getattr(self.driver, "probe_matches", 0),
            probe_rechecks=getattr(self.driver, "probe_rechecks", 0),
            probe_late=getattr(self.driver, "probe_late", 0),
            probe_unfocused=getattr(self.driver, "probe_unfocused", 0),
            probe_invalid=getattr(self.driver, "probe_invalid", 0),
            probe_lost=getattr(self.driver, "probe_lost", 0),
            fresh_focus=getattr(self.driver, "fresh_focus", 0),
            editor_transfers=int(bool(job.get("editor_transfer"))),
            focus_repeats=getattr(self.driver, "focus_repeats", 0),
            echo_repeats=getattr(self.driver, "echo_repeats", 0),
            paste_delay_ms=getattr(self.driver, "paste_delays", 0),
            scrolls=sum(t.get("reply_evidence", {}).get("back_steps", 0) for t in job.get("turns", [])),
            shared_reads=sum(n.get("shared_reads", 0) for n in nav),
            screens=len(screens),
            screen_ms=sum(s.get("ms", 0) for s in screens),
        )


def totals(rows):
    values = [row["sensing"] for row in rows if row.get("sensing")]
    if not values:
        return {}
    return {
        key: sum(v.get(key, 0) for v in values)
        for key in (
            "layouts",
            "layout_ms",
            "queries",
            "query_ms",
            "window_ms",
            "shared_reads",
            "fast_fields",
            "full_focus",
            "probe_lookup_ms",
            "probe_ms",
            "probe_reads",
            "probe_matches",
            "probe_rechecks",
            "probe_late",
            "probe_unfocused",
            "probe_invalid",
            "probe_lost",
            "fresh_focus",
            "editor_transfers",
            "focus_repeats",
            "echo_repeats",
            "paste_delay_ms",
            "scrolls",
            "screens",
            "screen_ms",
        )
    }


def slow_reads(link):
    stats = getattr(link, "stats", None)
    reads = stats.get("captureLayout") if isinstance(stats, dict) else None
    return (
        isinstance(reads, list)
        and len(reads) >= 2
        and all(type(x) in (float, int) and 0.12 < x < 10 for x in reads[-2:])
    )


def paste_result(link, late):
    """Adjust only the first observation delay, never the decision to send."""
    prior = getattr(link, "paste_lag", 0)
    prior = prior if type(prior) is int and 0 <= prior <= 8 else 0
    # On a slow layout, being early by a few milliseconds costs another full
    # read. Increase promptly after a miss, decrease slowly on clean echoes.
    link.paste_lag = min(8, prior + 5) if late else max(0, prior - 1)


def cadence(link, interval):
    """A slow capture already spaces polls. Keep a yield between unfinished reads."""
    return max(0.045, interval * 0.46) if slow_reads(link) and interval > 0.05 else interval


def transition_result(link, phase, late):
    """Learn whether a page was still attaching, scoped to this one connection."""
    if phase not in ("tap", "back", "overlay") or not isinstance(getattr(link, "stats", None), dict):
        return
    prior = getattr(link, "transition_lag", None)
    if not isinstance(prior, dict):
        prior = link.transition_lag = {}
    level = prior.get(phase, 0)
    level = level if type(level) is int and 0 <= level <= 4 else 0
    prior[phase] = min(level + 2, 4) if late else max(0, level - 1)


def settle(link, phase):
    """Bound the time before the first read while a slow accessibility tree is invalid.

    This is a scheduling hint only. A timer never counts as evidence of a transition.
    Cheap transports and missing telemetry retain the immediate read.
    """
    stats = getattr(link, "stats", None)
    values = stats.get("captureLayout") if isinstance(stats, dict) else None
    if not isinstance(values, list):
        return 0
    recent = [v for v in values[-6:] if type(v) in (int, float) and math.isfinite(v) and 0 < v < 15]
    if not recent:
        return 0
    lag = statistics.median(recent)
    if lag < 0.145:
        return 0
    if phase == "paste":
        level = getattr(link, "paste_lag", 0)
        level = level if type(level) is int and 0 <= level <= 8 else 0
        # Bound the extra delay by the price of another observation. No
        # scheduled time or prior success ever stands in for the exact echo.
        return min(0.18, min(0.088, lag * 0.22) + level * min(0.011, lag * 0.023))
    history = getattr(link, "transition_lag", None)
    level = history.get(phase) if isinstance(history, dict) else 0
    level = level if type(level) is int and 0 <= level <= 4 else 0
    if phase == "overlay":
        return min(0.041, lag * 0.12) + level * 0.036
    if phase in ("tap", "back"):
        # A sliding view can temporarily expose both routes. Delay only the
        # first read; overlapping frames still cannot become evidence.
        wait = 0.655
        return min(0.69, min(wait, lag * 3.15) + level * 0.035)
    return 0
