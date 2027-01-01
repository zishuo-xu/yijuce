"""Single local entry point for operators and maintainers."""

import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def health():
    try:
        with urllib.request.urlopen(
            "http://127.0.0.1:" + str(int(os.getenv("XY_PORT", "18763"))) + "/health", timeout=1.2
        ) as r:
            result = json.load(r)
            return result if result.get("service") == "xiaoyi-bench" else None
    except (OSError, ValueError):
        return None


def doctor():
    import hashlib

    import cloud
    import device
    import link
    import localprofile

    checks = {}
    try:
        checks["hdc"] = device.hdc("-v")[:48]
    except RuntimeError as exc:
        checks["hdc"] = str(exc)
    try:
        device.target()
        checks["device"] = "已连接一台设备"
    except RuntimeError as exc:
        checks["device"] = str(exc)
    checks["rpc"] = (
        "可用"
        if link.AGENT.is_file() and hashlib.sha256(link.AGENT.read_bytes()).hexdigest() == link.SHA
        else "未安装或未通过校验，使用 HDC Shell"
    )
    if health():
        import client

        try:
            state = client.call("state")
            checks["planner"] = state["planner"] if state.get("text_configured", True) else "需配置 API"
        except (OSError, ValueError, KeyError):
            checks["planner"] = "工作台凭据不可用"
    else:
        try:
            if os.getenv("XY_MODEL_URL"):
                checks["planner"] = os.getenv("XY_MODEL_ID") or "需填写模型 ID"
            elif os.getenv("XY_PLAN_URL"):
                checks["planner"] = os.getenv("XY_PLAN_MODEL") or "需填写模型 ID"
            elif cfg := localprofile.load():
                checks["planner"] = cfg["model"]
            else:
                cloud.credential()
                checks["planner"] = cloud.MODEL
        except RuntimeError:
            checks["planner"] = "需配置 API"
    checks["web"] = "在线" if health() else "未启动"
    print(json.dumps(checks, ensure_ascii=False, indent=2))
    return int("已连接" not in checks["device"])


def check_model():
    """Use the running server's own model, or check the environment without starting a device session."""
    try:
        if health():
            import client

            result = client.call("check-model", {"scope": "connection"})
        else:
            from engine import Runner

            runner = Runner()
            try:
                result = runner.check_model({"scope": "connection"})
            finally:
                runner.shutdown()
    except (OSError, ValueError, RuntimeError):
        print("无法完成模型检查，请检查当前配置与工作台状态。", file=sys.stderr)
        return 3
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["ok"] else 2 if result["connected"] else 3


def main(argv):
    cmd = argv[0] if argv else "web"
    if cmd == "configure":
        import localprofile

        return localprofile.cli(argv[1:])
    if cmd == "check-model":
        if len(argv) > 1:
            print("python bench.py check-model   使用当前模型检查连接、规划和图片理解，不操作手机。")
            return 0 if argv[1] in ("--help", "-h") else 3
        return check_model()
    if cmd in ("web", "serve"):
        from server import serve

        serve()
        return 0
    if cmd == "doctor":
        return doctor()
    if cmd == "learn":
        from recording import cli

        return cli(argv[1:])
    if cmd == "demo":
        import tempfile
        import unittest
        from unittest.mock import patch

        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.dict(
                os.environ,
                {"XY_STATE_DIR": tmp, "XY_MODEL_URL": "", "XY_PLAN_URL": "", "XY_VISION_URL": ""},
            ),
        ):
            suite = unittest.defaultTestLoader.discover(str(ROOT / "tests"), pattern="test_bench.py")
            print("离线回放 · 使用模拟界面和本地模拟模型，无需 USB 或 API 凭据。", flush=True)
            ok = unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful()
        if ok:
            print("回放通过。用浏览器打开 examples/demo.html，切换文字和图片验收条件。")
        return 0 if ok else 1
    if cmd in ("run", "test", "recheck"):
        import client

        entry = client.recheck_main if cmd == "recheck" else client.main
        if "--help" in argv or "-h" in argv:
            return entry(argv[1:])
        if not health():
            # The same API is hosted in-process for a headless run. It binds
            # localhost exclusively. Never run two drivers against one phone.
            import threading

            import server

            try:
                http = server.ThreadingHTTPServer((server.HOST, server.PORT), server.Handler)
            except OSError:
                print("本地端口不可用，未启动第二个执行器。", file=sys.stderr)
                return 3
            for folder in (server.SAMPLES, server.REPORTS):
                folder.mkdir(parents=True, exist_ok=True, mode=0o700)
            server.recover_interrupted()
            threading.Thread(target=http.serve_forever, daemon=True).start()
            try:
                return entry(argv[1:])
            finally:
                server.runner.shutdown()
                http.shutdown()
                http.server_close()
        return entry(argv[1:])
    print(
        '一句测\n  python bench.py web [--no-open]\n  python bench.py doctor\n  python bench.py check-model\n  python bench.py demo\n  python bench.py learn examples/recording.json --out suite.json [--save]\n  python bench.py run "一句话目标" [--execute] [--image 01.jpg]\n  python bench.py test --case case.json --execute --junit results.xml\n  python bench.py test --suite examples/general.json [--execute --csv results.csv --html results.html]\n  python bench.py recheck --labeled [--semantic] [--visual]'
    )
    return 0 if cmd in ("help", "-h", "--help") else 3


if __name__ == "__main__":
    os.umask(0o077)
    sys.exit(main(sys.argv[1:]))
