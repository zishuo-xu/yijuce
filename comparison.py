"""Paired comparisons of saved intent-based batches. No model calls or device access."""

from __future__ import annotations

import datetime
import html
import json
import math
from copy import deepcopy
from pathlib import Path

import modelmeter
from batches import TERMINAL, distribution

OBSERVED = ("pass", "review", "fail")
LABELS = {
    "pass": "通过",
    "review": "待复核",
    "fail": "未通过",
    "stopped": "停止",
    "error": "异常",
    "skipped": "未启动",
}


def _duration(x):
    return x if type(x) in (float, int) and 0 <= x <= 1e9 and math.isfinite(x) else None


def _contract(batch):
    spec = batch.get("spec") or {}
    cases = spec.get("cases") or []
    rows = batch.get("items") or []
    if (
        batch.get("status") not in TERMINAL
        or not cases
        or len(cases) != len(rows)
        or any(
            r.get("status") not in TERMINAL or not c.get("task") or c.get("task") != r.get("task")
            for c, r in zip(cases, rows)
        )
    ):
        raise ValueError("需要两个已结束、记录完整且测试目标一致的批次。")
    # Preserve order, repeated goals, inputs, attachment choices and all budgets.
    # Display names, unlike task text, need not be identical.
    return json.dumps(
        {
            "cases": [{k: v for k, v in c.items() if k != "name"} for c in cases],
            "limits": [spec.get(k) for k in ("max_images", "max_sends")],
            "context": [bool(spec.get(k)) for k in ("clear_context", "delete_history")],
        },
        sort_keys=True,
        ensure_ascii=False,
        allow_nan=False,
    )


def _side(row):
    stats = row.get("stats") or {}
    return dict(
        status=row["status"],
        sent=row.get("sent"),
        unconfirmed=row.get("unconfirmed", 0),
        interaction=_duration(stats.get("interaction")),
        total=_duration(stats.get("total")),
    )


def _pair(left, right):
    before, after = _side(left), _side(right)
    eligible = (
        all(
            s["status"] in OBSERVED
            and not s["unconfirmed"]
            and s["interaction"] is not None
            and type(s["sent"]) is int
            and s["sent"] >= 0
            for s in (before, after)
        )
        and before["sent"] == after["sent"]
    )
    a, b = before["status"] == "pass", after["status"] == "pass"
    return dict(
        task=right["task"],
        name=right.get("name") or right["task"][:36],
        before=before,
        after=after,
        eligible=eligible,
        delta=round(after["interaction"] - before["interaction"], 3) if eligible else None,
        change="same" if a == b else "gained" if b else "lost",
    )


def compare(before, after):
    if not before.get("id") or not after.get("id") or before["id"] == after["id"]:
        raise ValueError("请选择另一个已结束的批次作为基线。")
    if _contract(before) != _contract(after):
        raise ValueError("用例顺序、输入、样图、发送预算或会话策略不一致，无法做同题对比。")
    rows = [_pair(a, b) for a, b in zip(before["items"], after["items"])]
    paired = [r for r in rows if r["eligible"]]

    def describe(source, side):
        durations = [r[side]["interaction"] for r in paired]
        return {
            "id": source["id"],
            "created": source.get("created", ""),
            "model_usage": source.get("model_usage"),
            "decision": source.get("decision"),
            "seconds": _duration(source.get("seconds")),
            "wall_seconds": _duration(source.get("wall_seconds")),
            "clock_gap": source.get("clock_gap"),
            "released": source.get("released"),
            "original_pass": source.get("_root_pass", sum(r[side]["status"] == "pass" for r in rows)),
            "continuations": source.get("_continuations", []),
            "pass": sum(r[side]["status"] == "pass" for r in rows),
            "counts": {status: sum(r[side]["status"] == status for r in rows) for status in LABELS},
            "first_decisions": sum(
                r[side]["status"] in ("pass", "fail") and not r[side]["unconfirmed"] for r in rows
            ),
            "interaction": distribution(durations),
            "under_5s": sum(t <= 5 for t in durations),
            "under_4s": sum(t < 4 for t in durations),
            "total_time": distribution(
                [
                    r[side]["total"]
                    for r in paired
                    if r["before"]["total"] is not None and r["after"]["total"] is not None
                ]
            ),
        }

    return dict(
        version=1,
        total=len(rows),
        paired=len(paired),
        rows=rows,
        before=describe(before, "before"),
        after=describe(after, "after"),
    )


