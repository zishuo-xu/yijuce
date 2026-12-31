"""Build the optional, local-only macOS Vision helper from the included Swift source."""

import hashlib
import io
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / "tools" / "ReadLabels.swift"
FOLDER = ROOT / ".local-ocr"


def build():
    if sys.platform != "darwin":
        raise SystemExit("本机识屏依赖 macOS 的 Vision 框架。其他系统仍能使用纯控件模式。")
    if SOURCE.is_symlink() or FOLDER.is_symlink():
        raise SystemExit("请使用项目自带的识屏源码和本地目录。")
    FOLDER.mkdir(mode=0o700, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=FOLDER) as tmp:
        target = Path(tmp) / "read-labels"
        subprocess.run(["/usr/bin/xcrun", "swiftc", "-O", str(SOURCE), "-o", str(target)], check=True)
        target.chmod(0o700)
        # Warm the OS language model outside every test and verify a real recognition.
        tile = Image.new("RGB", (316, 98), "white")
        font = ImageFont.truetype("/System/Library/Fonts/STHeiti Medium.ttc", 38)
        ImageDraw.Draw(tile).text((30, 49), "本机识别", font=font, fill="black", anchor="lm")
        data = io.BytesIO()
        tile.save(data, format="PNG")
        begin = time.monotonic()
        proc = subprocess.run(
            [str(target)], input=data.getvalue(), stdout=subprocess.PIPE, timeout=90, check=True
        )
        if "本机识别" not in proc.stdout.decode("utf-8").replace(" ", ""):
            raise SystemExit("系统识屏自检未通过。保留原有组件。")
        latin = Image.new("RGB", (300, 92), "white")
        ImageDraw.Draw(latin).text((28, 46), "56132", font=font, fill="black", anchor="lm")
        buf = io.BytesIO()
        latin.save(buf, format="PNG")
        digits = subprocess.run(
            [str(target), "--latin"], input=buf.getvalue(), stdout=subprocess.PIPE, timeout=90, check=True
        )
        if "56132" not in digits.stdout.decode("utf-8").replace(" ", ""):
            raise SystemExit("系统数字识屏自检未通过。保留原有组件。")
        print(f"本机中文和数字识别自检通过，首次识别共耗时 {time.monotonic() - begin:.2f} 秒。")
        manifest = Path(tmp) / "build.txt"
        manifest.write_text(" ".join(hashlib.sha256(f.read_bytes()).hexdigest() for f in (SOURCE, target)))
        os.replace(target, FOLDER / target.name)
        os.replace(manifest, FOLDER / manifest.name)
    print("本机识屏已就绪。识别仅在此 Mac 上进行。")


if __name__ == "__main__":
    build()
