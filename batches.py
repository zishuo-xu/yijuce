"""Server-owned serial device queue. A batch contains data, never executable steps."""

import datetime
import hashlib
import json
import math
import os
import re
import threading
import time
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from copy import deepcopy
from functools import partial

import cases
import conversation
import dialogue
import grading
import modelmeter
import nativework
import navigator
import recording
import screenreader
import sensing
from link import BatchConnection

ID = r"[0-9]{8}-[0-9]{6}-[a-f0-9]{8}"
TERMINAL = ("pass", "fail", "review", "error", "stopped", "skipped")


def normalize(body):
    if not isinstance(body, dict) or type(body.get("version", 1)) is not int or body.get("version", 1) != 1:
        raise ValueError("不支持的测试集版本。")
    name = body.get("name") or "自然语言批量测试"
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 96:
        raise ValueError("批次名称须为 1 至 96 个字。")
    rows = body.get("cases")
    if not isinstance(rows, list) or not 1 <= len(rows) <= 100:
        raise ValueError("请提供 1 至 100 条自然语言用例。")
    result = []
    for row in rows:
        if isinstance(row, str):
            row = {"task": row}
        if not isinstance(row, dict) or any(
            k in row for k in ("steps", "script", "plan", "execute", "command", "document")
        ):
            raise ValueError("批量用例只接受测试目标和选项，不能包含执行步骤。")
        result.append(cases.normalize(row))
    spec = {"version": 1, "name": name.strip(), "cases": result}
    for key, mx in (("max_images", len(result)), ("max_sends", 4 * len(result))):
        value = body.get(key, mx)
        if type(value) is not int or not 0 <= value <= 400:
            raise ValueError("请填写 0 到 400 的整数上限。")
        spec[key] = value
    return spec


