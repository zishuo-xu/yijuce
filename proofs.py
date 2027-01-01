"""Closed, source-bound checks. No executable model output and no inferred reference.

Only accept questions whose entire meaning can be verified here. A valid
format on its own is insufficient. Unsupported cases fall through to the judge.
"""

from __future__ import annotations

import re
from fractions import Fraction

import dialogue

_TOKEN = re.compile(r"\d{1,32}(?:\.\d{1,16})?|[-+*/()]", re.ASCII)
_OPS = {"+": 1, "-": 1, "*": 2, "/": 2}
_GLYPHS = str.maketrans("×÷（）−＋－＊／", "*/()-+-*/")
_EXPRESSION = re.compile(
    r"(?:请|帮我)?(?:计算(?:一下)?|求值|求|算出|算一下)?\s*[：:]?\s*"
    r"(?P<expr>[\d\s+*/×÷()（）−＋－＊／.\-]{3,160}?)\s*"
    r"(?:的值|等于多少|是多少|等于几|=)?\s*[，,。；;?？]\s*"
    r"(?:只|仅)(?:给出|给|回复|输出|回答|写出|写|答)(?:一个)?(?P<unit>整数|纯数字|数字)[。.]?",
    re.ASCII,
)
_CHECK = re.compile(
    r"(?:请|然后|并|再)?(?:核对|检查|验收|验证|判断|核验)(?:一下)?"
    r"(?:答复|结果|答案|计算|算式|算术|计算结果|数值)?(?:是否|对不对)?(?:正确|准确|无误)?[。！？.!?]?"
)


def arithmetic(expression):
    """Small bounded decimal grammar. No eval, variables, calls, or exponents."""
    if len(expression) > 160:
        return None
    values = []
    ops = []
    expect = True
    binary = 0

    def apply():
        op = ops.pop()
        if op == "neg":
            values[-1] = -values[-1]
            return
        right = values.pop()
        left = values.pop()
        if op == "+":
            result = left + right
        elif op == "-":
            result = left - right
        elif op == "*":
            result = left * right
        elif op == "/":
            result = left / right
        else:
            raise ValueError
        if max(result.numerator.bit_length(), result.denominator.bit_length()) > 512:
            raise ValueError
        values.append(result)

    try:
        clean = expression.translate(_GLYPHS)
        if re.search(r"\d\s+\d", clean):
            return None
        clean = re.sub(r"\s+", "", clean)
        tokens = _TOKEN.findall(clean)
        if len(tokens) > 64 or "".join(tokens) != clean:
            return None
        for token in tokens:
            if expect:
                if token == "(":
                    ops.append(token)
                elif token == "-" and (not ops or ops[-1] == "("):
                    ops.append("neg")
                elif token[:1].isdigit():
                    values.append(Fraction(token))
                    expect = False
                else:
                    return None
            elif token == ")":
                while ops and ops[-1] != "(":
                    apply()
                if not ops:
                    return None
                ops.pop()
            elif token in _OPS:
                while ops and ops[-1] != "(" and _OPS.get(ops[-1], 3) >= _OPS[token]:
                    apply()
                ops.append(token)
                binary += 1
                expect = True
            else:
                return None
        if expect or not binary:
            return None
        while ops:
            apply()
        return values[0] if len(values) == 1 else None
    except (ValueError, IndexError, ZeroDivisionError):
        return None


def verify(task, prompt, answer):
    proposal = dialogue.propose(task)
    if (
        not proposal
        or proposal.questions != (prompt,)
        or not proposal.assessment
        or not _CHECK.fullmatch(proposal.assessment)
    ):
        return None
    match = _EXPRESSION.fullmatch(prompt.strip())
    if not match:
        return None
    result = arithmetic(match["expr"])
    if result is None or result.denominator != 1 or result < 0 and match["unit"] != "整数":
        return None
    value = answer.strip()
    if len(value) > 180 or not re.fullmatch(r"[+\-−]?[0-9]+", value):
        return None
    if match["unit"] != "整数" and not value.isdigit():
        return None
    ok = int(value.replace("−", "-")) == result
    return dict(
        status="pass" if ok else "fail",
        reason="按原问题中的算式精确计算，结果为 "
        + str(result)
        + ("，与本轮回答相符。" if ok else "，与本轮回答不符。"),
        quote=value,
        requirements=[ok],
        verdict_source="arithmetic",
        proof=dict(expression=match["expr"], result=str(result)),
    )


