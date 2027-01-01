"""Export observations before independent review. Score only after labels are bound."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path

import batches
import reporting

_ERROR = "批次、原始证据和独立标注不一致。不得删除未执行项、替换批次或覆盖首判。"


def _fields(data, names):
    return {k: data[k] for k in names.split() if k in data}


def _turn(t):
    v = _fields(t, "prompt answer kind submission observed has_image")
    if f := t.get("foreground"):
        v["focus"] = _fields(f, "before samples active")
    if f := t.get("field_evidence"):
        v["field"] = [
            _fields(s, "input answer locale title active same_host") for s in f.get("samples", [])
        ]
    return v


def _route(r):
    def sample(s):
        return {
            **_fields(s, "owner title header foreground"),
            "labels": [h.get("label") for h in s.get("hits", [])],
        }

    return dict(
        inside=r.get("inside"),
        reads=[sample(s) for s in r.get("samples", [])],
        resumed=[sample(s) for s in r.get("resumed", [])],
        returned=r.get("restored"),
    )


def blind(batch, jobs):
    """Allowlist evidence. No automatic verdict, reasoning, screenshot or timing."""
    items = batch["items"]
    if not items or batch["status"] in ("running", "planning") or len(items) != len(batch["spec"]["cases"]):
        raise ValueError(_ERROR)
    rows = []
    seen = set()
    for i, (case, row) in enumerate(zip(batch["spec"]["cases"], items), 1):
        if case["task"] != row["task"] or row["status"] not in batches.TERMINAL:
            raise ValueError(_ERROR)
        item = dict(index=i, task=case["task"])
        rows.append(item)
        rid = row.get("id")
        if not rid:
            if row["status"] in ("pass", "fail", "review"):
                raise ValueError(_ERROR)
            continue
        r = jobs.get(rid)
        if (
            rid in seen
            or not r
            or r["id"] != rid
            or r["batch"] != batch["id"]
            or r["task"] != row["task"]
            or r["status"] != row["status"]
        ):
            raise ValueError(_ERROR)
        seen.add(rid)
        item.update(
            turns=[_turn(t) for t in r.get("turns", [])], pages=[_route(g) for g in r.get("navigation", [])]
        )
        if recovery := r.get("recovery"):
            item["returned"] = recovery.get("ok")
        if proof := r.get("native_evidence"):
            item["native"] = _fields(proof, "sha file original lines formats language")
            item["native"]["captures"] = [s.get("sha") for s in proof.get("frames", [])]
    digest = hashlib.sha256(
        json.dumps([batch["id"], rows], sort_keys=True, ensure_ascii=False, allow_nan=False).encode()
    ).hexdigest()
    return dict(fingerprint=digest, cases=rows)


def complete(run, item):
    if not run or item.get("unconfirmed") or item.get("release_failed") or run.get("released") is False:
        return False
    if "recovery" in run and run["recovery"].get("ok") is not True:
        return False
    if any(page.get("restored") is not True for page in run.get("navigation", [])):
        return False
    if "loop" in run and run["loop"].get("completed") is not True:
        return False
    turns = run.get("turns", [])
    return len(turns) == run.get("plan", {}).get("turns") and all(
        t.get("submission") == "observed" and t.get("observed") is True and "wait" in t for t in turns
    )


def score(batch, jobs, review):
    packet = blind(batch, jobs)
    rows = review.get("labels")
    if (
        review.get("fingerprint") != packet["fingerprint"]
        or not isinstance(rows, list)
        or len(rows) != len(packet["cases"])
    ):
        raise ValueError(_ERROR)
    pairs = []
    details = []
    for idx, (item, ref) in enumerate(zip(batch["items"], rows), 1):
        if (
            not isinstance(ref, dict)
            or type(ref.get("index")) is not int
            or ref["index"] != idx
            or ref.get("reference") not in ("pass", "fail", "uncertain")
            or any(type(ref.get(k)) is not bool for k in ("assisted", "verified"))
        ):
            raise ValueError(_ERROR)
        status = item["status"]
        gold = ref["reference"]
        pairs.append((status, gold))
        finished = complete(jobs.get(item.get("id")), item) and ref["verified"]
        correct = status == gold and gold != "uncertain"
        details.append(
            dict(
                index=idx,
                first=status,
                reference=gold,
                verified=finished,
                assisted=ref["assisted"],
                autonomous=finished and not ref["assisted"] and correct,
            )
        )
    n = len(details)
    autonomous = sum(d["autonomous"] for d in details)
    return dict(
        total=n,
        autonomous=autonomous,
        autonomy_rate=autonomous / n,
        assisted=sum(d["assisted"] for d in details),
        verified=sum(d["verified"] for d in details),
        first=reporting.score(pairs),
        cases=details,
    )


def main():
    p = argparse.ArgumentParser(description="导出盲评材料，或用独立标注核对首次验收与自主完成率。")
    p.add_argument("batch", type=Path, help="本机 reports/batches/<id>/batch.json")
    p.add_argument("--labels", type=Path, help="包含 fingerprint 和全部 labels 的 JSON 文件")
    args = p.parse_args()
    path = args.batch.resolve()
    b = json.loads(path.read_text())
    if path.name != "batch.json" or path.parent.name != b["id"] or path.parent.parent.name != "batches":
        raise ValueError(_ERROR)
    root = path.parents[2]
    jobs = {}
    for row in b["items"]:
        if rid := row.get("id"):
            if not re.fullmatch(batches.ID, rid):
                raise ValueError(_ERROR)
            filename = root / rid / "run.json"
            if filename.resolve() != filename:
                raise ValueError(_ERROR)
            jobs[rid] = json.loads(filename.read_text())
    result = score(b, jobs, json.loads(args.labels.read_text())) if args.labels else blind(b, jobs)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
