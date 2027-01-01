"""Portable, self-contained run reports. Never include full-device screenshots."""

import base64
import html

import modelmeter
import supervision

STATUS = {
    "pass": "通过",
    "review": "待复核",
    "fail": "未通过",
    "error": "执行异常",
    "stopped": "已停止",
    "running": "执行中",
}
NAMES = {
    "open": "打开",
    "objective": "根据现场选择验证工具",
    "seek": "动态查找同屏控件",
    "inspect": "进入页面并查找",
    "agent": "进入智能体",
    "field": "核对专用输入框与目标语言",
    "attach": "选择样图",
    "type": "输入",
    "choose": "按上一轮完整回复选择追问",
    "inquire": "依据本轮实际回答生成一次追问",
    "submit": "发送并观察",
    "verify": "验收",
    "tap": "点击",
    "visible": "检查可见",
    "absent": "检查不可见",
    "back": "返回",
    "swipe": "滑动",
}


SENSOR_FIELDS = (
    ("layouts", "整页读取次数"),
    ("layout_ms", "整页读取(ms)"),
    ("queries", "局部查询次数"),
    ("query_ms", "局部查询含属性(ms)"),
    ("window_ms", "窗口查询(ms)"),
    ("shared_reads", "复用页面次数"),
    ("fast_fields", "快速核对输入框次数"),
    ("full_focus", "整页复核焦点次数"),
    ("fresh_focus", "沿用即时焦点次数"),
    ("editor_transfers", "接续定位空输入框次数"),
    ("focus_repeats", "聚焦后增读次数"),
    ("echo_repeats", "回显增读次数"),
    ("paste_delay_ms", "粘贴后初次等候(ms)"),
    ("scrolls", "长回复核验滚动次数"),
    ("screens", "本机识屏次数"),
    ("screen_ms", "本机识屏(ms)"),
)


def clock_note(record):
    gap = record.get("clock_gap")
    if type(gap) not in (float, int) or abs(gap) < 1:
        return ""
    wall = record.get("wall_seconds")
    info = f"系统时钟经过 {wall:.2f} 秒，" if type(wall) in (float, int) else ""
    return info + f"与程序计时相差 {abs(gap):.2f} 秒。请检查电脑睡眠或时钟调整，谨慎比较耗时。"


def sensor_line(s):
    if not s:
        return ""

    def read(k):
        return max(0, s.get(k, 0)) if type(s.get(k)) is int else 0

    notes = [
        f"整页读取 {read('layouts')} 次 / {read('layout_ms') / 1000:.2f} s",
        f"局部查询 {read('queries')} 次 / {read('query_ms') / 1000:.2f} s",
        f"窗口查询 {read('window_ms') / 1000:.2f} s",
    ]
    if read("probe_reads"):
        notes.append(
            f"焦点快查命中 {read('probe_matches')}/{read('probe_reads')} 次，用时 {read('probe_ms') / 1000:.2f} s"
        )
    if read("fast_fields"):
        notes.append(f"快速核对输入框 {read('fast_fields')} 次")
    for key, label in (
        ("full_focus", "整页复核焦点"),
        ("fresh_focus", "沿用即时焦点"),
        ("editor_transfers", "接续定位空输入框"),
        ("focus_repeats", "聚焦后增读"),
        ("echo_repeats", "回显增读"),
        ("scrolls", "滚动复核长回复"),
    ):
        if read(key):
            notes.append(f"{label} {read(key)} 次")
    if read("paste_delay_ms"):
        notes.append(f"粘贴后初次等候 {read('paste_delay_ms')} ms")
    if read("shared_reads"):
        notes.append(f"复用新鲜页面 {read('shared_reads')} 次")
    if read("screens"):
        notes.append(f"本机识屏 {read('screens')} 次 / {read('screen_ms') / 1000:.2f} s")
    return " · ".join(notes)


