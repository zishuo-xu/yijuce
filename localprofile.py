"""Opt-in local overrides. Only macOS Keychain stores the provider credential.

A saved secret is bound to the canonical destination and model. Installation
is local and explicit. There is no HTTP API for changing this trust boundary.
"""

from __future__ import annotations

import argparse
import base64
import getpass
import hashlib
import ipaddress
import json
import os
import re
import subprocess
import tempfile
import urllib.parse
from pathlib import Path

PATH = Path(__file__).resolve().parent / ".local-profile.json"
SERVICE = "ai.yijuce.model"
_PRIVATE = tuple(ipaddress.ip_network(net) for net in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))
_INVALID = "请检查本机配置。局域网 HTTP 需显式授权并指定内网 IPv4 和端口。"


def remote(s):
    if not isinstance(s, str) or not re.fullmatch(r"[0-9.]{7,15}:[1-9][0-9]{0,4}", s):
        raise ValueError(_INVALID)
    host, port = s.split(":")
    try:
        addr = ipaddress.IPv4Address(host)
    except ValueError:
        raise ValueError(_INVALID) from None
    if int(port) > 65535 or not any(addr in net for net in _PRIVATE):
        raise ValueError(_INVALID)
    return s


def validate(data):
    if not isinstance(data, dict) or set(data) - {"url", "model", "lan_http", "target", "compact"}:
        raise ValueError(_INVALID)
    url, model = data.get("url"), data.get("model")
    if not isinstance(url, str) or not isinstance(model, str) or not model.strip() or len(model) > 200:
        raise ValueError(_INVALID)
    if any(type(data.get(k, False)) is not bool for k in ("lan_http", "compact")):
        raise ValueError(_INVALID)
    if (
        not re.fullmatch(r"https?://[a-zA-Z0-9.:-]+(?:/[a-zA-Z0-9._~-]+)*/?", url)
        or ".." in url
        or "/./" in url
    ):
        raise ValueError(_INVALID)
    u = urllib.parse.urlsplit(url)
    if not u.hostname or u.port == 0:
        raise ValueError(_INVALID)
    if u.scheme == "http":
        if not data.get("lan_http"):
            raise ValueError(_INVALID)
        remote(u.netloc)
    url = url.rstrip("/")
    if not u.path.strip("/"):
        url += "/v1"
    if not url.endswith("/chat/completions"):
        url += "/chat/completions"
    out = dict(
        url=url, model=model.strip(), lan_http=u.scheme == "http", compact=data.get("compact", False)
    )
    if "target" in data:
        out["target"] = remote(data["target"])
    return out


def load():
    if PATH.is_symlink():
        raise ValueError("本机配置不允许使用符号链接。")
    if not PATH.exists():
        return None
    st = PATH.stat()
    if not PATH.is_file() or st.st_size > 4096 or st.st_mode & 0o077 or st.st_uid != os.getuid():
        raise ValueError("本机配置必须是当前用户独有的小型文件，权限为 600。")
    return validate(json.loads(PATH.read_text()))


def account(cfg):
    identity = json.dumps([cfg["url"], cfg["model"]], separators=(",", ":"))
    return "endpoint-" + hashlib.sha256(identity.encode()).hexdigest()


def read_key(name):
    try:
        r = subprocess.run(
            ["/usr/bin/security", "find-generic-password", "-s", SERVICE, "-a", name, "-w"],
            capture_output=True,
            timeout=15,
            check=True,
        )
        key = base64.b64decode(r.stdout.strip(), validate=True).decode()
        if not re.fullmatch(r"[!-~]{1,4096}", key):
            raise ValueError
        return key
    except (ValueError, OSError, subprocess.SubprocessError):
        raise RuntimeError("钥匙串中未找到此地址和模型对应的密钥，未启用其他服务。") from None


def save_key(name, key):
    if not re.fullmatch(r"[!-~]{1,4096}", key) or not re.fullmatch("endpoint-[0-9a-f]{64}", name):
        raise ValueError("请检查模型密钥。")
    token = base64.b64encode(key.encode()).decode()
    cmd = f"add-generic-password -U -a {name} -s {SERVICE} -l Yijuce-Model -w {token}\n"
    # Keep secrets off argv, logs and the inherited environment.
    subprocess.run(
        ["/usr/bin/security", "-i"], input=cmd, text=True, capture_output=True, timeout=30, check=True
    )
    if read_key(name) != key:
        raise RuntimeError("钥匙串没有确认写入。")


def install(data, key):
    cfg = validate(data)
    save_key(account(cfg), key)
    with tempfile.NamedTemporaryFile("w", dir=PATH.parent, delete=False) as t:
        json.dump(cfg, t, ensure_ascii=False)
    os.replace(t.name, PATH)


def model():
    cfg = load()
    if not cfg:
        return None
    return {k: v for k, v in cfg.items() if k != "target"} | {"key": read_key(account(cfg))}


def cli(argv):
    p = argparse.ArgumentParser(description="在本机保存一个模型，可选绑定远程 HDC 设备。重启工作台后生效。")
    p.add_argument("--url", required=True)
    p.add_argument("--model", required=True)
    p.add_argument("--target", help="已通过 HDC 连接的内网 IPv4:端口")
    p.add_argument(
        "--lan-http", action="store_true", help="明确允许无加密的局域网 HTTP，仅用于指定主机和端口"
    )
    p.add_argument("--compact", action="store_true", help="启用本地绑定、合并规划和提前验收")
    args = validate({k: v for k, v in vars(p.parse_args(argv)).items() if v is not None})
    install(args, getpass.getpass("API 密钥（不回显） "))
    print("已写入本机配置与钥匙串。请重启工作台并运行 python bench.py check-model 验证。")
    return 0
