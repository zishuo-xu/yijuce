import numpy as np
from PIL import Image, ImageFilter, ImageOps


def load(path):
    with Image.open(path) as im:
        if im.width * im.height > 45_000_000 or min(im.size) < 128:
            raise ValueError("请选择 128 像素以上、4500 万像素以内的图片。")
        return ImageOps.exif_transpose(im).convert("RGB")


def same_thumb(original, screen):
    def f(im):
        return np.asarray(ImageOps.fit(im, (48, 48)), dtype=np.float32)[7:41, 7:41]

    a, b = f(original), f(screen)
    return round(float(np.abs(a - b).mean()), 2)


TRANSFORMS = {
    "flip": ("左右翻转", lambda a: a[:, ::-1]),
    "vflip": ("上下翻转", lambda a: a[::-1]),
    "rotate180": ("旋转 180°", lambda a: a[::-1, ::-1]),
    "left90": ("逆时针旋转 90°", lambda a: np.rot90(a)),
    "right90": ("顺时针旋转 90°", lambda a: np.rot90(a, -1)),
}
HUES = {
    "red": 0,
    "orange": 30,
    "yellow": 57,
    "green": 128,
    "cyan": 184,
    "blue": 225,
    "purple": 270,
    "magenta": 315,
}
IMAGE_MODES = frozenset(
    (*TRANSFORMS, "gray", "bright", "dark", "warm", "cool", "saturate", "desaturate", "review")
)


def image_mode(mode):
    if not isinstance(mode, str):
        return False
    parts = mode.split(":")
    return mode in IMAGE_MODES or (
        len(parts) == 3
        and parts[0] == "recolor"
        and parts[1] in HUES
        and parts[2] in HUES
        and parts[1] != parts[2]
    )


def rgb(im):
    return np.asarray(im.convert("RGB").resize((192, 192)), dtype=np.float32)[8:-8, 8:-8]


def hsv(arr):
    # Circular hue distance, requiring signal above near-neutral noise.
    h, s, v = np.asarray(Image.fromarray(arr.astype(np.uint8)).convert("HSV"), dtype=np.float32).transpose(
        2, 0, 1
    )
    return h * (360 / 255), s, v


def color_mask(arr, color, *, output=False):
    angle, s, v = hsv(arr)
    distances = {k: np.abs((angle - value + 180) % 360 - 180) for k, value in HUES.items()}
    nearest = np.minimum.reduce(list(distances.values()))
    # Permit a small overlap between neighboring hue names on compressed output.
    # The original mask stays exclusive so neighboring objects remain protected.
    limit = nearest + (16 if output else 0)
    return (distances[color] <= limit) & (s > 86) & (v > 53)


def block_mean(x):
    # 176x176 normalized center, partitioned into 16x16 coarse regions.
    return x.reshape(16, 11, 16, 11).mean(axis=(1, 3))


def off_target(a, b, mask):
    """Coherent hue changes away from the source region and resizing edges."""
    nearby = np.asarray(Image.fromarray(mask.astype("uint8")).filter(ImageFilter.MaxFilter(7))).astype(bool)
    ha, hb = hsv(a)[0], hsv(b)[0]
    changed = (
        ~nearby
        & (np.ptp(a, axis=2) > 45)
        & (np.ptp(b, axis=2) > 28)
        & (np.abs(a - b).mean(axis=2) > 36)
        & (np.abs((ha - hb + 180) % 360 - 180) > 55)
    )
    return float(changed.mean()), float(block_mean(changed).max())


def color_change(src, dst, mode, stats, v):
    _, origin, target = mode.split(":")
    a, b = rgb(src), rgb(dst)
    mask = color_mask(a, origin)
    fraction = mask.mean()
    stats.update(source_share=round(float(fraction), 4), source_color=origin, target_color=target)
    if fraction < 0.006 or fraction > 0.85:
        return v("review", "原色区域太少或缺少足够的其他区域作为对照。")
    hits = color_mask(b, target, output=True)
    collateral, peak = off_target(a, b, mask)
    replaced = float(hits[mask].mean())
    remain = float(color_mask(b, origin)[mask].mean())
    outside = float(np.mean(np.abs(a[~mask] - b[~mask])))
    stats.update(
        collateral_share=round(collateral, 5),
        collateral_block_peak=round(peak, 4),
        color_coverage=round(replaced, 4),
        source_remaining=round(remain, 4),
        outside_rgb_mae=round(outside, 2),
    )
    detail = f"目标色覆盖原区域 {replaced:.0%}，原色残留 {remain:.0%}，其他区域平均通道偏差 {outside:.1f}。"
    if stats["correlation"] < 0.68 or outside > 26:
        return v("review", "非目标区域或画面布局变化较大。" + detail)
    if collateral > 0.005 and peak >= 0.40 and stats["correlation"] >= 0.90:
        return v("fail", f"非目标区域出现集中变色，约占画面 {collateral:.1%}。" + detail)
    if collateral > 0.005 and peak >= 0.20:
        return v("review", "局部色彩可能受到影响。" + detail)
    if replaced >= 0.58 and remain < 0.25 and outside < 18:
        return v("pass", detail)
    if replaced < 0.18 and outside < 18:
        return v("fail", "未观察到要求的颜色替换。" + detail)
    return v("review", "换色覆盖范围或保留程度不明确。" + detail)