def sensor_html(job):
    lines = []
    lineage = job.get("lineage")
    if isinstance(lineage, dict) and lineage.get("reason"):
        lines.append("<p>前后图关联　" + html.escape(str(lineage["reason"])) + "</p>")
    stats = sensor_line(job.get("sensing"))
    if stats:
        lines.append("<p>" + stats + "</p><small>这些读屏计数已包含在各执行阶段中，耗时可能重叠。</small>")
    for i, t in enumerate(job.get("turns", []), 1):
        field = t.get("field_evidence")
        if isinstance(field, dict):
            parts = " · ".join(str(x) for x in field.get("field", []))
            evidence = "、".join(
                f"{item['ms'] / 1000:.3f} 秒"
                for item in field.get("samples", [])
                if isinstance(item, dict) and type(item.get("ms")) is int
            )
            lines.append(
                "<p>"
                + html.escape(parts)
                + "　尝试粘贴 "
                + html.escape(str(field.get("pastes", 0)))
                + " 次。页面可在粘贴后自动处理。</p>"
            )
            lines.append(
                "<p>稳定结果采样　"
                + (evidence or "证据不足")
                + "　"
                + ("已确认返回普通对话" if field.get("returned") else "未确认返回")
                + "</p>"
            )
        if t.get("reply_evidence", {}).get("detached"):
            lines.append(f"<p>第 {i} 轮 · 问题已滚出视口，已核对同一张回复卡的连续观测。</p>")
        proof = t.get("screen_proof")
        if isinstance(proof, dict):
            reason = html.escape(str(proof.get("reason") or "本轮识屏待复核。"))
            lines.append(f"<p>第 {i} 轮 · 本机识屏　{reason}</p>")
    return '<div class="dialog"><h3>页面读取</h3>' + "".join(lines) + "</div>" if lines else ""


