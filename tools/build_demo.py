"""Build a private-data-free, script-free sample from the actual local evaluators."""

import base64
import html
import io
import sys
from pathlib import Path

from PIL import Image, ImageOps

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import cloud
import quality
from reporting import STATUS

ROOT = Path(__file__).resolve().parents[1]


def encode(im):
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def verdict(result):
    status = result["status"]
    return (
        f'<div class="verdict {status}"><b>{STATUS[status]}</b>'
        f"<span>{html.escape(result['reason'])}</span></div>"
    )


def choices(name, rows):
    buttons, labels, cards, styles = [], [], [], []
    for i, (title, body) in enumerate(rows):
        key = name + str(i)
        buttons.append(
            f'<input type="radio" name="{name}" id="{key}" aria-controls="{key}-panel"'
            + (" checked" if i == 0 else "")
            + ">"
        )
        labels.append(f'<label for="{key}">{title}</label>')
        cards.append(f'<div class="panel" id="{key}-panel">{body}</div>')
        styles.append(f"#{key}:checked ~ #{key}-panel {{display:block}}")
        styles.append(f"#{key}:checked ~ div label[for={key}] {{background:#076c58;color:white}}")
        styles.append(f"#{key}:focus-visible ~ div label[for={key}] {{outline:3px solid #86cbbd}}")
    return (
        "".join(buttons) + '<div class="switch">' + "".join(labels) + "</div>" + "".join(cards),
        "\n".join(styles),
    )


def text_demo():
    rows = []
    for title, mode in [("包含答案", "contains"), ("只能有数字", "exact")]:
        answer = "43。需要我解释一下怎么算的吗？"
        turn = {"prompt": "16 加 27 等于多少？", "answer": answer}
        result = cloud.judge("", [], turn, mode, "43")
        assert result["status"] == ("pass" if mode == "contains" else "fail")
        goal = "回复中包含 43 即可。" if mode == "contains" else "只允许回复 43，不加其他文字。"
        rows.append(
            (
                title,
                '<p class="rule">'
                + goal
                + '</p><div class="answer"><small>模拟回复</small><p>'
                + answer
                + "</p></div>"
                + verdict(result),
            )
        )
    return choices("text", rows)


def image_demo():
    # Asymmetric synthetic calibration target. No camera roll or run paths.
    src = Image.new("RGB", (540, 324), "#f4ebd7")
    for color, box in [
        ("#103f48", (40, 35, 169, 289)),
        ("#208c83", (184, 35, 295, 197)),
        ("#e99446", (310, 35, 500, 197)),
        ("#e6bd58", (184, 212, 406, 289)),
        ("#934232", (421, 212, 500, 289)),
    ]:
        src.paste(color, box)
    rows = []
    for title, out, expected in [
        ("已翻转", ImageOps.mirror(src), "pass"),
        ("原图返回", src, "fail"),
        ("未加载", Image.new("RGB", src.size, "#e4e9eb"), "review"),
    ]:
        result = quality.analyze(src, out, "flip")
        assert result["status"] == expected
        metrics = result["metrics"]
        evidence = (
            f"镜像相关性 {metrics['mirror']:.2f}　·　原图相关性 {metrics['correlation']:.2f}"
            if expected != "review"
            else "预览为纯色，缺少可比对的结构"
        )
        pair = f'<div class="pair"><figure><img src="{encode(src)}" alt="输入色卡"><figcaption>输入色卡</figcaption></figure><figure><img src="{encode(out)}" alt="模拟返回的色卡"><figcaption>模拟结果</figcaption></figure></div>'
        rows.append((title, pair + verdict(result) + '<p class="evidence">' + evidence + "</p>"))
    return choices("pic", rows)


def build():
    answers, astyle = text_demo()
    pictures, pstyle = image_demo()
    template = (ROOT / "tools" / "demo.template.html").read_text(encoding="utf-8")
    return (
        template.replace("<!--text-->", answers)
        .replace("<!--pic-->", pictures)
        .replace("/*controls*/", astyle + "\n" + pstyle)
    )


if __name__ == "__main__":
    (ROOT / "examples" / "demo.html").write_text(build(), encoding="utf-8")
