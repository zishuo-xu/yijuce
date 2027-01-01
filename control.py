"""Device-independent execution policy. No model, selectors, coordinates or reference answers.

An approved program bounds effects. A decision binds exactly one tool invocation
to current evidence. The executor reports the outcome before asking again.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import agency
import supervision


@dataclass(frozen=True)
class Evidence:
    kind: str
    value: str
    observed: bool
    accepted: bool
    source: int

    @classmethod
    def latest(cls, turns, checks):
        if not turns or not isinstance(turns[-1], dict) or any(not isinstance(c, dict) for c in checks):
            return None
        turn = turns[-1]
        answer = turn.get("answer")
        current = [c for c in checks if c.get("turn") == len(turns)]
        if not isinstance(answer, str):
            return None
        return cls(
            turn.get("kind"),
            answer.strip(),
            turn.get("observed") is True
            and turn.get("submission") == "observed"
            and "wait" in turn
            and turn.get("has_image") is False,
            bool(current) and all(c.get("status") == "pass" for c in current),
            len(turns),
        )


def choose(step, evidence, *, resolve=None):
    """Only the original goal may opt in to resolving nonliteral alternatives."""
    if (
        not evidence
        or not evidence.observed
        or not evidence.accepted
        or evidence.kind != "text"
        or not evidence.value
        or not step
        or step[0] != "choose"
        or not 3 <= len(step) <= 9
        or len(step) % 2 == 0
    ):
        return None
    if resolve is not None:
        if len(evidence.value) > 1800 or len(set(step[1::2])) != len(step[1::2]):
            return None
        return agency.select(
            "根据完整回复选择唯一语义相符的条件。拒绝含糊、并列、否定或只提到某个词的情况。",
            "语义分支",
            step[1::2],
            dict(answer=evidence.value),
            resolve,
        )
    matches = [i for i, expected in enumerate(step[1::2]) if evidence.value == expected]
    return matches[0] if len(matches) == 1 else None


@dataclass(frozen=True)
class Decision:
    index: int
    tool: str
    args: tuple
    reason: str = ""
    alternative: int | None = None
    source: int | None = None
    siblings: tuple = ()
    proof: dict | None = None

    def public(self):
        return {
            k: v
            for k, v in dict(
                step=self.index + 1,
                tool=self.tool,
                reason=self.reason,
                alternative=self.alternative,
                source=self.source,
            ).items()
            if v is not None
        }


class Agenda:
    """Linear effect boundaries with adaptive tools between them.

    No step may skip a dependency or acquire extra submission rights. Only
    adjacent independent read goals can share a current, checked proof.
    """

    def __init__(self, steps, *, share=False, resolve=None, inquire=None):
        self.inquire = inquire
        self.resolve = resolve
        self.program = tuple(tuple(step) for step in steps)
        self.share = share
        self.pos = 0
        self.current = None
        self.credits = {}
        self.stopped = False

    @property
    def pending(self):
        return self.program[self.pos :]

    def next(self, evidence=None):
        if self.current:
            raise RuntimeError("上个工具调用尚未结束，未重复执行。")
        if self.stopped or self.pos == len(self.program):
            return None
        i = self.pos
        step = self.program[i]
        op = step[0]
        if op == "inquire":
            new = self.inquire(evidence, step[1]) if self.inquire else None
            if new:
                q, proof = new
                action = Decision(
                    i,
                    "type",
                    (q,),
                    "根据首轮实际答复生成一个有原文依据的追问。",
                    source=evidence.source,
                    proof=proof,
                )
            else:
                action = Decision(i, "stop", (), "未取得真实、可核对且安全的追问，未追加发送。")
        elif op == "choose":
            choice = choose(step, evidence, resolve=self.resolve)
            if choice is None:
                action = Decision(i, "stop", (), "上一轮没有唯一匹配的已验收回复，未发送追问。")
            else:
                action = Decision(
                    i,
                    "type",
                    (step[2 + choice * 2],),
                    f"第 {evidence.source} 轮完整回复匹配第 {choice + 1} 个条件，只执行对应追问。",
                    choice + 1,
                    evidence.source,
                )
        elif op == "seek" and i in self.credits:
            source, proof = self.credits.pop(i)
            action = Decision(
                i,
                "reuse",
                step[1:],
                "同一对观测已独立覆盖这项检查，省去重复导航。",
                source=source + 1,
                proof=proof,
            )
        elif op == "seek" and self.share:
            siblings = []
            for n in range(i + 1, len(self.program)):
                s = self.program[n]
                if s[0] != "seek":
                    break
                if n not in self.credits:
                    siblings.append((n, s[1:]))
            action = Decision(i, op, step[1:], siblings=tuple(siblings))
        else:
            action = Decision(i, op, step[1:])
        self.current = action
        return action

    def finish(self, verdict=None, *, proofs=None):
        action = self.current
        if action is None:
            raise RuntimeError("没有待确认的工具调用。")
        if proofs:
            allowed = dict(action.siblings)
            if (
                not verdict
                or verdict.get("status") != "pass"
                or any(
                    n not in allowed or tuple(record.get("aim", ())) != allowed[n]
                    for n, record in proofs.items()
                )
            ):
                raise ValueError("不能向其他步骤转移未通过的观察。")
            self.credits.update({n: (self.pos, record) for n, record in proofs.items()})
        self.pos += 1
        self.current = None
        result = supervision.after_check(verdict, self.pending) if verdict else "continue"
        if action.tool == "stop" or result == "stop":
            self.stopped = True
            return "stop"
        return result


@dataclass
class Reconsider:
    """A bounded retry budget for discarded reads, never for an issued effect."""

    limit: int = 2
    discarded: set = field(default_factory=set)

    def allow(self, before, after, *, safe, issued=False):
        if (
            not safe
            or issued
            or not before
            or not after
            or before == after
            or before in self.discarded
            or after in self.discarded
            or len(self.discarded) >= self.limit
        ):
            return False
        self.discarded.add(before)
        return True
