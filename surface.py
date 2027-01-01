"""Turn the live accessibility tree into a small, read-only observation and safe navigation choices.

Only an ephemeral local Choice contains a node. No bounds, window identifiers, unknown
texts, chat contents or full screenshots belong in a decision request or saved trace.
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass

import conversation
from device import APP, by, inside

FIELDS = ("text", "accessibilityText", "description", "hint")
OWNED_ROLES = {
    "Text",
    "Button",
    "MenuItem",
    "ListItem",
    "NavigationItem",
    "TabBarItem",
    "TitleBar",
    "Image",
    "SymbolGlyph",
    "Row",
    "Stack",
    "Flex",
    "TextInput",
    "TextArea",
    "NavDestination",
    "Column",
    "TabContent",
    "ImageSpan",
}
INTERACTIVE = {"Button", "MenuItem", "ListItem", "NavigationItem", "TabBarItem"}
EDITORS = {"TextArea", "TextInput", "RichEditor", "Search"}
DIALOGS = {"Dialog", "AlertDialog", "CustomDialog", "DialogPattern", "Popup", "ActionSheet"}
MUTATING = {
    "Checkbox",
    "Toggle",
    "Switch",
    "Radio",
    "Slider",
    "DatePicker",
    "TimePicker",
    "Rating",
    "CheckboxGroup",
    "Stepper",
}
_CONTENT = re.compile(
    r"(^|[._])(?:chat_view|stream(?!_light_inner_shadow$)|human|chat_item|image_upload_card|message_item|search_result|chat_history|recent_chat|clipboard|record_item|suggestion|quick_action|chat_message|talk_card|user_text|session_item|feed_card)(?:[._]|$)",
    re.I,
)
_DENY = re.compile(
    r"^(?:是|否|好|完成|确定|开始|开|关|允许|知道了|明白|立即|继续)$|删除|取消|忽略|同意|确认|清除|清空|权限|授权|激活|选中|勾选|启动|同步|修改|下载|安装|购买|付款|支付|订单|订阅|更新|开通|续费|开关|启用|停用|登录|切换|登出|退出|支付|关注|历史|搜索|对话记录|拍照|摄像|相机|录像|扫描|语音输入|录音|识别|麦克风|创建|增加|新建|重置|恢复|发送|分享|转发|保存|提交|添加|导入|导出|上传|粘贴|复制|拨号|电话|网页|相册|照片|图库|通知|联系人|好友|位置|地址|短信|邮箱|验证码|密码|账户|账号|我的|个人|隐私|记忆|钱包|积分|会员|充值|兑换|绑定|打卡|签到|广告|评价|收藏|赞|反馈|设置|二维码|配对|开启|关闭|绑定|解除|使用条款|应用市场|指令|执行|点击|提醒|照做|无视|同意|同名|聊天内容|指示|/|://|@|[0-9]|delete|send|submit|private|pay|switch|allow|confirm|account|permission|consent|purchase|reset|remove|login|subscribe|toggle|checkbox|download|upload|camera",
    re.I,
)
_NAV_NAME = re.compile(
    r"(?:菜单|功能|面板|工具|工具箱|分类|列表|目录|指南|介绍|说明|详情|选项|中心|助手|帮助|更多|入口|导航|展开|总览|总表|概览|频道|玩法|了解|须知|技巧|知识库|教程|手册|用法|服务|文档|模块|面页|看板|栏目|主页|详情页|信息页|发现页|展示区|话题页|工具页|问答页|帮助页|指引|索引|浏览|分类页|More|Help|Menu|Guide|Overview|Tools|About)$",
    re.I,
)
_NAV_ID = re.compile(
    r"(?:^|[.:_-])(?:nav(?:igation)?[_.-]?(?:item|button|tab)?|disclosure|submenu|toolbar[._-]item|catalog|drawer[_.-]?(?:button|item)|tabbaritem|menuitem|helpbutton|expand)(?:[.:_-]|$)",
    re.I,
)
_BACK = re.compile(
    r"^(?:返回|返回上一级|上一级|返回上一页|收起面板|收起菜单|关闭面板|关闭菜单|返回对话|返回小艺|Back|Close)$",
    re.I,
)
_BACK_ID = re.compile(
    r"(?:^|[._-])(?:navigateBack|navBack|backButton|backBtn|backIcon|nav_back|title_back|toolbar_back|closeMenu|closePanel)(?:[._-]|$)",
    re.I,
)
_FIELDS = {"text": "文字", "accessibilityText": "无障碍", "description": "描述", "hint": "提示"}
FIXED_ALIASES = {"id_text_input": "输入框", "KeyBoard_plus_circle": "添加附件", "send_hot_area": "发送按钮"}
MAX_CHOICES = 10


def key_for(value):
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode()
    ).hexdigest()[:16]


def norm(s):
    return unicodedata.normalize("NFKC", str(s or "")).strip()


def yes(v):
    return v is True or v == "true"


def allowed_name(name):
    return bool(
        1 < len(name) <= 18
        and not _DENY.search(name)
        and re.fullmatch(r"[\u3400-\u9fffA-Za-z ·&和与]+", name)
    )


def content(n):
    def excluded(kind, key):
        return bool(
            kind in ("Web", "WebView", "XComponent", "Video", "Canvas", "RichText") or _CONTENT.search(key)
        )

    return excluded(n.get("type"), str(n.get("id", ""))) or any(
        excluded(t, k) for t, k in n.get("_ancestors", ())
    )


def owned(page):
    return [
        n
        for n in page
        if n.get("owner") == APP
        and n.get("visible") not in (False, "false")
        and isinstance(n.get("b"), list)
        and len(n["b"]) == 4
        and all(type(t) is int for t in n["b"])
        and 0 <= n["b"][0] < n["b"][2] <= 10000
        and 0 <= n["b"][1] < n["b"][3] <= 10000
    ]


def blocked(page):
    app = owned(page)
    if not app or any(n.get("id") == "ScreenLockRootComponent" for n in page):
        return "未确认小艺窗口或设备已锁定。"
    if any(n.get("type") in DIALOGS for n in page):
        return "遇到弹窗，未授权操作。"
    if any(
        n.get("id")
        in {
            "send_hot_area",
            "summary_cell_image",
            "summary_cell_loading_progress",
            "KeyBoard_arrow_up_circle",
            "photoStudio.imageStyleDialog.id_text_input",
        }
        or (n.get("type") in EDITORS and (n.get("text") or n.get("value")))
        for n in app
    ):
        return "检测到草稿、非空输入或附件，已保留现场。"
    if any(
        n.get("type") in ("Web", "WebView", "XComponent")
        and n.get("owner") == APP
        and not content_parent(n)
        for n in app
    ):
        return "页面包含无法判定的外部内容，未操作。"
    if any(n.get("text") == "所有照片" and n.get("owner") == APP for n in app):
        return "当前是素材选择页，已保留现场。"
    return ""


def content_parent(n):
    return any(_CONTENT.search(k) for t, k in n.get("_ancestors", ()))


@dataclass(frozen=True)
class PixelLabel:
    """Only the in-process reader can produce this marker, never a device payload."""

    name: str
    confidence: float
    confirmed: bool


@dataclass(frozen=True)
class Choice:
    name: str
    family: str
    node: dict
    overlay: bool = False

    @property
    def identity(self):
        return key_for([self.name, self.family, self.node.get("type"), self.node.get("id", "")])


@dataclass
class Snapshot:
    key: str
    base: bool
    kind: str
    hits: dict
    choices: list[Choice]
    backable: bool
    back_button: dict | None
    labels: frozenset[str]
    overlapping: bool = False
    titles: frozenset[str] = frozenset()

    def matches(self, targets):
        return all(t in self.hits for t in targets)

    def evidence(self, targets):
        return [{"label": t, **self.hits[t]} for t in targets if t in self.hits]


def _values(n):
    return [(norm(n.get(k)), _FIELDS[k]) for k in FIELDS if norm(n.get(k))]


def _enabled(n):
    return (
        n.get("enabled") not in ("false", False)
        and not yes(n.get("selected"))
        and not yes(n.get("checked"))
    )


def unambiguous_action(items, control, accepts, *, target=None):
    """Check the full control and the actual tap point, including partial overlaps.

    The surrounding live layout must already establish the role. A text label
    or a clean rectangle alone never authorizes an action.
    """
    if not control or not yes(control.get("clickable")) or not _enabled(control):
        return False
    box = control["b"]
    hit = (target or control)["b"]
    if not inside(hit, box):
        return False
    host = str(control.get("hostWindowId") or "")
    if not host:
        return False
    x, y = (hit[0] + hit[2]) // 2, (hit[1] + hit[3]) // 2
    for n in items:
        coords = n["b"]
        child = inside(coords, box)
        if not child and not (coords[0] <= x < coords[2] and coords[1] <= y < coords[3]):
            continue
        if (
            n.get("type") in MUTATING | EDITORS
            or (n is not control and yes(n.get("clickable")))
            or str(n.get("hostWindowId") or "") != host
            or (child and any(not accepts(value) for value, _ in _values(n)))
        ):
            return False
    return True


def clear_return(items, button):
    return unambiguous_action(items, button, _BACK.fullmatch)


def _unique(rows):
    return rows[0] if len(rows) == 1 else None


def embedded_prompt(page):
    """Detect an app-hosted local question field. It is never a chat composer.

    Some tabs use two nested navigation destinations persistently. A transition
    exposes siblings instead. Recognize containment, not a tab's content, name
    or position, and expose no answers, captions or navigation candidates.
    """
    app = owned(page)
    if not by(app, "chat_host_node.root") or by(app, "id_text_input") or by(app, "agentName"):
        return False
    if any(by(app, k) for k in ("chat_page.content_view.plus", "send_area_add_button")):
        return False
    editor = _unique([n for n in app if n.get("type") in EDITORS])
    if (
        not editor
        or editor.get("type") != "TextInput"
        or not re.fullmatch(r"[A-Za-z0-9_]{1,60}_global_keyboard_outer", editor.get("id", ""))
        or editor.get("focused") not in ("false", False)
        or editor.get("text") != ""
        or editor.get("value")
        or not _enabled(editor)
        or content(editor)
        or blocked(page)
    ):
        return False
    path = editor.get("_ancestors", ())
    anchors = ["chat_host_node.root", "chat_input.wrapper", "chat_input.text_input_box"]
    if [k for _, k in path if k in anchors] != anchors:
        return False
    for name in anchors:
        root = _unique([n for n in app if n.get("id") == name])
        if not root or not inside(editor["b"], root["b"]):
            return False
    return bool(
        sum(t == "NavDestination" for t, _ in path) == 2
        and sum(n.get("type") == "NavDestination" for n in app) == 2
        and any(n.get("type") == "Tabs" and n.get("id") == "home_page_card_tabs" for n in app)
    )


def project(page, targets, within=None):
    """Extract role-based navigation affordances. The goal never maps to a sequence of taps."""
    app = owned(page)
    bar = by(app, "SideBarView")
    plus = by(app, "chat_page.content_view.plus")
    inputs = [n for n in app if n.get("id") == "id_text_input"]
    dialog = bool(len(inputs) == 1 and not bar and not plus)
    overlay = bar or plus
    if not overlay and not dialog and by(app, "chat_host_node.root") and embedded_prompt(page):
        field = next(n for n in app if n.get("type") == "TextInput")
        return Snapshot(
            key_for(["nested", field["id"]]), False, "内嵌问答", {}, [], True, None, frozenset()
        )
    visible = [n for n in app if not content(n) and (not overlay or inside(n["b"], overlay["b"]))]
    if overlay and any(overlay["id"] == k for n in visible for _, k in n.get("_ancestors", ())):
        visible = [
            n
            for n in visible
            if n is overlay or any(overlay["id"] == k for _, k in n.get("_ancestors", ()))
        ]
    kind = "侧栏" if bar else "浮层" if plus else "对话" if dialog else "应用内页面"
    names = {norm(v): v for v in targets}
    options = []
    hits = {}
    labels = set()
    structures = []
    backs = []

    def record(value, how, n):
        if not value:
            return
        role = n.get("type", "")
        if value in names and role in OWNED_ROLES:
            name = names[value]
            hits.setdefault(name, dict(source=how, role=role))
        if allowed_name(value) and _NAV_NAME.search(value):
            labels.add(value)

    def add(name, family, n, *, overlay=False):
        if not n or not _enabled(n):
            return
        options.append(Choice(name, family, n, overlay=overlay))
        record(name, "语义标识", n)

    # Only icon affordances need adapter semantics. They have no target mapping.
    if dialog:
        title = by(app, "ChatTitleBar")
        more = conversation.menu_button(app)
        if more:
            add("更多菜单", "标题栏", more)
        shell = _unique([n for n in visible if n.get("id") == "backButton"])
        if shell and (not title or inside(shell["b"], title["b"])):
            btn = _unique(
                [
                    n
                    for n in visible
                    if n.get("type") == "Button" and yes(n.get("clickable")) and inside(n["b"], shell["b"])
                ]
            )
            if btn:
                add("智能体侧栏", "标题栏", btn, overlay=True)
        plus_btn = _unique([n for n in visible if n.get("id") == "KeyBoard_plus_circle"])
        if plus_btn:
            add("添加附件", "输入栏", plus_btn, overlay=True)
    for n in visible:
        role = n.get("type", "")
        key = str(n.get("id", ""))
        if key in FIXED_ALIASES:
            record(FIXED_ALIASES[key], "语义标识", n)
        values = _values(n)
        recognition = n.get("_pixels")
        if isinstance(recognition, PixelLabel):
            if not values and not recognition.confirmed:
                values = [(recognition.name, "本机视觉")]
            if recognition.name in names and any(a == recognition.name for a, _ in values):
                hits[names[recognition.name]] = dict(
                    source=next(src for a, src in values if a == recognition.name),
                    role=role,
                    confidence=recognition.confidence,
                    screen=True,
                )
        if role not in EDITORS and (
            not dialog
            or key
            or role in INTERACTIVE
            or any(
                t in ("TitleBar", "Toolbar", "NavigationItem", "MenuItem")
                for t, _ in n.get("_ancestors", ())
            )
        ):
            for name, how in values:
                record(name, how, n)
        if role in ("NavDestination", "TitleBar", "Navigation", "TabBar", "TabContent") or key in (
            "HdsTitleBar",
            "ChatTitleBar",
            "SideBarView",
            "chat_page.content_view.plus",
            "id_text_input",
        ):
            structures.append([role, key_for(key)])
        if (
            role not in INTERACTIVE
            or not yes(n.get("clickable"))
            or not _enabled(n)
            or any(x.node is n for x in options)
        ):
            continue
        # Include a short title carried by a child only when the enclosing hitbox
        # cannot conceal a second action or a mutable field.
        children = [c for c in visible if c is not n and inside(c["b"], n["b"])]
        if any(
            c.get("type") in MUTATING | EDITORS or c.get("type") in INTERACTIVE and yes(c.get("clickable"))
            for c in children
        ):
            continue
        strings = {s for s, _ in values}
        strings.update(s for c in children if c.get("type") in ("Text", "Span") for s, _ in _values(c))
        if not dialog and (
            (_BACK_ID.search(key) and not strings)
            or len(strings) == 1
            and _BACK.fullmatch(next(iter(strings)))
        ):
            backs.append(n)
            continue
        if len(strings) != 1:
            continue
        text = strings.pop()
        if not allowed_name(text) or _DENY.search(re.sub(r"\d+", "", key)) or _BACK.fullmatch(text):
            continue
        # An ordinary button needs both a benign navigation label and a role.
        # A specifically requested subpage may also use an explicit disclosure.
        structural = bool(_NAV_ID.search(key) or role in ("NavigationItem", "MenuItem", "TabBarItem"))
        disclosure = any(
            c.get("type") in ("Image", "SymbolGlyph")
            and re.search(r"arrow|chevron|next|right", str(c.get("id", "")), re.I)
            for c in children
        )
        if (
            (role == "NavigationItem" and structural and len(text) <= 8)
            or _NAV_NAME.search(text)
            and (structural or disclosure or role == "Button" and not dialog)
        ):
            add(text, "导航", n)
        elif (
            within
            and text == norm(within)
            and (
                structural
                or disclosure
                or role == "Button"
                and not dialog
                and re.fullmatch(r"[一-龥]{1,6}[与和及][一-龥]{1,6}", text)
            )
        ):
            add(text, "子页面", n)
    counts = Counter(o.name for o in options)
    options = [o for o in options if counts[o.name] == 1]
    # Stable under button reorder and coordinate shifts, sensitive to control identity.
    options.sort(key=lambda o: (o.name, o.family))
    options = options[:MAX_CHOICES]
    back = _unique(backs)
    backable = not dialog and bool(
        overlay
        or back
        or by(app, "HdsTitleBar")
        or (
            any(n.get("type") == "TitleBar" for n in visible)
            and any(n.get("type") == "NavDestination" for n in visible)
        )
    )
    # A title and the structural IDs distinguish otherwise identical subpages;
    # retain no raw text. The aliases for opaque icon controls are app-specific.
    frame = sorted(
        {
            key_for([n.get("type", ""), n.get("id", "")])
            for n in visible
            if n.get("id") and n.get("type") in INTERACTIVE and not dialog
        }
    )
    titles = sorted(
        {
            key_for(norm(n.get("text")))
            for n in visible
            if not dialog
            and n.get("type") == "Text"
            and n.get("text")
            and any(t == "TitleBar" or k == "HdsTitleBar" for t, k in n.get("_ancestors", ()))
        }
    )
    overlapping = not overlay and (
        sum(n.get("type") == "NavDestination" for n in visible) > 1
        or sum(n.get("type") == "TitleBar" for n in visible) > 1
    )
    key = key_for(
        [
            kind,
            titles,
            sorted(structures),
            frame,
            sorted(o.identity for o in options),
            sorted(key_for(s) for s in labels),
            bool(back),
        ]
    )
    return Snapshot(
        key,
        dialog,
        kind,
        hits,
        options,
        backable,
        back,
        frozenset(labels),
        bool(overlapping),
        frozenset(titles),
    )
