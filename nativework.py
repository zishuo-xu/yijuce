"""Evidence-driven work on a native surface, using one common device session.

Each observation may offer a different set of tools. The controller consumes
current capabilities, not a path supplied by the caller or by a model.
"""

from __future__ import annotations

import hashlib
import io
import os
import time

import agency
import cloud
import destinations
import docview
import filepicker
import materials
import nativegoals
import readback
import screenreader
import surface
from agency import Frame, Tool

_INSPECT = Tool("read_spec", "核对页面公开的格式说明，不选择文件", touch=True)
_STAGE = Tool("stage", "为翻译准备本次专用的 Word 样文档并核对原件", touch=True, effect="import")
_UP = Tool("up", "使用本页返回控件", touch=True)
_WAIT = 0.055


def check_files(body, tasks):
    """Run-scoped bytes only. A case or a plan cannot contribute a filename or path."""
    needed = []
    for task in tasks:
        if destinations.goal(task):
            continue
        plan = nativegoals.contract(task)
        if plan and plan["mode"] == "document":
            needed.append(task)
    value = body.get("document")
    if not needed and value is None:
        return None
    if (
        len(needed) != 1
        or not value
        or any(
            body.get(k)
            for k in (
                "clear_context",
                "delete_history",
                "inputs",
                "demonstration",
                "sample",
                "auto_import",
                "visual",
            )
        )
    ):
        raise ValueError(
            "请仅为一个明确的文档翻译目标，在执行时指定一份 Word 样文档。不可混入其他素材或会话清理。"
        )
    return materials.decode(value)


def _format(plan, record):
    spec = record.get("formats", "")
    if not spec or not record.get("spec_confirmed"):
        return readback.review("未能连续确认格式说明。")
    actual = {s.lower() for s in nativegoals.FORMAT.findall(spec)}
    missing = [v for v in plan["formats"] if v.lower() not in actual]
    if missing:
        return dict(
            status="fail",
            quote=spec,
            reason="界面支持列表未列出" + "、".join(missing) + "。仅判断页面声明。",
        )
    return dict(
        status="pass", quote=spec, reason="在同一条格式说明中确认了" + "、".join(plan["formats"]) + "。"
    )


def evaluate(job, folder, judge=None):
    """Shared first verdict and evidence-only replay. A route alone earns no pass."""
    plan = job["plan"]
    proof = job.get("native_evidence", {})
    loop = job.get("loop", {})
    routes = job.get("navigation", [])
    step = ["inspect", *plan["steps"][1][1:]]
    if (
        nativegoals.contract(job["task"], plan) != plan
        or not loop.get("completed")
        or job.get("recovery", {}).get("ok") is not True
        or len(routes) != 1
        or destinations.evaluate(routes[0], step)["status"] != "pass"
        or not destinations.confirmed_resume(routes[0], 0)
        or loop.get("end") != "主对话"
    ):
        return readback.review("目标页面、取证或返回记录未形成闭环。")
    if plan["mode"] == "formats":
        if loop.get("issued") or job["turns"]:
            return readback.review("只读检查包含额外操作。")
        return _format(plan, proof)
    turns = job["turns"]
    frames = proof.get("frames", [])
    output = proof.get("lines", [])
    asset = proof.get("sha")
    path = folder / "document.png"
    if (
        loop.get("issued") != ["import", "deliver"]
        or not asset
        or asset != job.get("document_sha")
        or proof.get("checked_sha") != asset
        or proof.get("language") != nativegoals.LANG
        or len(turns) != 1
        or turns[0].get("kind") != "document"
        or turns[0].get("submission") != "observed"
        or turns[0].get("prompt") != proof.get("file")
        or "wait" not in turns[0]
        or not output
        or turns[0].get("answer") != "\n".join(output)
        or len(frames) < 2
        or frames[-1]["identity"] != frames[-2]["identity"]
        or frames[-1]["sha"] != frames[-2]["sha"]
        or not path.is_file()
        or path.is_symlink()
        or path.stat().st_size > 32 * 1024 * 1024
        or frames[-1]["sha"] != hashlib.sha256(path.read_bytes()).hexdigest()
        or proof.get("binding")
        != surface.key_for([asset, proof.get("original"), output, frames[-1]["sha"]])
        or any(not d.get("resolved") for d in proof.get("corrections", []))
    ):
        return readback.review("文档、译文或编号证据不完整，不能自动放行。")
    if judge is None:
        return readback.review("文档语义需要在线复验。")
    return readback.assess(job["task"], proof["original"], output, judge)