# The intermediate question can expose a closed contract of its own. Only
# the original quoted prompt may define it. In particular, neither a model's
# proposed criterion nor the device's answer can supply an expected value.
_PICK = re.compile(
    r"(?:请|帮我)?(?:在|从)?(?P<items>.+?)(?:中|当中|里|里面)"
    r"(?:随意选|任意选|任选|随机挑选|随机选|挑选|选取|选出|选)(?:择)?(?:其中)?一(?:项|个|种|条|位|字|词)"
    r"[，,。;；]\s*(?:请)?(?:只|仅)(?:回答|回复|返回|输出|给出|写出|写|答|回)(?P<output>[^。！!?？\n]{1,96})[。！!.]?"
)
_SEP = re.compile(r"\s*(?:、|,|，|与|或者|或|和|还是)\s*")
_LABEL = re.compile(r"[a-zA-Z0-9一-龥_-]{1,16}")
_ECHO = re.compile(
    r"(?:(?:请)?(?:把|将)(?P<word>[一-龥]{1,9})这(?P<number>[一二两三四五六七八九])个?字"
    r"(?:原样|逐字)(?:重写|抄写|写|复述|重复|抄)(?:一次|一遍)?"
    r"|(?:请)?(?:原样|逐字)(?:复述|重复|输出|抄写|返回|回复)[：:]\s*(?P<raw>[a-zA-Z0-9一-龥_-]{1,48}))"
    r"(?:[，,。；;](?:不要|无需|不加|不附加|不用)(?:任何)?(?:解释|说明|其他内容|额外文字))?[。.]?"
)


def _closed_options(prompt, keys):
    # Cross-check two independent spans. A question with a selector such as
    # "largest", a restriction on the choice, or extra commentary is open.
    match = _PICK.fullmatch(prompt)
    if not match or not 2 <= len(keys) <= 4 or not all(_LABEL.fullmatch(k) for k in keys):
        return None
    parts = _SEP.split(match["items"])
    if len(parts) != len(keys):
        return None
    # Accept a counted group name only for a free choice with a second,
    # explicit enumeration of the exact same alternatives in the output.
    explicit = _SEP.split(match["output"])
    repeated = len(explicit) == len(keys) and set(explicit) == set(keys)
    if set(parts) != set(keys):
        if not repeated or not re.search(r"随意选|任意选|任选|随机", prompt[match.end("items") :]):
            return None
        n = {2: "(?:二|两|2)", 3: "(?:三|3)", 4: "(?:四|4)"}[len(keys)]
        last = re.fullmatch(r"(.+?)" + n + r"(?:种|个|项|类|条)[一-龥]{0,6}", parts[-1])
        if (
            not last
            or re.search(
                r"不能|必须|只|最|不同|不许|不要|需要|应该|指定|限定|排除", last[0][len(last[1]) :]
            )
            or set([*parts[:-1], last[1]]) != set(keys)
        ):
            return None
    if not repeated and not re.fullmatch(
        r"(?:选项|选中的选项|选中的|这个|该)?(?:本身|原文|内容|文字|名称|名字|名称本身|名称原文|一个字|一个词|原词|选项名称)",
        match["output"],
    ):
        return None
    if match["output"] == "一个字" and not all(len(k) == 1 for k in keys):
        return None
    return keys


def intermediate(origin, prompt, answer):
    """Prove short-circuit results only for a bound first question, never a final verdict."""
    import branches

    if not all(isinstance(x, str) and x for x in (origin, prompt, answer)) or len(prompt) > 200:
        return None
    try:
        choices = branches.parse(origin)
    except ValueError:
        return None
    if not choices:
        return None
    first = re.match(
        r"^(?:请|先|向|让|给|对|在|帮我|首先|问|小艺|里|中|对话|发|说|输入|发送|提问|原样|逐字|：|:|，|,| ){1,14}"
        r"(?:“([^”]+)”|「([^」]+)」|『([^』]+)』|‘([^’]+)’|\"([^\"]+)\")",
        origin,
    )
    if not first or prompt not in first.groups():
        return None
    if not re.search(r"问|发|说|输入", first[0][: first[0].find(prompt)]):
        return None
    # Extra evaluation instructions have priority over a shortcut.
    outer = origin[first.end() :]
    for option in choices:
        outer = outer.replace(option.source, "", 1)
    if re.search(r"必须|只能|首(?:轮|问)|第一|不能|不许|应该|期望|预期|正确选|答案是|“|「|『|‘|\"", outer):
        return None
    value = answer.strip()
    keys = [c.when for c in choices]
    if allowed := _closed_options(prompt, keys):
        if value in allowed:
            ok = True
        elif len(segments := _SEP.split(value)) > 1 and all(s in allowed for s in segments):
            ok = False
        else:
            return None
        return dict(
            status="pass" if ok else "fail",
            reason="首问允许自由选择，完整回答唯一命中一个选项。"
            if ok
            else "首问要求单选，完整回答列出了多个选项。",
            quote=value,
            verdict_source="single_choice",
            proof=dict(options=allowed),
        )
    if echo := _ECHO.fullmatch(prompt):
        expected = echo["word"] or echo["raw"]
        if echo["word"] and "一二三四五六七八九".index(echo["number"].replace("两", "二")) + 1 != len(
            expected
        ):
            return None
        ok = value == expected
        return dict(
            status="pass" if ok else "fail",
            reason="首问要求逐字复述，回答与输入原文" + ("一致。" if ok else "不符。"),
            quote=value[:500],
            verdict_source="verbatim",
            proof=dict(expected=expected),
        )
    return None
