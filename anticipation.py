"""Begin grading a completed, attributable answer during the stability read.

No UI handle or page reaches a worker. Only a matching second observation can
redeem the result. This operation cannot unlock a follow-up or a phone action.
"""

from __future__ import annotations

import os
import time
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy

import cloud
import grading


class Ticket:
    def __init__(self, question, work):
        self.question = question
        self.work = work
        self.anchor = self.value = self.future = None
        self.revoked = self.used = self.confirmed = False
        self.pool = None

    def revoke(self):
        if self.future is not None:
            self.revoked = True

    def observe(self, receipt, page, answer):
        if self.used or self.revoked:
            return
        if not answer or self.question != receipt.prompt:
            self.revoke()
            return
        anchor = receipt.completed_card(page)
        if self.future is not None:
            if not anchor or anchor != self.anchor or answer != self.value:
                self.revoke()
            elif receipt.observations == self.index + 1:
                self.confirmed = True
            return
        if not anchor:
            return
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="reply-evidence")
        self.anchor = anchor
        self.index = receipt.observations
        self.value = answer
        self.future = self.pool.submit(self.work, answer)

    def claim(self, turn):
        if self.used:
            return None
        self.used = True
        proof = turn.get("reply_evidence") or {}
        if (
            not self.revoked
            and self.confirmed
            and self.future is not None
            and turn.get("kind") == "text"
            and turn.get("prompt") == self.question
            and turn.get("answer") == self.value
            and turn.get("has_image") is False
            and turn.get("observed") is True
            and turn.get("submission") == "observed"
            and "wait" in turn
            and proof.get("linked") is True
            and proof.get("prompt_seen") is True
            and proof.get("detached") is False
            and proof.get("lookback") is False
            and proof.get("observations") == self.index + 1
        ):
            future, self.future = self.future, None
            self.pool.shutdown(wait=False)
            self.pool = None
            return future
        self.close()
        return None

    def close(self):
        self.used = True
        if self.pool:
            self.pool.shutdown(wait=True, cancel_futures=True)
            self.pool = None
        self.work = self.future = self.anchor = self.value = None


def prepare(runner, job, plan, index, meter):
    """The built-in evaluator is pure. External hooks, images and OCR retain their own ordering."""
    steps = plan["steps"]
    turn = job["turns"][-1]
    if (
        os.getenv("XY_DISABLE_EARLY_GRADE") == "1"
        or os.getenv("XY_DISABLE_PARALLEL_GRADE") == "1"
        or runner.hybrid
        or runner.judge_fn not in (runner.assess, cloud.judge)
        or runner.planner_fn is not cloud.plan
        or runner.app_name != "小艺"
        or (runner.planner and runner.planner.get("provider") != "opencode-go")
        or any(plan.get(k) for k in ("scope", "screen", "uses_image", "context_image", "agent"))
        or any(job.get(k) for k in ("conversation", "visual_requested", "auto_import", "demonstration"))
        or any(c.get("status") != "pass" for c in job["checks"])
        or steps[index] != ["submit", "text"]
        or index + 1 >= len(steps)
        or steps[index + 1][:2] != ["verify", "semantic"]
        or turn.get("has_image") is not False
        or any(t.get("kind") != "text" or t.get("has_image") for t in job["turns"])
        or (plan.get("conditional") and len(job["turns"]) == 1)
    ):
        return None
    # Copy only the data the regular grader would receive. No invented wait
    # or observation marker. Conditional proofs require the committed receipt.
    text = turn["prompt"]
    task = job["task"] if len(job["turns"]) == plan["turns"] else text
    criterion = steps[index + 1][2]
    prior = [dict(prompt=r["prompt"], answer=r["answer"]) for r in job["turns"][:-1]]
    case = cloud.assessment_turn(job["task"], dict(prompt=text, has_image=False), job["checks"])
    api = deepcopy(runner.planner)

    def evaluate(answer):
        args = (task, prior, dict(case, answer=answer), "semantic", criterion, api)
        return meter.call("judge", grading._evaluate, cloud.judge, args)

    return Ticket(text, evaluate)


def resolve(future, turn, boundary=None):
    value, started, finished, wall = future.result()
    boundary = time.monotonic() if boundary is None else boundary
    turn["early_grade"] = {
        "matched": True,
        "elapsed": round(max(0, finished - started), 4),
        "overlap": round(max(0, min(finished, boundary) - started), 4),
    }
    return value, started, finished, wall
