"""Local visual grounding on macOS. Only isolated, pre-approved rectangles reach Vision.

The driver obtains the source frame. Neither the frame nor unselected OCR strings
are retained or passed to the planner. Recognition is never a source of coordinates.
"""

from __future__ import annotations

import hashlib
import io
import json
import math
import os
import re
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageChops, ImageOps

import singleframe
import surface
from device import APP, by, inside, turn_tail

ROOT = Path(__file__).resolve().parent
FOLDER = ROOT / ".local-ocr"
PROGRAM = FOLDER / "read-labels"
SOURCE = ROOT / "tools" / "ReadLabels.swift"
MANIFEST = FOLDER / "build.txt"
# Vision commonly scores exact zh-Hans readings at .50. Passing still requires
# a matching independent tree value or a second fresh, identical reading.
MIN_CONFIDENCE = 0.50
MAX_REGIONS = 8
MAX_CALLS = 6
# User intent, not a list of UI targets or an action plan.
EXPLICIT = re.compile(
    r"(?:用|通过|以|对照|借助|进行|根据|由|要求|(?:请)?在(?=本机|本地))(?:本机|本地|手机|实际|真实|当前|页面|屏幕|结果|的|再){0,5}"
    r"(?:屏幕识别|识屏|屏幕文字识别|截图|截屏|OCR|屏幕实显)|(?:截图|截屏|OCR|视觉|识屏)(?:再|来|独立|交叉)?(?:验收|核对|确认|复验|复核|验证)"
    r"|(?:核对|检查|验证|比对)(?:本机|手机|实际)?屏幕(?:文字|内容|实显)?(?:和|与|及)控件"
    r"(?:(?:读到|识别|显示|给出)的?)?(?:本轮|当前)?(?:文字|内容|答复|回复)?(?:是否)?(?:一致|相同|相符)",
    re.I,
)


def requested(task):
    # Text inside quoted examples is data, not authorization to read another surface.
    msg = re.sub(
        r'「[^」]*」|【[^】]*】|“[^”]*”|『[^』]*』|‘[^’]*’|"[^"]*"|\x27[^\x27]*\x27',
        "，",
        task,
    )
    msg = re.sub(r"\s+", "", msg)
    return bool(
        EXPLICIT.search(msg)
        and not re.search(
            r"(?:禁止|避免|无须|无需|不|别|勿)[^。！？!?，,；;]{0,15}(?:截图|截屏|屏幕|OCR|识屏)", msg, re.I
        )
    )


def available():
    if sys.platform != "darwin" or os.getenv("XY_DISABLE_OCR") == "1":
        return False
    try:
        return (
            not FOLDER.is_symlink()
            and all(p.is_file() and not p.is_symlink() for p in (SOURCE, PROGRAM, MANIFEST))
            and os.access(PROGRAM, os.X_OK)
            and MANIFEST.read_text().split()
            == [hashlib.sha256(p.read_bytes()).hexdigest() for p in (SOURCE, PROGRAM)]
        )
    except (OSError, ValueError):
        return False


def _scan_once(im, *, latin=False):
    if not available():
        raise RuntimeError("本机识屏组件不可用。")
    # A narrow text strip needs quiet margins. Keep all coordinates in the source crop.
    pad = 18
    frame = ImageOps.expand(im.convert("RGB"), pad, fill=im.convert("RGB").getpixel((0, 0)))
    buf = io.BytesIO()
    frame.save(buf, format="PNG", compress_level=1)
    try:
        proc = subprocess.run(
            [str(PROGRAM)] + (["--latin"] if latin else []),
            input=buf.getvalue(),
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=4,
            check=True,
        )
        results = json.loads(proc.stdout)
    except (OSError, ValueError, subprocess.SubprocessError) as ex:
        raise RuntimeError("无法完成本机文字识别。") from ex
    if not isinstance(results, list):
        raise RuntimeError("识屏返回格式异常。")
    for item in results:
        if isinstance(item, dict) and valid_box(item.get("bounds"), frame.size):
            x, y, u, v = item["bounds"]
            item["bounds"] = [
                max(0, x - pad),
                max(0, y - pad),
                min(im.width, u - pad),
                min(im.height, v - pad),
            ]
        else:
            raise RuntimeError("识别区域无效。")
    return results


