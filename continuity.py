"""Associate a streaming answer with its own question before it scrolls out.

This state is ephemeral, per send, and cannot be restored from a report.
It never infers identity from the last answer, a coordinate or a text match alone.
"""

import re
import time
from typing import NamedTuple

from device import APP, by, inside, reply_body, turn_tail

USER = "human_text_card.build.text"
ITEM = "chat_view.build.chat_item_"
STREAM = "stream_text_card.build.text"
CARD = "chat_item.build.stream_text_card"
DONE = "chat_item.build.feedback_card"
VIEW = "chat_page.chat_view"
UNIQUE = re.compile(re.escape(ITEM) + r"[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}")
LAYERS = {"SideBarView", "chat_page.content_view.plus", "ScreenLockRootComponent", "summary_cell_image"}


def _single(page, key):
    found = [n for n in page if n.get("id") == key]
    return found[0] if len(found) == 1 and found[0].get("owner") == APP else None


def _text(s):
    return re.sub(r"[\s\u200b\ufeff\u2060]+", "", s or "")


def _valid(page, body, view):
    # This path cannot establish that an answer hidden above/below the scroll
    # viewport is complete, even if its last paragraph looks plausible.
    region = body.get("b", [])
    box = view.get("b", [])
    if len(region) != 4 or len(box) != 4 or not inside(region, box):
        return False
    if region[1] <= box[1] + 1 or region[3] >= box[3] - 1:
        return False
    lower = by(page, "chat_page.bottom_bar_overlay")
    if lower and lower.get("b") and region[3] > lower["b"][1]:
        return False
    return True


def _bounds(box):
    return bool(
        isinstance(box, (tuple, list))
        and len(box) == 4
        and all(type(i) is int for i in box)
        and 0 <= box[0] < box[2] <= 20000
        and 0 <= box[1] < box[3] <= 20000
    )


class Frame(NamedTuple):
    text: str
    body: tuple
    view: tuple
    floor: int
    head: bool
    done: bool


