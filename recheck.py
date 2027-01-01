"""Re-evaluate saved observations. No device, gesture, plan generation, or mutation."""

import hashlib
import io
import json
import time
from pathlib import Path

import agency
import checkpoints
import cloud
import control
import destinations
import foreground
import imagechain
import inquiry
import lineage
import livefields
import localvision
import nativework
import navigator
import quality
import screenreader


def unsure(reason):
    return dict(status="review", reason=reason)


def generated(image):
    if image is None or min(image.size) < 128:
        return dict(status="fail", reason="未取得第一轮可用的生成预览。")
    if quality.has_detail(image) is False:
        return unsure("首轮预览缺少足够细节，可能仍为空白占位。未继续发送编辑指令。")
    return dict(status="pass", reason="已取得本轮生成图，仅将它作为接续编辑的对照图。")


def missing_image(turn):
    return dict(
        status="fail", reason="本轮只返回文字，没有生成要求的图片。" + str(turn.get("no_image", ""))[:180]
    )


def image_check(src, out, criterion, mode, prompt, *, analyze=quality.analyze, vision=None, chained=False):
    local = analyze(src, out, mode) if src is not None else unsure("无输入图，需视觉模型核对生成内容。")
    record = {"local": local}
    verdict = local
    if vision:
        record["vision_model"] = vision["model"]
        try:
            compare = cloud.compare_edit if mode == "review" and src is not None else cloud.compare
            with localvision.session(vision) as provider:
                visual = compare(provider, dict(prompt=prompt, expect=criterion), src, out)
            record["visual"] = visual
            if mode == "review" or local["status"] == visual["status"]:
                verdict = {**local, **visual}
            else:
                verdict = {**local, **unsure("本地指标与视觉验收不一致。" + visual["reason"])}
        except (ValueError, RuntimeError) as ex:
            verdict = {**local, **unsure(str(ex))}
    if (
        chained
        and src is not None
        and (mode in quality.TONE_ONLY or mode in quality.TRANSFORMS or mode.startswith("recolor:"))
    ):
        geometry = quality.continuity(quality.aligned(src, mode), out)
        if mode in quality.TRANSFORMS:
            geometry["alignment"] = mode
            geometry["reason"] = "按预期方向对齐后，" + geometry["reason"]
        record["continuity"] = geometry
        if verdict.get("status") == "pass":
            verdict = {
                **verdict,
                "status": geometry["status"],
                "reason": verdict["reason"] + geometry["reason"],
            }
    if chained and src is not None:
        audit = record["lineage"] = lineage.compare(src, out, mode)
        if audit["conflict"] and verdict["status"] != "fail":
            verdict = {**verdict, "status": "fail", "reason": audit["reason"]}
    return verdict, record


def question_check(folder, task, history, turn, criterion, api):
    """Use only the image bound to this observed question, for an explicit multimodal check."""
    src = folder / "input.png"
    if (
        turn.get("kind") != "text"
        or turn.get("has_image") is not True
        or turn.get("observed") is not True
        or not turn.get("attachment_sha256")
        or not src.is_file()
        or src.is_symlink()
        or src.stat().st_size > 12_000_000
    ):
        return unsure("没有与本轮问题绑定的样图，未发送图片。")
    snapshot = src.read_bytes()
    if hashlib.sha256(snapshot).hexdigest() != turn["attachment_sha256"]:
        return unsure("样图与本轮提交时的记录不一致，未发送图片。")
    image = quality.load(io.BytesIO(snapshot))
    return cloud.judge(task, history, turn, "semantic", criterion, api, image=image)


def recovered_image(folder, job, turn):
    rec = folder / "recovered"
    file = rec / "recovery.json"
    if not file.is_file() or file.is_symlink() or rec.is_symlink():
        return None
    data = json.loads(file.read_text())
    img = rec / "result.png"
    if (
        data.get("rid") == job["id"]
        and data.get("prompt") == turn["prompt"]
        and data.get("seen_twice") is True
        and img.is_file()
        and not img.is_symlink()
    ):
        return img