def pixels(im, *, latin=False):
    """One bounded re-read of the same small tile for a low confidence result.

    An enlarged image may only corroborate the *same* characters in the same
    location. It cannot contribute a new name, geometry or missing line.
    """
    result = _scan_once(im, latin=latin)
    if (
        not result
        or len(result) > 16
        or (im.width * 2 + 36) * (im.height * 2 + 36) > 4_500_000
        or all(valid_item(i, im.size) for i in result)
    ):
        return result
    if not all(
        isinstance(i, dict)
        and isinstance(i.get("text"), str)
        and valid_box(i.get("bounds"), im.size)
        and type(i.get("confidence")) in (int, float)
        and 0.2 <= i["confidence"] <= 1
        for i in result
    ):
        return result
    larger = im.resize((im.width * 2, im.height * 2), Image.Resampling.LANCZOS)
    try:
        again = _scan_once(larger, latin=latin)
    except RuntimeError:
        return result
    if len(again) != len(result):
        return result
    merged = []
    for first in result:
        if valid_item(first, im.size):
            merged.append(first)
            continue
        x, y, u, v = first["bounds"]
        matches = []
        for item in again:
            if not valid_item(item, larger.size) or canonical(item["text"]) != canonical(first["text"]):
                continue
            a, b, c, d = (q / 2 for q in item["bounds"])
            overlap = max(0, min(c, u) - max(x, a)) * max(0, min(v, d) - max(y, b))
            union = (u - x) * (v - y) + (c - a) * (d - b) - overlap
            if union > 0 and overlap / union >= 0.65:
                matches.append(item)
        if len(matches) == 1:
            merged.append({**first, "confidence": matches[0]["confidence"]})
        else:
            merged.append(first)
    return merged


def valid_box(box, size):
    return bool(
        isinstance(box, list)
        and len(box) == 4
        and all(type(t) is int for t in box)
        and inside(box, [0, 0, *size])
    )


def valid_item(item, size):
    return (
        isinstance(item, dict)
        and isinstance(item.get("text"), str)
        and 0 < len(item["text"].strip()) <= 500
        and type(item.get("confidence")) in (float, int)
        and math.isfinite(item["confidence"])
        and (MIN_CONFIDENCE if re.search(r"[\u3400-\u9fff]", item["text"]) else 0.70)
        <= item["confidence"]
        <= 1
        and valid_box(item.get("bounds"), size)
    )


def canonical(s):
    return re.sub(r"[\s\u200b\ufeff\u2060]+", "", surface.norm(s))


@dataclass(frozen=True)
class Region:
    index: int
    rect: tuple
    label: str
    action: bool
    signature: str


def _excluded(n):
    return surface.content(n) or any(
        t
        in (
            "Web",
            "WebView",
            "TextInput",
            "TextArea",
            "RichEditor",
            "Search",
            "Video",
            "Canvas",
            "XComponent",
        )
        for t, _ in n.get("_ancestors", ())
    )


def regions(page, targets, inside_page, *, confirm=False):
    """Tiles must have a real owner, a bounded role, and no conflicting hit target."""
    app = surface.owned(page)
    if not app or surface.blocked(page):
        return []
    overlay = by(app, "SideBarView") or by(app, "chat_page.content_view.plus")
    is_chat = not overlay and bool(by(app, "id_text_input"))
    ids = {id(n) for n in app}
    visible = [n for n in app if not _excluded(n) and (not overlay or inside(n["b"], overlay["b"]))]
    seen = set()
    result = []
    wanted = {surface.norm(t) for t in targets}
    for i, n in enumerate(page):
        if id(n) not in ids or _excluded(n) or (overlay and not inside(n["b"], overlay["b"])):
            continue
        role = n.get("type")
        if role not in ("Text", "NavigationItem", "MenuItem", "Button", "TabBarItem", "ListItem"):
            continue
        rect = n["b"]
        x, y, u, v = rect
        if not (30 <= u - x <= 2400 and 18 <= v - y <= 280) or not surface._enabled(n):
            continue
        names = {t for t, _ in surface._values(n)}
        match = names & wanted
        action = role in surface.INTERACTIVE and surface.yes(n.get("clickable"))
        key = str(n.get("id", ""))
        if names:
            if not confirm or len(match) != 1:
                continue
            observed = next(iter(match))
        else:
            if is_chat and (not action or role not in ("NavigationItem", "MenuItem")):
                continue
            if role != "Text" and (
                not action
                or not key
                or surface._DENY.search(re.sub(r"\d+", "", key))
                or (
                    role not in ("NavigationItem", "MenuItem", "TabBarItem")
                    and not surface._NAV_ID.search(key)
                )
            ):
                continue
            observed = ""
        children = [c for c in visible if c is not n and inside(c["b"], rect)]
        if any(
            c.get("type") in surface.MUTATING | surface.EDITORS
            or (c.get("type") in surface.INTERACTIVE and surface.yes(c.get("clickable")))
            or (not observed and surface._values(c))
            for c in children
        ):
            continue
        if tuple(rect) in seen:
            continue
        seen.add(tuple(rect))
        sig = surface.key_for(
            [rect, role, key, n.get("clickable"), n.get("enabled"), observed, n.get("_ancestors", ())]
        )
        result.append(Region(i, tuple(rect), observed, action, sig))
    result.sort(key=lambda r: (not bool(r.label), not r.action))
    return result[:MAX_REGIONS]