def _joined(queue, record, index):
    """Only incorporate verified child attempts at their original skipped positions."""
    _contract(record)
    merged = deepcopy(record)
    merged["_root_pass"] = sum(r["status"] == "pass" for r in record["items"])
    merged["_continuations"] = []
    current = record
    seen = {record["id"]}
    positions = list(range(len(record["items"])))
    while current["status"] in ("stopped", "error"):
        choices = [e for e in index if e.get("parent") == current["id"] and e["id"] not in seen]
        if len(choices) != 1:
            break
        child = queue.get(choices[0]["id"])
        if (
            child.get("released") is not True
            or child.get("request_id") != "resume-" + current["id"]
            or child.get("parent") != current["id"]
            or child.get("status") not in TERMINAL
        ):
            break
        skipped = [
            i for i, r in enumerate(current["items"]) if r.get("status") == "skipped" and not r.get("id")
        ]
        if not skipped:
            break
        source = current["spec"]
        remaining = [source["cases"][i] for i in skipped]
        plans = [r.get("plan") or {} for r in current["items"] if r.get("id")]
        expected = {
            **source,
            "cases": remaining,
            "max_sends": max(0, source.get("max_sends", 0) - sum(p.get("turns", 0) for p in plans)),
            "max_images": max(
                0,
                source.get("max_images", 0)
                - sum(p.get("steps", []).count(["submit", "image"]) for p in plans),
            ),
        }
        try:
            if _contract(child) != _contract(
                {**current, "spec": expected, "items": [current["items"][i] for i in skipped]}
            ):
                break
        except (ValueError, KeyError, TypeError):
            break
        if any(not r.get("id") and r.get("status") != "skipped" for r in child["items"]):
            break
        positions = [positions[i] for i in skipped]
        for slot, row in zip(positions, child["items"]):
            merged["items"][slot] = deepcopy(row)
        merged["_continuations"].append(
            dict(
                id=child["id"],
                status=child["status"],
                started=sum(bool(r.get("id")) for r in child["items"]),
            )
        )
        a, b = _duration(merged.get("seconds")), _duration(child.get("seconds"))
        merged["seconds"] = round(a + b, 3) if a is not None and b is not None else None
        wa, wb = _duration(merged.get("wall_seconds")), _duration(child.get("wall_seconds"))
        merged["wall_seconds"] = round(wa + wb, 3) if wa is not None and wb is not None else None
        if child.get("clock_gap") is not None:
            merged["clock_gap"] = child["clock_gap"]
        merged["model_usage"] = (
            modelmeter.combine(merged["model_usage"], child["model_usage"])
            if merged.get("model_usage") and child.get("model_usage")
            else None
        )
        seen.add(child["id"])
        current = child
    return merged


def lookup(queue, uid, base=None):
    recent = queue.listing()
    current = _joined(queue, queue.get(uid), recent)
    key = _contract(current)
    now = datetime.datetime.fromisoformat(current["created"]).timestamp()
    candidates = []
    for entry in recent:
        if entry.get("id") == uid or entry.get("status") not in TERMINAL:
            continue
        try:
            t = datetime.datetime.fromisoformat(entry["created"]).timestamp()
        except (KeyError, TypeError, ValueError):
            continue
        if t < now:
            candidates.append((t, entry["id"]))
    alternatives = []
    for _, rid in sorted(candidates, reverse=True):
        try:
            earlier = queue.get(rid)
            if _contract(earlier) == key:
                complete = earlier["status"] in OBSERVED and all(
                    row.get("status") in OBSERVED
                    and not row.get("unconfirmed")
                    and _duration((row.get("stats") or {}).get("interaction")) is not None
                    for row in earlier["items"]
                )
                alternatives.append(dict(id=rid, created=earlier["created"], complete=complete))
        except (ValueError, OSError, KeyError, TypeError):
            continue
    if not base and not alternatives:
        raise ValueError(
            "最近 100 个批次里没有更早的同题记录。用「载入目标」保留相同的输入和预算，再运行后即可对比。"
        )
    # Preserve chronology in the chooser. Never sort candidates by speed or success.
    if not base:
        base = next((a["id"] for a in alternatives if a["complete"]), alternatives[0]["id"])
    earlier = queue.get(base)
    result = compare(_joined(queue, earlier, recent), current)
    result["baselines"] = alternatives
    return result