def render(f, j):
    advice = supervision.outcome(j)
    outcome_note = (
        ("<p><b>" + html.escape(advice["label"]) + "</b>　" + html.escape(advice["detail"]) + "</p>")
        if advice and advice["detail"]
        else ""
    )

    def e(s):
        return html.escape(str(s))

    def photo(name, title):
        if not (f / name).exists():
            return ""
        raw = base64.b64encode((f / name).read_bytes()).decode()
        return f'<figure><figcaption>{title}</figcaption><img alt="{title}" src="data:image/png;base64,{raw}"></figure>'

    app = e(j.get("app", "小艺"))
    p = j.get("plan", {})
    demo = j.get("demonstration")
    origin = ""
    if demo:
        timeline = "".join(
            f"<tr><td>{o['ms'] / 1000:.2f} s</td><td>{e(o['text'])}</td></tr>" for o in demo["observations"]
        )
        source = ("模拟录屏" if demo["synthetic"] else "录屏") + " · " + e(demo["source"])
        origin = f"<h2>录屏示范</h2><p>{source}</p><small>下列内容用于复原测试意图。本次结论只依据这次运行的观测。</small><details><summary>查看演示时间线</summary><table>{timeline}</table></details>"
    windows = route_html(j) + sensor_html(j)
    for turn in j.get("turns", []):
        focus = turn.get("foreground")
        if not focus:
            continue
        history = "".join(
            f"<tr><td>+{ms / 1000:.3f} s</td><td>{e(name)}</td></tr>" for ms, name in focus["samples"]
        )
        current = focus.get("active")
        extra = f"另查交互窗口为{e(current[1])}。" if current else ""
        recovery = j.get("recovery", {})
        windows += f"<h2>前台应用核验</h2><p>发送前为{e(focus['before'])}，预期为{e(focus['target'])}。{extra}</p><p>{e(recovery.get('reason', '未确认返回。'))}</p><details><summary>查看 {len(focus['samples'])} 次系统焦点采样</summary><table><tr><th>相对发送时刻</th><th>焦点窗口</th></tr>{history}</table></details>"
    m = j.get("metrics", {})
    status = STATUS.get(j["status"], "处理中")
    details = (
        "".join(
            f"<tr><td>{label}</td><td>{e(m['before'][k])}</td><td>{e(m['after'][k])}</td></tr>"
            for k, label in [
                ("chroma", "平均通道极差"),
                ("p95", "通道极差 P95"),
                ("luma", "平均亮度"),
                ("warmth", "红蓝通道差"),
            ]
        )
        if m
        else ""
    )
    times = "".join(
        f"<div><small>{e(k)}</small><strong>{e(v)} s</strong></div>" for k, v in j.get("timing", {}).items()
    )
    turns = "".join(
        "<h3>第 "
        + str(i + 1)
        + " 轮</h3><small>"
        + (
            ("已核对输入原文" if t.get("field_evidence") else "实际发送")
            if "wait" in t or "answer" in t or t.get("observed") is True
            else "计划输入 · 未确认发送结果"
        )
        + "</small><p>"
        + e(t["prompt"])
        + "</p>"
        + (
            "<small>"
            + ("页面结果" if t.get("field_evidence") else app + "回复")
            + "</small><blockquote>"
            + e(t["answer"])
            + "</blockquote>"
            if "answer" in t
            else ""
        )
        for i, t in enumerate(j.get("turns", []))
    )
    checks = "".join(
        '<div class="check"><b>'
        + STATUS[c["status"]]
        + "　"
        + e(c["criterion"])
        + "</b><p>"
        + e(c["reason"])
        + "</p>"
        + ("<q>" + e(c["quote"]) + "</q>" if c.get("quote") else "")
        + "</div>"
        for c in j.get("checks", [])
    )

    def describe(s):
        if s[0] == "choose":
            return (
                " ／ ".join("「" + k + "」 → 「" + m + "」" for k, m in zip(s[1::2], s[2::2]))
                + "。仅按唯一匹配项追问。"
            )
        return " · ".join(s[1:])

    plan = "".join(
        "<li>"
        + e(
            ({"submit": "粘贴一次并观察", "type": "准备原文"} if p.get("panel") else {}).get(
                s[0], NAMES[s[0]]
            )
        )
        + "　"
        + e(describe(s))
        + "</li>"
        for s in p.get("steps", [])
    )
    pictures = (
        photo("generated.png", "首轮生成图") if p.get("context_image") else photo("input.png", "输入样图")
    ) + photo("result.png", "同一对话的编辑结果" if p.get("context_image") else "小艺返回预览")
    image_metrics = (
        f"""<table><tr><th>图像指标</th><th>输入</th><th>结果</th></tr>{details}</table><p>亮度结构相关系数　{e(m.get("correlation", "—"))}　　左右镜像相关系数　{e(m.get("mirror", "—"))}</p>"""
        if m
        else ""
    )
    c = j.get("connection", {})
    overlap = (
        f"任务规划 {e(c['planner_seconds'])} s 与 {e(c['channel'])} 连接 {e(c['seconds'])} s 并行。操作计至点击发送前。等待时间包括发送点击和轮询。"
        if c
        else ""
    )
    early = [t["early_grade"] for t in j.get("turns", []) if t.get("early_grade")]
    if early:
        overlap += f" 验收与复核回复重叠 {sum(v.get('overlap', 0) for v in early):.2f} s，仅将剩余等待计入验收耗时。"
        if not all(v.get("matched") for v in early):
            overlap += " 回复证据变化时已放弃预判。"
    if p.get("panel"):
        overlap = "操作包含进入专用页面和核对空输入框。等回复从尝试粘贴开始，返回小艺单独计时。"
    elif p.get("navigation") and not j.get("turns"):
        overlap = "操作包含读屏、点击、取证和返回。动态决策单列模型选路时间。"
    note = "基于对话预览，无法验证导出原图的像素细节。" if pictures else ""
    if (
        p.get("context_image")
        and len(j.get("turns", [])) == 2
        and j["turns"][1].get("observed")
        and j["turns"][1].get("has_image") is False
    ):
        note = "本次以首轮生成预览为基准。第二轮直接发送文字，没有选图、点击结果或启动编辑入口。" + note
    title = (
        e(p.get("agent", "小艺")) + " · 生图后直接发送编辑指令" if p.get("context_image") else e(j["task"])
    )
    subheading = (
        ("<details><summary>查看完整测试目标</summary><p>" + e(j["task"]) + "</p></details>")
        if p.get("context_image")
        else ""
    )
    adjustments = "".join(
        "<li>" + e(change["reason"]) + "</li>"
        for change in j.get("adaptations", [])
        if isinstance(change, dict) and change.get("reason")
    )
    if adjustments:
        adjustments = "<h2>执行中的判断</h2><ul>" + adjustments + "</ul>"
    if j.get("released") is False:
        subheading += (
            '<div class="caution">本轮已停止，HDC 测试会话释放未确认。请检查连接，不要直接重发。</div>'
        )
    if gap := clock_note(j):
        subheading += '<div class="caution">' + e(gap) + "</div>"
    if j.get("resumption"):
        subheading += '<div class="caution">' + e(j.get("note", "")) + "</div>"
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>一句测 · {app}测试记录 · {status}</title>
<style>body{{max-width:900px;margin:38px auto;padding:0 5%;color:#1e2b34;font:15px/1.68 system-ui;overflow-wrap:anywhere}}.caution{{padding:14px 18px;border-left:3px solid #b97715;background:#fff5e3;margin:14px 0;color:#80521a}}summary{{cursor:pointer;color:#11675a}}h1{{font-size:25px;line-height:1.5}}h2{{font-size:19px;margin:25px 0 8px}}h3,figcaption{{color:#107261}}article,section{{display:flex;gap:15px}}section{{flex-wrap:wrap;gap:22px;margin:20px 0}}figure{{margin:0;flex:1}}img{{width:100%;border-radius:13px}}small{{color:#64727e}}table{{width:100%;text-align:left}}td,th{{padding:7px;border-bottom:1px solid #ddd}}strong{{display:block;font-size:19px}}blockquote,.check{{background:#f1f7f5;border-radius:12px;padding:14px;margin:10px 0}}q{{color:#476974}}p,blockquote{{white-space:pre-wrap;margin:8px 0}}@media print{{body{{margin:0;font-size:12px}}}}</style>
<small>一句测　/　{app}　/　{e(j["created"])}　/　{e(j.get("model", ""))}</small>
<h1>{status}　{title}</h1>{subheading}<p>{e(j.get("reason", ""))}</p>{outcome_note}<section>{times}</section>
<small>{overlap} {e(j.get("cost") or "")}</small>{e(modelmeter.describe(j.get("model_usage")))}{turns}
<article>{pictures}</article><small>{note}</small>
{windows}<h2>验收依据</h2>{checks if checks else e(p.get("expect", ""))}{image_metrics}{origin}
{adjustments}<h2>预览与执行计划</h2><ol>{plan}</ol>
<h2>执行记录</h2>{"".join("<div>" + e(v) + "</div>" for v in j["events"])}<small>{e(j.get("note", "") if not j.get("resumption") else "")}　{e(j["id"])}</small></html>"""


def score(outcomes):
    """Compare (automatic status, independently assigned reference) pairs only."""
    rows = list(outcomes)
    for status, label in rows:
        if status not in {*STATUS, "skipped", "pending"} or label not in (
            None,
            "pass",
            "fail",
            "uncertain",
            "excluded",
        ):
            raise ValueError("无法识别判定或参考标签。")
    eligible = [(s, g) for s, g in rows if g in ("pass", "fail")]
    judged = [(s, g) for s, g in eligible if s in ("pass", "fail")]
    correct = sum(s == g for s, g in judged)
    return dict(
        total=len(rows),
        eligible=len(eligible),
        judged=len(judged),
        correct=correct,
        false_pass=judged.count(("pass", "fail")),
        false_fail=judged.count(("fail", "pass")),
        abstained=sum(s == "review" for s, _ in eligible),
        unavailable=sum(s not in ("review", "pass", "fail") for s, _ in eligible),
        accuracy=correct / len(judged) if judged else None,
        coverage=len(judged) / len(eligible) if eligible else None,
        end_to_end=correct / len(eligible) if eligible else None,
    )


def batch_csv(items):
    import csv
    import io

    def safe(value):
        if value is None:
            return ""
        if isinstance(value, str) and value.lstrip().startswith(
            ("=", "+", "-", "@", "＝", "＋", "－", "＠")
        ):
            return "'" + value
        return value

    buf = io.StringIO(newline="")
    writer = csv.writer(buf)
    writer.writerow(
        [
            "序号",
            "用例",
            "测试目标",
            "结论",
            "判定依据",
            "手机操作含点击(s)",
            "首次发送前(s)",
            "等待(s)",
            "验收(s)",
            "会话准备(s)",
            "单条总计(s)",
            "确认发送",
            "未确认",
            "积分回执",
            "运行编号",
            "目标应用",
            "首次稳定段起点(s)",
            "返回小艺(s)",
            "已确认回到小艺",
            "复用连接",
            "来自录屏",
            "导航目标",
            "已恢复目标",
            "动态决策次数",
            "动态决策(s)",
            *(title for _, title in SENSOR_FIELDS),
        ]
    )
    for i, r in enumerate(items, 1):
        stats = r.get("stats", {})
        writer.writerow(
            [
                safe(v)
                for v in (
                    i,
                    r["name"],
                    r.get("task"),
                    r["status"],
                    r.get("reason"),
                    *(
                        stats.get(k)
                        for k in ("interaction", "to_send", "wait", "evaluation", "preparation", "total")
                    ),
                    r.get("sent"),
                    r.get("unconfirmed"),
                    r.get("credits"),
                    r.get("id"),
                    r.get("foreground_target"),
                    stats.get("transition"),
                    stats.get("recovery"),
                    r.get("recovery", {}).get("ok"),
                    r.get("reused"),
                    r.get("from_recording"),
                    r.get("navigation_goals"),
                    r.get("restored_goals"),
                    r.get("decisions"),
                    stats.get("decision"),
                    *(r.get("sensing", {}).get(k) for k, _ in SENSOR_FIELDS),
                )
            ]
        )
    return buf.getvalue()


def batch_html(batch, load):
    """Self-contained, script-free evidence summary. Do not embed private photos or unrelated UI text."""
    from pathlib import Path
    from string import Template

    from batches import summary

    def esc(value):
        return html.escape(str(value if value is not None else ""))

    def sec(v):
        return f"{v:.2f}" if isinstance(v, (int, float)) else "—"

    def badge(s):
        labels = {**STATUS, "skipped": "未启动", "pending": "排队中", "planning": "规划中"}
        return f'<span class="state {esc(s) if s in labels else ""}">{labels.get(s, "未知")}</span>'

    rows = batch["items"]
    sums = summary(rows)
    times = sums["timing"]
    hits = [
        r["stats"]["interaction"]
        for r in rows
        if r.get("status") in ("pass", "review", "fail")
        and not r.get("unconfirmed")
        and r.get("stats", {}).get("interaction") is not None
    ]
    limit = f"{sums['within_4s']} / {len(hits)}" if hits else "—"
    counts = sums["counts"]
    metrics = [
        (
            "测试通过",
            f"{counts['pass']} / {len(rows)}",
            f"未通过 {counts['fail']} · 待复核 {counts['review']}",
        ),
        ("批次执行", sec(batch.get("seconds")) + " s", "不含独立预览和准备现场"),
        (
            "手机操作 P95",
            f"{times['interaction']['p95']:.3f} s" if hits else "—",
            "中位 " + sec(times["interaction"].get("p50")) + " s",
        ),
        ("操作少于 4 秒", limit, "仅统计具备完整计时的任务"),
    ]
    keys = [
        f"首判覆盖 {sums['first_decisions']} / {len(rows)}，准确率需另行核对",
        f"手机操作最慢 {sec(times['interaction'].get('maximum'))} s",
        f"单条总计 P95 {sec(times['total'].get('p95'))} s",
        f"已确认发送 {sums['sent']} 次",
        f"未确认发送 {sums['unconfirmed']} 次",
        f"积分回执合计 {sums['credits']} 分",
        f"复用 HDC 连接 {sums['reused_connections']} 次",
    ]
    if batch.get("decision", {}).get("mode") == "hybrid":
        role = "仅选路" if batch["decision"].get("scope") == "route" else "选路与首判"
        keys.append("混合决策 · Jev · " + role + " · " + batch["decision"]["model"])
    if batch.get("model_usage", {}).get("calls"):
        keys.append(modelmeter.describe(batch["model_usage"]))
    if sums.get("early_matches") or sums.get("early_discards"):
        keys.append(
            f"确认回复期间并行验收 {sums.get('early_matches', 0)} 轮，重叠 {sums.get('evidence_overlap', 0):.2f} s，放弃 {sums.get('early_discards', 0)} 轮预判。"
        )
    if sums.get("grade_overlap"):
        keys.append(f"末轮验收与后续任务重叠 {sums['grade_overlap']:.2f} s，逐条耗时不可直接相加。")
    if sums.get("sensing"):
        keys.append(sensor_line(sums["sensing"]))
    if sums["navigation_goals"]:
        keys.append(
            f"动态导航 {sums['navigation_goals']} 项，已恢复 {sums['restored_goals']} 项 · 模型决策 {sums['decisions']} 次"
        )
    if sums["handoffs"]:
        keys.append(f"前台核验 {sums['handoffs']} 次，确认返回 {sums['returned']} 次")
    if batch.get("released") is False:
        keys.append("连接释放未确认")
    if gap := clock_note(batch):
        keys.append(gap)
    if batch.get("spec", {}).get("clear_context"):
        keys.append("每条清除上下文")
    if batch.get("spec", {}).get("delete_history"):
        keys.append("每条删除对话记录")
    peak = max([1] + [r.get("stats", {}).get("total") or 0 for r in rows])
    durations, detail = [], []
    navigation = bool(sums["navigation_goals"])
    for num, row in enumerate(rows, 1):
        status = row["status"]
        s = row.get("stats", {})
        name = esc(row.get("name") or row.get("task"))
        total = s.get("total")
        act, wait, check = (s.get(k) for k in ("interaction", "wait", "evaluation"))
        decision = s.get("decision") if navigation else None
        decision_cell = f"<span>{sec(decision)}</span>" if navigation else ""
        pieces = []
        if total is not None and act is not None and wait is not None and not row.get("unconfirmed"):
            rest = max(0, total - act - wait - (check or 0) - (decision or 0))
            for css, val in zip(
                ("touch", "decision", "wait", "evaluation", "rest"), (act, decision, wait, check, rest)
            ):
                if val:
                    pieces.append(f'<i class="{css}" style="width:{100 * val / peak:.3f}%"></i>')
        durations.append(
            f'<div class="grid"><span><span class="index">{num:02}</span>{name}</span><span>{sec(act)}</span>{decision_cell}<span>{sec(wait)}</span><span>{sec(check)}</span><span class="bar">{"".join(pieces)}</span><strong>{sec(total)}</strong></div>'
        )
        rid = row.get("id")
        job = load(rid) if rid else None
        status_css = "insight" if status == "pass" else "insight issue"
        content = [f'<div class="label">测试目标</div><p>{esc(row.get("task"))}</p>']
        if not job and rid:
            content.append('<div class="note">明细不可用，仅显示原批次汇总。</div>')
        if job:
            content.append(route_html(job) + sensor_html(job))
            for idx, turn in enumerate(job.get("turns", []), 1):
                sent = "实际发送" if turn.get("observed") is True or "wait" in turn else "未确认发送"
                if turn.get("field_evidence"):
                    sent = "已核对输入原文" if "wait" in turn else "输入结果未确认"
                fragment = f'<div class="dialog"><div class="label">第 {idx} 轮 · {sent}</div><p>{esc(turn.get("prompt"))}</p>'
                if "answer" in turn:
                    fragment += f'<div class="label">实际回复</div><p>{esc(turn["answer"])}</p>'
                if turn.get("preview"):
                    fragment += '<div class="label">图片保存在单条报告，本页不附图。</div>'
                focus = turn.get("foreground")
                if focus:
                    transitions = []
                    for stamp, app in focus.get("samples", []):
                        if not transitions or transitions[-1][1] != app:
                            transitions.append((stamp, app))
                    path = " → ".join(f"{esc(x)} +{t / 1000:.2f}s" for t, x in transitions)
                    fragment += f'<div class="label">焦点变化 · 发送前为{esc(focus.get("before"))}</div><p>{path}</p>'
                    if focus.get("active"):
                        fragment += f'<div class="label">交互窗口复核</div><p>{esc(focus["active"][1])}　{esc(job.get("recovery", {}).get("reason"))}</p>'
                content.append(fragment + "</div>")
            if job.get("checks"):
                content.append('<div class="label">自动验收</div>')
                for check in job["checks"]:
                    which = f"第 {check['turn']} 轮 · " if check.get("turn") else ""
                    content.append(
                        f"<p>{badge(check.get('status'))}　{which}{esc(check.get('criterion'))}</p>"
                    )
        content.append(f'<div class="{status_css}">{esc(row.get("reason"))}</div>')
        if job:
            content.append(f'<div class="path">{esc(job.get("model"))}　·　{esc(rid)}</div>')
        expanded = " open" if status in ("fail", "review", "error", "stopped") else ""
        detail.append(
            f'<details id="case-{num}"{expanded}><summary><span class="index">{num:02}</span>{badge(status)}<span>{name}</span></summary><div class="detail">{"".join(content)}</div></details>'
        )
    first_issue = next(
        ((i, r) for i, r in enumerate(rows, 1) if r["status"] in ("fail", "error", "review", "stopped")),
        None,
    )
    conclusion = esc(batch.get("reason"))
    if first_issue:
        i, row = first_issue
        brief = str(row.get("reason") or "")[:110]
        if brief:
            conclusion += f'　<a href="#case-{i}">第 {i} 项 · {esc(row.get("name"))}</a>　{esc(brief)}'
    template = Template(Path(__file__).with_name("batch.template.html").read_text(encoding="utf-8"))
    return template.substitute(
        title=esc(batch["name"]),
        timing_class="with-decisions" if navigation else "",
        decision_header="<span>决策</span>" if navigation else "",
        decision_key='<span><i class="decision"></i>动态决策</span>' if navigation else "",
        decision_note="动态决策单列模型选路时间。复用导航提示仍会重新取证。" if navigation else "",
        date=esc(str(batch.get("created", "")).replace("T", " ")),
        badge=badge(batch["status"]),
        conclusion=conclusion,
        batchid=esc(batch.get("id")),
        metrics="".join(f"<div><span>{a}</span><b>{v}</b><small>{b}</small></div>" for a, v, b in metrics),
        keys="".join(f"<span>{esc(k)}</span>" for k in keys),
        durations="".join(durations),
        evidence="".join(detail),
    )


def route_html(job):
    """Evidence only. No chat snapshots, private layout text, geometry, or executable markup."""

    def e(value):
        return html.escape(str(value))

    sections = []
    for record in job.get("navigation", []):
        goal = "、".join(record.get("aim", []))
        if record.get("inside"):
            goal = record["inside"] + " › " + goal
        rows = []
        for i, item in enumerate(record.get("trace", []), 1):
            label = e(item["control"])
            if item.get("label_source") == "本机视觉":
                label += " · 本机视觉"
            row = f"<b>{i:02}　{e(item['via'])}</b>　{label}"
            if item["op"] == "unchanged":
                row += " · 未确认换页"
            if len(item.get("options", [])) > 1:
                row += "<br><small>当时可选　" + e(" / ".join(item["options"])) + "</small>"
            if 0 < len(item.get("present", [])) < len(record["aim"]):
                row += "<br><small>此页命中　" + e(" / ".join(item["present"])) + "</small>"
            rows.append(f"<p>{row}</p>")
        items = []
        if record.get("shared_from"):
            rows = [f"<p>复用第 {e(record['shared_from'])} 项的两次观测，单独验收，无重复点击。</p>"]
        if not rows and len(record.get("samples", [])) == 2:
            rows.append("<p>当前页已经满足目标，无需点击。</p>")
        for sample in record.get("samples", []):
            names = " · ".join(
                x["label"]
                + "（"
                + x["source"]
                + ("＋本机视觉" if x.get("screen") and x["source"] != "本机视觉" else "")
                + "）"
                for x in sample["hits"]
            )
            items.append(f"<div>+{sample['ms'] / 1000:.2f}s　{e(names)}</div>")
        for sample in record.get("resumed", []):
            labels = " · ".join(x["label"] for x in sample["hits"])
            items.append(
                f"<div>+{sample['ms'] / 1000:.2f}s　返回后核对　{e(sample['title'])} · {e(labels)}</div>"
            )
        note = "已核实返回对话" if record.get("restored") else "未确认恢复"
        sections.append(
            f'<div class="dialog"><h3>动态导航 · {e(goal)}</h3><p>在线决策 {record["decisions"]} 次 · {record["decision_ms"] / 1000:.2f} 秒　{note}</p>'
            + "".join(rows)
            + "".join(items)
            + "</div>"
        )
    if loop := job.get("loop"):
        lines = []
        labels = {
            "executed": "已执行",
            "stale": "页面变化，已撤销决策",
            "pending": "未确认",
            "abstain": "停止",
        }
        for n, event in enumerate(loop.get("trace", []), 1):
            how = "模型选择" if event.get("source") == "model" else "本机执行"
            label = event.get("title") or "不采取动作"
            verdict = labels.get(event.get("outcome"), "未执行")
            lines.append(
                f"<p>{n:02}　{e(event.get('at', ''))} · {how}　{e(label)}　<small>{verdict}</small></p>"
            )
        if loop.get("reason"):
            lines.append(f"<p>{e(loop['reason'])}</p>")
        sections.append('<div class="dialog"><h3>操作与纠错</h3>' + "".join(lines) + "</div>")
        proof = job.get("native_evidence", {})
        if proof.get("formats"):
            sections.append("<p>格式说明　" + e(proof["formats"]) + "</p>")
        if proof.get("sha"):
            facts = [
                f"<p>样文档　{e(proof.get('file', ''))} · SHA-256 {e(proof['sha'])}</p>",
                f"<p>译文取证 {len(proof.get('frames', []))} 帧 · 分区复核 {len(proof.get('corrections', []))} 项</p>",
            ]
            for key, title in (("original", "原文"), ("lines", "译文识读")):
                text = "<br>".join(e(line) for line in proof.get(key, []))
                facts.append(f"<h4>{title}</h4><div>{text}</div>")
            sections.append('<div class="dialog"><h3>本机取证</h3>' + "".join(facts) + "</div>")
    return "".join(sections)