def distribution(values):
    vals = sorted(float(x) for x in values if x is not None)
    if not vals:
        return {"n": 0}
    n = len(vals)
    return dict(
        n=n,
        mean=round(sum(vals) / n, 3),
        p50=round((vals[(n - 1) // 2] + vals[n // 2]) / 2, 3),
        p95=round(vals[math.ceil(0.95 * n) - 1], 3),
        maximum=round(vals[-1], 3),
    )


def summary(items):
    counts = Counter(x["status"] for x in items)
    timing = {
        name: distribution(
            x.get("stats", {}).get(name)
            for x in items
            if x["status"] in ("pass", "fail", "review") and not x.get("unconfirmed")
        )
        for name in (
            "total",
            "operation",
            "interaction",
            "wait",
            "evaluation",
            "decision",
            "to_send",
            "transition",
            "recovery",
        )
    }
    return dict(
        counts={k: counts[k] for k in (*TERMINAL, "pending", "running")},
        total=len(items),
        first_decisions=sum(x["status"] in ("pass", "fail") and not x.get("unconfirmed") for x in items),
        within_4s=sum(
            x["status"] in ("pass", "fail", "review")
            and not x.get("unconfirmed")
            and x.get("stats", {}).get("interaction") is not None
            and 0 <= x["stats"]["interaction"] < 4
            for x in items
        ),
        within_5s=sum(
            x["status"] in ("pass", "fail", "review")
            and not x.get("unconfirmed")
            and x.get("stats", {}).get("interaction") is not None
            and 0 <= x["stats"]["interaction"] <= 5
            for x in items
        ),
        completed=sum(counts[k] for k in TERMINAL if k != "skipped"),
        sent=sum(x.get("sent", 0) for x in items),
        unconfirmed=sum(x.get("unconfirmed", 0) for x in items),
        credits=sum(x.get("credits", 0) for x in items),
        reused_connections=sum(x.get("reused", False) is True for x in items),
        handoffs=sum(bool(x.get("foreground_target")) for x in items),
        returned=sum(x.get("recovery", {}).get("ok") is True for x in items),
        navigation_goals=sum(x.get("navigation_goals", 0) for x in items),
        restored_goals=sum(x.get("restored_goals", 0) for x in items),
        decisions=sum(x.get("decisions", 0) for x in items),
        grade_overlap=round(sum(x.get("grade_overlap", 0) for x in items), 3),
        evidence_overlap=round(sum(x.get("evidence_overlap", 0) for x in items), 3),
        early_matches=sum(x.get("early_matches", 0) for x in items),
        early_discards=sum(x.get("early_discards", 0) for x in items),
        timing=timing,
        **({"sensing": sensing.totals(items)} if any(i.get("sensing") for i in items) else {}),
    )


def measure(run):
    t = run["timing"]
    turns = run.get("turns", [])
    confirmed = [x for x in turns if "wait" in x]
    stats = dict(
        total=t.get("总计"),
        operation=t.get("操作"),
        wait=round(sum(max(0, x["wait"] - x.get("click", 0)) for x in confirmed), 3)
        if len(confirmed) == len(turns)
        else None,
        interaction=None,
        evaluation=t.get("验收"),
        decision=t.get("动态决策"),
        preparation=t.get("会话准备"),
    )
    if stats["operation"] is not None and len(confirmed) == len(turns):
        stats["interaction"] = round(
            stats["operation"]
            + sum(x.get("click", 0) for x in confirmed)
            + t.get("返回小艺", 0)
            + t.get("焦点预检", 0),
            3,
        )
    if confirmed:
        stats["to_send"] = round(confirmed[0]["send_at"] + confirmed[0].get("click", 0), 3)
    foreground_check = next((v for v in run.get("checks", []) if v.get("mode") == "foreground"), {})
    if "transition_ms" in foreground_check:
        stats["transition"] = foreground_check["transition_ms"] / 1000
    if "recovery" in run:
        stats["recovery"] = run["recovery"]["seconds"]
    receipts = re.findall(
        r"(?:本次已消耗|实际消耗|已消耗)\s*(\d+)\s*积分",
        " · ".join(x["cost"] for x in turns if x.get("cost")) or run.get("cost") or "",
    )
    return dict(
        status=run["status"],
        reason=run.get("reason", ""),
        stats=stats,
        **({"model_usage": run["model_usage"]} if "model_usage" in run else {}),
        **({"sensing": run["sensing"]} if run.get("sensing") else {}),
        foreground_target=foreground_check.get("criterion"),
        navigation_goals=len(run.get("navigation", [])),
        restored_goals=sum(x["restored"] is True for x in run.get("navigation", [])),
        decisions=sum(x["decisions"] for x in run.get("navigation", [])),
        from_recording=bool(run.get("demonstration")),
        reused=run.get("connection", {}).get("reused", False),
        release_failed=run.get("released") is False,
        sent=len(confirmed),
        unconfirmed=len(turns) - len(confirmed),
        credits=sum(int(v) for v in receipts),
        image=any(x.get("kind") == "image" for x in confirmed),
        grade_overlap=run.get("parallel_grade", {}).get("overlap", 0),
        evidence_overlap=round(sum(t.get("early_grade", {}).get("overlap", 0) for t in turns), 4),
        early_matches=sum(t.get("early_grade", {}).get("matched") is True for t in turns),
        early_discards=sum(t.get("early_grade", {}).get("matched") is False for t in turns),
        **({"recovery": run["recovery"]} if run.get("recovery") else {}),
    )


def planning_width(runner, distinct):
    """Bound provider concurrency. No parallel execution of phone actions."""
    config = getattr(runner, "planner", None)
    if config and config.get("local_mlx"):
        return 1
    default = 5 if not config or config.get("provider") == "opencode-go" else 3
    configured = os.getenv("XY_PLAN_WORKERS", "")
    width = int(configured) if configured in ("1", "2", "3", "4", "5", "6") else default
    return max(1, min(distinct, width))


class BatchQueue:
    def __init__(self, runner, root):
        self.runner = runner
        self._root = root
        self.active = None
        self.worker = None
        self.stop = threading.Event()

    @property
    def root(self):
        return self._root() / "batches"

    def path(self, uid):
        if not isinstance(uid, str) or not re.fullmatch(ID, uid):
            raise ValueError("批次编号无效。")
        return self.root / uid / "batch.json"

    def save(self, b):
        from engine import atomic

        b["summary"] = summary(b["items"])
        f = self.path(b["id"])
        f.parent.mkdir(exist_ok=True, parents=True, mode=0o700)
        if b["status"] in TERMINAL:
            tmp = f.with_name("report-" + uuid.uuid4().hex + ".tmp")
            try:
                tmp.write_text(self._html(b), encoding="utf-8")
                tmp.replace(f.with_name("report.html"))
            except (OSError, ValueError, KeyError, TypeError):
                b["report_error"] = "汇总报告写入失败，已保留批次记录。可在工作台重新导出。"
                tmp.unlink(missing_ok=True)
        atomic(f, b)

    def _html(self, b):
        from reporting import batch_html

        def detail(rid):
            if not isinstance(rid, str) or not re.fullmatch(ID, rid):
                return None
            parent = self._root() / rid
            path = parent / "run.json"
            if parent.is_symlink() or path.is_symlink():
                return None
            try:
                job = json.loads(path.read_text())
            except (OSError, ValueError):
                return None
            if not isinstance(job, dict) or job.get("id") != rid or job.get("batch") != b["id"]:
                return None
            return job

        return batch_html(b, detail)

    def html(self, uid):
        b = self.get(uid)
        if b["status"] not in TERMINAL:
            raise ValueError("请等待批次结束再导出报告。")
        return self._html(b)

    def get(self, uid):
        f = self.path(uid)
        if not f.is_file() or f.is_symlink():
            raise ValueError("找不到这个批次。")
        return json.loads(f.read_text())

    def listing(self):
        rows = []
        for path in sorted(self.root.glob("*/batch.json"), reverse=True)[:100]:
            if not re.fullmatch(ID, path.parent.name):
                continue
            j = self.get(path.parent.name)
            rows.append(
                {
                    k: j.get(k)
                    for k in ("id", "name", "created", "status", "summary", "seconds", "reason", "parent")
                }
            )
        return rows

    def preview(self, body, stop=None, *, meter=None):
        spec = normalize(body)
        independent = body.get("independent", False)
        if type(independent) is not bool:
            raise ValueError("分项预检开关仅接受布尔值。")
        meter = meter or modelmeter.Meter(access=modelmeter.Access())

        for item in spec["cases"]:
            recording.ready(item.get("demonstration"))

        def rejected(exc):
            if not independent:
                raise exc
            # No action can be sourced from this placeholder, even in a cache.
            return dict(unavailable=True, reason=str(exc)[:260], turns=0, steps=[], uses_image=False)

        def plan(c):
            if stop and stop.is_set():
                raise InterruptedError("已停止规划。")
            try:
                return meter.call(
                    "plan", self.runner.preview, c["task"], c.get("inputs"), c.get("demonstration")
                )
            except ValueError as exc:
                return rejected(exc)

        # Do not occupy the entire planning pool waiting on the same goal.
        # Preserve the original order and execution budget, including repeats.
        keys = [
            (c["task"], tuple(c.get("inputs") or ()), json.dumps(c.get("demonstration"), sort_keys=True))
            for c in spec["cases"]
        ]
        unique = dict(zip(keys, spec["cases"]))
        candidates = []
        singles = []
        offer = getattr(self.runner, "offer", None)
        denied = {}
        for key, c in unique.items():
            try:
                proposal = offer(c) if callable(offer) else None
            except ValueError as exc:
                denied[key] = rejected(exc)
                continue
            if isinstance(proposal, dialogue.Proposal) and not proposal.literal:
                candidates.append((key, c, proposal))
            else:
                singles.append([(key, c, None)])
        width = dialogue.MAX_GROUP
        blocks = [candidates[i : i + width] for i in range(0, len(candidates), width)]
        if len(blocks) > 1 and len(blocks[-1]) == 1:
            blocks[-1].insert(0, blocks[-2].pop())

        # Queue the independent plans on one bounded pool. Never make a worker
        # wait on its own pool, or serialize rejected members behind one another.
        approved = 0
        grouped = [g for g in blocks if len(g) > 1]
        singles.extend(g for g in blocks if len(g) == 1)
        with ThreadPoolExecutor(max_workers=planning_width(self.runner, len(unique))) as pool:
            pending = {
                pool.submit(meter.call, "plan_group", self.runner.prime, [e[2] for e in g], stop): g
                for g in grouped
            }
            results = {k: pool.submit(plan, c) for g in singles for k, c, _ in g}
            for done in as_completed(pending):
                approved += done.result()
                for k, c, _ in pending[done]:
                    results[k] = pool.submit(plan, c)
            resolved = denied | {k: future.result() for k, future in results.items()}
        plans = [deepcopy(resolved[k]) for k in keys]
        sends = sum(p["turns"] for p in plans)
        images = sum(s == ["submit", "image"] for p in plans for s in p["steps"])
        return dict(
            plans=plans,
            sends=sends,
            images=images,
            attachments=sum(p["uses_image"] for p in plans),
            **(
                {"documents": sum(p.get("mode") == "document" for p in plans)}
                if any(p.get("mode") == "document" for p in plans)
                else {}
            ),
            model_usage=meter.summary(),
            **(
                {
                    "planning_groups": dict(
                        proposed=sum(map(len, grouped)),
                        approved=approved,
                        requests=len(grouped),
                    )
                }
                if grouped
                else {}
            ),
        )

    def resume_skipped(self, uid, body):
        if body.get("execute") is not True:
            raise ValueError("继续批次须明确指定 execute=true。")
        b = self.get(uid)
        if b["status"] not in ("stopped", "error"):
            raise ValueError("只有已停止或异常的批次可以接续。")
        missing = [
            i for i, row in enumerate(b["items"]) if row["status"] == "skipped" and not row.get("id")
        ]
        if not missing:
            raise ValueError("没有从未启动的用例。请核对已启动项的现场。")
        prior = b["spec"]
        if prior.get("delete_history") and body.get("confirm_delete_history") is not True:
            raise ValueError("接续批次需要重新确认删除对话记录。")
        started = [row.get("plan") or {} for row in b["items"] if row.get("id")]
        base = b["spec"]
        new = {
            **base,
            "name": base["name"][:86] + " · 接续",
            "cases": [base["cases"][i] for i in missing],
            "max_images": max(
                0, base["max_images"] - sum(p.get("steps", []).count(["submit", "image"]) for p in started)
            ),
            "max_sends": max(0, base["max_sends"] - sum(p.get("turns", 0) for p in started)),
            "execute": True,
            "request_id": "resume-" + uid,
            "confirm_delete_history": body.get("confirm_delete_history") is True,
        }
        if body.get("document") is not None:
            new["document"] = body["document"]
            asset = nativework.check_files(new, [c["task"] for c in new["cases"]])
            if not asset or asset.sha != base.get("document_sha"):
                raise ValueError("接续时必须重新指定相同的文档。")
        return self.start(new, parent=uid)

    def start(self, body, *, parent=None):
        if body.get("execute") is not True:
            raise ValueError("运行批次必须明确指定 execute=true。")
        request = body.get("request_id")
        if request is not None and (
            not isinstance(request, str) or not re.fullmatch("[a-zA-Z0-9_-]{8,96}", request)
        ):
            raise ValueError("批次请求编号无效。")
        spec = {**normalize(body), **conversation.options(body)}
        if type(body.get("independent", False)) is not bool:
            raise ValueError("分项预检开关仅接受布尔值。")
        if body.get("independent"):
            if any(spec.get(k) for k in conversation.ACTIONS):
                raise ValueError("分项预检不能同时改变对话或清理历史。")
            spec["independent"] = True
        material = nativework.check_files(body, [c["task"] for c in spec["cases"]])
        if material:
            spec["document_sha"] = material.sha
        fingerprint = hashlib.sha256(
            json.dumps(spec, sort_keys=True, ensure_ascii=False).encode()
        ).hexdigest()
        with self.runner.lock:
            if request:
                for f in self.root.glob("*/batch.json"):
                    other = json.loads(f.read_text())
                    if other.get("request_id") == request:
                        if other.get("fingerprint") != fingerprint:
                            raise RuntimeError("该请求编号已用于另一个批次。")
                        return other["id"]
            if self.active or self.runner.active:
                raise RuntimeError("手机正忙，请等待当前执行结束。")
            uid = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:8]
            self.runner.decision_ready()
            b = dict(
                id=uid,
                decision=self.runner.decision_state(),
                created=datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
                request_id=request,
                fingerprint=fingerprint,
                parent=parent,
                name=spec["name"],
                spec=spec,
                status="planning",
                reason="正在规划并核对执行上限",
                seconds=0,
                items=[dict(name=c["name"], task=c["task"], status="pending") for c in spec["cases"]],
            )
            self.save(b)
            self.active = uid
            self.stop.clear()
            self.worker = threading.Thread(
                target=self._run, args=(b, body.get("document")), name="batch-" + uid
            )
            self.worker.start()
            return uid

    def cancel(self, uid):
        with self.runner.lock:
            if uid != self.active or not uid:
                raise RuntimeError("该批次未在执行。")
            self.stop.set()
            if self.runner.active:
                self.runner.stop.set()

    def recover(self):
        for f in self.root.glob("*/batch.json"):
            b = json.loads(f.read_text())
            if b.get("status") in ("planning", "running"):
                b.update(status="error", reason="上次进程中断，未自动重发。")
                for item in b["items"]:
                    if item["status"] == "running":
                        item.update(status="error", reason=b["reason"])
                        if item.get("id"):
                            path = self._root() / item["id"] / "run.json"
                            if path.is_file():
                                item.update(measure(json.loads(path.read_text())))
                    elif item["status"] == "pending":
                        item.update(status="skipped", reason="进程已中断。")
                self.save(b)

    def _run(self, b, document=None):
        from engine import default_sample, valid

        start = time.monotonic()
        wall_start = time.time()
        spec = b["spec"]
        uid = b["id"]
        session = BatchConnection()
        session.parallel_grades = True
        pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="route-rank")
        session.next_ranking = None
        pending = grading.Pending()
        access = modelmeter.Access()
        planning = modelmeter.Meter(access=access)
        meters = [modelmeter.Meter(access=access) for _ in spec["cases"]]

        def save():
            b["seconds"] = round(time.monotonic() - start, 3)
            sensing.record_elapsed(b, b["seconds"], time.time() - wall_start)
            self.save(b)

        def check():
            access.check()
            if self.stop.is_set():
                raise InterruptedError("已停止队列，未自动重发。")

        try:
            preview = self.preview(spec, self.stop, meter=planning)
            check()
            b["planning_seconds"] = round(time.monotonic() - start, 3)
            b.update({k: preview[k] for k in ("images", "sends", "attachments")})
            if b["images"] > spec["max_images"] or b["sends"] > spec["max_sends"]:
                raise ValueError("计划超出图片或总发送次数上限，手机尚未操作。")
            if any(p.get("screen") for p in preview["plans"]) and not screenreader.available():
                raise ValueError("本批需要本机识屏。请先安装识屏组件，手机尚未操作。")
            runs = []
            for i, (c, p) in enumerate(zip(spec["cases"], preview["plans"])):
                if p.get("unavailable"):
                    runs.append(None)
                    b["items"][i].update(status="skipped", planning_blocked=True, reason=p["reason"])
                    continue
                if (p.get("agent") or p.get("destination")) and any(
                    spec.get(k) for k in conversation.ACTIONS
                ):
                    raise ValueError("智能体会话不能自动清除，未操作手机。")
                if c.get("visual") and not self.runner.image_ready():
                    raise ValueError("尚未配置视觉验收服务。")
                req = cases.as_run(c, dict(execute=True, request_id="batch-" + uid + "-" + str(i + 1)))
                req.update({k: True for k in conversation.ACTIONS if spec.get(k)})
                if req.get("delete_history"):
                    req["confirm_delete_history"] = True
                if p["uses_image"]:
                    if c.get("demonstration") and not req.get("sample"):
                        raise ValueError("录屏选图需要明确指定本次测试样图，未操作手机。")
                    req["sample"] = valid(req.get("sample", default_sample()))
                if p.get("mode") == "document":
                    if not document or any(
                        req.get(x) for x in ("inputs", "demonstration", "sample", "auto_import", "visual")
                    ):
                        raise ValueError("请为文档目标单独提供 Word 材料。")
                    req["document"] = document
                runs.append(req)
                b["items"][i].update(plan=p, planned_images=p["steps"].count(["submit", "image"]))
            if not any(runs):
                raise ValueError("没有通过预检的可执行目标，未连接手机。")
            b.update(status="running", reason="按顺序使用一台手机")
            save()
            for i, (req, p) in enumerate(zip(runs, preview["plans"])):
                if req is None:
                    continue
                item = b["items"][i]
                with self.runner.lock:
                    check()
                    session.current_meter = meters[i]
                    session.interest = (
                        navigator.interest(preview["plans"][i + 1 :])
                        if not any(spec.get(k) for k in conversation.ACTIONS)
                        else ()
                    )
                    session.current_ranking = session.next_ranking
                    session.next_ranking = None
                    if (
                        i + 1 < len(runs)
                        and os.getenv("XY_DISABLE_LOOKAHEAD") != "1"
                        and not any(spec.get(k) for k in conversation.ACTIONS)
                    ):
                        nxt = preview["plans"][i + 1]
                        if (
                            nxt.get("navigation")
                            and nxt["steps"][1][0] in navigator.OPS
                            and not any(p.get(k) for k in ("scope", "screen", "uses_image", "agent"))
                            and p["steps"][-1][0] == "verify"
                            and p["steps"][-2] == ["submit", "text"]
                        ):
                            session.next_ranking = navigator.Ranking(
                                nxt["steps"][1],
                                pool,
                                partial(meters[i + 1].call, "route", self.runner.decision_fn),
                                self.runner.routes,
                            )
                    following = time.monotonic()
                    rid = self.runner.start(
                        req, owner=uid, prepared=p, session=session, retain=any(runs[i + 1 :])
                    )
                    item.update(id=rid, status="running")
                    b["index"] = i
                    worker = self.runner.worker
                save()
                try:
                    if pending.pending:
                        while worker.is_alive():
                            worker.join(0.12)
                            if pending.ready():
                                pending.finish(following)
                                save()
                                break
                finally:
                    worker.join()
                pending.finish(following)
                j = json.loads((self._root() / rid / "run.json").read_text())
                item.update(measure(j))
                if j["status"] == "running" and j.get("parallel_grade"):
                    advanced = getattr(session, "prepared_grade", None)
                    session.prepared_grade = None
                    if self.stop.is_set() or j.get("released") is False:
                        from engine import report

                        if advanced is not None:
                            advanced.result()
                            j["model_usage"] = meters[i].summary()

                        j.pop("parallel_grade", None)
                        j.update(
                            status="stopped" if self.stop.is_set() else "error",
                            reason="已停止或连接未释放，保留本轮回复，未启动末轮验收。",
                        )
                        report(j)
                        item.update(measure(j))
                    else:
                        pending.submit(j, item, self.runner, meters[i], prepared=advanced)
                        save()
                        continue
                save()
                if j["status"] == "stopped":
                    raise InterruptedError("已停止当前用例和后续队列。")
                if j.get("recovery", {}).get("ok") is False:
                    raise RuntimeError("未能确认返回小艺，已停止后续用例。核对现场后可接续未启动项。")
                if j["status"] in ("running", "error") or j.get("released") is False:
                    raise RuntimeError("执行异常或连接未释放，已停止后续用例。" + j.get("reason", ""))
            pending.finish()
            access.check()
            counts = summary(b["items"])["counts"]
            b.update(
                status="fail"
                if counts["fail"]
                else "review"
                if counts["review"] or counts["skipped"]
                else "pass",
                reason=f"通过 {counts['pass']}，未通过 {counts['fail']}，待复核 {counts['review']}。"
                + (f"预检未通过 {counts['skipped']} 项。" if counts["skipped"] else ""),
            )
        except InterruptedError as e:
            b.update(status="stopped", reason=str(e))
        except (ValueError, RuntimeError, OSError) as e:
            b.update(status="error", reason=str(e)[:350])
        except Exception as e:
            b.update(status="error", reason="批次异常 " + type(e).__name__ + "，未重发。")
        finally:
            try:
                b["released"] = session.close() and not any(x.get("release_failed") for x in b["items"])
                if getattr(session, "prepared_grade", None) is not None:
                    session.prepared_grade.result()
                pool.shutdown(wait=True, cancel_futures=True)
                try:
                    pending.close()
                except Exception:
                    b.update(status="error", reason="末轮验收记录未能保存，请检查报告目录。")
                b["model_usage"] = modelmeter.combine(planning, *meters)
                if not b["released"]:
                    b.update(status="error", reason="无法确认 HDC 测试会话已释放。" + b["reason"])
                for item in b["items"]:
                    if item["status"] in ("pending", "running"):
                        item.update(
                            status="skipped" if item["status"] == "pending" else "error", reason=b["reason"]
                        )
                save()
            finally:
                with self.runner.lock:
                    self.active = None
