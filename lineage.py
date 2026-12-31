"""Local correspondence is separate from the request's edit contract.

A matching patch is evidence of shared visual content, not proof of server
state or an unchanged background. No embeddings, downloads or stored crops.
"""

import numpy as np
from PIL import Image

import quality

SIDE = 144
RADIUS = 7
SEARCH = 14
PATCH = 2 * RADIUS + 1


def _sample(im):
    rgb = np.asarray(im.convert("RGB").resize((SIDE, SIDE), Image.Resampling.LANCZOS), dtype=np.float32)
    return rgb, np.asarray(Image.fromarray(rgb.astype(np.uint8)).convert("L"), dtype=np.float32)


def _peaks(a, b):
    """Compare textured regions using zero-mean normalized cross correlation."""
    # A stripe or blank sky cannot locate an object in two dimensions.
    row, col = np.gradient(a)
    window = np.lib.stride_tricks.sliding_window_view(b, (PATCH, PATCH))
    seen = set()
    chosen = []
    possible = 0
    for y in range(12, SIDE - 10, 12):
        for x in range(12, SIDE - 10, 12):
            yi, xi = y - RADIUS, x - RADIUS
            sl = np.s_[yi : yi + PATCH, xi : xi + PATCH]
            patch = a[sl]
            signal = patch - patch.mean()
            strength = float(np.sqrt((signal * signal).sum()))
            if strength < 9 * PATCH:
                continue
            sy, sx = row[sl], col[sl]
            xx = float((sx * sx).mean())
            xy = float((sx * sy).mean())
            yy = float((sy * sy).mean())
            if (xx * yy - xy * xy) < 0.035 * (xx + yy) ** 2:
                continue
            possible += 1
            y0 = max(0, yi - SEARCH)
            x0 = max(0, xi - SEARCH)
            v = window[y0 : yi + SEARCH + 1, x0 : xi + SEARCH + 1]
            dev = v - v.mean((2, 3), keepdims=True)
            norm = np.sqrt(np.einsum("ijkl,ijkl->ij", dev, dev))
            scores = np.einsum("ijkl,kl->ij", dev, signal) / (strength * np.maximum(norm, 5 * PATCH))
            my, mx = np.unravel_index(np.argmax(scores), scores.shape)
            score = float(scores[my, mx])
            if score < 0.88:
                continue
            scores[max(0, my - 4) : my + 5, max(0, mx - 4) : mx + 5] = -2
            if score - float(scores.max()) < 0.055:
                continue
            tx, ty = x0 + mx + RADIUS, y0 + my + RADIUS
            pos = (int(tx // 7), int(ty // 7))
            if pos in seen:
                continue
            seen.add(pos)
            chosen.append((int(3 * (y // 48) + x // 48 + 1), int(tx - x), int(ty - y)))
    # Disallow isolated matches even if they have a large correlation.
    stable = [c for c in chosen if sum(max(abs(c[1] - o[1]), abs(c[2] - o[2])) <= 3 for o in chosen) >= 3]
    zones = sorted({z for z, _, _ in stable})
    return {"features": possible, "matches": len(stable), "zones": zones}


def _support(data):
    return data["matches"] >= 6 and len(data["zones"]) >= 3 and data["matches"] >= data["features"] * 0.15


def compare(src, out, mode):
    """Assess shared detail, not subject labels. Geometric edits also require preservation."""
    result = dict(content="uncertain", conflict=False, reason="局部细节不足以独立确认两张图的关联。")
    if min(*src.size, *out.size) < 180:
        return result
    expected = quality.aligned(src, mode)
    if abs(expected.width * out.height / (expected.height * out.width) - 1) > 0.055:
        # An unchanged landscape image can still be the same source even when
        # the requested quarter-turn would have been portrait.
        if mode in ("left90", "right90"):
            return compare(src, out, "review")
        return result
    colors, reference = _sample(expected)
    actual, target = _sample(out)
    aligned = _peaks(reference, target)
    geometric = mode in quality.TRANSFORMS
    other = None
    if (
        geometric
        and not _support(aligned)
        and abs(src.width * out.height / (src.height * out.width) - 1) <= 0.055
    ):
        other = _peaks(_sample(src)[1], target)
    match = other if other and _support(other) else aligned
    result.update(match, alignment="original" if match is other or not geometric else mode)
    if _support(match):
        result.update(
            content="supported",
            reason=f"有 {match['matches']} 处纹理对应，分布在九宫格中的 {len(match['zones'])} 个区域。",
        )
    if geometric:
        # Downsample first and discard the outer border to tolerate preview and antialiasing noise.
        # A nearby strong correspondence never excuses a large region that was replaced.
        a = colors[9:-9, 9:-9]
        b = actual[9:-9, 9:-9]
        delta = np.abs(a - b).mean(axis=2)
        changed = delta > 36
        fraction = changed.mean()
        density = changed.reshape(3, 42, 3, 42).mean((1, 3))
        result.update(
            changed_fraction=round(float(fraction), 4),
            changed_cells=[round(float(t), 4) for t in density.flat],
        )
        if fraction > 0.055 and density.max() > 0.32 and _support(aligned):
            result["conflict"] = True
            result["reason"] += (
                f"按要求对齐后，内部仍有 {fraction:.1%} 的像素存在明显色差，未保留整幅画面。"
            )
    return result
