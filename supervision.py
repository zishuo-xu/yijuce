"""Local execution decisions based only on observed state and the approved plan."""

from __future__ import annotations

# Unknown operations are consequential by default. Inspection never adds a new goal.
READ_ONLY = frozenset({"verify", "visible", "absent"})


def after_check(check, remaining):
    """An inconclusive precondition cannot authorize another device interaction."""
    if not remaining:
        return "finish"
    if check.get("status") == "pass":
        return "continue"
    if check.get("status") == "review" and all(step[0] in READ_ONLY for step in remaining):
        return "observe"
    return "stop"


def outcome(run):
    """Explain what is known independently of the product verdict, including old reports."""
    rows = run.get("turns") or []
    state = run.get("status")
    checks = run.get("checks") or []
    complete = sum("wait" in t or t.get("observed") is True for t in rows)
    unknown = len(rows) - complete
    remaining = (run.get("halt") or {}).get("remaining_sends", 0)
    suffix = f"已停止后续 {remaining} 次发送。" if remaining else ""
    stage = (run.get("trace") or [{}])[-1].get("action")
    if state == "running":
        return None
    if unknown:
        return {
            "kind": "unconfirmed",
            "label": "发送状态未确认",
            "detail": "可能已经发出。先检查手机上的对话，工具不会自动重发。",
        }
    if state in ("stopped", "error"):
        if not rows:
            detail = "没有进入消息发送步骤。"
            if stage == "type":
                detail += "输入框可能留有草稿。"
        else:
            detail = f"已有 {complete} 轮观测，已发出的消息不会撤回。"
        return {
            "kind": "interrupted",
            "label": "执行中断" if state == "error" else "主动停止",
            "detail": detail,
        }
    if state == "review":
        if run.get("recovery", {}).get("ok") is False:
            return {
                "kind": "recovery",
                "label": "未确认安全返回",
                "detail": "请核对当前页面，再开始下一条测试。" + suffix,
            }
        text = any(c.get("mode") == "semantic" and c.get("status") == "review" for c in checks)
        if text and any(t.get("answer") for t in rows):
            return {
                "kind": "verifier",
                "label": "文字验收待复核",
                "detail": "已保存回复，可以重新验收，无需再操作手机。" + suffix,
            }
        return {
            "kind": "insufficient",
            "label": "证据不足",
            "detail": "本次无法确定是否符合要求。" + suffix,
        }
    if state == "fail":
        return {"kind": "mismatch", "label": "未满足验收条件", "detail": suffix}
    return None