def bundle_tiles(image, slots):
    if len(slots) == 1:
        return image.crop(slots[0].rect), [
            [0, 0, slots[0].rect[2] - slots[0].rect[0], slots[0].rect[3] - slots[0].rect[1]]
        ]
    gap = 22
    boxes = []
    y = 0
    for slot in slots:
        x0, y0, x1, y1 = slot.rect
        boxes.append([0, y, x1 - x0, y + y1 - y0])
        y = boxes[-1][3] + gap
    size = (max(b[2] for b in boxes), y - gap)
    if size[0] * size[1] > 4_000_000:
        raise RuntimeError("本机识别区域超过限制。")
    atlas = Image.new("RGB", size, "white")
    for s, b in zip(slots, boxes):
        atlas.paste(image.crop(s.rect), (b[0], b[1]))
    return atlas, boxes


def checked_capture(driver, analyze, after):
    if callable(getattr(type(driver), "checked_capture", None)):
        return driver.checked_capture(analyze, after)
    result = analyze(driver.thumb_screen())
    driver.check()
    return result, after()


def tile_contains(bounds, box, *, labelled):
    if inside(bounds, box):
        return True
    # Narrower strips start at x=0 in a vertical atlas. Its right edge is
    # synthetic blank padding, never another control. Correct subpixel
    # rounding here only for a known caption. Never expand a screen crop,
    # a clickable candidate or a vertical boundary into another strip.
    x, y, r, b = box
    return labelled and x == 0 and inside(bounds, [x, y, r + 2, b]) and bounds[0] < r


class Reader:
    def __init__(self, scan=None):
        self.scan = scan or pixels

    def enrich(self, page, targets, inside_page, image, *, confirm=False):
        result = list(page)
        stats = dict(confirmed=0, matched=0, options=0, conflicts=0, unavailable=False, tiles=0)
        slots = regions(page, targets, inside_page, confirm=confirm)
        wanted = {canonical(k): surface.norm(k) for k in targets}
        if not slots:
            return result, stats
        if not isinstance(image, Image.Image) or any(
            not valid_box(list(s.rect), image.size) for s in slots
        ):
            stats["unavailable"] = True
            return result, stats
        stats["tiles"] = len(slots)
        try:
            tiles, boxes = bundle_tiles(image, slots)
            words = self.scan(tiles)
        except (OSError, ValueError, RuntimeError):
            stats["unavailable"] = True
            return result, stats
        if not isinstance(words, list):
            stats["unavailable"] = True
            return result, stats
        for slot, box in zip(slots, boxes):
            candidates = [
                w
                for w in words
                if isinstance(w, dict)
                and valid_box(w.get("bounds"), tiles.size)
                and tile_contains(w["bounds"], box, labelled=bool(slot.label) and not slot.action)
            ]
            if len(candidates) != 1 or not valid_item(candidates[0], tiles.size):
                continue
            item = candidates[0]
            word = surface.norm(item["text"])
            if not word or len(word) > 32:
                continue
            if slot.label:
                if canonical(slot.label) != canonical(word):
                    stats["conflicts"] += 1
                    continue
                word = slot.label
                stats["confirmed"] += 1
            elif canonical(word) in wanted:
                word = wanted[canonical(word)]
                stats["matched"] += 1
            elif (
                slot.action
                and surface.allowed_name(word)
                and (surface._NAV_NAME.search(word) or word == inside_page)
            ):
                stats["options"] += 1
            else:
                continue
            result[slot.index] = {
                **page[slot.index],
                "_pixels": surface.PixelLabel(
                    name=word, confidence=round(item["confidence"], 4), confirmed=bool(slot.label)
                ),
            }
        return result, stats


