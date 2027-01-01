import hashlib
import hmac
import json
import os
import re
import secrets
import signal
import sys
import threading
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import cases
import comparison
import intent
import learning
import modelmeter
import recheck
import recording
import reporting
import supervision
from device import target
from engine import REPORTS, ROOT, SAMPLES, Runner, valid

HOST = "127.0.0.1"
PORT = int(os.getenv("XY_PORT", "18763"))
URL = f"http://{HOST}:{PORT}"
HOME = Path(os.environ.get("XY_STATE_DIR", Path.home() / "Library/Application Support/XiaoyiBench"))


def token():
    HOME.mkdir(exist_ok=True, parents=True, mode=0o700)
    p = HOME / "api-token"
    if not p.exists():
        with os.fdopen(os.open(p, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as f:
            f.write(secrets.token_urlsafe(32))
    return p.read_text().strip()


TOKEN = token()
runner = Runner()
ID = r"[0-9]{8}-[0-9]{6}-[a-f0-9]{8}"


def run_data(rid):
    f = REPORTS / rid / "run.json"
    if not f.exists():
        raise ValueError("任务不存在。")
    return json.loads(f.read_text())


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, data, status=200, mime="application/json; charset=utf-8"):
        if not isinstance(data, bytes):
            data = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; script-src 'self'; frame-ancestors 'none'; base-uri 'none'",
        )
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(data)

    def file(self, f):
        if not f.is_file():
            return self.send({"error": "文件不存在。"}, 404)
        self.send(
            f.read_bytes(),
            200,
            {
                ".png": "image/png",
                ".jpg": "image/jpeg",
                ".jpeg": "image/jpeg",
                ".html": "text/html; charset=utf-8",
                ".js": "text/javascript; charset=utf-8",
                ".css": "text/css; charset=utf-8",
            }[f.suffix],
        )

    def handle_api(self):
        if self.headers.get("Host") != f"{HOST}:{PORT}":
            return self.send({"error": "主机无效。"}, 403)
        path = urllib.parse.urlsplit(self.path).path
        post = self.command == "POST"
        if not post and path in (
            "/",
            "/app.js",
            "/batch.js",
            "/recording.js",
            "/workbench.js",
            "/style.css",
            "/workspace.css",
        ):
            return self.file(ROOT / ("index.html" if path == "/" else path[1:]))
        if not post and path == "/demo.html":
            return self.file(ROOT / "examples" / "demo.html")
        if not post and path == "/favicon.ico":
            return self.send(b"", 204, "image/x-icon")
        if not post and path == "/health":
            return self.send({"service": "xiaoyi-bench", "version": "0.16.1"})
        auth = hmac.compare_digest(
            self.headers.get("Authorization", "").encode(), ("Bearer " + TOKEN).encode()
        )
        browser = (
            self.headers.get("X-XY-Client") == "bench"
            and self.headers.get("Sec-Fetch-Site") == "same-origin"
            and (not post or self.headers.get("Origin") == URL)
        )
        if not (auth or browser):
            return self.send({"error": "缺少有效的本机 API 凭据。"}, 401)
        if not post:
            if path == "/v1/state":
                return self.send(runner.state())
            if path == "/v1/cases":
                return self.send(cases.listing())
            if path == "/v1/learn/example":
                return self.send(json.loads((ROOT / "examples/recording.json").read_text()))
            cm = re.fullmatch(r"/v1/cases/([a-f0-9]{18})", path)
            if cm:
                return self.send(cases.load(cm[1]))
            if path == "/v1/device":
                try:
                    target()
                    return self.send(dict(connected=True))
                except RuntimeError as e:
                    return self.send(dict(connected=False, reason=str(e)))
            if path == "/v1/learning":
                bank = learning.Bank(REPORTS)
                return self.send(
                    {
                        **bank.snapshot(),
                        "score": bank.summary(),
                        "navigation_hints": len(runner.routes.entries),
                    }
                )
            if path == "/v1/references":
                return self.send(learning.Bank(REPORTS).references())
            report = re.fullmatch("/v1/batches/(" + ID + ")/report[.]html", path)
            if report:
                return self.send(
                    runner.batches.html(report[1]).encode("utf-8"), 200, "text/html; charset=utf-8"
                )
            export = re.fullmatch("/v1/batches/(" + ID + ")/report[.]csv", path)
            if export:
                items = runner.batches.get(export[1])["items"]
                return self.send(
                    reporting.batch_csv(items).encode("utf-8-sig"), 200, "text/csv; charset=utf-8"
                )
            compared = re.fullmatch("/v1/batches/(" + ID + ")/compare(?:/(" + ID + "))?([.]html)?", path)
            if compared:
                result = comparison.lookup(runner.batches, compared[1], compared[2])
                if compared[3]:
                    return self.send(
                        comparison.render(result).encode("utf-8"), 200, "text/html; charset=utf-8"
                    )
                return self.send(result)
            if path == "/v1/batches":
                return self.send(runner.batches.listing())
            batch = re.fullmatch("/v1/batches/(" + ID + ")", path)
            if batch:
                return self.send(runner.batches.get(batch[1]))
            summary = re.fullmatch("/v1/runs/(" + ID + ")/summary", path)
            if summary:
                return self.send(intent.summarize(run_data(summary[1])))
            receipt = re.fullmatch(r"/v1/receipts/([a-zA-Z0-9_-]{8,96})", path)
            if receipt:
                j = runner.lookup_request(receipt[1])
                if j is None:
                    return self.send({"found": False})
                return self.send({"found": True, "run_id": j["id"], "plan_id": j.get("plan_id")})
            if path in ("/v1/runs", "/v1/runs/recent"):
                recent = [
                    p.name
                    for p in sorted(REPORTS.iterdir(), reverse=True)
                    if re.fullmatch(ID, p.name) and (p / "run.json").is_file()
                ][:100]
                rows = [run_data(name) for name in recent]
                if path.endswith("/recent"):
                    return self.send([intent.list_item(j) for j in rows])
                return self.send(rows)
            m = re.fullmatch(
                "/v1/runs/(" + ID + ")(?:/(input[.]png|generated[.]png|result[.]png|report[.]html))?", path
            )
            if m:
                if m[2] in ("input.png", "generated.png", "result.png", "report.html"):
                    return self.file(REPORTS / m[1] / m[2])
                run = run_data(m[1])
                # Explain older reports in the UI without mutating the stored observation or raw API.
                if browser and not auth and "outcome" not in run:
                    if advice := supervision.outcome(run):
                        run["outcome"] = advice
                return self.send(run)
            if path.startswith("/v1/samples/"):
                return self.file(SAMPLES / valid(path[12:]))
        else:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 20_000_000:
                raise ValueError("请求体须在 20 MB 以内。")
            buf = self.rfile.read(size)
            if path == "/v1/learn/video":
                return self.send(runner.video_input(buf, self.headers.get("X-XY-Video-Consent")))
            if path == "/v1/samples":
                from io import BytesIO

                from PIL import Image

                try:
                    with Image.open(BytesIO(buf)) as im:
                        if (
                            im.format not in ("JPEG", "PNG")
                            or im.width * im.height > 45000000
                            or min(im.size) < 128
                        ):
                            raise ValueError()
                        ext = "png" if im.format == "PNG" else "jpg"
                        im.verify()
                except Exception:
                    raise ValueError("请上传 128 像素以上、4500 万像素以内的 PNG 或 JPEG。")
                name = "XY_" + hashlib.sha256(buf).hexdigest()[:16] + "." + ext
                f = SAMPLES / name
                if not f.exists():
                    f.write_bytes(buf)
                return self.send({"sample": name}, 201)
            body = json.loads(buf)
            if not isinstance(body, dict):
                raise ValueError("请提供 JSON 对象。")
            if path == "/v1/learning":
                bank = learning.Bank(REPORTS)
                if set(body) == {"enabled"}:
                    bank.set_enabled(body["enabled"])
                    if not body["enabled"]:
                        runner.routes.clear()
                elif set(body) == {"clear"} and body["clear"] is True:
                    bank.clear()
                    runner.routes.clear()
                else:
                    raise ValueError("请选择学习开关或清空本地统计。")
                return self.send(
                    {
                        **bank.snapshot(),
                        "score": bank.summary(),
                        "navigation_hints": len(runner.routes.entries),
                    }
                )
            action = re.fullmatch("/v1/runs/(" + ID + ")/(reference|recheck)", path)
            if action:
                uid = action[1]
                bank = learning.Bank(REPORTS)
                if action[2] == "reference":
                    if "label" not in body:
                        raise ValueError("请给出独立复核结果。")
                    return self.send(bank.label(uid, body["label"]))
                if any(k not in ("semantic", "visual") or type(v) is not bool for k, v in body.items()):
                    raise ValueError("复验只接受布尔类型的文本和视觉模型开关。")
                if not (REPORTS / uid / "run.json").is_file() or (REPORTS / uid).is_symlink():
                    raise ValueError("缺少运行记录。")
                with runner.lock:
                    vision = runner.image_api() if body.get("visual") else None
                    planner = runner.planner
                    shared_model = runner.shared_model and not runner.vision
                if body.get("visual") and not vision:
                    raise ValueError("请先配置支持图片输入的模型。")
                return self.send(
                    recheck.evaluate(
                        REPORTS / uid,
                        semantic=body.get("semantic", False),
                        planner=planner,
                        vision=vision,
                        shared_model=shared_model,
                    )
                )
            if path == "/v1/cases":
                if body.get("sample"):
                    valid(body["sample"])
                return self.send(cases.save(body), 201)
            cm = re.fullmatch(r"/v1/cases/([a-f0-9]{18})/run", path)
            if cm:
                return self.send({"id": runner.start(cases.as_run(cases.load(cm[1]), body))}, 202)
            resumed = re.fullmatch("/v1/batches/(" + ID + ")/resume", path)
            if resumed:
                return self.send({"id": runner.batches.resume_skipped(resumed[1], body)}, 202)
            if path == "/v1/batches/preview":
                return self.send(runner.batches.preview(body))
            if path == "/v1/batches":
                return self.send({"id": runner.batches.start(body)}, 202)
            batch = re.fullmatch("/v1/batches/(" + ID + ")/stop", path)
            if batch:
                runner.batches.cancel(batch[1])
                return self.send({"stopping": True})
            if path == "/v1/config/video":
                if set(body) != {"video"}:
                    raise ValueError("请明确提供独立的视频服务选项。")
                runner.config_video(body["video"])
                return self.send(runner.state())
            if path == "/v1/learn":
                if (
                    set(body) - {"recording", "save"}
                    or "recording" not in body
                    or type(body.get("save", False)) is not bool
                ):
                    raise ValueError("请提供录屏观察记录和可选保存开关。")
                return self.send(
                    recording.learn(body["recording"], save=body.get("save", False)),
                    201 if body.get("save") else 200,
                )
            if path == "/v1/config/local-vision":
                if set(body) != {"enabled"}:
                    raise ValueError("仅接受 enabled 开关。")
                runner.use_local_vision(body["enabled"])
                return self.send(runner.state())
            if path == "/v1/check-model":
                return self.send(runner.check_model(body))
            if path in ("/v1/config", "/v1/config/decision"):
                data = {"decision": body} if path.endswith("/decision") else body
                usage = runner.config(data)
                return self.send(
                    {**runner.state(), **({"probe_usage": usage} if usage and usage["calls"] else {})}
                )
            if path in ("/v1/plan", "/v1/plan/usage"):
                m = modelmeter.Meter()
                preview = m.call(
                    "plan",
                    runner.describe_plan,
                    body.get("task"),
                    body.get("inputs"),
                    body.get("demonstration"),
                )
                return self.send(
                    preview["plan"] if path == "/v1/plan" else {**preview, "model_usage": m.summary()}
                )
            if path == "/v1/runs":
                return self.send({"id": runner.start(body)}, 202)
            m = re.fullmatch("/v1/runs/(" + ID + ")/stop", path)
            if m:
                runner.cancel(m[1])
                return self.send({"stopping": True})
        self.send({"error": "没有这个接口。"}, 404)

    def do_GET(self):
        try:
            self.handle_api()
        except (ConnectionResetError, BrokenPipeError):
            pass
        except (ValueError, RuntimeError) as ex:
            self.send({"error": str(ex)[:300]}, 409 if isinstance(ex, RuntimeError) else 400)
        except Exception as ex:
            self.send({"error": "请求异常 " + type(ex).__name__}, 500)

    do_POST = do_GET


