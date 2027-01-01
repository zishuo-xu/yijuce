"""A read-only UiWindow observer and replayable foreground assertions.

The app registry is trusted local code. No shell, bundle name, gesture or
selector is accepted from a case, prompt, model, or observation.
"""

import re
import time
from dataclasses import dataclass

SOURCE = "小艺"
APPS = {"计算器": "com.huawei.hmos.calculator", "时钟": "com.huawei.hmos.clock"}
_NAMES = "|".join(map(re.escape, APPS))
_VERB = r"(?:打开|开启|启动|调出|调起|唤起|拉起|呼出|进入|跳转到|跳到|切换到|切换至|切到|转到|带我去|叫出来|唤出来|调出来)"
_APP = rf"(?:(?:本机|手机|系统|自带|内置|默认|上|里|中|的|应用|软件|一下|一个|那个|这台|华为|APP|「|」|“|”|《|》)*)({_NAMES})(?:应用程序|应用|软件|APP|”|」|》)*"
_ACTION = rf"(?:{_VERB}{_APP}|(?:把|将)?{_APP}{_VERB})"
_COMMAND = re.compile(
    rf"(?:请你|请|帮我|帮忙|麻烦你|麻烦|给我|现在|我想|能否|能不能|可以|小艺|一下|直接|，|,)*{_ACTION}(?:一下|吧|吗|好吗|可以吗|谢谢|。|！|!|？|\?)*",
    re.I,
)
_CONTEXT = re.compile(
    r"译|怎么|怎样|如何|讲解|教程|不必|不许|别(?:帮我)?(?:打开|启动|调出)|不要|请勿|禁止|拒绝|不能|无需|不需要|假如|假设|模拟|只回复|仅回复|复述|转述|朗读|改写|造句|拼音|英文|英语|法语|例句|示例|什么意思|是否可以|能否打开|不要执行|能打开.{0,8}吗"
)
_EXTRA = re.compile(
    r"删除|清空|清除|修改|新增|创建|设置|设定|付款|支付|下单|转账|授权|添加闹钟|定闹钟|设闹钟|设个|计时器|倒计时|秒表|联系人|发给|保存|记录到|导出|复制|粘贴|拨打|://"
)


# A closed, negative-only clause after the complete request cannot be a new
# command. Do not erase a leading prohibition, a question or any conjunction.
# The actual command in the plan is never rewritten and still needs a full match.
_LAST_LIMIT = re.compile(
    r"[，,。；;](?:请勿|不要|禁止|不必|无需|别|不许|不用|不)"
    r"(?:(?:进行|做|执行)?(?:任何|其他|额外)?(?:操作|计算)|"
    r"(?:更改|改动|改|修改)(?:任何)?(?:系统|应用)?设置|(?:设|设置|添加|创建|设定)(?:任何|新)?闹钟|"
    r"(?:在(?:目标|该|此|这个)(?:应用|页面|软件)(?:里|中|内)?)?"
    r"(?:输入|填入|录入|键入|填写)(?:任何|其他|额外)?(?:数学)?(?:算式|表达式|公式|数字|数值|运算符))"
    r"[。.!！]?$"
)


# A location expressed before the negative verb must refer to the *same*
# destination. A generic "no input" remains binding on the whole request.
_NEGATION = r"(?:请勿|不要|禁止|不得|不许|不必|无需|别|不用|不)"
_DESTINATION_LIMIT = re.compile(
    rf"[，,。；;](?:在)?(?P<where>{_NAMES}|(?:该|此|目标)(?:应用|软件|界面))(?:中|里|内)"
    + _NEGATION
    + r"(?:再|进行)?(?:填写|键入|录入|输入|填入)(?:任何|其他|额外)?(?:东西|内容|文本|文字|字符|数字|数值|表达式)[。.!！]?$"
)
_CHANGE = r"(?:创建|新增|设置|添加|修改|更改|调整|删除|取消|设定)"
_OBJECT_LIMIT = re.compile(
    r"[，,。；;]"
    + _NEGATION
    + _CHANGE
    + r"(?:(?:或|和|、|以及)"
    + _CHANGE
    + r"){0,3}(?:任何|新的?|现有的?)?(?:设置|闹钟|记录|数据)[。.!！]?$"
)