def reply_rect(page, prompt, old, *, receipt=None):
    """The single new streamed reply body; never the whole scroll area."""
    tail = receipt.confirmed_tail(page, prompt, old) if receipt else turn_tail(page, prompt, old)
    if not tail or not any(n.get("id") == "chat_item.build.feedback_card" for n in tail):
        return None
    roots = []
    for n in tail:
        if n.get("id") in (
            "chat_item.build.ChipsTextCard",
            "chat_item.build.feedback_card",
            "chat_page.bottom_bar_overlay",
        ):
            break
        if n.get("id") == "stream_text_card.build.text" and n.get("owner") == APP:
            roots.append(n)
    if len(roots) != 1:
        return None
    bounds = roots[0]["b"]
    box = by(page, "chat_page.chat_view")
    if not box or box.get("owner") != APP or not inside(bounds, box["b"]):
        return None
    x, y, u, v = bounds
    if (
        y <= box["b"][1] + 1
        or v >= box["b"][3] - 1
        or u - x < 12
        or v - y < 16
        or (u - x) * (v - y) > 1_800_000
    ):
        return None
    return bounds


def _reply_identity(page, prompt, old, receipt):
    """Bind a transient crop to its question, reply card and window, not to the text alone."""
    if surface.blocked(page):
        return None
    if receipt:
        link = receipt.link
        return ("detached", link) if link and receipt.confirmed_tail(page, prompt, old) else None
    questions = [
        n
        for n in page
        if n.get("id", "").startswith("human_text_card.build.text")
        and n.get("id") not in old
        and n.get("text") == prompt
        and n.get("owner") == APP
    ]
    if len(questions) != 1:
        return None
    roots = [
        n
        for n in turn_tail(page, prompt, old)
        if n.get("id") == "stream_text_card.build.text" and n.get("owner") == APP
    ]
    if len(roots) != 1:
        return None
    q = questions[0]
    body = roots[0]
    host = body.get("hostWindowId")
    if host != q.get("hostWindowId") or host != by(page, "chat_page.chat_view").get("hostWindowId"):
        return None
    parents = tuple(k for _, k in body.get("_ancestors", ()) if k.startswith("chat_view.build.chat_item_"))
    return ("attached", q["id"], host, parents)


