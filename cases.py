"""Portable intent-only cases. No executable steps, tokens or device identifiers."""

import hashlib
import json
import os
import re
import uuid
from pathlib import Path

import recording

HERE = Path(__file__).resolve().parent
CASES = HERE / "cases"
VERSION = 1


def fixed_inputs(value):
    """Optional fixture data, never a list of UI actions."""
    if value is None:
        return None
    if (
        not isinstance(value, list)
        or not 1 <= len(value) <= 4
        or any(
            not isinstance(v, str)
            or not 1 <= len(v) <= 1000
            or not v.strip()
            or re.search(r"[\x00-\x1f\x7f]", v)
            or len(v.encode("utf-8")) > 2600
            for v in value
        )
    ):
        raise ValueError("固定输入须为 1 至 4 条单行文字。")
    return value.copy()


def normalize(data):
    if not isinstance(data, dict) or data.get("version", 1) != 1:
        raise ValueError("不支持的用例版本。")
    task = data.get("task")
    if not isinstance(task, str) or not 1 <= len(task.strip()) <= 1200:
        raise ValueError("请输入测试目标。")
    task = task.strip()
    name = data.get("name") or task[:36]
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 96:
        raise ValueError("用例名称须为 1 至 96 个字。")
    sample = data.get("sample")
    if sample is not None and (
        not isinstance(sample, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}\.(?:png|jpg|jpeg)", sample)
    ):
        raise ValueError("请使用样图库中的文件名。")
    case = dict(version=1, name=name.strip(), task=task)
    for flag in ("auto_import", "visual"):
        if flag in data and type(data[flag]) is not bool:
            raise ValueError("用例开关必须为布尔值。")
        if data.get(flag):
            case[flag] = True
    if sample:
        case["sample"] = sample
    inputs = fixed_inputs(data.get("inputs"))
    if inputs:
        case["inputs"] = inputs
    if "demonstration" in data:
        case["demonstration"] = recording.normalize(data["demonstration"], task, inputs)
    return case


def key(case):
    return hashlib.sha256(json.dumps(case, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:18]


def save(data):
    case = normalize(data)
    CASES.mkdir(exist_ok=True, mode=0o700)
    cid = key(case)
    path = CASES / (cid + ".json")
    if not path.exists():
        tmp = CASES / ("." + uuid.uuid4().hex + ".tmp")
        tmp.write_text(json.dumps(case, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, path)
    return {"id": cid, **case}


def load(cid):
    if not re.fullmatch("[a-f0-9]{18}", cid):
        raise ValueError("用例编号无效。")
    path = CASES / (cid + ".json")
    if path.is_symlink() or not path.is_file():
        raise ValueError("找不到对应的用例。")
    raw = json.loads(path.read_text(encoding="utf-8"))
    case = normalize(raw)
    if key(case) != cid:
        raise ValueError("用例已在外部编辑，请重新导入。")
    return {"id": cid, **case}


def listing():
    if not CASES.is_dir():
        return []
    result = []
    for path in sorted(CASES.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            result.append(load(path.stem))
        except (ValueError, OSError):
            continue
    return result


def as_run(case, options):
    request = {
        k: case[k]
        for k in ("task", "sample", "visual", "auto_import", "inputs", "demonstration")
        if k in case
    }
    request.update(execute=options.get("execute") is True, request_id=options.get("request_id"))
    for k in ("clear_context", "delete_history", "confirm_delete_history"):
        if k in options:
            request[k] = options[k]
    return request
