"""On-demand model check. No phone, conversation, or user file is accessed."""

from __future__ import annotations

import re
import secrets
import time

from PIL import Image, ImageDraw

import cloud
import modelmeter

PALETTE = ("red", "green", "blue", "yellow", "orange", "purple")


def cards():
    """Make two fresh cards. Their actual order is never supplied in the prompt."""
    colors = secrets.SystemRandom().sample(PALETTE, len(PALETTE))
    images = []
    for i in (0, 3):
        im = Image.new("RGB", (384, 128), "white")
        pen = ImageDraw.Draw(im)
        for j, color in enumerate(colors[i : i + 3]):
            pen.rectangle((j * 128 + 3, 3, (j + 1) * 128 - 4, 124), fill=color)
        images.append(im)
    return colors, images


def hint(exc):
    # Never surface a provider response, a URL with credentials, or raw exceptions.
    code = re.search(r"\bHTTP (\d{3})\b", str(exc))
    if code:
        value = int(code[1])
        return f"HTTP {value} · " + {
            400: "请求格式或模型能力不匹配。",
            401: "身份验证失败，请核对密钥。使用网关时也需确认上游模型的登录授权。",
            403: "当前账号无权使用这个接口或模型。",
            404: "请核对接口地址和模型 ID。",
            413: "接口拒绝了图片大小。",
            415: "接口不接受当前图片格式。",
            422: "接口不接受当前输入格式。",
            429: "请求受限，请检查额度或稍后再试。",
        }.get(value, "服务未成功响应，请检查服务状态。")
    if isinstance(exc, cloud.ModelResponseError):
        return "服务已响应，但格式不兼容。请检查接口和 JSON 输出能力。"
    if "订阅抵扣" in str(exc):
        return "OpenCode Go 未按订阅抵扣，检查已停止。请核对订阅和余额设置。"
    if isinstance(exc, (TimeoutError, cloud.ModelTimeout)):
        return "连接超时，请稍后重试。"
    if "凭据" in str(exc):
        return "未找到 OpenCode Go 凭据，请先登录或填写自定义接口。"
    return "未收到可解析的 JSON，请检查网络、接口地址和模型响应格式。"


def probe(api, name):
    """Check actual inference, plan validation and ordered multi-image input independently."""
    start = time.monotonic()
    meter = modelmeter.Meter()
    items = []

    def mark(key, title, ok, reason=""):
        items.append(dict(id=key, name=title, ok=ok, reason=reason))

    task = "让小艺把“蓝色”翻译成英语，核对意思是否正确。"
    try:
        raw = meter.call("probe", cloud.ask, cloud.PLAN, task, api)
    except cloud.ModelResponseError:
        raw = None
        mark("connection", "接口连接", True, "已收到接口响应。")
    except (ValueError, RuntimeError, OSError) as exc:
        mark("connection", "接口连接", False, hint(exc))
    else:
        mark("connection", "接口连接", True, "收到了结构化回复。")
    if items[0]["ok"]:
        try:
            p = cloud.validate(raw, task)
            ok = (
                p["mode"] in ("semantic", "exact", "contains")
                and p["turns"] == 1
                and "蓝色" in p["prompt"]
                and not p["uses_image"]
                and not p.get("navigation")
                and re.search("译|英文|英语", p["prompt"]) is not None
                and ["submit", "text"] in p["steps"]
            )
        except (ValueError, TypeError, KeyError, IndexError):
            ok = False
        mark(
            "planning",
            "任务规划",
            ok,
            "能生成可执行计划。"
            if ok
            else ("接口未返回有效的 JSON 对象。" if raw is None else "回复未通过测试计划校验。"),
        )
        expected, images = cards()
        try:
            result = meter.call(
                "probe",
                cloud.ask,
                "按给出的图片顺序，从左到右列出每张图的三个色块。按原顺序返回 JSON 对象，colors 是含六个英文小写颜色名的一维数组。",
                {"allowed": list(PALETTE)},
                api,
                images,
            )
            actual = result.get("colors") if isinstance(result, dict) else None
            hit = actual == expected
            mark(
                "vision",
                "图片理解",
                hit,
                "两张图的 6 个色块顺序全部正确。"
                if hit
                else "未能按顺序认出两张测试图，暂不能确认图片能力。",
            )
        except (ValueError, RuntimeError, OSError) as exc:
            mark("vision", "图片理解", False, hint(exc))
    return dict(
        model=name,
        ok=all(i["ok"] for i in items),
        connected=items[0]["ok"],
        items=items,
        seconds=round(time.monotonic() - start, 2),
        model_usage=meter.summary(),
    )