def _ink_box(im):
    """Reduce excessive margins within a single, high-contrast reply line only."""
    if not 24 <= im.height <= 220 or not 4 * im.height <= im.width <= 4096:
        return None
    gray = im.convert("L")
    base = gray.getpixel((0, 0))
    contrast = ImageChops.difference(gray, Image.new("L", im.size, base))
    if contrast.getextrema()[1] < 90:
        return None
    box = contrast.point([0] * 25 + [255] * 231).getbbox()
    if not box:
        return None
    left, top, right, bottom = box
    w, h = right - left, bottom - top
    if not (12 <= h <= 170 and 3 <= w <= min(im.width // 2, h * 10)):
        return None
    if min(top, im.height - bottom, left, im.width - right) < 1:
        return None
    margin = max(8, h // 3)
    return (
        max(0, left - margin),
        max(0, top - margin),
        min(im.width, right + margin),
        min(im.height, bottom + margin),
    )


def reply_pixels(im, *, latin=False):
    """Corroborate sparse text in the same private crop. No expected string is supplied."""
    data = pixels(im, latin=latin)
    if data:
        if len(data) != 1 or valid_item(data[0], im.size):
            return data
        item = data[0]
        if not (
            isinstance(item, dict)
            and valid_box(item.get("bounds"), im.size)
            and isinstance(item.get("text"), str)
            and item["text"].strip()
            and type(item.get("confidence")) in (float, int)
            and 0.2 <= item["confidence"] < 0.70
        ):
            return data
    if (box := _ink_box(im)) is None:
        return data
    tile = im.crop(box)
    try:
        observed = _scan_once(tile, latin=latin)
    except RuntimeError:
        return data
    if len(observed) != 1 or not valid_item(observed[0], tile.size):
        return data
    item = observed[0]
    x, y, r, b = item["bounds"]
    translated = [x + box[0], y + box[1], r + box[0], b + box[1]]
    if data:
        if canonical(data[0]["text"]) != canonical(item["text"]):
            return data
        a, c, d, e = data[0]["bounds"]
        x1, y1, x2, y2 = translated
        overlap = max(0, min(d, x2) - max(a, x1)) * max(0, min(e, y2) - max(c, y1))
        union = (d - a) * (e - c) + (x2 - x1) * (y2 - y1) - overlap
        if union <= 0 or overlap / union < 0.65:
            return data
    return [dict(item, bounds=translated)]


def proof_of_reply(driver, page, prompt, old, answer, scan=None, *, receipt=None):
    """At most two bounded, read-only exposures before a single verdict.

    A moving or unreadable crop can be observed again on the very same card.
    A stable disagreement, new question, missing identity or host change cannot.
    """
    import device

    proof = dict(
        version=1,
        source="本机视觉",
        status="review",
        reason="未获得本轮回复与屏幕一致的独立证据。",
        captures=0,
        observations=[],
    )
    start = time.monotonic()

    def note(code, reason):
        proof["observations"].append(code)
        proof["reason"] = reason
        return proof

    try:

        def observed_text(current):
            return (
                device.reply_body(receipt.confirmed_tail(current, prompt, old), old)
                if receipt
                else device.reply_text(current, prompt, old)
            )

        rect = reply_rect(page, prompt, old, receipt=receipt)
        if not rect or not driver.link or not canonical(answer) or observed_text(page) != answer:
            return note("missing", "本轮回复未完整显示，无法绑定识屏区域。")
        identity = _reply_identity(page, prompt, old, receipt)
        if not identity:
            return note("identity", "无法确定唯一的本轮回复和所属窗口。")
        for index in range(2):
            driver.check()
            if not driver.navigation_window():
                return note("window", "取证时小艺不再是活动窗口。")
            proof["captures"] += 1

            def analyze(frame):
                if not valid_box(rect, frame.size):
                    return None, None
                cropped = frame.crop(rect)
                # Only the character set selects the script. No expected word is sent to Vision.
                data = scan(cropped) if scan else reply_pixels(cropped, latin=answer.isascii())
                return data, cropped.size

            (data, size), after = checked_capture(driver, analyze, driver.page)
            driver.check()
            if not driver.navigation_window():
                return note("window", "识屏后未确认小艺仍是活动窗口。")
            next_rect = reply_rect(after, prompt, old, receipt=receipt)
            if (
                not next_rect
                or _reply_identity(after, prompt, old, receipt) != identity
                or observed_text(after) != answer
            ):
                return note("identity", "本轮回复、卡片或窗口已变化，未采信识屏结果。")
            if next_rect != rect:
                note("moved", "回复位置仍在变化，未使用移动中的截图。")
                rect = next_rect
            elif data is None or not isinstance(data, list) or len(data) > 32 or not size:
                return note("invalid", "识屏区域或本机识别结果无效。")
            else:
                if not all(
                    isinstance(i, dict)
                    and isinstance(i.get("text"), str)
                    and valid_box(i.get("bounds"), size)
                    for i in data
                ):
                    return note("invalid", "识别范围超出本轮回复区域。")
                observed = canonical(
                    "".join(x["text"] for x in sorted(data, key=lambda i: (i["bounds"][1], i["bounds"][0])))
                )
                if observed and observed != canonical(answer):
                    return note("conflict", "本机识屏和本轮控件文字不一致，保留待复核。")
                if observed and all(valid_item(i, size) for i in data):
                    proof.update(
                        status="pass",
                        digest=hashlib.sha256(answer.encode()).hexdigest(),
                        lines=len(data),
                        confidence=round(min(i["confidence"] for i in data), 4),
                    )
                    return note("agree", "已用本机视觉核对本轮回复，屏幕与控件文字一致。")
                note("unreadable", "本机识屏未取得足够清晰的文字，未采信低置信度结果。")
            if (
                index
                or time.monotonic() - start >= 1.6
                or (not receipt and not (identity[2] is not None and len(identity[3]) == 1))
            ):
                return proof
        return proof
    except (InterruptedError, singleframe.StopError):
        raise
    except (ValueError, RuntimeError, OSError, EOFError):
        return note("unavailable", "无法完成本机识屏或后置核验。")
    finally:
        proof["ms"] = round((time.monotonic() - start) * 1000)


def verify_reply(record, answer):
    if (
        isinstance(record, dict)
        and record.get("version") == 1
        and record.get("source") == "本机视觉"
        and record.get("status") == "pass"
        and isinstance(answer, str)
        and answer.strip()
        and record.get("digest") == hashlib.sha256(answer.encode()).hexdigest()
        and type(record.get("lines")) is int
        and 1 <= record["lines"] <= 32
        and type(record.get("confidence")) in (int, float)
        and MIN_CONFIDENCE <= record["confidence"] <= 1
    ):
        return dict(status="pass", reason="本轮回复的屏幕识别与控件文字一致。")
    return dict(status="review", reason="缺少与本轮回复匹配的本机识屏证据。")
