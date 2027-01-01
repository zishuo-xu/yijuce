"""Explicit, single-use Word test fixtures. Never open an arbitrary path from a case."""

from __future__ import annotations

import base64
import binascii
import hashlib
import io
import re
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path
from xml.etree import ElementTree as ET

MAX = 1_000_000
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_INVALID = "请提供一份无隐私的小型单页 Word 样文档，仅含普通文字和表格，不含链接、图像、宏或嵌入对象。"


@dataclass(frozen=True)
class Material:
    raw: bytes
    rows: list
    sha: str

    @property
    def name(self):
        return "YJC-" + self.sha[:12].upper() + ".docx"

    @property
    def remote(self):
        return "/storage/media/100/local/files/Docs/Download/" + self.name


def _plain(doc):
    body = doc.find(_W + "body")
    if body is None or any(
        n.tag.split("}")[-1]
        in {
            "altChunk",
            "control",
            "drawing",
            "object",
            "pict",
            "fldSimple",
            "fldChar",
            "instrText",
            "hyperlink",
            "del",
            "ins",
            "vanish",
            "webHidden",
            "sdt",
            "txbxContent",
            "sym",
            "br",
            "tab",
            "footnoteReference",
            "commentReference",
            "moveFrom",
            "moveTo",
            "endnoteReference",
            "subDoc",
            "headerReference",
            "footerReference",
        }
        for n in doc.iter()
    ):
        raise ValueError(_INVALID)

    def value(node):
        return "".join(v.text or "" for v in node.iter(_W + "t")).strip()

    rows = []
    for n in body:
        if n.tag == _W + "p":
            if text := value(n):
                rows.append(text)
        elif n.tag == _W + "tbl":
            for row in n.findall(_W + "tr"):
                cells = [value(c) for c in row.findall(_W + "tc")]
                if not 1 <= len(cells) <= 8 or not all(cells) or row.find(".//" + _W + "tbl") is not None:
                    raise ValueError(_INVALID)
                rows.append(cells)
        elif n.tag != _W + "sectPr":
            raise ValueError(_INVALID)
    if not rows or len(rows) > 24 or len(value(body)) > 1500:
        raise ValueError(_INVALID)
    return rows


def decode(encoded):
    if not isinstance(encoded, str) or not 1 <= len(encoded) <= 4 * (MAX // 3 + 1):
        raise ValueError(_INVALID)
    try:
        raw = base64.b64decode(encoded, validate=True)
        if len(raw) > MAX:
            raise ValueError
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            members = z.infolist()
            names = {v.filename for v in members}
            if (
                not {"[Content_Types].xml", "_rels/.rels", "word/document.xml"} <= names
                or len(names) != len(members)
                or len(names) > 75
                or sum(s.file_size for s in members) > 5_000_000
            ):
                raise ValueError
            for part in members:
                key = part.filename
                if (
                    ".." in key
                    or "\\" in key
                    or key.startswith("/")
                    or part.flag_bits & 1
                    or not re.fullmatch(
                        r"\[Content_Types\]\.xml|_rels/\.rels|(?:word|docProps|customXml)/[\w./-]+\.(?:xml|rels)|docProps/thumbnail\.jpeg",
                        key,
                    )
                    or re.search(
                        r"(?:^|/)(?:header|footer|footnotes|endnotes|comments|embeddings|media|activeX|vba|oleObject)",
                        key,
                        re.I,
                    )
                ):
                    raise ValueError
                data = z.read(part)
                if key.endswith(".jpeg"):
                    continue
                if b"\x00" in data or re.search(
                    rb"<!\s*(?:DOCTYPE|ENTITY)|macroEnabled|vbaProject", data, re.I
                ):
                    raise ValueError
                if key.endswith(".rels"):
                    if any(
                        r.get("TargetMode", "Internal") != "Internal"
                        or re.search(r"[:\\]|^//", r.get("Target", ""))
                        for r in ET.fromstring(data)
                    ):
                        raise ValueError
                if key == "[Content_Types].xml" and b"wordprocessingml.document.main+xml" not in data:
                    raise ValueError
            rows = _plain(ET.fromstring(z.read("word/document.xml")))
    except (
        binascii.Error,
        ET.ParseError,
        zipfile.BadZipFile,
        ValueError,
        OSError,
        RuntimeError,
        KeyError,
        EOFError,
    ):
        raise ValueError(_INVALID) from None
    return Material(raw, rows, hashlib.sha256(raw).hexdigest())


def encode(path):
    if (
        path.is_symlink()
        or not path.is_file()
        or path.suffix.lower() != ".docx"
        or path.stat().st_size > MAX
    ):
        raise ValueError(_INVALID)
    value = base64.b64encode(path.read_bytes()).decode("ascii")
    decode(value)
    return value


def verify_remote(shell, asset):
    parts = shell("sha256sum", asset.remote).strip().split()
    return parts == [asset.sha, asset.remote]


def stage(driver, asset):
    """Use a generated safe basename. Never overwrite a different download."""
    driver.check()
    if not driver.navigation_window():
        raise RuntimeError("准备材料前无法核实前台。")
    remote = asset.remote
    state = driver.shell(
        f"if [ -e {remote} ] || [ -L {remote} ]; then echo exists; else echo missing; fi"
    ).strip()
    if state == "missing":
        with tempfile.TemporaryDirectory(prefix="yijuce-") as directory:
            path = Path(directory) / asset.name
            path.write_bytes(asset.raw)
            driver.check()
            if not driver.navigation_window():
                raise RuntimeError("传输前应用已变化，未导入。")
            driver.call("file", "send", str(path), remote)
    elif state != "exists":
        raise RuntimeError("无法核对下载目录，未写入文件。")
    if not verify_remote(driver.shell, asset):
        raise RuntimeError("手机上样文档的内容或路径无法核实，未选择或覆盖文件。")
    return "reused" if state == "exists" else "imported"
