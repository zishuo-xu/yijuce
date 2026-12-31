"""Read a single in-memory JPEG from an independent, temporary Hypium socket.

The local port is owned by Link. No image stream is left active between
observations, and no screen is written to disk or transmitted to a model.
"""

import io
import json
import re
import socket
import time

from PIL import Image

LIMIT = 8 * 1024 * 1024


class StopError(RuntimeError):
    """Never proceed with interaction if termination was not acknowledged."""


def _send(stream, api):
    data = dict(
        module="com.ohos.devicetest.hypiumApiHelper",
        method="Captures",
        params=dict(api=api, args=[]),
        request_id=str(time.time_ns()),
    )
    stream.sendall(json.dumps(data, separators=(",", ":")).encode() + b"\n")


def _receive(stream, deadline):
    left = deadline - time.monotonic()
    if left <= 0:
        raise TimeoutError("取图等待超时。")
    stream.settimeout(left)
    part = stream.recv(256 * 1024)
    if not part:
        raise EOFError("取图通道已断开。")
    return part


def _ack(data):
    message = json.loads(data)
    if (
        not isinstance(message, dict)
        or message.get("result") is not True
        or type(message.get("pts")) is not int
        or message["pts"] < 0
    ):
        raise ValueError("未确认本次取图请求。")
    return message["pts"]


def _stop(stream, begin):
    try:
        _send(stream, "stopCaptureScreen")
        tail = bytearray()
        deadline = time.monotonic() + 1.1
        while len(tail) <= LIMIT:
            tail.extend(_receive(stream, deadline))
            pos = tail.rfind(b'{"', max(0, len(tail) - 2048))
            if pos != -1 and tail.endswith(b"\n"):
                stamp = _ack(tail[pos:])
                if stamp < begin:
                    raise ValueError("取图时序错误。")
                return
        raise ValueError("取图尾帧过长。")
    except (OSError, EOFError, ValueError) as exc:
        raise StopError("未确认单帧通道已停止，已中断本次测试。") from exc


def read(port, display):
    if not isinstance(port, str) or not re.fullmatch(r"tcp:[0-9]{1,5}", port):
        raise ValueError("取图需要当前 USB 转发端口。")
    number = int(port[4:])
    if (
        not 1 <= number <= 65535
        or not all(type(d) is int and 0 < d <= 8192 for d in display)
        or display[0] * display[1] > 20000000
    ):
        raise ValueError("无效的取图通道或屏幕尺寸。")
    with socket.create_connection(("127.0.0.1", number), timeout=1.1) as stream:
        stream.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        deadline = time.monotonic() + 1.25
        begin = 0
        data = bytearray()
        _send(stream, "startCaptureScreen")
        try:
            while b"\n" not in data and len(data) < 4096:
                data.extend(_receive(stream, deadline))
            header, sep, data = data.partition(b"\n")
            if not sep or len(header) > 2048:
                raise ValueError("取图协议不匹配。")
            begin = _ack(header)
            start = 0
            while True:
                end = data.find(b"\xff\xd9", start)
                if end != -1:
                    break
                if len(data) > LIMIT:
                    raise ValueError("单帧过长。")
                start = max(0, len(data) - 1)
                data.extend(_receive(stream, deadline))
            if not data.startswith(b"\xff\xd8") or end + 2 > LIMIT:
                raise ValueError("缺少有效的预览帧。")
            del data[end + 2 :]
        finally:
            _stop(stream, begin)
    with Image.open(io.BytesIO(data), formats=("JPEG",)) as frame:
        if frame.size == display:
            return frame.convert("RGB")
        if frame.width * 2 != display[0] or frame.height * 2 != display[1]:
            raise ValueError("画面与屏幕尺寸不匹配。")
        return frame.convert("RGB").resize(display, Image.Resampling.BICUBIC)