def recover_interrupted():
    for d in REPORTS.iterdir():
        if re.fullmatch(ID, d.name) and (d / "run.json").exists():
            j = run_data(d.name)
            if j["status"] == "running":
                from engine import report

                j.update(status="error", reason="进程上次中断，未重发。")
                report(j)
    runner.batches.recover()


def serve():
    os.umask(0o077)
    for folder in (REPORTS, SAMPLES):
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        http = ThreadingHTTPServer((HOST, PORT), Handler)
    except OSError:
        import urllib.request

        try:
            if (
                json.load(urllib.request.urlopen(URL + "/health", timeout=2)).get("service")
                == "xiaoyi-bench"
            ):
                if "--no-open" not in sys.argv:
                    webbrowser.open(URL)
                sys.exit(0)
        except Exception:
            pass
        raise SystemExit("端口已占用，请设置 XY_PORT。")
    recover_interrupted()
    print("一句测 · 真机测试台  " + URL + "   按 Control+C 退出。", flush=True)
    if "--no-open" not in sys.argv:
        webbrowser.open(URL)

    def terminate(*_):
        raise SystemExit

    if threading.current_thread() is threading.main_thread():
        signal.signal(signal.SIGTERM, terminate)
    try:
        http.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        runner.shutdown()
        http.server_close()


if __name__ == "__main__":
    serve()