class Receipt:
    def __init__(self, prompt, old):
        self.prompt = prompt
        self.old = old
        self.link = None
        self.question = None
        self.seen = False
        self.detached = False
        self.disabled = False
        self.prefix = ""
        self.looked_back = False
        self.back_steps = 0
        self.overhang = None
        self.direction = None
        self.scroll_seconds = 0.0
        self.observations = 0
        self.unbound = None

    def invalidate(self):
        self.link = None
        self.disabled = True
        self.overhang = None
        self.detached = False
        self.unbound = None
        self.prefix = ""

    def proof(self):
        return dict(
            version=1,
            prompt_seen=self.seen,
            linked=bool(self.link),
            detached=self.detached,
            lookback=self.looked_back,
            back_steps=self.back_steps,
            direction=self.direction,
            scroll_seconds=self.scroll_seconds,
            observations=self.observations,
        )

    def _bind(self, page, tail, question):
        if self.disabled or question.get("owner") != APP or any(n.get("id") in LAYERS for n in page):
            return
        view = _single(page, VIEW)
        body = _single(tail, STREAM)
        card = _single(tail, CARD)
        if not (view and body and card):
            return
        parents = [key for _, key in body.get("_ancestors", ()) if UNIQUE.fullmatch(key)]
        if len(parents) != 1 or parents[0] in self.old:
            return
        key = parents[0]
        parent = _single(tail, key)
        host = question.get("hostWindowId")
        if (
            not parent
            or host in (None, "")
            or any(n.get("hostWindowId") != host for n in (view, parent, card, body))
            or not tail.index(parent) < tail.index(card) < tail.index(body)
        ):
            return
        if self.link and self.link != (key, host):
            self.invalidate()
            return
        self.link = key, host
        fragment = _text(reply_body(tail, self.old, completed=False))
        if fragment and not self.prefix and _valid(page, body, view):
            self.prefix = fragment[:48]

    def _detached(self, page):
        if (
            not self.link
            or self.disabled
            or any(n.get("id") in LAYERS or n.get("id", "").startswith(USER) for n in page)
        ):
            return []
        key, host = self.link
        parent = _single(page, key)
        view = _single(page, VIEW)
        if not parent or not view:
            self.invalidate()
            return []
        tail = page[page.index(parent) :]
        body = _single(tail, STREAM)
        card = _single(tail, CARD)
        if (
            not body
            or not card
            or not tail.index(card) < tail.index(body)
            or any(n.get("hostWindowId") != host for n in (parent, view, body, card))
            or [key_ for _, key_ in body.get("_ancestors", ()) if UNIQUE.fullmatch(key_)] != [key]
            or not _valid(page, body, view)
        ):
            return []
        done = _single(tail, DONE)
        if (
            not done
            or done.get("hostWindowId") != host
            or tail.index(done) <= tail.index(body)
            or any(n.get("owner") != APP for n in tail[: tail.index(done) + 1])
        ):
            return []
        return tail

    def confirmed_tail(self, page, prompt, old):
        """Only for a just-established detached answer in this same send."""
        if not self.detached or self.prompt != prompt or self.old != old:
            return []
        return self._detached(page)

    def read(self, page):
        self.observations += 1
        self.detached = False
        found = [n for n in page if n.get("id", "").startswith(USER)]
        if found:
            latest = found[-1]
            tail = turn_tail(page, self.prompt, self.old)
            if not tail or latest.get("owner") != APP:
                if self.seen:
                    self.invalidate()
                return None
            if self.seen and latest["id"] != self.question:
                self.invalidate()
                return None
            self.seen = True
            self.question = latest["id"]
            self._bind(page, tail, latest)
            return reply_body(tail, self.old)
        tail = self._detached(page)
        out = reply_body(tail, self.old)
        if out and _text(out).startswith(self.prefix):
            self.detached = True
            return out
        return None

    def completed_card(self, page):
        """Provisional read only. Bind to this new question, reply, owner and window."""
        if (
            not self.link
            or self.disabled
            or self.detached
            or self.looked_back
            or not self.seen
            or not self.question
            or any(n.get("id") in LAYERS for n in page)
        ):
            return None
        key, host = self.link
        question = _single(page, self.question)
        view = _single(page, VIEW)
        editor = _single(page, "id_text_input")
        tail = turn_tail(page, self.prompt, self.old)
        body = _single(tail, STREAM)
        parent = _single(tail, key)
        card = _single(tail, CARD)
        done = _single(tail, DONE)
        require = (question, view, editor, parent, card, body, done)
        if (
            not all(require)
            or any(n.get("hostWindowId") != host for n in require)
            or editor.get("text") != ""
            or not _valid(page, body, view)
            or not tail.index(parent) < tail.index(card) < tail.index(body) < tail.index(done)
            or any(n.get("owner") != APP for n in tail[: tail.index(done) + 1])
            or [name for _, name in body.get("_ancestors", ()) if UNIQUE.fullmatch(name)] != [key]
        ):
            return None
        return self.question, key, host

    def stranded(self, page, now):
        """Fail closed early only when a completed, unbound card has stopped changing."""
        if (
            not self.seen
            or any(n.get("id", "").startswith(USER) for n in page)
            or not _single(page, DONE)
            or not _single(page, STREAM)
            or not (editor := _single(page, "id_text_input"))
            or editor.get("text") != ""
            or any(n.get("id") in LAYERS for n in page)
        ):
            self.unbound = None
            return False
        shape = tuple(
            (n.get("id"), n.get("b"), n.get("text"))
            for n in page
            if n.get("id") in (STREAM, DONE) or n.get("type") in ("Text", "Span", "RichText")
        )
        if self.unbound is None or self.unbound[0] != shape:
            self.unbound = (shape, now)
        return now - self.unbound[1] >= 3.0

    def _window(self, page):
        view = _single(page, VIEW)
        editor = _single(page, "id_text_input")
        if (
            not view
            or not editor
            or editor.get("text") != ""
            or editor.get("hostWindowId") != view.get("hostWindowId")
            or any(n.get("id") in LAYERS | {"send_hot_area", "summary_cell_loading_progress"} for n in page)
        ):
            raise RuntimeError("对话窗口、输入状态或遮挡发生变化，未采信回看结果。")
        return view

    def _frame(self, page):
        """A response may span the viewport. Compare the actual accessibility
        string, not an OCR crop, substring, approximate match or stitched output."""
        view = self._window(page)
        prompts = [n for n in page if n.get("id", "").startswith(USER)]
        scope = page
        if prompts:
            current = prompts[-1]
            if (
                current.get("text") != self.prompt
                or current.get("owner") != APP
                or current.get("id") in self.old
                or current.get("id") != self.question
            ):
                raise RuntimeError("回看未能确认本次提问，未采信正文。")
            scope = turn_tail(page, self.prompt, self.old)
        body = _single(scope, STREAM)
        card = _single(scope, CARD)
        if not body or not card or not scope.index(card) < scope.index(body):
            raise RuntimeError("回答区域不唯一，已停止回看。")
        parents = [k for _, k in body.get("_ancestors", ()) if UNIQUE.fullmatch(k)]
        host = body.get("hostWindowId")
        if (
            len(parents) != 1
            or parents[0] in self.old
            or host in (None, "")
            or (parents[0], host) != self.link
        ):
            raise RuntimeError("回复卡片缺少本轮的独立身份，已停止回看。")
        parent = _single(page, parents[0])
        members = [parent, card, view, body]
        if not parent or parent not in scope or scope.index(parent) >= scope.index(card):
            raise RuntimeError("无法确认本轮回复归属。")
        if prompts:
            members.append(prompts[-1])
        done = _single(scope, DONE)
        if any(n.get("id") == DONE for n in scope):
            if not done or scope.index(done) <= scope.index(body):
                raise RuntimeError("完成标记重复或不属于本轮。")
            members.append(done)
        if any(n.get("hostWindowId") != host for n in members):
            raise RuntimeError("本轮问题和回复不在同一窗口。")
        span = scope[scope.index(parent) :]
        stop = next(
            (
                i
                for i, n in enumerate(span)
                if n.get("id") in (DONE, "chat_page.bottom_bar_overlay", "chat_item.build.ChipsTextCard")
            ),
            len(span),
        )
        if any(n.get("owner") != APP for n in span[:stop]):
            raise RuntimeError("回复区域混入其他应用，未读取内容。")
        text = reply_body(span, self.old, completed=False)
        if not text or not _text(text).startswith(self.prefix):
            raise RuntimeError("回看的正文与本轮流式内容不符。")
        region = body.get("b") or []
        box = view.get("b") or []
        overlay = _single(page, "chat_page.bottom_bar_overlay")
        if (
            not overlay
            or overlay.get("hostWindowId") != host
            or not _bounds(box)
            or not _bounds(region)
            or not _bounds(overlay.get("b"))
            or not inside(region, box)
        ):
            raise RuntimeError("无法界定可安全滚动的对话区域。")
        floor = min(box[3], overlay["b"][1])
        return Frame(text, tuple(region), tuple(box), floor, bool(prompts), bool(done))

    def needs_footer(self, page, now):
        """Only move a settled, bound reply whose footer is probably below the fold."""
        frame = None
        if self.seen and self.link and not self.disabled and not self.back_steps:
            try:
                frame = self._frame(page)
            except RuntimeError:
                pass
        if (
            not frame
            or not frame.head
            or frame.done
            or frame.body[1] <= frame.view[1] + 1
            or frame.body[3] < frame.floor - 0.12 * (frame.floor - frame.view[1])
        ):
            self.overhang = None
            return False
        if not self.overhang or frame != self.overhang[0]:
            self.overhang = (frame, now)
            return False
        return now - self.overhang[1] >= 2.4

    def look_back(self, driver, page):
        return self._scroll(driver, page, "start")

    def look_forward(self, driver, page):
        return self._scroll(driver, page, "end")

    def _scroll(self, driver, page, direction):
        if not driver.link or self.disabled or not self.link or not self.seen or self.back_steps:
            raise RuntimeError("未建立连续的回复身份，或已回看过，停止滚动。")
        started = time.monotonic()
        try:
            return self._follow(driver, page, direction)
        finally:
            self.scroll_seconds = round(time.monotonic() - started, 3)

    def _follow(self, driver, page, direction):
        forward = direction == "end"
        before = self._frame(page)
        if (
            forward
            and (not before.head or before.done or before.body[1] <= before.view[1] + 1)
            or not forward
            and (before.head or not before.done)
        ):
            raise RuntimeError("当前页面不符合回看条件。")
        if self._frame(driver.page()) != before or not driver.navigation_window():
            raise RuntimeError("回看前卡片或前台应用发生变化。")
        self.observations += 1
        self.direction = direction
        current = before
        for count in range(3):
            left, top, right, bottom = current.body
            bottom = min(current.floor - 56, bottom)
            if right - left < 180 or bottom - top < 360:
                raise RuntimeError("没有足够的安全滑动区域。")
            center = (left + right) // 2
            height = bottom - top
            if forward:
                start = top + int(0.72 * height)
                end = start - int(0.4 * height)
            else:
                start = top + height // 4
                end = start + int(0.32 * height)
            if not current.view[1] < min(start, end) < max(start, end) < current.floor:
                raise RuntimeError("回看范围已离开当前对话。")
            driver.ui("swipe", center, start, center, end, 960 if forward else 780)
            self.back_steps = count + 1
            time.sleep(0.28)
            front = self._frame(driver.page())
            again = driver.page()
            self.observations += 2
            if front.text != before.text or self._frame(again) != front or not driver.navigation_window():
                raise RuntimeError("问题、回复与完成证据不能相互印证，未采信局部内容。")
            at_start = front.head and front.body[1] > front.view[1] + 1
            if front.done if forward else at_start:
                self.looked_back = True
                self.detached = False
                return again, front.text
            if current.body == front.body:
                raise RuntimeError("回看没有进展，未继续滑动。")
            current = front
        raise RuntimeError("回看三次后仍无法确认首尾，未采信局部内容。")