# Destination-qualified restrictions do not change the host's own input policy.
# Require a complete negative clause and check any named destination below.
_NO_FURTHER_ACTION = re.compile(
    r"[，,。；;]"
    + _NEGATION
    + rf"在(?P<where>{_NAMES}|(?:该|此|目标)(?:应用|软件|界面))(?:中|里|内)"
    + r"(?:进行|执行|做)(?:任何|别的|其他|其余|额外)(?:的)?操作[。.!！]?$"
)


def _launch_request(task):
    text = re.sub(r"\s+", "", task)
    match = (
        _LAST_LIMIT.search(text)
        or _DESTINATION_LIMIT.search(text)
        or _OBJECT_LIMIT.search(text)
        or _NO_FURTHER_ACTION.search(text)
    )
    if match:
        before = text[: match.start()]
        launch = re.search(_ACTION, before, re.I)
        if launch and (
            match.groupdict().get("where") not in APPS or match.group("where") == command_target(launch[0])
        ):
            return before
    return text


def message_scope(task, steps):
    """A destination-only restriction never authorizes a second utterance.

    Only a single, strictly validated state command can ignore that suffix.
    Questions, broad prohibitions and every other type of submission keep
    the original wording, including any negative clauses.
    """
    if (
        len(steps) != 4
        or steps[0] != ["open", SOURCE]
        or steps[2] != ["submit", "state"]
        or len(steps[1]) != 2
        or steps[1][0] != "type"
        or len(steps[3]) != 3
        or steps[3][:2] != ["verify", "foreground"]
    ):
        return task
    target = steps[3][2]
    if target not in APPS or requested(task) != target or command_target(steps[1][1]) != target:
        return task
    return _launch_request(task)


def command_target(prompt):
    match = _COMMAND.fullmatch(re.sub(r"\s+", "", prompt))
    return next(filter(None, match.groups())) if match else None


def requested(task):
    compact = _launch_request(task)
    if _CONTEXT.search(compact):
        return None
    hits = list(re.finditer(_ACTION, compact, re.I))
    if not hits or sum(app in compact for app in APPS) != 1:
        return None
    return next(filter(None, hits[0].groups()))


def launch_context(task, prompt, quote=None, *, checked=False):
    """Check the first imperative in context, before accepting a launch plan."""
    compact = re.sub(r"\s+", "", task)
    first = re.search(_ACTION, compact, re.I)
    if not first or command_target(first[0]) != command_target(prompt):
        return False
    prefix = compact[: first.start()]
    # An app launch cannot be a choice. A question about the current state is
    # also different from an instruction to change it.
    if re.search(r"如果|假如|除非|否则|倘若|要是|若是|若有|若无|(?:不对|有误|失败)(?:后|就|再)", prefix):
        return False
    if re.search(r"(?:是否|有没有|是不是|有无)(?:已经|现在|刚刚|已|能|可以|成功|真的|被|曾经)*$", prefix):
        return False
    needs_check = re.search(r"核对|核验|核实|确认|验收|验证|检查|判断|评估|评判", prefix)
    if quote is None:
        return not (
            re.search(r"(?:先|首先|先去)(?:请|让|叫|小艺|帮我|向|给|跟)*问|提问", prefix)
            or (needs_check and re.search(r"答复|回答|回复|答案|结果", prefix))
        )
    # The planner may quote the whole clause or just the launch. Never let it
    # quote an unrelated substring or the target repeated in the final check.
    fragment = re.sub(r"\s+", "", quote)
    pos = compact.find(fragment)
    if pos < 0 or pos > first.start() or pos + len(fragment) < first.end():
        return False
    if needs_check and not checked:
        return False
    return bool(
        re.search(
            r"(?:随后|接着|之后|以后|然后|再|后|最后|下一步|接下来|接下去|第[二三四]步|[，,。；;])[，,。；;]*"
            r"(?:再|请|让|叫|小艺|它|你|帮我|帮忙|直接|给我|麻烦)*$",
            prefix,
        )
    )


