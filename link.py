"""An HDC-bound Hypium session for one run, with a per-run extension name."""

import hashlib
import json
import os
import pathlib
import socket
import time
import uuid
from contextlib import suppress

AGENT = pathlib.Path(__file__).resolve().parent / "tools/uitest_agent_v1.2.2.so"
SHA = "e1b8e75fad983aa29640784ee4b457fe7ac1c916a15f72c8b899d5a7716da651"
UISOCK = "localabstract:uitest_socket"


class BusyDevice(RuntimeError):
    pass


class Link:
    def __init__(self, phone):
        self.phone = phone
        self.name = "xybench_" + uuid.uuid4().hex + ".so"
        self.remote = "/data/local/tmp/" + self.name
        self.port = None
        self.pushed = False
        self.sock = self.stream = None
        self.stats = {}
        self.setup = 0
        self.clock_offset = time.time() - time.monotonic()
        self.suspended = False

    def open(self):
        t = time.perf_counter()
        if os.getenv("XY_DISABLE_RPC") == "1":
            raise RuntimeError("已停用快速连接")
        if hashlib.sha256(AGENT.read_bytes()).hexdigest() != SHA:
            raise RuntimeError("设备组件校验失败")
        if "uitest start-daemon" in self.phone.shell('ps -ef | grep "uitest start-daemon" | grep -v grep'):
            raise BusyDevice("手机已有其他 UI 测试会话，已保留该会话。")
        self.pushed = True
        self.phone.call("file", "send", str(AGENT), self.remote)
        self.phone.shell(
            f"chmod 700 {self.remote} && uitest start-daemon singleness --extension-name {self.name}"
        )
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        spec = "tcp:" + str(port)
        if "OK" not in self.phone.call("fport", spec, UISOCK):
            raise RuntimeError("HDC 通道不可用")
        self.port = spec
        time.sleep(0.14)
        deadline = time.monotonic() + 3.6
        while True:
            try:
                self.sock = socket.create_connection(("127.0.0.1", port), timeout=3.5)
                self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                self.stream = self.sock.makefile("rb")
                self.ref = self.call("Driver.create", None, [])
                if not isinstance(self.ref, str) or not self.ref.startswith("Driver#"):
                    raise RuntimeError("设备握手失败")
                # The 3.5 s handshake bound is too short for an established
                # command under host backpressure. Never retry a gesture.
                self.sock.settimeout(12.0)
                self.setup = round(time.perf_counter() - t, 3)
                return self
            except (OSError, EOFError):
                self.disconnect()
                if time.monotonic() > deadline:
                    raise RuntimeError("设备握手超时") from None
                time.sleep(0.045)

    def request(self, method, params):
        # A suspended host can resume with the same monotonic timestamp on
        # macOS. A stale frame must not authorize a new action. A touch already
        # started still needs its release, even on a clock discontinuity.
        if abs((time.time() - time.monotonic()) - self.clock_offset) >= 1:
            self.suspended = True
        if self.suspended and not (method == "Gestures" and params["api"] == "touchUp"):
            self.observation = None
            raise RuntimeError("测试期间系统时钟跳变或电脑睡眠，已停止操作，未自动重发。")
        # Opaque lifetime token. Any new interaction invalidates an opening.
        self.observation = object()
        t = time.perf_counter()
        msg = {
            "module": "com.ohos.devicetest.hypiumApiHelper",
            "method": method,
            "params": params,
            "request_id": str(time.time_ns()),
        }
        try:
            self.sock.sendall(json.dumps(msg, ensure_ascii=False, separators=(",", ":")).encode() + b"\n")
            raw = self.stream.readline(16000000)
            if not raw:
                raise EOFError("UI 测试连接中断。")
            r = json.loads(raw)
        except (OSError, EOFError, ValueError):
            self.disconnect()
            raise
        self.stats.setdefault(params["api"], []).append(round(time.perf_counter() - t, 4))
        if r.get("exception") or str(r.get("request_id", msg["request_id"])) != msg["request_id"]:
            raise RuntimeError("手机不支持当前控件操作 " + params["api"])
        return r.get("result")

    def call(self, api, ref, args):
        return self.request(
            "callHypiumApi", {"api": api, "this": ref, "args": args, "message_type": "hypium"}
        )

    def tree(self):
        data = self.request("Captures", {"api": "captureLayout", "args": {}})
        if isinstance(data, str):
            data = json.loads(data)
        if not isinstance(data, (dict, list)) or not data:
            raise RuntimeError("手机未返回有效的控件树。")
        return data

    def act(self, api, *args):
        return self.call("Driver." + api, self.ref, list(args))

    def touch(self, x, y):
        if os.getenv("XY_STANDARD_TAP") == "1":
            return self.act("click", x, y)
        args = {"x": int(x), "y": int(y)}
        self.request("Gestures", {"api": "touchDown", "args": args})
        try:
            time.sleep(0.024)
        finally:
            self.request("Gestures", {"api": "touchUp", "args": args})

    def select(self, *filters, many=False):
        ref = "On#seed"
        for k, v in filters:
            ref = self.call("On." + k, ref, [v])
        return self.act("findComponents" if many else "findComponent", ref)

    def component(self, ref, op):
        return self.call("Component." + op, ref, [])

    def disconnect(self):
        if self.stream:
            with suppress(OSError):
                self.stream.close()
        if self.sock:
            with suppress(OSError):
                self.sock.close()
        self.stream = self.sock = None

    def _reap(self):
        """Re-discover our random extension before every cleanup, including on timeout."""
        cmd = f"ps -ef | grep {self.name} | grep -v grep"
        lines = self.phone.shell(cmd).splitlines()
        for line in lines:
            fields = line.split()
            if (
                len(fields) >= 7
                and fields[1].isdigit()
                and fields[-5].rsplit("/", 1)[-1] == "uitest"
                and fields[-4:] == ["start-daemon", "singleness", "--extension-name", self.name]
            ):
                self.phone.shell("kill", "-9", fields[1])
        paths = [self.remote]
        if getattr(self, "used_preview", False):
            paths.append(self.remote + ".jpeg")
        verify = "; ".join(f"if [ -e {p} ]; then echo {self.name}; fi" for p in paths)
        remaining = self.phone.shell("rm -f " + " ".join(paths) + "; " + verify + "; " + cmd)
        return self.name not in remaining

    def _unforward(self):
        # Use only the exact pair we created. An acknowledgement can be lost
        # after HDC removes it, so query the table before attempting it again.
        try:
            self.phone.call("fport", "rm", self.port, UISOCK)
        except RuntimeError:
            pass
        rows = self.phone.call("fport", "ls").strip().splitlines()
        if rows == ["[Empty]"]:
            return True
        if not rows:
            return False
        for line in rows:
            fields = line.split()
            if not any(
                v.startswith(("tcp:", "localabstract:", "localfilesystem:", "dev:")) for v in fields
            ):
                return False
            if self.port in fields and UISOCK in fields:
                return False
        return True

    def close(self):
        self.disconnect()
        # Retry teardown only, with a short reconnect window. Never retry a
        # gesture or model request. Keep unresolved handles visible to callers.
        deadline = time.monotonic() + 3.0
        for delay in (0.0, 0.16, 0.48, 1.05):
            if not self.port and not self.pushed:
                return True
            if delay:
                if time.monotonic() + delay > deadline:
                    break
                time.sleep(delay)
            if self.port:
                try:
                    if self._unforward():
                        self.port = None
                except RuntimeError:
                    pass
            if self.pushed:
                try:
                    if self._reap():
                        self.pushed = False
                except RuntimeError:
                    pass
        return not self.port and not self.pushed


