"""Small, bounded local UI hints. No screenshots, prompts, selectors or coordinates in the cache."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import threading
import uuid
from pathlib import Path
from statistics import median

from reporting import score

FIELDS = ("text", "accessibilityText", "description", "hint")
ANCHORS = (
    "ChatTitleBar",
    "ChatTitleMenu",
    "HdsTitleBar",
    "id_text_input",
    "KeyBoard_plus_circle",
    "chat_page.content_view.plus",
    "chat_page.chat_view",
    "MoreMenu",
    "title_bar.broadcastType.icon",
)
LOCK = threading.RLock()
RID = re.compile(r"[0-9]{8}-[0-9]{6}-[a-f0-9]{8}")


def signature(page):
    present = {n.get("id") for n in page}
    # Only membership of known static controls. No app text, unknown widget IDs or dimensions.
    return hashlib.sha256(bytes(int(k in present) for k in ANCHORS)).hexdigest()[:12]


def _write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = path.with_name("." + uuid.uuid4().hex + ".tmp")
    with os.fdopen(os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, path)


class Bank:
    def __init__(self, root):
        self.root = Path(root)
        self.path = self.root / "learning.json"
        self.stamp = None
        self.data = None

    def _read(self):
        try:
            stamp = self.path.stat().st_mtime_ns
            if self.data is not None and self.stamp == stamp:
                return self.data
            if self.path.is_symlink() or self.path.stat().st_size > 50000:
                raise ValueError
            raw = json.loads(self.path.read_text())
            if raw.get("version") != 1:
                raise ValueError
            fields = {
                k: v for k, v in raw["widgets"].items() if re.fullmatch("[0-9a-f]{12}", k) and v in FIELDS
            }
            waits = {
                k: [x for x in a if type(x) in (int, float) and 0 < x <= 180][-30:]
                for k, a in raw["waits"].items()
                if k in ("text", "image", "state") and isinstance(a, list)
            }
            self.stamp = stamp
            self.data = dict(version=1, enabled=raw.get("enabled") is True, widgets=fields, waits=waits)
        except (OSError, ValueError, AttributeError, TypeError, KeyError):
            self.data = dict(version=1, enabled=True, widgets={}, waits={})
            self.stamp = None
        return self.data

    def _change(self, fn):
        with LOCK:
            d = self._read()
            if fn(d) is False:
                return
            _write(self.path, d)
            self.stamp = self.path.stat().st_mtime_ns

    def snapshot(self):
        with LOCK:
            d = self._read()
            return dict(
                enabled=d["enabled"],
                layouts=len(d["widgets"]),
                waits={k: dict(n=len(a), median=round(median(a), 3)) for k, a in d["waits"].items() if a},
            )

    def clear(self):
        self._change(lambda d: d.update(waits={}, widgets={}))

    def set_enabled(self, flag):
        if type(flag) is not bool:
            raise ValueError("本地学习开关须为布尔值。")
        self._change(lambda d: d.update(enabled=flag))

    def preferred(self, page):
        with LOCK:
            d = self._read()
            return d["widgets"].get(signature(page)) if d["enabled"] else None

    def observe(self, page, target):
        from device import controls

        preferred = self.preferred(page)
        order = sorted(FIELDS, key=lambda k: k != preferred)
        # Always scan every candidate. Cache hits must not conceal ambiguity.
        matches = controls(page, target, fields=order)
        if len(matches) == 1:
            best = next((k for k in order if matches[0].get(k) == target), None)
            if best and best != preferred:

                def store(d):
                    if not d["enabled"]:
                        return False
                    widgets = d["widgets"]
                    widgets[signature(page)] = best
                    if len(widgets) > 48:
                        widgets.pop(next(iter(widgets)))

                try:
                    self._change(store)
                except OSError:
                    pass
        return matches

    def record(self, kind, seconds):
        if (
            kind not in ("text", "image", "state")
            or type(seconds) not in (int, float)
            or not math.isfinite(seconds)
            or not 0 < seconds <= 180
        ):
            return

        def append(d):
            if not d["enabled"]:
                return False
            a = d["waits"].setdefault(kind, [])
            a.append(round(seconds, 3))
            del a[:-30]

        try:
            self._change(append)
        except OSError:
            pass

    def interval(self, kind, elapsed):
        default = 0.16 if kind == "state" else 0.18 if kind == "text" else 0.48 if elapsed < 45 else 1.0
        with LOCK:
            d = self._read()
            values = d["waits"].get(kind, [])
            if not d["enabled"] or len(values) < 3:
                return default
            center = median(values)
        # Poll sparingly early, more often near the typical reply. Never extend a deadline.
        if kind == "state":
            return 0.24 if elapsed < center * 0.55 else 0.10 if elapsed < center * 1.20 else default
        if elapsed < center * 0.60:
            return (
                min(1.2, max(0.48, center / 24)) if kind == "image" else min(0.32, max(0.18, center / 25))
            )
        if elapsed < center * 1.18:
            return 0.21 if kind == "image" else 0.10
        return default

    def _dir(self, rid):
        if not isinstance(rid, str) or not RID.fullmatch(rid):
            raise ValueError("任务编号无效。")
        d = self.root / rid
        if d.is_symlink() or not (d / "run.json").is_file() or (d / "run.json").is_symlink():
            raise ValueError("找不到运行记录。")
        return d

    def label(self, rid, value, source="operator"):
        if value not in ("pass", "fail", "uncertain", "excluded", None) or source not in (
            "operator",
            "independent_review",
        ):
            raise ValueError("复核结论无效。")
        with LOCK:
            d = self._dir(rid)
            if json.loads((d / "run.json").read_text()).get("status") == "running":
                raise ValueError("执行结束后才可复核。")
            item = dict(label=value, source=source)
            _write(d / "reference.json", item)
            return item

    def references(self):
        data = []
        for p in sorted(self.root.glob("*/reference.json"), reverse=True):
            try:
                d = self._dir(p.parent.name)
                if p.is_symlink():
                    continue
                ref = json.loads(p.read_text())
                if ref.get("label") not in ("pass", "fail", "uncertain", "excluded"):
                    continue
                j = json.loads((d / "run.json").read_text())
                data.append(
                    dict(id=d.name, original=j["status"], label=ref["label"], source=ref.get("source"))
                )
            except (OSError, KeyError, ValueError, AttributeError, TypeError):
                continue
        return data

    def summary(self):
        return score((r["original"], r["label"]) for r in self.references())
