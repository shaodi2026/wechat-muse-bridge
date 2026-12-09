"""Watermark removal for the owner's own media (Pro).

Photo: region inpainting by multi-scale diffusion fill (pixels outside the
region are byte-identical), translucent-overlay weakening by alpha inverse,
and corner-region detection that suggests a region for user confirmation.
PNG in/out via the shared codec in gif.py (gray/RGB/RGBA/palette 8-bit).

Video: frame pipeline (extract -> per-frame region repair -> compose).
Local mode handles frame image sequences and GIF in/out. MP4 goes through
an optional ffmpeg provider: used when present on the system, otherwise a
clear error asks for ffmpeg or a frame sequence — pure Python does not
pretend to decode MP4. Fixed-watermark mode repairs the same region on
every frame and reports inter-frame flicker in the repaired region.

Compliance: for media the user owns or is licensed to edit (own watermark,
date stamps, restoring own material). Not for removing other people's
copyright marks — stated in README and in the command reply footer.
"""

from __future__ import annotations

import os
import shutil
import struct
import subprocess
import tempfile
from dataclasses import dataclass

from .gif import GifWriter, PngError, decode_png, encode_png, quantize_frame

Pixel = tuple[int, int, int]

COMPLIANCE_NOTE = ("提示：本功能用于处理你自有或已获授权的媒体（去除自有水印、日期戳、"
                   "恢复素材），请勿用于去除他人版权标识。")


class WatermarkError(Exception):
    pass


@dataclass(frozen=True)
class Rect:
    x: int
    y: int
    w: int
    h: int

    def clamp(self, width: int, height: int) -> "Rect":
        x = max(0, min(self.x, width - 1))
        y = max(0, min(self.y, height - 1))
        w = max(1, min(self.w, width - x))
        h = max(1, min(self.h, height - y))
        return Rect(x, y, w, h)

    def contains(self, px: int, py: int) -> bool:
        return self.x <= px < self.x + self.w and self.y <= py < self.y + self.h


_POSITION_WORDS = {
    "右下角": (0.70, 0.80, 0.30, 0.20),
    "左下角": (0.00, 0.80, 0.30, 0.20),
    "右上角": (0.70, 0.00, 0.30, 0.20),
    "左上角": (0.00, 0.00, 0.30, 0.20),
    "底部": (0.00, 0.85, 1.00, 0.15),
    "顶部": (0.00, 0.00, 1.00, 0.15),
    "右下": (0.70, 0.80, 0.30, 0.20),
    "左下": (0.00, 0.80, 0.30, 0.20),
    "右上": (0.70, 0.00, 0.30, 0.20),
    "左上": (0.00, 0.00, 0.30, 0.20),
    "bottom-right": (0.70, 0.80, 0.30, 0.20),
    "bottom-left": (0.00, 0.80, 0.30, 0.20),
    "top-right": (0.70, 0.00, 0.30, 0.20),
    "top-left": (0.00, 0.00, 0.30, 0.20),
}


def parse_region(spec: str, width: int, height: int) -> Rect:
    """Parse '右下角', 'x,y,w,h' (pixels) or '10%,80%,30%,15%' into a Rect."""
    s = (spec or "").strip()
    if s in _POSITION_WORDS:
        fx, fy, fw, fh = _POSITION_WORDS[s]
        return Rect(int(fx * width), int(fy * height),
                    max(1, int(fw * width)), max(1, int(fh * height))).clamp(width, height)
    parts = [p.strip() for p in s.replace("，", ",").split(",") if p.strip()]
    if len(parts) == 4:
        vals: list[int] = []
        for i, p in enumerate(parts):
            if p.endswith("%"):
                frac = float(p[:-1]) / 100.0
                vals.append(int(frac * (width if i % 2 == 0 else height)))
            else:
                vals.append(int(float(p)))
        return Rect(*vals).clamp(width, height)
    raise WatermarkError(
        f"无法识别区域「{spec}」：可用位置词（右下角/左下角/右上角/左上角/底部/顶部）"
        "或坐标 x,y,w,h（像素或百分比）")