class BatchConnection:
    """Own at most one live HDC channel between consecutive jobs of a serial batch.

    Driver state, callbacks, UI objects and drafts are recreated per job. Device
    selection is re-checked by each Driver constructor. Never reconnect a job
    after an uncertain write or use a channel across batches.
    """

    def __init__(self):
        self.held = None
        self.device = None
        self.opened = 0
        self.uses = 0
        self.enabled = os.getenv("XY_DISABLE_REUSE") != "1"

    def connect(self, driver):
        if getattr(driver, "share_connection", False) is not True:
            if self.held is not None:
                raise RuntimeError("批次设备适配器发生变化，已停止。")
            driver.connect()
            return False
        if self.device is None:
            self.device = driver.id
        if self.device != driver.id:
            raise RuntimeError("批次期间连接的设备已改变，未操作新设备。")
        if self.held is None:
            driver.connect()
            self.uses = 1
            self.opened = time.monotonic()
            return False
        driver.link = self.held
        self.held = None
        driver.link.phone = driver
        self.uses += 1
        return True

    def retain(self, driver):
        if (
            not self.enabled
            or getattr(driver, "share_connection", False) is not True
            or not driver.link
            or self.uses >= 16
            or time.monotonic() - self.opened > 150
        ):
            return False
        self.held = driver.link
        driver.link = None
        return True

    def close(self):
        if self.held is None:
            return True
        link = self.held
        self.held = None
        try:
            return link.close()
        except Exception:
            return False
