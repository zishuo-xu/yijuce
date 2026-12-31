"""Optional verified, version-pinned installation. Does not connect to any phone."""

import argparse
import hashlib
import io
import os
import uuid
import zipfile
from pathlib import Path
from urllib.request import urlopen

WHEEL = "https://mirrors.huaweicloud.com/repository/pypi/packages/a2/b5/55bdfe4d669558331499848dbc68269506abb9b4a771e3524a65f9845127/xdevice_devicetest-6.1.0.210-py3-none-any.whl"
DIGEST = "1c80f0da8d497d4e034f9873e966e8b2d8ef23ecc376c64c839c1493a813980e"
BINARY = "uitest_agent_v1.2.2.so"
NATIVE_SHA = "e1b8e75fad983aa29640784ee4b457fe7ac1c916a15f72c8b899d5a7716da651"


def install(raw, folder):
    if hashlib.sha256(raw).hexdigest() != DIGEST:
        raise ValueError("安装包校验失败。")
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        so = z.read("devicetest/res/prototype/native/" + BINARY)
        notice = z.read("xdevice_devicetest-6.1.0.210.dist-info/LICENSE")
    if hashlib.sha256(so).hexdigest() != NATIVE_SHA:
        raise ValueError("测试组件校验失败。")
    for name, value in [("Hypium-LICENSE", notice), (BINARY, so)]:
        path = folder / name
        if path.exists() and path.read_bytes() != value:
            raise FileExistsError("已有不同文件，请先检查 " + name)
        if path.is_symlink():
            raise ValueError("拒绝覆盖符号链接。")
    for name, value in [("Hypium-LICENSE", notice), (BINARY, so)]:
        tmp = folder / ("." + uuid.uuid4().hex + ".tmp")
        tmp.write_bytes(value)
        os.replace(tmp, folder / name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="获取已核对摘要的华为测试组件，只解压指定组件和许可。")
    parser.add_argument("--wheel", type=Path, help="离线使用指定版本的 wheel 包")
    args = parser.parse_args()
    if args.wheel:
        buf = args.wheel.read_bytes()
    else:
        with urlopen(WHEEL, timeout=35) as r:
            buf = r.read(5_000_000)
    install(buf, Path(__file__).resolve().parent)
    print("已校验并安装可选测试组件，尚未连接真机。")