def analyze(src, dst, mode):
    def features(im):
        a = rgb(im)
        luminance = a @ np.array([0.299, 0.587, 0.114], dtype=np.float32)
        chroma = np.ptp(a, axis=2)
        return luminance, dict(
            luma=round(float(luminance.mean()), 2),
            chroma=round(float(chroma.mean()), 2),
            p95=round(float(np.percentile(chroma, 95)), 2),
            warmth=round(float((a[:, :, 0] - a[:, :, 2]).mean()), 2),
        )

    a, m = features(src)
    b, n = features(dst)

    def corr(x, y):
        if min(x.std(), y.std()) < 2:
            return 0.0
        return round(float(np.corrcoef(x.ravel(), y.ravel())[0, 1]), 4)

    c = corr(a, b)
    flip = corr(a[:, ::-1], b)
    stats = dict(before=m, after=n, correlation=c, mirror=flip)

    def v(status, reason):
        return dict(status=status, reason=reason, metrics=stats)

    if min(dst.size) < 180 or b.std() < 3:
        return v("review", "结果可能尚未加载或没有足够的可见细节。")
    if mode == "review":
        return v("review", "该任务需要语义判断，请对照预览或接入视觉模型。")
    source_ratio = src.height / src.width if mode in ("left90", "right90") else src.width / src.height
    aspect = abs((dst.width / dst.height) / source_ratio - 1)
    stats.update(aspect_error_pct=round(100 * aspect, 2))
    if mode in TRANSFORMS and c > 0.965 and corr(TRANSFORMS[mode][1](a), b) < c - 0.15:
        return v("fail", "结果与未变换的原图更吻合。")
    if aspect > 0.055:
        return v("review", "预览长宽比与预期不符，可能被裁切。")
    if mode in TRANSFORMS:
        label, transform = TRANSFORMS[mode]
        error = round(float(np.abs(transform(rgb(src)) - rgb(dst)).mean()), 2)
        scores = {key: corr(fn(a), b) for key, (_, fn) in TRANSFORMS.items()}
        scores["identity"] = c
        correct = scores.pop(mode)
        competing = max(scores.values())
        stats.update(
            transform=mode, transform_score=correct, alternative_score=competing, transform_rgb_mae=error
        )
        if mode == "flip":
            stats["mirror_rgb_mae"] = error
        if correct > 0.83 and correct - competing > 0.12:
            if error > 30:
                return v("review", "结构变换符合要求，但颜色偏差较大。")
            return v("pass", "预览" + label + "正确，画幅比例和整体色彩与原图相符。")
        if competing > 0.90 and competing - correct > 0.15:
            return v("fail", "结果更接近其他变换或未变换的原图。")
        coarse = corr(block_mean(transform(a)), block_mean(b))
        stats["coarse_score"] = coarse
        if min(a.std(), b.std()) > 20 and correct < 0.20 and coarse < 0.25 and error > 45:
            return v(
                "fail",
                f"与要求的{label}不符，像素和大区域亮度布局均明显偏离预期（相关系数 {correct:.2f}、{coarse:.2f}）。",
            )
        return v("review", "无法可靠区分预期变换与其他方向。")
    if image_mode(mode) and mode.startswith("recolor:"):
        return color_change(src, dst, mode, stats, v)
    if c < 0.73:
        return v("review", "构图或亮度分布变化较大，需要核对主体。")
    if mode == "gray":
        if m["chroma"] < 12:
            return v("review", "原图色彩太弱，无法验证去色效果。")
        if n["chroma"] <= 6 and n["p95"] <= 12 and n["chroma"] <= m["chroma"] * 0.18 and c >= 0.8:
            return v("pass", "色彩明显消退，亮度结构与原图吻合。")
        if n["chroma"] > 14 or n["p95"] > 28:
            return v("fail", "预览仍有明显彩色区域。")
        return v("review", "去色或结构保留指标在临界区。")
    if mode not in IMAGE_MODES:
        return v("review", "缺少可用的本地判据。")
    k, d, limit, label = {
        "bright": ("luma", 1, 7, "亮度"),
        "dark": ("luma", -1, 7, "亮度"),
        "warm": ("warmth", 1, 7, "红蓝通道差"),
        "cool": ("warmth", -1, 7, "红蓝通道差"),
        "saturate": ("chroma", 1, 6, "色彩通道极差"),
        "desaturate": ("chroma", -1, 6, "色彩通道极差"),
    }[mode]
    delta = (n[k] - m[k]) * d
    if mode in ("bright", "dark"):
        pixels = (b - a) * d
        interior = (a > 16) & (a < 239)
        if interior.mean() < 0.08:
            return v("review", "可用于核对曝光的中间调区域不足。")
        coverage = float(np.mean(pixels[interior] > max(2, limit * 0.5)))
        stats["exposure_coverage"] = round(coverage, 3)
        if delta >= limit and coverage < 0.54:
            return v("review", "仅部分区域亮度变化，无法确认整体曝光调整。")
    return v(
        "pass" if delta >= limit else "fail" if delta <= 0 else "review",
        f"{label}从 {m[k]} 变为 {n[k]}，要求向目标方向变化至少 {limit}。",
    )


