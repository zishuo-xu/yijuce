"""Compact, versioned descriptions and receipts for the local test runner.

A goal is data. Only Runner can turn a validated, server-owned plan into device actions.
"""

from __future__ import annotations

import hashlib
import hmac
import json

import branches
import modelmeter
import supervision
from batches import measure

PROTOCOL = "yijuce/1"
TTL = 600


def plan_id(epoch, task, inputs, demonstration, plan):
    data = json.dumps(
        [PROTOCOL, task, inputs, demonstration, plan],
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return "p1_" + hmac.new(epoch, data, hashlib.sha256).hexdigest()


def effects(plan):
    """Count from validated actions, never trust model counters or a tool argument."""
    steps = plan["steps"]
    actions = [s[0] for s in steps]
    return {
        "sends": actions.count("submit"),
        **({"adaptive_followup": True} if "inquire" in actions else {}),
        **({"document": True} if ["submit", "document"] in steps else {}),
        "images": sum(s[:2] == ["submit", "image"] for s in steps),
        "attachment": "attach" in actions,
        "screen_read": bool(plan.get("screen")),
        "navigation": any(a in ("seek", "inspect", "field", "objective") for a in actions),
        "app_switch": plan.get("scope") == "state" or any(s[:2] == ["verify", "foreground"] for s in steps),
        "agent": plan.get("agent") or plan.get("destination") or None,
        "direct_ui": any(a in ("tap", "swipe", "back", "field", "objective") for a in actions),
        "continuation": bool(plan.get("context_image")),
        **({"auto_on_paste": True} if "field" in actions else {}),
    }


def describe(plan):
    """Describe permitted effects and assertions independently of the device layout."""
    return {
        "effects": effects(plan),
        **(
            {
                "choices": [
                    dict(
                        step=i + 1, options=branches.describe(s, meaning=bool(plan.get("semantic_choice")))
                    )
                    for i, s in enumerate(plan["steps"])
                    if s[0] == "choose"
                ]
            }
            if plan.get("conditional")
            else {}
        ),
        "messages": [s[1] for s in plan["steps"] if s[0] == "type"],
        "checks": [
            {"kind": s[1], "criterion": s[2]} if s[0] == "verify" else {"kind": s[0], "targets": s[1:]}
            for s in plan["steps"]
            if s[0] in ("verify", "visible", "absent", "seek", "inspect")
        ],
    }


def compact(text, limit):
    value = text if isinstance(text, str) else ""
    return value if len(value) <= limit else value[:limit] + "…"


def list_item(run):
    """The sidebar never needs raw evidence or every detail of the last 100 jobs."""
    return {
        **{k: run[k] for k in ("id", "task", "status", "created")},
        "timing": {"总计": run.get("timing", {}).get("总计")},
    }


def summarize(run):
    """Expose only task-scoped observations. Never emit traces, paths, screenshots or settings."""
    rows = run.get("turns") or []
    status = run["status"]
    measured = measure(run) if status != "running" else {}
    timing = measured.get("stats", {})
    uncertain = sum("wait" not in t for t in rows)
    brief = {
        "protocol": PROTOCOL,
        "run_id": run["id"],
        "goal": run["task"],
        "status": status,
        "delivery": {
            "observed": len(rows) - uncertain,
            "unconfirmed": uncertain,
            "auto_resend": False,
            "credits_observed": measured.get("credits") if any(t.get("cost") for t in rows) else None,
        },
        "navigation": [
            {
                "targets": [compact(v, 60) for v in r.get("aim", []) if isinstance(v, str)],
                "decisions": r.get("decisions"),
                "returned": r.get("restored"),
            }
            for r in run.get("navigation", [])
        ],
        "final": status != "running",
        "outcome": supervision.outcome(run),
        "reason": compact(run.get("reason"), 800),
        "timing_s": {k: timing.get(k) for k in ("interaction", "wait", "evaluation", "decision", "total")},
        "evidence": [],
        "checks": [],
        "usage": {
            k: run["model_usage"][k]
            for k in (
                "calls",
                "input_tokens",
                "output_tokens",
                "charged_usd",
                "active_seconds",
                "peak_parallel",
            )
            if k in (run.get("model_usage") or {})
        },
        "next": "wait"
        if status == "running"
        else "inspect_evidence"
        if uncertain or status in ("review", "error", "stopped") or run.get("released") is False
        else "done",
    }
    if run.get("released") is False:
        brief["release_confirmed"] = False
    if "wall_seconds" in run:
        brief["timing_s"]["wall"] = run["wall_seconds"]
    if "clock_gap" in run:
        brief["timing_s"]["clock_gap"] = run["clock_gap"]
    phases = (run.get("model_usage") or {}).get("by_phase")
    if isinstance(phases, dict):
        brief["usage"]["by_phase"] = {
            k: v for k, v in phases.items() if k in modelmeter.PHASES and type(v) is int and v >= 0
        }
    if run.get("adaptations"):
        brief["adaptations"] = [
            {k: v for k, v in item.items() if k in ("step", "source", "reason", "tool", "alternative")}
            for item in run["adaptations"]
        ]
    for n, t in enumerate(rows, 1):
        text = t.get("answer") or ""
        entry = {
            "turn": n,
            "prompt": compact(t.get("prompt"), 1000),
            "observed": t.get("observed") is True,
            "submission": "observed" if "wait" in t else "pending" if status == "running" else "unknown",
            "observation_kind": "foreground" if t.get("kind") == "state" else t.get("kind"),
            "source_turn": t.get("source_turn") if type(t.get("source_turn")) is int else None,
            "answer": compact(text, 1000),
            "truncated": len(text) > 1000,
            "image_returned": t.get("preview") in ("result.png", "generated.png"),
            "screen_match": (t.get("screen_proof", {}).get("observations") or [None])[-1] == "agree"
            if t.get("screen_proof")
            else None,
        }
        field = t.get("field_evidence")
        if isinstance(field, dict):
            entry["input_method"] = "auto_on_paste"
            entry["result_ms"] = [
                sample["ms"]
                for sample in field.get("samples", [])
                if isinstance(sample, dict) and type(sample.get("ms")) is int
            ]
            entry["returned"] = field.get("returned") is True and run.get("recovery", {}).get("ok") is True
        if t.get("foreground"):
            entry["foreground_target"] = compact(t["foreground"].get("target"), 64)
            entry["returned"] = run.get("recovery", {}).get("ok") is True
        brief["evidence"].append(entry)
    for c in run.get("checks", []):
        brief["checks"].append(
            {
                "turn": c.get("turn"),
                "kind": c.get("mode"),
                "status": c.get("status"),
                "reason": compact(c.get("reason"), 400),
                "quote": compact(c.get("quote"), 240),
            }
        )
    if run.get("lineage"):
        brief["continuity"] = compact(run["lineage"].get("reason"), 400)
    return brief