def evaluate(folder, *, semantic=False, planner=None, vision=None, shared_model=False):
    """Network checks require explicit opt-in. Photo questions also require a shared model."""
    start = time.monotonic()
    folder = Path(folder)
    j = json.loads((folder / "run.json").read_text())
    if j.get("status") == "running":
        raise ValueError("请等待执行结束再复验。")
    observed = j.get("turns", [])
    steps = j.get("plan", {}).get("steps", [])
    checks = []
    evidence = {"id": j["id"], "recovered": False, "checks": checks}
    if j.get("plan", {}).get("native") or any(s[0] == "objective" for s in steps):
        try:
            v = nativework.evaluate(
                j,
                folder,
                (lambda payload: cloud.ask(nativework.readback.COMPARE, payload, planner))
                if semantic
                else None,
            )
        except (ValueError, RuntimeError, OSError, IndexError, TypeError, KeyError, AttributeError):
            v = unsure("原任务、文档或页面证据无法复验。")
        return {**evidence, **v, "checks": [v], "seconds": round(time.monotonic() - start, 4)}
    if j.get("plan", {}).get("conditional") or any(s[0] == "choose" for s in steps):
        try:
            canonical = cloud.validate(j["plan"], j["task"])
            if not canonical.get("conditional") or canonical["steps"] != steps:
                raise ValueError
        except (KeyError, TypeError, ValueError):
            return {
                **evidence,
                **unsure("条件分支与原始目标不符。"),
                "seconds": round(time.monotonic() - start, 4),
            }
    visit = destinations.plan(j.get("task", ""), steps)
    scoped = destinations.requests_entry(j.get("task", ""))
    if any(s[0] == "agent" for s in steps):
        # Legacy image plans may omit the summary field. Only a valid, explicitly
        # scoped action can provide identity, never an arbitrary metadata flag.
        try:
            canonical = cloud.validate(j["plan"], j["task"])
            if canonical["steps"] != steps or not canonical.get("agent"):
                raise ValueError
            scoped = False
        except (KeyError, TypeError, ValueError):
            return {
                **evidence,
                **unsure("智能体操作与原始任务不符。"),
                "seconds": round(time.monotonic() - start, 4),
            }
    field_plan = livefields.plan(j.get("task", ""))
    if field_plan or j.get("plan", {}).get("panel") or any(s[0] == "field" for s in steps):
        if (
            not field_plan
            or field_plan != j.get("plan")
            or not isinstance(observed, list)
            or len(observed) != 1
            or not livefields.verify(field_plan, observed[0], j.get("navigation"), j.get("recovery"))
        ):
            return {
                **evidence,
                **unsure("专用页面、输入、结果或返回记录与原任务不一致。"),
                "seconds": round(time.monotonic() - start, 4),
            }
    elif visit or scoped or livefields.requested(j.get("task", "")) or j.get("plan", {}).get("destination"):
        if (
            not visit
            or visit != j.get("plan")
            or observed
            or not isinstance(j.get("navigation"), list)
            or len(j["navigation"]) != 1
        ):
            return {
                **evidence,
                **unsure("智能体核对与原任务或动作记录不对应。"),
                "seconds": round(time.monotonic() - start, 4),
            }
    planned_turns = sum(step[0] == "submit" for step in steps)
    # Older agent plans kept the explicit action without a separate summary field.
    ordinary_pair = j.get("plan", {}).get("context_image") and not any(step[0] == "agent" for step in steps)
    screen = j.get("plan", {}).get("screen")
    if not screen and screenreader.requested(j.get("task", "")):
        screen = "reply" if planned_turns else "navigation"
    n = -1
    nav_index = 0
    share = navigator.may_share(j.get("task", ""), j.get("plan", {}))
    contiguous = 0
    control_index = 0
    aligned = True
    prompt = kind = None
    has_attachment = pending_attachment = False
    for step in steps:
        op = step[0]
        if op != "seek":
            contiguous = nav_index
        if op == "attach":
            pending_attachment = True
        elif op == "type":
            prompt = step[1]
        elif op == "inquire":
            source = control.Evidence.latest(observed[: n + 1], checks)
            following = observed[n + 1] if n + 1 < len(observed) else None
            if not inquiry.replay(source, step[1], following):
                checks.append({**unsure("追问缺少与前一轮真实回答的对应证据。"), "mode": "inquire"})
                break
            prompt = following["prompt"]
        elif op == "choose":
            source = control.Evidence.latest(observed[: n + 1], checks)
            if canonical.get("semantic_choice") and not semantic:
                selected = None
            else:
                try:
                    selected = control.choose(
                        step,
                        source,
                        resolve=(lambda data: cloud.ask(agency.DECIDE, data, planner))
                        if canonical.get("semantic_choice")
                        else None,
                    )
                except (ValueError, RuntimeError, OSError):
                    selected = None
            expected = dict(source=n + 1, alternative=selected + 1) if selected is not None else None
            row = observed[n + 1] if n + 1 < len(observed) else None
            if (
                selected is None
                or not isinstance(row, dict)
                or row.get("choice") != expected
                or row.get("prompt") != step[2 + 2 * selected]
                or row.get("observed") is not True
                or row.get("submission") != "observed"
                or "wait" not in row
            ):
                checks.append({**unsure("未能由上一轮完整回复重建本轮追问。"), "mode": "choose"})
                break
            prompt = step[2 + 2 * selected]
        elif op == "submit":
            # A send can have zero, one or several assertions. Index the
            # original observation here, never by the count of assertions.
            n += 1
            has_attachment, pending_attachment = pending_attachment, False
            kind = step[1]
            row = observed[n] if n < len(observed) else None
            if (
                not isinstance(row, dict)
                or row.get("prompt") != prompt
                or row.get("kind") != kind
                or (
                    kind == "text" and (not isinstance(row.get("answer"), str) or not row["answer"].strip())
                )
            ):
                aligned = False
        elif op in navigator.OPS:
            journeys = j.get("navigation")
            row = journeys[nav_index] if isinstance(journeys, list) and nav_index < len(journeys) else None
            source = row.get("shared_from") if isinstance(row, dict) else None
            result = (
                destinations.evaluate(row, step)
                if visit
                else navigator.check_record(
                    journeys,
                    nav_index,
                    step,
                    screen=screen == "navigation",
                    shared=share and type(source) is int and source > contiguous,
                )
            )
            nav_index += 1
            if op != "seek":
                contiguous = nav_index
            checks.append({**result, "mode": op, "criterion": " · ".join(step[1:])})
            if result["status"] != "pass":
                break
        elif op in ("visible", "absent"):
            records = j.get("control_evidence") or []
            record = (
                records[control_index]
                if isinstance(records, list) and control_index < len(records)
                else None
            )
            control_index += 1
            v = (
                checkpoints.evaluate(record, step)
                if record
                else unsure("没有独立界面快照，无法重新验证控件。")
            )
            checks.append({**v, "mode": op, "criterion": step[1]})
            if v["status"] == "fail":
                break
        elif op == "verify":
            mode, criterion = step[1:]
            row = observed[n] if 0 <= n < len(observed) else {}
            try:
                if (
                    not aligned
                    or not prompt
                    or not kind
                    or not isinstance(row, dict)
                    or row.get("prompt") != prompt
                    or row.get("kind") != kind
                ):
                    v = unsure("缺少与本轮计划匹配的观测。")
                elif kind == "state":
                    if mode != "foreground" or row.get("observed") is not True:
                        v = unsure("缺少与本轮计划匹配的焦点证据。")
                    else:
                        foreground.authorize(j["task"], prompt, criterion)
                        v = foreground.evaluate(row.get("foreground"), criterion)
                elif kind == "text":
                    if not row.get("answer"):
                        v = unsure("缺少本轮完整回复。")
                    elif (
                        screen == "reply"
                        and n + 1 == planned_turns
                        and screenreader.verify_reply(row.get("screen_proof"), row["answer"])["status"]
                        != "pass"
                    ):
                        v = unsure("缺少与本轮回答匹配的本机识屏证据。")
                    elif mode == "semantic" and not semantic:
                        v = unsure("未启用回复复验。")
                    elif mode == "semantic" and has_attachment != bool(row.get("has_image")):
                        v = unsure("本轮选图记录与计划不一致，无法核对。")
                    elif mode == "semantic" and has_attachment and shared_model and vision:
                        expected = planner or {"provider": "opencode-go", "model": cloud.MODEL}
                        if vision != expected:
                            v = unsure("模型配置不一致，未发送本轮配图。")
                        else:
                            evidence["vision_model"] = evidence["text_model"] = vision["model"]
                            v = question_check(
                                folder,
                                row["prompt"] if n + 1 < planned_turns else j["task"],
                                observed[:n],
                                cloud.assessment_turn(j["task"], row, checks),
                                criterion,
                                vision,
                            )
                    else:
                        if mode == "semantic":
                            evidence["text_model"] = planner["model"] if planner else cloud.MODEL
                        v = cloud.judge(
                            row["prompt"] if n + 1 < planned_turns else j["task"],
                            observed[:n],
                            cloud.assessment_turn(j["task"], row, checks),
                            mode,
                            criterion,
                            planner,
                        )
                elif row.get("no_image") and row.get("observed"):
                    v = missing_image(row)
                elif ordinary_pair and not imagechain.verified_turn(row, n + 1):
                    v = unsure("缺少普通对话的本轮新图、同窗或来源核验记录，无法确认接续。")
                elif mode == "generated":
                    img = folder / "generated.png"
                    if (
                        row.get("preview") != "generated.png"
                        or row.get("observed") is not True
                        or row.get("has_image") is not False
                        or n != 0
                        or planned_turns != 2
                        or not j.get("plan", {}).get("context_image")
                        or img.is_symlink()
                        or not img.is_file()
                        or ("preview_sha256" in row and row["preview_sha256"] != imagechain.checksum(img))
                    ):
                        v = unsure("首轮生成图缺失或与取证摘要不符，不能验收接续。")
                    else:
                        v = generated(quality.load(img))
                else:
                    chained = j.get("plan", {}).get("context_image") is True
                    rec = None if chained else recovered_image(folder, j, row)
                    img = rec or folder / "result.png"
                    src = folder / ("generated.png" if chained else "input.png")
                    if (
                        not img.is_file()
                        or img.is_symlink()
                        or not (rec or row.get("observed") or "wait" in row)
                    ):
                        v = unsure("缺少已确认的返回图。")
                    elif chained and (
                        n != 1
                        or type(row.get("source_turn")) is not int
                        or row["source_turn"] != 1
                        or row.get("has_image") is not False
                        or row.get("observed") is not True
                        or row.get("preview") != "result.png"
                        or observed[0].get("preview") != "generated.png"
                        or observed[0].get("has_image") is not False
                        or observed[0].get("observed") is not True
                        or ("preview_sha256" in row and row["preview_sha256"] != imagechain.checksum(img))
                        or row.get("source_sha256") != observed[0].get("preview_sha256")
                    ):
                        v = unsure("接续轮次与上图不匹配。")
                    elif (row.get("has_image") or chained) and (not src.is_file() or src.is_symlink()):
                        v = unsure("缺少对应输入图。")
                    else:
                        evidence["recovered"] = bool(rec)
                        v, record = image_check(
                            quality.load(src) if row.get("has_image") or chained else None,
                            quality.load(img),
                            criterion,
                            mode,
                            prompt,
                            vision=vision if mode == "review" else None,
                            chained=chained,
                        )
                        evidence.update(record)
            except (OSError, ValueError, RuntimeError) as ex:
                v = unsure("复验未取得结论。" + str(ex)[:240])
            checks.append({**v, "criterion": criterion, "mode": mode, "turn": n + 1})
            if kind == "state" and mode == "foreground":
                restored = foreground.return_check(j["task"], j.get("recovery"))
                if restored:
                    checks.append(restored)
            if v["status"] == "fail" or (mode == "generated" and v["status"] != "pass"):
                break
    if not checks:
        checks.append(unsure("没有可复验的检查。"))
    status = max((x["status"] for x in checks), key={"pass": 0, "review": 1, "fail": 2}.get)
    evidence.update(
        status=status,
        reason=" ".join(dict.fromkeys(x["reason"] for x in checks if x["status"] == status)),
        seconds=round(time.monotonic() - start, 4),
    )
    return evidence
