"""Separate terminal, independent text assessment from serialized device work."""

import os
import time
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy

import cloud
import modelmeter
import screenreader


def eligible(job, plan, index, has_next):
    """Only an immutable terminal observation can outlive its device.

    In the middle of a dialogue the next turn depends on the current judgement.
    A screen check always finishes on the device thread before hand-off.
    """
    turns = job["turns"]
    if (
        not turns
        or len(turns) != plan["turns"]
        or not all(
            row.get("kind") == "text" and not row.get("has_image") and not row.get("source_turn")
            for row in turns
        )
    ):
        return False
    if len(turns) > 1:
        checked = {c.get("turn") for c in job.get("checks", []) if c.get("mode") in cloud.TEXT_MODES}
        if checked != set(range(1, len(turns))) or any(t.get("observed") is not True for t in turns):
            return False
    if plan.get("screen"):
        tail = turns[-1]
        if (
            plan["screen"] != "reply"
            or tail.get("observed") is not True
            or screenreader.verify_reply(tail.get("screen_proof"), tail.get("answer"))["status"] != "pass"
        ):
            return False
    return bool(
        has_next
        and os.getenv("XY_DISABLE_PARALLEL_GRADE") != "1"
        and index == len(plan["steps"]) - 1
        and plan["steps"][index][:2] == ["verify", "semantic"]
        and not any(plan.get(k) for k in ("scope", "agent", "uses_image", "context_image"))
        and not any(
            job.get(k) for k in ("conversation", "demonstration", "visual_requested", "auto_import")
        )
        and all(x.get("status") == "pass" for x in job.get("checks", []))
    )


def _evaluate(fn, context):
    started = time.monotonic()
    try:
        v = fn(*context)
        if (
            not isinstance(v, dict)
            or v.get("status") not in ("pass", "review", "fail")
            or not isinstance(v.get("reason"), str)
        ):
            raise ValueError("验收器返回值无效。")
    except (ValueError, RuntimeError) as exc:
        v = dict(status="review", reason=str(exc)[:320])
    except Exception:
        v = dict(status="review", reason="验收服务未能提供完整证据，未自动重试。")
    return v, started, time.monotonic(), time.time()


class Pending:
    """At most one previous grade awaits collection. No driver enters the pool."""

    def __init__(self):
        self.pool = ThreadPoolExecutor(1, thread_name_prefix="terminal-grade")
        self.pending = None

    def submit(self, job, row, runner, meter=None, *, prepared=None):
        if self.pending:
            raise RuntimeError("上一条验收仍未收集。")
        step = job["plan"]["steps"][-1]
        args = (
            job["task"],
            [{k: row[k] for k in ("prompt", "answer") if k in row} for row in job["turns"][:-1]],
            cloud.assessment_turn(job["task"], deepcopy(job["turns"][-1]), job.get("checks", [])),
            step[1],
            step[2],
            runner.planner,
        )
        queued = time.monotonic()
        wall_start = time.time()
        usage = meter or modelmeter.Meter()
        initial = None if meter else job.get("model_usage")
        future = (
            prepared
            if prepared is not None
            else self.pool.submit(usage.call, "judge", _evaluate, runner.judge_fn, args)
        )
        self.pending = (job, row, queued, wall_start, usage, initial, prepared is not None, future)
        row["grading"] = True

    def ready(self):
        return bool(self.pending and self.pending[-1].done())

    def finish(self, following=None):
        from batches import measure
        from engine import report

        if self.pending is None:
            return
        j, row, queued, wall_start, usage, initial, early, future = self.pending
        self.pending = None
        if early:
            from anticipation import resolve

            value, started, finished, wall_end = resolve(future, j["turns"][-1], queued)
        else:
            value, started, finished, wall_end = future.result()
        j["model_usage"] = modelmeter.combine(initial, usage)
        step = j["plan"]["steps"][-1]
        extra = max(0, finished - queued)
        t = j["timing"]
        t["验收"] = round(t.get("验收", 0) + max(0, finished - max(queued, started)), 2)
        t["总计"] = round(t.get("总计", 0) + extra, 2)
        if "wall_seconds" in j:
            from sensing import record_elapsed

            record_elapsed(j, t["总计"], j["wall_seconds"] + max(0, wall_end - wall_start))
        overlap = max(0, finished - max(started, following)) if following is not None else 0
        j["parallel_grade"] = dict(
            finished=True, overlap=round(overlap, 3), elapsed=round(finished - started, 3)
        )
        j["trace"][-1]["seconds"] = round(extra, 3)
        j["checks"].append({**value, "criterion": step[2], "mode": step[1], "turn": len(j["turns"])})
        reason = " ".join(dict.fromkeys(c["reason"] for c in j["checks"] if c["status"] == value["status"]))
        j.update(status=value["status"], reason=reason)
        j["events"].append(f"+{t['总计']:.2f}s　末轮验收完成 · " + value["reason"])
        report(j)
        row.pop("grading", None)
        row.update(measure(j))

    def close(self):
        try:
            self.finish()
        finally:
            self.pool.shutdown(wait=True)