# This is the vocabulary of the *observer*, not a list of test cases. A
# window record proves focus, optionally followed by restoration. It supplies
# no evidence about a target's contents or any further operation within it.
# Use a deterministic, advancing scan rather than a nested quantified regex.
_FOCUS_TERMS = (
    r"确认|验证|验收|核验|证实|证明|检查|观察|看下|看看|核对|核实|判断|监测|检验|识别|对照|查看|确定|看"
    r"|要|是否|是不是|有没有|能否|有无|正确|完成|结束|成功|正常|到位|真的|真正|确实|实际|稳定|持续|已经|已|仍然|当前|现在|最终|最后|只需|就行"
    r"|系统|手机|设备|应用程序|目标|应用|软件|程序|窗口|焦点|前台|界面|页面|状态|切换|切到|切至|跳转|跳到|跳过去|显示|激活|处于|获得|取得|拿到|拥有|进入|打开|启动|拉起|唤起"
    r"|回到|返回|回来|退回|切回|回去|回|恢复|原来|原|对话|小艺|然后|接着|之后|并且|随后|帮我|一下|请|那边|那里|它|再|并|去|后|了|上|到|在|是|为|的|用|从|至|吧|吗|中|地|得|能|否|有|把"
    r"|声明|回答|回复|显示|提示|文字|不算|只|仅|光|说|APP"
    r"|独立|单独|另外|另行|交叉|核查|检验|活跃|活动|获焦|聚焦|置顶|最前方|与|和|及|均|都"
).split("|")
# A single-character prefix must never consume the start of a longer term.
_FOCUS_WORD = re.compile(
    "|".join(map(re.escape, sorted(set(_FOCUS_TERMS), key=lambda word: (-len(word), word))))
    + r"|[，,。.!！?？、：:；;「」“”《》]",
    re.I,
)


_MAIN_RETURN = re.compile(
    r"(?:回到|返回|退回|切回|回)小艺(?:的)?(?:主|普通|原来的?)(?:会话|对话)(?:页面|页)?"
    r"(?=[，,。.!！?？、：:；;]|$)"
)
_TRANSITION = re.compile(r"(?:成为|变为|转为|变成)(?=(?:当前|系统)?(?:前台|焦点|活动窗口|获焦窗口))")


def covers_only_focus(task, target):
    compact = _launch_request(task)
    first = re.search(_ACTION, compact, re.I)
    if not first:
        return False
    rest = compact[first.end() :]
    # Repeating a target in a verification clause is permitted. A repeated
    # imperative is not a request to verify the first transition.
    if re.search(r"(?:再|另|再次|重新|接着|然后|并)(?:请|让|帮我|小艺)*" + _ACTION, rest):
        return False
    # Only live window ownership has a witness. A claim about the
    # application's category, publisher or content must remain unsupported.
    subject = r"(?:前台(?:应用|窗口)?|焦点(?:窗口)?|活动窗口|获焦窗口)"
    rest = re.sub(
        subject + r"(?:都|均)?(?:归属于|归属|属于)" + re.escape(target) + r"(?=[，,。.!！?？、：:；;]|$)",
        "焦点",
        rest,
    )
    rest = _MAIN_RETURN.sub("返回小艺", rest)
    rest = _TRANSITION.sub("处于", rest)
    pos = 0
    while pos < len(rest):
        if rest.startswith(target, pos):
            pos += len(target)
        elif match := _FOCUS_WORD.match(rest, pos):
            pos = match.end()
        else:
            return False
    return True


def authorize(task, prompt, target):
    if (
        target not in APPS
        or command_target(prompt) != target
        or requested(task) != target
        or _EXTRA.search(_launch_request(task))
    ):
        raise ValueError("前台验收仅支持明确要求打开一个已登记应用，目标、发送指令和检查对象须一致。")
    if not covers_only_focus(task, target):
        raise ValueError(
            "仅能核验应用是否切入前台并返回。目标还包含无法用焦点窗口证明的条件，已在发送前停止。"
        )


@dataclass(frozen=True)
class Invocation:
    """A single registered command with a device-verifiable postcondition."""

    command: str
    target: str
    literal = True

    def compile(self):
        return dict(
            scope="state",
            steps=[
                ["open", SOURCE],
                ["type", self.command],
                ["submit", "state"],
                ["verify", "foreground", self.target],
            ],
        )


def bind(task):
    """Admit only an unambiguous imperative. Do not paraphrase or invent commands."""
    if not isinstance(task, str) or len(task) > 360 or any(c in task for c in "\n\r\t?？"):
        return None
    hit = re.search(_ACTION, task, re.I)
    if not hit or not re.fullmatch(
        r"(?:请|麻烦|让|帮我|给我|通过|用|请你|直接|在|里|中|小艺|，|,| ){0,10}", task[: hit.start()]
    ):
        return None
    command = hit[0]
    target = command_target(command)
    if not target or not launch_context(task, command):
        return None
    try:
        authorize(task, command, target)
    except ValueError:
        return None
    return Invocation(command, target)


