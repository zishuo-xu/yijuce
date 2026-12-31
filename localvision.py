"""Optional offline MLX bridge. The caller cannot supply executable paths or endpoints."""

import atexit
import json
import os
import secrets
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.request
from contextlib import contextmanager
from pathlib import Path

import cloud

BASE = Path(__file__).resolve().parent / ".local-vision"
LOCK = threading.Lock()
_process = None


def available():
    return (
        (BASE / "env/bin/python").is_file()
        and os.access(BASE / "env/bin/python", os.X_OK)
        and (BASE / "model/config.json").is_file()
        and any((BASE / "model").glob("*.safetensors"))
    )


def config():
    return {"local_mlx": True, "model": "本机视觉 · MLX"}


def stop():
    global _process
    child = _process
    if child is None:
        return
    try:
        if child.poll() is None:
            child.terminate()
            try:
                child.wait(timeout=6)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait(timeout=3)
    except (OSError, subprocess.TimeoutExpired):
        pass
    finally:
        if _process is child:
            _process = None


atexit.register(stop)


def _ready(child, base, key):
    client = urllib.request.build_opener(urllib.request.ProxyHandler({}), cloud.NoRedirect())
    until = time.monotonic() + 40
    while child.poll() is None and time.monotonic() < until:
        try:
            # Require the server to enforce authentication before transmitting any image.
            with client.open(base + "/models", timeout=1):
                raise RuntimeError("本机视觉服务未启用认证，未传送图片。")
        except urllib.error.HTTPError as ex:
            ex.close()
            if ex.code == 401:
                req = urllib.request.Request(
                    base.removesuffix("/v1") + "/health", headers={"Authorization": "Bearer " + key}
                )
                with client.open(req, timeout=4) as r:
                    health = json.loads(r.read(65536))
                    if health.get("preload_failures"):
                        raise RuntimeError("本机视觉模型文件加载失败。")
                    if (
                        r.status == 200
                        and child.poll() is None
                        and health.get("model_ready") is True
                        and not health.get("preload_in_progress")
                    ):
                        return
        except OSError:
            pass
        time.sleep(0.2)
    raise RuntimeError("无法启动本机视觉模型，请检查独立的 MLX 环境和模型文件。")


@contextmanager
def session(api):
    """Start only for explicit visual work. Release model RAM after both comparisons."""
    global _process
    if not api.get("local_mlx"):
        yield api
        return
    if not available():
        raise RuntimeError("缺少本机视觉模型文件，没有切换到其他接口。")
    with LOCK:
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        key = secrets.token_urlsafe(32)
        endpoint = f"http://127.0.0.1:{port}/v1"
        cache = BASE / "cache"
        env = {k: os.environ[k] for k in ("PATH", "HOME", "TMPDIR", "LANG", "LC_ALL") if k in os.environ}
        env.update(
            MLX_VLM_SERVER_API_KEY=key,
            HF_HOME=str(cache / "hf"),
            XDG_CACHE_HOME=str(cache),
            MPLCONFIGDIR=str(cache / "plot"),
            HF_HUB_OFFLINE="1",
            HF_HUB_DISABLE_TELEMETRY="1",
            TOKENIZERS_PARALLELISM="false",
            PYTHONNOUSERSITE="1",
        )
        cmd = [
            str(BASE / "env/bin/python"),
            "-m",
            "mlx_vlm.server",
            "--model",
            "./model",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--max-tokens",
            "768",
            "--max-pixels",
            "480000",
        ]
        try:
            try:
                _process = subprocess.Popen(
                    cmd,
                    cwd=BASE,
                    env=env,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                _ready(_process, endpoint, key)
            except OSError:
                raise RuntimeError("本机视觉服务启动失败，未向外部模型发送图片。") from None
            yield {**cloud.adapter(endpoint, "./model", key), "mlx_transport": True}
        finally:
            stop()