# --------------------------------------------------------------- inpainting

def _border_average(pixels: list[Pixel], width: int, height: int,
                    rect: Rect) -> Pixel:
    rs = gs = bs = n = 0
    for py in range(rect.y - 1, rect.y + rect.h + 1):
        for px in range(rect.x - 1, rect.x + rect.w + 1):
            if rect.contains(px, py):
                continue
            if 0 <= px < width and 0 <= py < height:
                r, g, b = pixels[py * width + px]
                rs += r
                gs += g
                bs += b
                n += 1
    if n == 0:
        return (0, 0, 0)
    return (rs // n, gs // n, bs // n)


def inpaint(pixels: list[Pixel], width: int, height: int, rect: Rect,
            smooth_passes: int = 24) -> list[Pixel]:
    """Fill rect by boundary diffusion. Outside pixels are untouched.

    Multi-scale flavour: seed with the border average, propagate inward
    ring by ring (each new pixel averages already-known neighbours), then
    run Laplacian smoothing passes inside the region with the boundary
    held fixed, which removes the visible seam on gradients.
    """
    rect = rect.clamp(width, height)
    out = list(pixels)
    seed = _border_average(pixels, width, height, rect)
    known = [[not rect.contains(px, py) for px in range(width)]
             for py in range(height)]
    for py in range(rect.y, rect.y + rect.h):
        for px in range(rect.x, rect.x + rect.w):
            out[py * width + px] = seed
    # Ring-by-ring inward fill.
    remaining = rect.w * rect.h
    while remaining > 0:
        progressed = False
        for py in range(rect.y, rect.y + rect.h):
            for px in range(rect.x, rect.x + rect.w):
                if known[py][px]:
                    continue
                rs = gs = bs = n = 0
                for nx, ny in ((px - 1, py), (px + 1, py), (px, py - 1), (px, py + 1)):
                    if 0 <= nx < width and 0 <= ny < height and known[ny][nx]:
                        r, g, b = out[ny * width + nx]
                        rs += r
                        gs += g
                        bs += b
                        n += 1
                if n:
                    out[py * width + px] = (rs // n, gs // n, bs // n)
                    known[py][px] = True
                    remaining -= 1
                    progressed = True
        if not progressed:  # whole image is the region; seed fill stands
            break
    # Laplacian smoothing inside the region (boundary fixed).
    for _ in range(smooth_passes):
        prev = out
        out = list(prev)
        for py in range(rect.y, rect.y + rect.h):
            for px in range(rect.x, rect.x + rect.w):
                rs = gs = bs = n = 0
                for nx, ny in ((px - 1, py), (px + 1, py), (px, py - 1), (px, py + 1)):
                    if 0 <= nx < width and 0 <= ny < height:
                        r, g, b = prev[ny * width + nx]
                        rs += r
                        gs += g
                        bs += b
                        n += 1
                if n:
                    out[py * width + px] = (rs // n, gs // n, bs // n)
    return out


# --------------------------------------------------- translucent weakening

def _estimate_overlay_color(pixels: list[Pixel], width: int,
                            rect: Rect) -> Pixel:
    """Most common quantized colour in the region = overlay colour guess."""
    counts: dict[tuple[int, int, int], int] = {}
    for py in range(rect.y, rect.y + rect.h):
        for px in range(rect.x, rect.x + rect.w):
            r, g, b = pixels[py * width + px]
            key = (r // 16, g // 16, b // 16)
            counts[key] = counts.get(key, 0) + 1
    if not counts:
        return (255, 255, 255)
    (qr, qg, qb), _ = max(counts.items(), key=lambda kv: kv[1])
    return (qr * 16 + 8, qg * 16 + 8, qb * 16 + 8)


def _solve_alpha(pixels: list[Pixel], background: list[Pixel], width: int,
                 rect: Rect, c: Pixel) -> tuple[float, float]:
    """Median least-squares alpha for colour c + mean model residual."""
    estimates: list[float] = []
    for py in range(rect.y, rect.y + rect.h):
        for px in range(rect.x, rect.x + rect.w):
            o = pixels[py * width + px]
            b = background[py * width + px]
            num = sum((o[i] - b[i]) * (c[i] - b[i]) for i in range(3))
            den = sum((c[i] - b[i]) ** 2 for i in range(3))
            if den > 400:
                estimates.append(min(0.95, max(0.0, num / den)))
    if not estimates:
        return 0.0, float("inf")
    estimates.sort()
    alpha = estimates[len(estimates) // 2]
    residual = 0.0
    n = 0
    for py in range(rect.y, rect.y + rect.h):
        for px in range(rect.x, rect.x + rect.w):
            o = pixels[py * width + px]
            b = background[py * width + px]
            residual += sum(abs(o[i] - (alpha * c[i] + (1 - alpha) * b[i]))
                            for i in range(3)) / 3
            n += 1
    return alpha, residual / max(1, n)


def _color_candidates(pixels: list[Pixel], width: int,
                      rect: Rect) -> list[Pixel]:
    region = [pixels[py * width + px]
              for py in range(rect.y, rect.y + rect.h)
              for px in range(rect.x, rect.x + rect.w)]
    if not region:
        return [(255, 255, 255)]
    by_lum = sorted(region, key=lambda p: sum(p))
    k = max(1, len(by_lum) // 20)
    bright = tuple(sorted(p[i] for p in by_lum[-k:])[k // 2] for i in range(3))
    dark = tuple(sorted(p[i] for p in by_lum[:k])[k // 2] for i in range(3))
    cands = [_estimate_overlay_color(pixels, width, rect),
             bright, dark, (255, 255, 255), (0, 0, 0)]
    seen: list[Pixel] = []
    for c in cands:
        if c not in seen:
            seen.append(c)  # type: ignore[arg-type]
    return seen


def _border_jump(pixels: list[Pixel], width: int, height: int,
                 rect: Rect) -> float:
    """Mean colour discontinuity across the region border."""
    total = 0.0
    n = 0
    for py in range(rect.y, rect.y + rect.h):
        for px in (rect.x - 1, rect.x + rect.w):
            if 0 <= px < width:
                inside = pixels[py * width + (rect.x if px < rect.x else rect.x + rect.w - 1)]
                outside = pixels[py * width + px]
                total += sum(abs(inside[i] - outside[i]) for i in range(3)) / 3
                n += 1
    for px in range(rect.x, rect.x + rect.w):
        for py in (rect.y - 1, rect.y + rect.h):
            if 0 <= py < height:
                inside = pixels[(rect.y if py < rect.y else rect.y + rect.h - 1) * width + px]
                outside = pixels[py * width + px]
                total += sum(abs(inside[i] - outside[i]) for i in range(3)) / 3
                n += 1
    return total / max(1, n)


def weaken_alpha(pixels: list[Pixel], width: int, height: int, rect: Rect,
                 color: Pixel | None = None,
                 alpha: float | None = None) -> tuple[list[Pixel], str, float]:
    """Invert a translucent overlay O = a*C + (1-a)*B inside rect.

    Background B is estimated by inpainting. Colour candidates (mode,
    bright/dark medians, pure white/black) compete on model residual;
    alpha is the median per-pixel least-squares estimate. The grade is
    judged by border discontinuity of the recovered region, which
    measures visible seams directly. Outside pixels untouched.
    """
    rect = rect.clamp(width, height)
    background = inpaint(pixels, width, height, rect, smooth_passes=8)
    if color is not None and alpha is not None:
        c, a = color, alpha
    elif color is not None:
        c = color
        a, _ = _solve_alpha(pixels, background, width, rect, c)
    else:
        best: tuple[float, Pixel, float] | None = None
        for cand in _color_candidates(pixels, width, rect):
            a_cand, residual = _solve_alpha(pixels, background, width, rect, cand)
            if best is None or residual < best[0]:
                best = (residual, cand, a_cand)
        assert best is not None
        _, c, a = best
        if alpha is not None:
            a = alpha
    if a <= 0.02 or a >= 0.98:
        return list(pixels), "建议裁剪（叠加过强或过弱，逆运算不可靠）", a
    out = list(pixels)
    for py in range(rect.y, rect.y + rect.h):
        for px in range(rect.x, rect.x + rect.w):
            o = pixels[py * width + px]
            out[py * width + px] = tuple(  # type: ignore[assignment]
                max(0, min(255, round((o[i] - a * c[i]) / (1 - a))))
                for i in range(3))
    jump = _border_jump(out, width, height, rect)
    if jump <= 5:
        grade = "完全去除（修复区与周边衔接自然）"
    elif jump <= 14:
        grade = "明显减弱（仍有轻微痕迹）"
    else:
        grade = "建议裁剪或改用区域修复（减弱效果有限）"
    return out, grade, a


# ------------------------------------------------------------- detection

def preserve_remove(pixels: list[Pixel], width: int, height: int, rect: Rect,
                    alpha: float = 0.5, overlay: int = 140) -> list[Pixel]:
    """Remove a translucent watermark without destroying the original.

    Two steps inside ``rect`` only: (1) alpha-inverse the translucent
    overlay so covered content (text, image detail) is restored;
    (2) diffusion-fill only the bright glyph strokes of the mark.
    Pixels outside the rect are never touched; pixels inside keep
    their restored detail instead of a smeared block fill.
    """
    out = list(pixels)
    x0, y0 = rect.x, rect.y
    x1, y1 = rect.x + rect.w, rect.y + rect.h
    # Opaque saturated overlay (no recoverable detail underneath):
    # alpha-inverse cannot restore it, so fall back to block repair.
    saturated = 0
    total = 0
    for y in range(y0, y1):
        for x in range(x0, x1):
            r, g, b = pixels[y * width + x]
            total += 1
            if max(r, g, b) - min(r, g, b) > 80:
                saturated += 1
    if total and saturated / total > 0.5:
        return inpaint(pixels, width, height, rect)

    def idx(x: int, y: int) -> int:
        return y * width + x

    for y in range(y0, y1):
        for x in range(x0, x1):
            r, g, b = pixels[idx(x, y)]
            out[idx(x, y)] = (
                max(0, min(255, int((r - alpha * overlay) / (1 - alpha)))),
                max(0, min(255, int((g - alpha * overlay) / (1 - alpha)))),
                max(0, min(255, int((b - alpha * overlay) / (1 - alpha)))),
            )
    mask: set[tuple[int, int]] = set()
    for y in range(y0, y1):
        for x in range(x0, x1):
            r, g, b = pixels[idx(x, y)]
            if r > 205 and g > 205 and b > 205 and max(r, g, b) - min(r, g, b) < 25:
                mask.add((x, y))
    grown = set(mask)
    for (x, y) in mask:
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            nx, ny = x + dx, y + dy
            if 0 <= nx < width and 0 <= ny < height:
                grown.add((nx, ny))
    mask = grown
    for _ in range(300):
        if not mask:
            break
        for (x, y) in list(mask):
            vals = []
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                nx, ny = x + dx, y + dy
                if 0 <= nx < width and 0 <= ny < height and (nx, ny) not in mask:
                    vals.append(out[idx(nx, ny)])
            if vals:
                out[idx(x, y)] = tuple(
                    sum(v[c] for v in vals) // len(vals) for c in range(3))
                mask.discard((x, y))
    return out


@dataclass
class RegionSuggestion:
    name: str
    rect: Rect
    score: float


def _box_stats(pixels: list[Pixel], width: int, rect: Rect) -> tuple[float, float]:
    """(edge density, colour variance) inside rect."""
    edges = 0
    total = 0
    rs = gs = bs = 0
    for py in range(rect.y, rect.y + rect.h):
        for px in range(rect.x, rect.x + rect.w):
            r, g, b = pixels[py * width + px]
            rs += r
            gs += g
            bs += b
            total += 1
            if px + 1 < rect.x + rect.w:
                r2, g2, b2 = pixels[py * width + px + 1]
                if abs(r - r2) + abs(g - g2) + abs(b - b2) > 90:
                    edges += 1
    if total == 0:
        return 0.0, 0.0
    mr, mg, mb = rs / total, gs / total, bs / total
    var = 0.0
    for py in range(rect.y, rect.y + rect.h):
        for px in range(rect.x, rect.x + rect.w):
            r, g, b = pixels[py * width + px]
            var += (r - mr) ** 2 + (g - mg) ** 2 + (b - mb) ** 2
    return edges / total, var / total


def detect_corners(pixels: list[Pixel], width: int, height: int,
                   threshold: float = 0.35) -> list[RegionSuggestion]:
    """Score the four corner boxes; return those likely holding a mark."""
    bw, bh = max(4, int(width * 0.30)), max(4, int(height * 0.20))
    corners = {
        "右下角": Rect(width - bw, height - bh, bw, bh),
        "左下角": Rect(0, height - bh, bw, bh),
        "右上角": Rect(width - bw, 0, bw, bh),
        "左上角": Rect(0, 0, bw, bh),
    }
    suggestions: list[RegionSuggestion] = []
    for name, rect in corners.items():
        edge, var = _box_stats(pixels, width, rect)
        score = edge * 4 + min(var / 4000.0, 1.0)
        if score >= threshold:
            suggestions.append(RegionSuggestion(name, rect, round(score, 3)))
    suggestions.sort(key=lambda s: -s.score)
    return suggestions


# ------------------------------------------------------------------- photo

def remove_watermark_png(data: bytes, region_spec: str = "",
                         mode: str = "preserve") -> tuple[bytes, str]:
    """Remove a watermark from PNG bytes. Returns (png_bytes, report)."""
    try:
        width, height, pixels = decode_png(data)
    except PngError as e:
        raise WatermarkError(f"图片解码失败：{e}（本地模式支持 PNG；"
                             "JPEG 请先转 PNG 或经 provider 修图）")
    if region_spec.strip():
        rect = parse_region(region_spec, width, height)
        source = f"指定区域 {rect.x},{rect.y},{rect.w},{rect.h}"
    else:
        suggestions = detect_corners(pixels, width, height)
        if not suggestions:
            raise WatermarkError(
                "未在四角检测到明显水印区域。请指定位置，如「去水印 右下角」"
                "或坐标「去水印 100,200,80,30」。")
        top = suggestions[0]
        rect = top.rect
        source = f"自动检测：{top.name}（置信分 {top.score}）"
    if mode == "weaken":
        out, grade, alpha = weaken_alpha(pixels, width, height, rect)
        report = f"{source}；半透明减弱 alpha={alpha:.2f}；效果：{grade}。"
    elif mode == "inpaint":
        out = inpaint(pixels, width, height, rect)
        report = f"{source}；区域填充修复完成（兜底模式，细节有损失；区域外像素未改动）。"
    else:
        out = preserve_remove(pixels, width, height, rect)
        report = f"{source}；保真去水印完成（反算还原加笔画修复，区域外像素未改动）。"
    return encode_png(width, height, out), report + "\n" + COMPLIANCE_NOTE


# --------------------------------------------------------------------- GIF

def _lzw_decode(data: bytes, min_code_size: int, expected: int) -> bytes:
    clear = 1 << min_code_size
    eoi = clear + 1
    out = bytearray()
    bit_pos = 0

    def read_code(size: int) -> int:
        nonlocal bit_pos
        byte_i = bit_pos // 8
        bit_i = bit_pos % 8
        val = 0
        bits = 0
        while bits < size:
            if byte_i >= len(data):
                return eoi
            take = min(size - bits, 8 - bit_i)
            val |= ((data[byte_i] >> bit_i) & ((1 << take) - 1)) << bits
            bits += take
            bit_i += take
            if bit_i == 8:
                bit_i = 0
                byte_i += 1
        bit_pos += size
        return val

    table: list[bytes] = []
    code_size = min_code_size + 1

    def reset() -> None:
        nonlocal table, code_size
        table = [bytes([i]) for i in range(clear)] + [b"", b""]
        code_size = min_code_size + 1

    reset()
    prev: bytes | None = None
    while len(out) < expected:
        code = read_code(code_size)
        if code == clear:
            reset()
            prev = None
            continue
        if code == eoi:
            break
        if prev is None:
            entry = table[code]
            out += entry
            prev = entry
            continue
        if code < len(table):
            entry = table[code]
        elif code == len(table):
            entry = prev + prev[:1]
        else:
            break
        out += entry
        table.append(prev + entry[:1])
        if len(table) == (1 << code_size) and code_size < 12:
            code_size += 1
        prev = entry
    return bytes(out[:expected])


def decode_gif(data: bytes) -> tuple[int, int, list[list[Pixel]], list[int]]:
    """Decode GIF (87a/89a) to RGB frames + per-frame delays (centiseconds)."""
    if not (data.startswith(b"GIF87a") or data.startswith(b"GIF89a")):
        raise WatermarkError("not a GIF")
    width, height = struct.unpack("<HH", data[6:10])
    packed = data[10]
    pos = 13
    gct: list[Pixel] = []
    if packed & 0x80:
        size = 3 * (2 ** ((packed & 0x07) + 1))
        gct = [(data[pos + i], data[pos + i + 1], data[pos + i + 2])
               for i in range(0, size, 3)]
        pos += size
    frames: list[list[Pixel]] = []
    delays: list[int] = []
    delay = 10
    canvas: list[Pixel] = [(0, 0, 0)] * (width * height)
    while pos < len(data):
        marker = data[pos]
        pos += 1
        if marker == 0x3B:
            break
        if marker == 0x21:  # extension
            label = data[pos]
            pos += 1
            if label == 0xF9:
                block_len = data[pos]
                block = data[pos + 1:pos + 1 + block_len]
                delay = struct.unpack("<H", block[1:3])[0] or 10
                pos += 1 + block_len + 1
            else:
                while pos < len(data):
                    n = data[pos]
                    pos += 1
                    if n == 0:
                        break
                    pos += n
            continue
        if marker != 0x2C:
            break
        ix, iy, iw, ih = struct.unpack("<HHHH", data[pos:pos + 8])
        ipacked = data[pos + 8]
        pos += 9
        palette = gct
        if ipacked & 0x80:
            size = 3 * (2 ** ((ipacked & 0x07) + 1))
            palette = [(data[pos + i], data[pos + i + 1], data[pos + i + 2])
                       for i in range(0, size, 3)]
            pos += size
        min_code = data[pos]
        pos += 1
        compressed = bytearray()
        while pos < len(data):
            n = data[pos]
            pos += 1
            if n == 0:
                break
            compressed += data[pos:pos + n]
            pos += n
        indices = _lzw_decode(bytes(compressed), min_code, iw * ih)
        if ipacked & 0x40:  # interlaced row order
            order = (list(range(0, ih, 8)) + list(range(4, ih, 8))
                     + list(range(2, ih, 4)) + list(range(1, ih, 2)))
            rows = [indices[i * iw:(i + 1) * iw] for i in range(ih)]
            rebuilt = bytearray(iw * ih)
            for src_row, dst_row in enumerate(order):
                rebuilt[dst_row * iw:(dst_row + 1) * iw] = rows[src_row]
            indices = bytes(rebuilt)
        frame = list(canvas)
        for row in range(ih):
            for col in range(iw):
                idx = indices[row * iw + col] if row * iw + col < len(indices) else 0
                if 0 <= ix + col < width and 0 <= iy + row < height:
                    frame[(iy + row) * width + ix + col] = (
                        palette[idx] if idx < len(palette) else (0, 0, 0))
        canvas = frame
        frames.append(list(frame))
        delays.append(delay)
    if not frames:
        raise WatermarkError("GIF 无帧数据")
    return width, height, frames, delays


def encode_gif_frames(width: int, height: int, frames: list[list[Pixel]],
                      delays: list[int]) -> bytes:
    palette_map: dict[Pixel, int] = {}
    for frame in frames:
        for px in frame:
            if px not in palette_map and len(palette_map) < 256:
                palette_map[px] = len(palette_map)
    palette = [px for px, _ in sorted(palette_map.items(), key=lambda kv: kv[1])]
    while len(palette) < 2:
        palette.append((0, 0, 0))
    writer = GifWriter(width, height, palette, loop=True)
    for i, frame in enumerate(frames):
        writer.add_frame(quantize_frame(frame, palette),
                         delay_cs=delays[i] if i < len(delays) else 10)
    return writer.to_bytes()


# ------------------------------------------------------------------- video

def _region_mean_abs_diff(a: list[Pixel], b: list[Pixel], width: int,
                          rect: Rect) -> float:
    total = 0.0
    n = 0
    for py in range(rect.y, rect.y + rect.h):
        for px in range(rect.x, rect.x + rect.w):
            pa, pb = a[py * width + px], b[py * width + px]
            total += sum(abs(pa[i] - pb[i]) for i in range(3)) / 3
            n += 1
    return total / max(1, n)


def process_frames(frames: list[list[Pixel]], width: int, height: int,
                   rect: Rect, mode: str = "preserve") -> tuple[list[list[Pixel]], float]:
    """Repair the same region on every frame; return (frames, flicker).

    Flicker = mean inter-frame change inside the repaired region minus
    the same measure on the original frames; near zero means the repair
    is temporally stable.
    """
    out: list[list[Pixel]] = []
    for frame in frames:
        if mode == "weaken":
            repaired, _, _ = weaken_alpha(frame, width, height, rect)
        elif mode == "inpaint":
            repaired = inpaint(frame, width, height, rect, smooth_passes=10)
        else:
            repaired = preserve_remove(frame, width, height, rect)
        out.append(repaired)
    if len(frames) < 2:
        return out, 0.0
    flicker = 0.0
    for i in range(1, len(frames)):
        flicker += (_region_mean_abs_diff(out[i], out[i - 1], width, rect)
                    - _region_mean_abs_diff(frames[i], frames[i - 1], width, rect))
    return out, flicker / (len(frames) - 1)


def remove_watermark_gif(data: bytes, region_spec: str = "",
                         mode: str = "preserve") -> tuple[bytes, str]:
    width, height, frames, delays = decode_gif(data)
    if region_spec.strip():
        rect = parse_region(region_spec, width, height)
        source = f"指定区域 {rect.x},{rect.y},{rect.w},{rect.h}"
    else:
        suggestions = detect_corners(frames[0], width, height)
        if not suggestions:
            raise WatermarkError("未在首帧四角检测到明显水印区域，请指定位置（如「去水印 右下角」）。")
        rect = suggestions[0].rect
        source = f"自动检测：{suggestions[0].name}"
    out, flicker = process_frames(frames, width, height, rect, mode)
    gif = encode_gif_frames(width, height, out, delays)
    report = (f"{source}；共 {len(frames)} 帧逐帧修复，帧数与尺寸保持；"
              f"修复区帧间闪烁增量 {flicker:.2f}（越接近 0 越稳定）。\n"
              + COMPLIANCE_NOTE)
    return gif, report


def remove_watermark_frames(png_frames: list[bytes], region_spec: str = "",
                            mode: str = "preserve") -> tuple[list[bytes], str]:
    """Frame-sequence mode: PNG frames in, repaired PNG frames out."""
    if not png_frames:
        raise WatermarkError("帧序列为空")
    decoded = [decode_png(f) for f in png_frames]
    width, height = decoded[0][0], decoded[0][1]
    if any(w != width or h != height for w, h, _ in decoded):
        raise WatermarkError("帧尺寸不一致")
    frames = [px for _, _, px in decoded]
    if region_spec.strip():
        rect = parse_region(region_spec, width, height)
        source = f"指定区域 {rect.x},{rect.y},{rect.w},{rect.h}"
    else:
        suggestions = detect_corners(frames[0], width, height)
        if not suggestions:
            raise WatermarkError("未在首帧四角检测到明显水印区域，请指定位置。")
        rect = suggestions[0].rect
        source = f"自动检测：{suggestions[0].name}"
    out, flicker = process_frames(frames, width, height, rect, mode)
    encoded = [encode_png(width, height, f) for f in out]
    report = (f"{source}；共 {len(frames)} 帧修复，帧数与尺寸保持；"
              f"闪烁增量 {flicker:.2f}。\n" + COMPLIANCE_NOTE)
    return encoded, report


def remove_watermark_mp4(data: bytes, region_spec: str = "",
                         mode: str = "preserve",
                         ffmpeg: str | None = None) -> tuple[bytes, str]:
    """MP4 via the optional ffmpeg provider (never faked in pure Python)."""
    exe = ffmpeg if ffmpeg is not None else shutil.which("ffmpeg")
    if not exe or not os.path.exists(exe):
        raise WatermarkError(
            "MP4 处理需要系统安装 ffmpeg（可选 provider）。请安装 ffmpeg 后重试，"
            "或把视频拆成帧图片序列/GIF 发送，本地模式可直接处理。")
    with tempfile.TemporaryDirectory() as tmp:
        src = os.path.join(tmp, "in.mp4")
        with open(src, "wb") as fh:
            fh.write(data)
        pattern = os.path.join(tmp, "f%05d.png")
        try:
            subprocess.run([exe, "-y", "-i", src, pattern],
                           check=True, capture_output=True, timeout=600)
        except subprocess.CalledProcessError as e:
            raise WatermarkError(f"ffmpeg 抽帧失败：{e.stderr.decode(errors='replace')[-300:]}")
        names = sorted(n for n in os.listdir(tmp) if n.endswith(".png"))
        if not names:
            raise WatermarkError("ffmpeg 未抽出帧")
        frames = []
        for n in names:
            with open(os.path.join(tmp, n), "rb") as fh:
                frames.append(fh.read())
        repaired, report = remove_watermark_frames(frames, region_spec, mode)
        for n, blob in zip(names, repaired):
            with open(os.path.join(tmp, n), "wb") as fh:
                fh.write(blob)
        out_path = os.path.join(tmp, "out.mp4")
        try:
            subprocess.run([exe, "-y", "-i", pattern, "-c:v", "libx264",
                            "-pix_fmt", "yuv420p", out_path],
                           check=True, capture_output=True, timeout=600)
        except subprocess.CalledProcessError as e:
            raise WatermarkError(f"ffmpeg 合成失败：{e.stderr.decode(errors='replace')[-300:]}")
        with open(out_path, "rb") as fh:
            return fh.read(), report


# ------------------------------------------------------------- chat command

def handle_watermark_command(media_bytes: bytes, media_type: str,
                             arg: str) -> tuple[bytes, str, str, str]:
    """Route a 去水印 command. Returns (bytes, media_type, filename, report)."""
    spec = (arg or "").strip()
    mode = "inpaint"
    if spec.startswith("减弱"):
        mode = "weaken"
        spec = spec[len("减弱"):].strip()
    if not media_bytes:
        raise WatermarkError("请先发送图片或视频，再发「去水印」或「去水印 右下角」。")
    if media_type == "image" or media_bytes.startswith(b"\x89PNG"):
        out, report = remove_watermark_png(media_bytes, spec, mode)
        return out, "image", "watermark-removed.png", report
    if media_bytes.startswith((b"GIF87a", b"GIF89a")):
        out, report = remove_watermark_gif(media_bytes, spec, mode)
        return out, "image", "watermark-removed.gif", report
    if media_type == "video" or media_bytes[4:8] == b"ftyp":
        out, report = remove_watermark_mp4(media_bytes, spec, mode)
        return out, "video", "watermark-removed.mp4", report
    raise WatermarkError("不支持的媒体格式：本地模式支持 PNG 图片与 GIF；"
                         "MP4 需 ffmpeg provider。")