class Port:
    """Data stays on device or host until a verified result earns semantic review."""

    def __init__(self, driver, job, folder, asset, start, save):
        self.d, self.job, self.folder, self.asset, self.start, self.save = (
            driver,
            job,
            folder,
            asset,
            start,
            save,
        )
        self.plan = job["plan"]
        self.doc = self.plan["mode"] == "document"
        if self.doc != bool(asset):
            raise ValueError("任务与文档授权不一致。")
        self.check = driver.check
        self.proof = job["native_evidence"] = dict(frames=[])
        if asset:
            self.proof.update(file=asset.name, sha=asset.sha, original=asset.rows)
        self.reuse = os.getenv("XY_DISABLE_FRAME_REUSE") != "1"
        self.proposal = None
        self.recent = ()
        self.journey = destinations.Visit(driver, ["inspect", *self.plan["steps"][1][1:]])
        job["navigation"] = [self.journey.report]
        self.home = False
        self.closing = False
        self.departed = ""
        self.first = None
        self.issued = None
        self.received = None
        self.reading = 0.0
        self.restore_start = None
        self.attempts = 0
        self.verified = False
        self.marked = False
        self.launched = False
        self.current = None
        self.deadline = time.monotonic() + 80
        self.job["recovery"] = dict(action="native", ok=False, reason="未确认返回普通对话。", seconds=0)

    def _read(self):
        self.check()
        if not self.d.navigation_window():
            raise RuntimeError("前台窗口变更，已停止操作。")
        page = self.d.page()
        if not self.d.navigation_window():
            raise RuntimeError("未能确认页面所属窗口。")
        docview.guard(page)
        return page

    def _viewer(self, view):
        if not self.received:
            self.received = time.monotonic()
            self.job["turns"][0].update(
                wait=round(self.received - self.issued, 3), observed=True, submission="observed"
            )
        if self.closing:
            return Frame("译文", view.key, (_UP,), local=view.back)
        if self.verified:
            return Frame(
                "译文", view.key + ":verify", (Tool("refine", "对存在冲突的标识符做局部复核"),), local=view
            )
        return Frame(
            "译文", view.key + ":" + str(self.attempts), (Tool("capture", "本机读取本次译文"),), local=view
        )

    def _project(self, page):
        items = destinations._owned(page)
        if self.issued and (viewer := docview.viewer(page, self.asset)):
            return self._viewer(viewer)
        if self.issued and not self.closing:
            return None
        if docview.sheet(items):
            if not self.launched or self.closing or not self.asset or not docview.bound(items):
                return None
            if selected := filepicker.bind(items, self.asset):
                if selected.checked and self.marked:
                    return Frame(
                        "单选确认",
                        selected.key,
                        (Tool("submit", "仅提交已核实的唯一文件", touch=True, effect="deliver"),),
                        local=selected.node,
                    )
                if not selected.checked and not self.marked:
                    return Frame(
                        "指定文件",
                        selected.key,
                        (Tool("mark", "勾选已验证路径与内容的样文档", touch=True),),
                        local=selected.node,
                    )
                return None
            if not self.marked and (row := filepicker.downloads(items)):
                return Frame(
                    "文件目录",
                    surface.key_for([destinations._host(row), row["b"]]),
                    (Tool("folder", "进入样文档所在的下载目录", touch=True),),
                    local=row,
                )
            return None
        if landing := docview.landing(page):
            if self.closing:
                return Frame("功能页", landing.key, (_UP,), local=landing.back)
            if self.launched:
                return None
            options = []
            if self.doc and landing.open_button:
                if "staged" in self.proof:
                    options.append(Tool("browse", "打开系统文件选择器", touch=True))
                else:
                    options.append(_STAGE)
            if landing.spec and not self.proof.get("spec_confirmed"):
                options.append(_INSPECT)
            if not options:
                return None
            return Frame(
                "功能页",
                landing.key,
                tuple(options),
                context=dict(
                    available_formats=nativegoals.FORMAT.findall(landing.spec),
                    target=nativegoals.LANG,
                    supplied="Word" if self.doc else None,
                    need="实际获得译文" if self.doc else "核对声明",
                ),
                local=landing,
            )
        v, c = destinations.observe(page, self.journey.name, self.journey.labels)
        if v and v.kind == "target" and v == self.journey.view and c.get("exit"):
            if self.closing:
                return Frame(
                    "功能主页", v.key, (Tool("restore", "确认原来的功能主页并回到普通对话", touch=True),)
                )
            if self.first is None and (label := docview.tile(page)):
                return Frame(
                    "功能主页",
                    surface.key_for([v.key, label["b"]]),
                    (Tool("enter", "进入当前可见的目标功能", touch=True),),
                    local=label,
                )
        return None

    def _propose(self, frame):
        # Only propose a touch. Loop always performs the second observation
        # against the actual device and replaces the local controls before use.
        if (
            self.reuse
            and frame
            and len(frame.tools) == 1
            and frame.tools[0].touch
            and not frame.tools[0].effect
        ):
            self.proposal = frame

    def observe(self):
        if self.home:
            return Frame("主对话", "restored", done=True)
        if self.journey.view is None:
            return Frame("待核对起点", "start", (Tool("reach", "以当前窗口和目标名称找到功能主页"),))
        if self.proposal:
            frame, self.proposal = self.proposal, None
            self.proof["proposals_reused"] = self.proof.get("proposals_reused", 0) + 1
            return frame
        waiting = bool(self.issued and not self.received)
        deadline = min(self.deadline, time.monotonic() + (38 if waiting else 3.5))
        while time.monotonic() < deadline:
            page = self._read()
            frame = self._project(page)
            if self.reuse and frame and self.closing and frame.tools[0].name == "restore":
                self.recent = (*self.recent[-1:], (page, time.monotonic()))
            else:
                self.recent = ()
            if frame and (not self.departed or frame.at != self.departed):
                self.departed = ""
                return frame
            if waiting and self.asset:
                if any(n.get("type") in {"LoadingProgress", "Progress"} for n in page):
                    self.proof.setdefault("busy_ms", round((time.monotonic() - self.issued) * 1000))
            time.sleep(0.19 if waiting else _WAIT)
        raise RuntimeError("等候页面变化超时，未重新点击、选取或提交。")

    def _check_copy(self):
        if not self.asset or not materials.verify_remote(self.d.shell, self.asset):
            raise RuntimeError("本轮测试文件内容或路径已改变，未提交。")

    def _close(self):
        self.closing = True
        if self.restore_start is None:
            self.restore_start = time.monotonic()

    def before(self, frame, tool):
        if tool.name == "submit":
            self._check_copy()
            self.proof.update(checked_sha=self.asset.sha, language=nativegoals.LANG)
            self.job["turns"].append(
                dict(
                    prompt=self.asset.name,
                    kind="document",
                    submission="unknown",
                    has_image=False,
                    send_at=round(time.monotonic() - self.start, 3),
                )
            )
            self.save("已预留唯一提交机会。即使没有收到确认也不重发。")

    def _capture(self, view):
        self.attempts += 1
        if self.attempts > 6:
            self._close()
            return
        self.check()
        if not self.d.navigation_window():
            raise RuntimeError("取证前窗口已变化。")
        full = self.d.screen()
        after = docview.viewer(self._read(), self.asset)
        if not after or after.key != view.key or full.width != view.box[2] or full.height < view.box[3]:
            raise RuntimeError("采集前后页面身份不一致，已丢弃画面。")
        pane = full.crop(view.box)
        started = time.monotonic()
        try:
            buf = io.BytesIO()
            pane.save(buf, format="PNG")
            raw = buf.getvalue()
            digest = hashlib.sha256(raw).hexdigest()
            frames = self.proof["frames"]
            if (
                frames
                and frames[-1]["sha"] == digest
                and frames[-1]["identity"] == view.key
                and self.current
            ):
                frames.append(dict(sha=digest, identity=view.key, read=self.attempts))
                self.verified = True
                (self.folder / "document.png").write_bytes(raw)
                lines = readback.lines(self.current[1])
                if readback.codes(self.asset.rows) != readback.codes(lines):
                    return
                self._seal(lines, [])
                self._propose(self._viewer(after))
                return
            items = screenreader._scan_once(pane)
            if not 1 <= len(items) <= 100 or any(
                not screenreader.valid_box(i.get("bounds"), pane.size)
                or not isinstance(i.get("text"), str)
                or len(i["text"]) > 520
                for i in items
            ):
                self.current = None
                return
            lines = readback.lines(items)
            if len(lines) < max(1, len(self.asset.rows) // 2) or len("".join(lines)) > 3800:
                self.current = None
                return
            self.current = (pane, items)
            frames.append(dict(sha=digest, identity=view.key, read=self.attempts))
        finally:
            self.reading += time.monotonic() - started

    def _seal(self, lines, corrections):
        self.proof.update(
            lines=lines,
            corrections=corrections,
            binding=surface.key_for(
                [self.asset.sha, self.asset.rows, lines, self.proof["frames"][-1]["sha"]]
            ),
        )
        self.job["turns"][0]["answer"] = self.job["answer"] = "\n".join(lines)
        self._close()

    def perform(self, frame, tool):
        self.check()
        op = tool.name
        if op == "reach":
            self.journey.enter()
            if not self.journey.report["samples"] or not self.journey.controls.get("exit"):
                raise RuntimeError("无法确认指定功能主页及其返回控件。")
            if self.reuse:
                docview.guard(self.journey.last_page)
                self._propose(self._project(self.journey.last_page))
        elif op == "read_spec":
            self.proof.update(formats=frame.local.spec, spec_confirmed=True)
            if not self.doc:
                self._close()
                self._propose(Frame("功能页", frame.local.key, (_UP,), local=frame.local.back))
        elif op == "stage":
            self.proof.update(
                formats=frame.local.spec, staged=materials.stage(self.d, self.asset), spec_confirmed=True
            )
        elif op == "capture":
            self._capture(frame.local)
        elif op == "refine":
            t0 = time.monotonic()
            try:
                self._seal(*readback.resolve(*self.current, self.asset.rows))
            finally:
                self.reading += time.monotonic() - t0
        elif op == "restore":
            self.journey.resume(recent=self.recent)
            self.recent = ()
            _, verdict, report = self.journey.finish()
            if not report["restored"] or verdict["status"] != "pass":
                raise RuntimeError("没有确认返回原始对话。")
            self.home = True
            self.job["recovery"].update(ok=True, reason="已核对原始页面并确认返回普通对话。")
        else:
            if op not in {"enter", "folder", "mark", "submit", "up", "browse"}:
                raise RuntimeError("未知控件。")
            target = frame.local
            if op == "browse":
                self._check_copy()
                self.launched = True
                target = target.open_button
            elif op == "enter":
                self.first = frame.key
            elif op == "mark":
                self._check_copy()
                self.marked = True
            if not self.d.navigation_window():
                raise RuntimeError("执行前窗口发生变化，未操作。")
            self.check()
            if op == "submit":
                self.issued = time.monotonic()
            self.d.tap(target)
            self.departed = frame.at
            if op == "submit":
                self.job["turns"][0]["click"] = round(time.monotonic() - self.issued, 4)
            time.sleep(_WAIT)


def run(driver, job, folder, asset, api, usage, add, start, save):
    if not driver.link or not driver.navigation_window():
        raise RuntimeError("文档功能需要可核对前台的连接，请从小艺普通对话开始。")
    if asset and not screenreader.available():
        raise RuntimeError("需要本机识屏组件才能核对文档，未操作手机。")
    t0 = time.monotonic()
    port = Port(driver, job, folder, asset, start, save)
    grants = {"import", "deliver"} if asset else set()

    def decide(request):
        return usage.call("route", cloud.ask, agency.DECIDE, request, api)

    loop = agency.Loop(job["task"], port, decide, grants=grants, before=port.before)
    job["loop"] = loop.report
    try:
        loop.run()
    finally:
        end = time.monotonic()
        recovery = end - port.restore_start if port.restore_start else 0.0
        wait = ((port.received or end) - port.issued) if port.issued else 0.0
        decision = sum(row.get("model_ms", 0) for row in loop.report["trace"]) / 1000
        add("操作", max(0, end - t0 - recovery - wait - decision - port.reading))
        add("动态决策", decision)
        add("等回复", wait)
        add("返回小艺", recovery)
        add("验收", port.reading)
        job["recovery"]["seconds"] = round(recovery, 3)
        job["trace"].extend(
            dict(action=e.get("tool", "stop"), seconds=e.get("work_ms", 0) / 1000, decision=e["source"])
            for e in loop.report["trace"]
        )
        route = port.journey.report
        route["decisions"] = loop.report["decisions"]
        route["decision_ms"] = round(1000 * decision)
    port.check()
    t = time.monotonic()
    try:
        check = evaluate(
            job, folder, lambda data: usage.call("judge", cloud.ask, readback.COMPARE, data, api)
        )
    except (ValueError, RuntimeError, OSError) as ex:
        check = readback.review(str(ex)[:240])
    add("验收", time.monotonic() - t)
    port.check()
    job["checks"].append(dict(check, criterion=job["task"], mode=job["plan"]["mode"]))
    job.update(status=check["status"], reason=check["reason"])