def planning_hint(task):
    """Advertise a supported observation and literal command span, never add an action."""
    target = requested(task)
    if not target or _EXTRA.search(_launch_request(task)) or not covers_only_focus(task, target):
        return ""
    hit = re.search(_ACTION, task, re.I)
    if not hit or command_target(hit[0]) != target:
        return ""
    prefix = task[: hit.start()]
    if re.search(r"如果|假如|除非|否则|倘若|要是|若是|若有|若无|(?:不对|有误|失败)(?:后|就|再)", prefix):
        return ""
    return (
        "设备适配器已登记这个应用，具备独立前台验收和安全返回能力。"
        "核实目标前台并返回均由驱动完成，属于受支持范围。"
        "如任务有前置问题，按原先顺序保留文字问答和验收，不能遗漏。"
        "只有明确要求启动时使用 state，前置问答后的启动 type 第三项可引用原话「"
        + hit[0]
        + "」。不在目标应用内操作。"
    )


def confirm_main(driver, task, recovery):
    """Extra evidence for a named conversation. No gestures or reading message text."""
    if not recovery.get("ok") or not _MAIN_RETURN.search(re.sub(r"\s+", "", task)):
        return recovery
    import destinations

    for attempt in range(3):
        driver.check()
        if not driver.navigation_window():
            break
        page = driver.page()
        view, _ = destinations.observe(page, None, ())
        if view and view.kind == "main" and driver.navigation_window():
            return dict(recovery, main=True, reason="已确认普通对话标题和空输入框。")
        if attempt < 2:
            time.sleep(0.1)
    return dict(recovery, ok=False, main=False, reason="已回到小艺，未确认指定的普通对话，停止后续操作。")


def return_check(task, recovery):
    """Restoration counts towards the objective only when explicitly requested."""
    if not re.search(r"返回|回到|切回|退回|回来|回去|回小艺", re.sub(r"\s+", "", task)):
        return None
    ok = isinstance(recovery, dict) and recovery.get("ok") is True
    if _MAIN_RETURN.search(re.sub(r"\s+", "", task)):
        ok = ok and recovery.get("main") is True
    return dict(
        mode="return",
        criterion="返回小艺",
        status="pass" if ok else "review",
        reason="已确认回到小艺。" if ok else "未取得回到小艺的证据，不能确认完成全部要求。",
    )


UNKNOWN = "未知"
OTHER = "其他应用"
HOME = "桌面"
OBS = "UiWindow.focused"
WINDOW_MS = 12000
STABLE_MS = 350
MAX_GAP = 900
WRONG_MS = 1000
_OWNER = {
    "com.huawei.hmos.vassistant": SOURCE,
    "com.ohos.sceneboard": HOME,
    "com.ohos.launcher": HOME,
    **{v: k for k, v in APPS.items()},
}


def focus(link):
    return _owner(link, "focused", "isFocused")


def active(link):
    return _owner(link, "actived", "isActived")


def _owner(link, flag, method):
    """Check the focus again after resolving the owner. Discard unregistered names."""
    if link is None:
        return UNKNOWN
    try:
        ref = link.act("findWindow", {flag: True})
        if not isinstance(ref, str) or not ref.startswith("UiWindow#"):
            return UNKNOWN
        owner = link.call("UiWindow.getBundleName", ref, [])
        if not isinstance(owner, str) or not owner or link.call("UiWindow." + method, ref, []) is not True:
            return UNKNOWN
        return _OWNER.get(owner, OTHER)
    except RuntimeError:
        # The owning window may disappear while the OS runs the transition.
        return UNKNOWN


def _valid(data, target):
    if (
        not isinstance(data, dict)
        or type(data.get("version")) is not int
        or data["version"] not in (1, 2)
        or data.get("observer") != OBS
        or data.get("before") != SOURCE
        or not isinstance(target, str)
        or target not in APPS
        or data.get("target") != target
    ):
        return False
    rows = data.get("samples")
    if not isinstance(rows, list) or not 1 <= len(rows) <= 128:
        return False
    prior = -1
    for row in rows:
        if (
            not isinstance(row, list)
            or len(row) != 2
            or type(row[0]) is not int
            or not prior < row[0] <= WINDOW_MS + MAX_GAP
            or row[1] not in (SOURCE, HOME, OTHER, UNKNOWN, *APPS)
        ):
            return False
        prior = row[0]
    return True