def render(result):
    def e(s):
        return html.escape(str(s))

    n = result["total"]
    k = result["paired"]
    left = result["before"]
    right = result["after"]

    def sec(v):
        return f"{v:.2f} s" if v is not None else "—"

    def before_after(fn):
        return f"{fn(left)} → {fn(right)}"

    metrics = [
        ("测试通过", before_after(lambda x: f"{x['pass']}/{n}")),
        ("首判覆盖", before_after(lambda x: f"{x['first_decisions']}/{n}")),
        ("手机操作最慢", before_after(lambda x: sec(x["interaction"].get("maximum"))) if k else "—"),
        ("手机操作中位", before_after(lambda x: sec(x["interaction"].get("p50"))) if k else "没有可比耗时"),
        ("手机操作 P95", before_after(lambda x: f"{x['interaction']['p95']:.3f} s") if k else "—"),
        ("操作少于 4 秒", before_after(lambda x: f"{x['under_4s']}/{k}") if k else "—"),
        ("单条总计 P95", before_after(lambda x: sec(x["total_time"].get("p95")))),
        ("整批执行", before_after(lambda x: sec(x["seconds"]))),
    ]
    if any(x.get("wall_seconds") is not None for x in (left, right)):
        metrics.append(("系统时钟经过", before_after(lambda x: sec(x["wall_seconds"]))))
    for name, side in (("基线", left), ("本次", right)):
        if side.get("model_usage", {}) and side["model_usage"].get("calls"):
            metrics.append((name + "模型用量", modelmeter.describe(side["model_usage"])))
    cards = "".join(f"<div><small>{e(title)}</small><b>{e(value)}</b></div>" for title, value in metrics)
    rows = []
    for i, r in enumerate(result["rows"], 1):
        a, b = r["before"], r["after"]
        text = f"{r['delta']:+.2f} s" if r["eligible"] else "不可比"
        klass = "gain" if r["change"] == "gained" else "loss" if r["change"] == "lost" else ""
        rows.append(
            f'<article><div class="title"><b>{i:02d}　{e(r["name"])}</b><strong class="{klass}">{e(LABELS[a["status"]])} → {e(LABELS[b["status"]])}</strong></div>'
            f'<p>{e(r["task"])}</p><div class="line"><span>手机操作　{sec(a["interaction"])} → {sec(b["interaction"])}</span><b>{text}</b></div></article>'
        )
    notices = []
    for label, g in (("基线", left), ("本次", right)):
        if g.get("clock_gap"):
            notices.append(
                f"<p>{label}存在系统时钟和程序计时不一致的区间，请核对原批次，谨慎比较耗时。</p>"
            )
        if g.get("released") is False:
            notices.append(f"<p>{label}批次结束时未确认 USB 已释放。</p>")
        counts = g.get("counts", {})
        items = [f"{e(LABELS[status])} {e(counts[status])}" for status in LABELS if counts.get(status)]
        if items:
            notices.append(f"<p>{label}　{' · '.join(items)}</p>")
        if g.get("continuations"):
            notices.append(
                f"<p>{label}原批通过 {g['original_pass']}/{n}，纳入 {len(g['continuations'])} 次接续后通过 {g['pass']}/{n}。仅补入从未启动的项目。原有失败或异常保留，批次耗时合计不含两段间隔。</p>"
            )
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>一句测 · 同题对比</title><style>
*{{box-sizing:border-box}}body{{background:#f2f6f5;color:#182e30;font:15px/1.6 system-ui,sans-serif;max-width:1000px;padding:20px;margin:auto;overflow-wrap:anywhere}}
header{{padding:15px 0}}h1{{font-size:28px;margin:8px 0}}p,small{{color:#526b70}}small{{display:block;font-size:13px}}
section{{display:grid;gap:10px;grid-template-columns:repeat(2,minmax(0,1fr))}}section div,article{{border:1px solid #dae5e2;background:white;padding:14px 18px;border-radius:12px;break-inside:avoid}}
section b{{font-size:20px;display:block;margin-top:4px}}article{{margin-top:12px}}.title,.line{{display:flex;gap:8px;justify-content:space-between;flex-wrap:wrap}}.line{{font-variant-numeric:tabular-nums}}.gain,header b{{color:#006d5a}}.loss{{color:#aa4323}}@media(max-width:580px){{section{{grid-template-columns:1fr}}body{{padding:12px}}}}
</style><header><b>一句测　/　批次分析</b><h1>同题对比</h1><small>基线　{e(left["created"])}　{e(left["id"])}</small><small>本次　{e(right["created"])}　{e(right["id"])}</small></header>
<section>{cards}</section>{"".join(notices)}<p>通过数按全部 {n} 条计算，含异常和未启动项。手机操作按 {k} 对取样，要求两边都有完整计时和相同的已确认发送次数。负数表示本次用时更少。P95 按最近秩统计，4.000 秒不计入少于 4 秒。单条总计包括规划与连接、交互、等待和验收，不摊入批次共用的预览时间。</p>
<p>比较相同的测试目标与会话策略。实际输入、手机环境、模型响应和历史上下文可能不同。整批执行不含单独预览。首判覆盖统计给出通过或未通过结论且没有未确认发送的任务。判定准确率需要独立参考答案。</p>
{"".join(rows)}</html>"""


def main():
    import argparse

    p = argparse.ArgumentParser(description="离线对比两份同题批次 JSON，无需连接手机。")
    p.add_argument("baseline", type=Path)
    p.add_argument("current", type=Path)
    p.add_argument("--html", type=Path)
    args = p.parse_args()
    try:
        a, b = (json.loads(path.read_text(encoding="utf-8-sig")) for path in [args.baseline, args.current])
        result = compare(a, b)
        if args.html:
            with args.html.open("x", encoding="utf-8") as f:
                f.write(render(result))
        else:
            print(json.dumps(result, ensure_ascii=False, indent=2))
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as err:
        p.error(str(err))


if __name__ == "__main__":
    main()