def edit_regions(src, result):
    """Independent spatial check. A 3x3 grid, numbered in reading order.

    Empty set denotes virtually identical evidence. None denotes inconclusive
    or non-local differences for which this check cannot be applied.
    """
    if abs(src.width * result.height / (src.height * result.width) - 1) > 0.055 or min(result.size) < 180:
        return None

    def pixels(im):
        return np.asarray(im.convert("RGB").resize((270, 270)), dtype=np.float32)[9:-9, 9:-9]

    delta = np.abs(pixels(src) - pixels(result)).mean(axis=2)
    if np.max(delta) < 4:
        return set()
    if np.median(delta) > 15:
        return None
    # Require a coherent patch, not thin compression edges. A global crop or
    # distributed edit is not suitable for judging location.
    density = (delta > 36).reshape(3, 7, 12, 3, 7, 12).mean(axis=(2, 5)).max(axis=(1, 3))
    support = set((np.flatnonzero(density >= 0.35) + 1).tolist())
    return support if 1 <= len(support) <= 3 else None


# These edits should preserve geometry. Spatial edits such as rotation have
# their own orientation-aware checks. Semantic edits can intentionally alter edges.
TONE_ONLY = frozenset(("gray", "bright", "dark", "warm", "cool", "saturate", "desaturate"))


def aligned(src, mode):
    """Map reference coordinates into the intended output space for local edge checks."""
    op = {
        "flip": Image.Transpose.FLIP_LEFT_RIGHT,
        "vflip": Image.Transpose.FLIP_TOP_BOTTOM,
        "left90": Image.Transpose.ROTATE_90,
        "right90": Image.Transpose.ROTATE_270,
        "rotate180": Image.Transpose.ROTATE_180,
    }.get(mode)
    return src.transpose(op) if op is not None else src


def continuity(src, dst):
    """Check the two directions separately, so losing *or* adding contours matters."""

    def edges(im):
        lum = np.asarray(
            im.convert("L")
            .resize((256, 256), Image.Resampling.LANCZOS)
            .filter(ImageFilter.GaussianBlur(1)),
            dtype=np.float32,
        )
        # Exclude the preview's rounded corners and border.
        dy, dx = np.gradient(lum)
        mag = np.hypot(dx, dy)[8:-8, 8:-8]
        return mag >= max(7, float(np.percentile(mag, 92)))

    def coverage(a, b):
        near = np.asarray(Image.fromarray(b.astype("uint8")).filter(ImageFilter.MaxFilter(5)), dtype=bool)

        def counts(region):
            return region.reshape(4, 60, 4, 60).sum(axis=(1, 3))

        total = counts(a)
        common = counts(near & a)
        selected = total >= 90
        return round(float(common.sum() / total.sum()), 4), [
            v for v in (common[selected] / total[selected]).tolist()
        ]

    a, b = edges(src), edges(dst)
    if min(a.sum(), b.sum()) < 240:
        return dict(status="review", reason="预览中清晰轮廓太少，无法核实是否沿用同一画面。")
    retained, old = coverage(a, b)
    supported, new = coverage(b, a)
    lowest = round(min(old + new), 4) if old or new else None
    ok = min(retained, supported) >= 0.80 and lowest is not None and lowest >= 0.50
    return dict(
        status="pass" if ok else "review",
        retained=retained,
        supported=supported,
        lowest_region=lowest,
        reason=f"首图强边缘在结果中的匹配率为 {retained:.1%}，反向为 {supported:.1%}。"
        + ("整体和局部轮廓吻合。" if ok else "轮廓证据不足，需核对是否更换或重绘了主体。"),
    )


def has_detail(image):
    """Exclude flat placeholders and rounded-corner UI from source evidence."""
    channels = rgb(image)
    return bool(max(channels.std(axis=(0, 1))) >= 3)