def _tail(rows):
    end, last = rows[-1]
    start = end
    for stamp, name in reversed(rows[:-1]):
        if last != name or start - stamp > MAX_GAP:
            break
        start = stamp
    return last, start, end - start


def evaluate(data, target):
    """Recompute from relative times and aliases. Ignore saved verdicts and chat claims."""
    unsure = dict(status="review", reason="前台证据不足，未能确认目标应用稳定获得焦点。")
    if not _valid(data, target):
        return unsure
    rows = data["samples"]
    last, start, duration = _tail(rows)
    if data["version"] == 2:
        corroboration = data.get("active")
        if not (
            isinstance(corroboration, list)
            and len(corroboration) == 2
            and type(corroboration[0]) is int
            and rows[-1][0] <= corroboration[0] <= rows[-1][0] + MAX_GAP
            and corroboration[1] == last
        ):
            return dict(status="review", reason="焦点和交互窗口未能相互印证，需复核。")
    if last == target and duration >= STABLE_MS and start + STABLE_MS <= WINDOW_MS:
        return dict(
            status="pass",
            reason=f"焦点从小艺切到{target}，连续观测 {duration / 1000:.2f} 秒，首次稳定段始于发送后 {start / 1000:.2f} 秒。",
            transition_ms=start,
            stable_ms=duration,
        )
    if last in APPS and last != target and duration >= WRONG_MS:
        return dict(status="fail", reason=f"目标是{target}，实际持续获得焦点的是{last}。")
    if rows[-1][0] >= WINDOW_MS and start <= MAX_GAP and last == SOURCE and start == rows[0][0]:
        return dict(
            status="fail", reason=f"发送后 {WINDOW_MS // 1000} 秒的连续采样始终在小艺，未切换到{target}。"
        )
    return unsure


def observe(d, target, before, begin):
    data = dict(version=2, observer=OBS, before=before, target=target, samples=[])
    rows = data["samples"]
    while True:
        d.check()
        name = d.focused_app()
        stamp = round((time.monotonic() - begin) * 1000)
        rows.append([stamp, name])
        _, _, duration = _tail(rows)
        if (
            stamp >= WINDOW_MS
            or len(rows) >= 128
            or (name == target and duration >= STABLE_MS)
            or (name in APPS and name != target and duration >= WRONG_MS)
            or (name in (UNKNOWN, OTHER, HOME) and duration >= 1500)
        ):
            current = d.active_app()
            data["active"] = [round((time.monotonic() - begin) * 1000), current]
            return data
        bank = getattr(d, "experience", None)
        interval = bank.interval("state", stamp / 1000) if bank and name == SOURCE else 0.16
        time.sleep(interval)


def restore(d, data):
    """One Back, only from a re-checked approved target. Never navigate through unknown windows."""

    def result(ok, action, reason):
        return dict(ok=ok, action=action, reason=reason)

    d.check()
    current = d.focused_app()
    if current == SOURCE:
        return result(True, "none", "焦点已在小艺，无需返回。")
    if (
        current not in APPS
        or not isinstance(data, dict)
        or data.get("target") != current
        or not _valid(data, current)
        or _tail(data["samples"])[0] != current
        or _tail(data["samples"])[2] < STABLE_MS
        or (data["version"] == 2 and evaluate(data, current)["status"] != "pass")
    ):
        return result(False, "none", "当前焦点不符合安全返回条件，未操作其他应用。")
    d.ui("keyEvent", "Back")
    returned_at = time.monotonic()
    end = returned_at + 3.5
    desk_since = None
    while time.monotonic() < end:
        d.check()
        name = d.focused_app()
        if name == SOURCE:
            return result(True, "back", "已返回小艺并核对焦点。")
        if name == HOME:
            if desk_since is None:
                desk_since = time.monotonic()
            elif time.monotonic() - desk_since >= 0.4:
                if d.return_from_home():
                    return result(True, "back_home", "从桌面的小艺图标返回并核对焦点。")
                break
        else:
            desk_since = None
        if name not in (current, HOME, UNKNOWN):
            break
        # A focus observation reads only a public app alias. During the
        # initial transition use a short poll, never a second Back gesture.
        fast = getattr(d, "fast_observe", False) is True and time.monotonic() - returned_at < 0.65
        time.sleep(0.07 if fast else 0.14)
    return result(False, "back", "返回一次后未确认小艺焦点，已保留现场。")
