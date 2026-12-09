"""Local GIF production: pure-Python GIF89a encoder (LZW), PNG decoder
subset, dot-matrix text rendering, Ken Burns animation, templates.

No generation service involved: everything is deterministic local code.
The built-in 5x7 dot-matrix font covers ASCII letters/digits/punctuation;
Chinese characters render as a stroked placeholder box (documented
degradation — use pinyin text for crisp results).
"""

from __future__ import annotations

import struct
import zlib

# --------------------------------------------------------------------- GIF

def _lzw_encode(indices: bytes, min_code_size: int) -> bytes:
    clear = 1 << min_code_size
    eoi = clear + 1
    table: dict[bytes, int] = {bytes([i]): i for i in range(clear)}
    next_code = eoi + 1
    code_size = min_code_size + 1
    out_bits: list[int] = []
    buffer = 0
    bits = 0

    def emit(code: int):
        nonlocal buffer, bits
        buffer |= code << bits
        bits += code_size
        while bits >= 8:
            out_bits.append(buffer & 0xFF)
            buffer >>= 8
            bits -= 8

    emit(clear)
    if not indices:
        emit(eoi)
    else:
        prefix = bytes([indices[0]])
        for px in indices[1:]:
            cand = prefix + bytes([px])
            if cand in table:
                prefix = cand
                continue
            emit(table[prefix])
            if next_code < 4096:
                table[cand] = next_code
                next_code += 1
                if next_code - 1 >= (1 << code_size) and code_size < 12:
                    code_size += 1
            else:
                emit(clear)
                table = {bytes([i]): i for i in range(clear)}
                next_code = eoi + 1
                code_size = min_code_size + 1
            prefix = bytes([px])
        emit(table[prefix])
        emit(eoi)
    if bits > 0:
        out_bits.append(buffer & 0xFF)
    return bytes(out_bits)


def _sub_blocks(data: bytes) -> bytes:
    out = bytearray()
    for i in range(0, len(data), 255):
        chunk = data[i:i + 255]
        out.append(len(chunk))
        out.extend(chunk)
    out.append(0)
    return bytes(out)


class GifWriter:
    """GIF89a writer with a global palette of up to 256 colors."""

    def __init__(self, width: int, height: int, palette: list[tuple[int, int, int]],
                 loop: int = 0):
        if not (1 <= width <= 65535 and 1 <= height <= 65535):
            raise ValueError("bad dimensions")
        if not palette or len(palette) > 256:
            raise ValueError("palette must have 1-256 colors")
        self.width = width
        self.height = height
        self.palette = list(palette)
        self.loop = loop
        self.frames: list[tuple[bytes, int]] = []  # (indices, delay_cs)

    def add_frame(self, indices: bytes, delay_cs: int = 50) -> None:
        if len(indices) != self.width * self.height:
            raise ValueError("frame size mismatch")
        self.frames.append((bytes(indices), delay_cs))

    def to_bytes(self) -> bytes:
        pal_size_bits = max(1, (len(self.palette) - 1).bit_length())
        pal_entries = 1 << pal_size_bits
        header = bytearray(b"GIF89a")
        header += struct.pack("<HH", self.width, self.height)
        header.append(0x80 | ((pal_size_bits - 1) << 4) | (pal_size_bits - 1))
        header.append(0)  # background color index
        header.append(0)  # aspect ratio
        for i in range(pal_entries):
            r, g, b = self.palette[i] if i < len(self.palette) else (0, 0, 0)
            header += bytes([r & 0xFF, g & 0xFF, b & 0xFF])
        # NETSCAPE2.0 loop extension
        header += b"\x21\xFF\x0BNETSCAPE2.0\x03\x01" + struct.pack("<H", self.loop) + b"\x00"
        min_code = max(2, pal_size_bits)
        for indices, delay in self.frames:
            header += b"\x21\xF9\x04\x00" + struct.pack("<H", delay) + b"\x00\x00"
            header += b"\x2C" + struct.pack("<HHHH", 0, 0, self.width, self.height) + b"\x00"
            header.append(min_code)
            header += _sub_blocks(_lzw_encode(indices, min_code))
        header += b"\x3B"
        return bytes(header)


def quantize_frame(pixels: list[tuple[int, int, int]],
                   palette: list[tuple[int, int, int]]) -> bytes:
    """Map RGB pixels to nearest palette indices."""
    out = bytearray()
    for (r, g, b) in pixels:
        best, best_d = 0, 1 << 30
        for i, (pr, pg, pb) in enumerate(palette):
            d = (r - pr) ** 2 + (g - pg) ** 2 + (b - pb) ** 2
            if d < best_d:
                best_d, best = d, i
        out.append(best)
    return bytes(out)


# --------------------------------------------------------------------- PNG

class PngError(Exception):
    pass


def decode_png(data: bytes) -> tuple[int, int, list[tuple[int, int, int]]]:
    """Decode non-interlaced 8-bit PNG (gray/RGB/RGBA/palette subset)."""
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise PngError("not a PNG")
    pos = 8
    width = height = 0
    bit_depth = color_type = 0
    palette: list[tuple[int, int, int]] = []
    idat = bytearray()
    while pos < len(data):
        if pos + 8 > len(data):
            break
        length = struct.unpack(">I", data[pos:pos + 4])[0]
        ctype = data[pos + 4:pos + 8]
        chunk = data[pos + 8:pos + 8 + length]
        pos += 12 + length
        if ctype == b"IHDR":
            width, height, bit_depth, color_type = struct.unpack(">IIBB", chunk[:10])
            if chunk[12] != 0:
                raise PngError("interlaced PNG not supported")
            if bit_depth != 8:
                raise PngError("only 8-bit PNG supported")
        elif ctype == b"PLTE":
            palette = [(chunk[i], chunk[i + 1], chunk[i + 2])
                       for i in range(0, len(chunk) - 2, 3)]
        elif ctype == b"IDAT":
            idat.extend(chunk)
        elif ctype == b"IEND":
            break
    if not width:
        raise PngError("missing IHDR")
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}.get(color_type)
    if channels is None:
        raise PngError(f"unsupported color type {color_type}")
    raw = zlib.decompress(bytes(idat))
    stride = width * channels
    pixels: list[tuple[int, int, int]] = []
    prev = bytearray(stride)
    p = 0
    for _y in range(height):
        ftype = raw[p]
        p += 1
        line = bytearray(raw[p:p + stride])
        p += stride
        for i in range(stride):
            a = line[i - channels] if i >= channels else 0
            b = prev[i]
            c = prev[i - channels] if i >= channels else 0
            if ftype == 1:
                line[i] = (line[i] + a) & 0xFF
            elif ftype == 2:
                line[i] = (line[i] + b) & 0xFF
            elif ftype == 3:
                line[i] = (line[i] + (a + b) // 2) & 0xFF
            elif ftype == 4:
                pa = abs(b - c)
                pb = abs(a - c)
                pc = abs(a + b - 2 * c)
                pred = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                line[i] = (line[i] + pred) & 0xFF
            elif ftype != 0:
                raise PngError(f"bad filter {ftype}")
        prev = line
        for x in range(width):
            i = x * channels
            if color_type == 0:
                v = line[i]
                pixels.append((v, v, v))
            elif color_type == 3:
                pixels.append(palette[line[i]] if line[i] < len(palette) else (0, 0, 0))
            elif color_type == 4:
                v = line[i]
                pixels.append((v, v, v))
            else:
                pixels.append((line[i], line[i + 1], line[i + 2]))
    return width, height, pixels


def encode_png(width: int, height: int, pixels: list[tuple[int, int, int]]) -> bytes:
    """Minimal RGB PNG encoder (for tests and template output)."""
    def chunk(ctype: bytes, payload: bytes) -> bytes:
        c = ctype + payload
        return struct.pack(">I", len(payload)) + c + struct.pack(">I", zlib.crc32(c) & 0xFFFFFFFF)
    raw = bytearray()
    for y in range(height):
        raw.append(0)
        for x in range(width):
            raw.extend(pixels[y * width + x])
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(bytes(raw))) + chunk(b"IEND", b""))


# --------------------------------------------------------------- dot font

# 5x7 font, rows top->bottom, '#' = on. Covers A-Z, 0-9 and punctuation.
_FONT_SRC = {
    "A": [".###.", "#...#", "#...#", "#####", "#...#", "#...#", "#...#"],
    "B": ["####.", "#...#", "#...#", "####.", "#...#", "#...#", "####."],
    "C": [".###.", "#...#", "#....", "#....", "#....", "#...#", ".###."],
    "D": ["####.", "#...#", "#...#", "#...#", "#...#", "#...#", "####."],
    "E": ["#####", "#....", "#....", "####.", "#....", "#....", "#####"],
    "F": ["#####", "#....", "#....", "####.", "#....", "#....", "#...."],
    "G": [".###.", "#...#", "#....", "#.###", "#...#", "#...#", ".###."],
    "H": ["#...#", "#...#", "#...#", "#####", "#...#", "#...#", "#...#"],
    "I": [".###.", "..#..", "..#..", "..#..", "..#..", "..#..", ".###."],
    "J": ["..###", "...#.", "...#.", "...#.", "...#.", "#..#.", ".##.."],
    "K": ["#...#", "#..#.", "#.#..", "##...", "#.#..", "#..#.", "#...#"],
    "L": ["#....", "#....", "#....", "#....", "#....", "#....", "#####"],
    "M": ["#...#", "##.##", "#.#.#", "#.#.#", "#...#", "#...#", "#...#"],
    "N": ["#...#", "##..#", "#.#.#", "#..##", "#...#", "#...#", "#...#"],
    "O": [".###.", "#...#", "#...#", "#...#", "#...#", "#...#", ".###."],
    "P": ["####.", "#...#", "#...#", "####.", "#....", "#....", "#...."],
    "Q": [".###.", "#...#", "#...#", "#...#", "#.#.#", "#..#.", ".##.#"],
    "R": ["####.", "#...#", "#...#", "####.", "#.#..", "#..#.", "#...#"],
    "S": [".####", "#....", "#....", ".###.", "....#", "....#", "####."],
    "T": ["#####", "..#..", "..#..", "..#..", "..#..", "..#..", "..#.."],
    "U": ["#...#", "#...#", "#...#", "#...#", "#...#", "#...#", ".###."],
    "V": ["#...#", "#...#", "#...#", "#...#", "#...#", ".#.#.", "..#.."],
    "W": ["#...#", "#...#", "#...#", "#.#.#", "#.#.#", "##.##", "#...#"],
    "X": ["#...#", ".#.#.", "..#..", "..#..", "..#..", ".#.#.", "#...#"],
    "Y": ["#...#", "#...#", ".#.#.", "..#..", "..#..", "..#..", "..#.."],
    "Z": ["#####", "....#", "...#.", "..#..", ".#...", "#....", "#####"],
    "0": [".###.", "#..##", "#.#.#", "##..#", "#...#", "#...#", ".###."],
    "1": ["..#..", ".##..", "..#..", "..#..", "..#..", "..#..", ".###."],
    "2": [".###.", "#...#", "....#", "..##.", ".#...", "#....", "#####"],
    "3": ["####.", "....#", "....#", ".###.", "....#", "....#", "####."],
    "4": ["...#.", "..##.", ".#.#.", "#..#.", "#####", "...#.", "...#."],
    "5": ["#####", "#....", "####.", "....#", "....#", "#...#", ".###."],
    "6": [".###.", "#....", "#....", "####.", "#...#", "#...#", ".###."],
    "7": ["#####", "....#", "...#.", "..#..", ".#...", ".#...", ".#..."],
    "8": [".###.", "#...#", "#...#", ".###.", "#...#", "#...#", ".###."],
    "9": [".###.", "#...#", "#...#", ".####", "....#", "....#", ".###."],
    " ": ["....."] * 7,
    "!": ["..#..", "..#..", "..#..", "..#..", "..#..", ".....", "..#.."],
    "?": [".###.", "#...#", "....#", "..##.", "..#..", ".....", "..#.."],
    ".": [".....", ".....", ".....", ".....", ".....", ".....", "..#.."],
    ",": [".....", ".....", ".....", ".....", "..#..", "..#..", ".#..."],
    ":": [".....", "..#..", ".....", ".....", ".....", "..#..", "....."],
    "-": [".....", ".....", ".....", "#####", ".....", ".....", "....."],
    "+": [".....", "..#..", "..#..", "#####", "..#..", "..#..", "....."],
    "'": ["..#..", "..#..", ".#...", ".....", ".....", ".....", "....."],
    "♥": [".#.#.", "#####", "#####", ".###.", "..#..", ".....", "....."],
}
_PLACEHOLDER = ["#####", "#...#", "#.#.#", "#...#", "#.#.#", "#...#", "#####"]


def glyph(ch: str) -> list[str]:
    return _FONT_SRC.get(ch.upper(), _PLACEHOLDER)


def render_text_indices(text: str, fg: int = 1, bg: int = 0,
                        scale: int = 2, pad: int = 4) -> tuple[int, int, bytes]:
    """Render text to palette indices. Returns (width, height, indices)."""
    glyphs = [glyph(c) for c in text]
    gw, gh = 5, 7
    width = pad * 2 + (len(glyphs) * (gw + 1) - 1) * scale if glyphs else pad * 2
    height = pad * 2 + gh * scale
    buf = bytearray([bg]) * (width * height)
    for gi, g in enumerate(glyphs):
        x0 = pad + gi * (gw + 1) * scale
        for row in range(gh):
            for col in range(gw):
                if g[row][col] == "#":
                    for dy in range(scale):
                        for dx in range(scale):
                            x = x0 + col * scale + dx
                            y = pad + row * scale + dy
                            buf[y * width + x] = fg
    return width, height, bytes(buf)


# -------------------------------------------------------------- animations

_DEFAULT_PALETTE = [(255, 255, 255), (30, 30, 30), (230, 60, 80), (250, 180, 40),
                    (60, 140, 230), (80, 200, 120)]


def text_gif(text: str, palette: list[tuple[int, int, int]] | None = None,
             scale: int = 3, frames: int = 12) -> bytes:
    """Animated text GIF: characters appear one by one, then hold."""
    pal = palette or _DEFAULT_PALETTE
    width, height, _ = render_text_indices(text, scale=scale)
    writer = GifWriter(width, height, pal)
    for i in range(1, len(text) + 1):
        _, _, idx = render_text_indices(text[:i], scale=scale)
        full = bytearray(width * height)
        # render partial text aligned left into full canvas
        pw, ph, pidx = render_text_indices(text[:i], scale=scale)
        for y in range(ph):
            full[y * width:y * width + pw] = pidx[y * pw:(y + 1) * pw]
        writer.add_frame(bytes(full), delay_cs=18)
    for _ in range(max(1, frames - len(text))):
        _, _, idx = render_text_indices(text, scale=scale)
        writer.add_frame(idx, delay_cs=40)
    return writer.to_bytes()


def countdown_gif(numbers: tuple[int, ...] = (3, 2, 1),
                  palette: list[tuple[int, int, int]] | None = None) -> bytes:
    pal = palette or _DEFAULT_PALETTE
    width, height, _ = render_text_indices("0", scale=6)
    writer = GifWriter(width, height, pal)
    for n in numbers:
        _, _, idx = render_text_indices(str(n), scale=6)
        writer.add_frame(idx, delay_cs=80)
    _, _, idx = render_text_indices("GO!", scale=6)
    # GO! is wider; rebuild at its size
    w2, h2, idx2 = render_text_indices("GO!", scale=6)
    writer2 = GifWriter(w2, h2, pal)
    for n in numbers:
        _, _, idxn = render_text_indices(str(n), scale=6)
        canvas = bytearray(w2 * h2)
        nw, nh, _ = render_text_indices(str(n), scale=6)
        for y in range(nh):
            canvas[y * w2:y * w2 + nw] = idxn[y * nw:(y + 1) * nw]
        writer2.add_frame(bytes(canvas), delay_cs=80)
    writer2.add_frame(idx2, delay_cs=120)
    return writer2.to_bytes()


def ken_burns_gif(pixels: list[tuple[int, int, int]], width: int, height: int,
                  frames: int = 16, zoom: float = 1.25,
                  palette: list[tuple[int, int, int]] | None = None) -> bytes:
    """Slow zoom-in animation over a still image (nearest-neighbour)."""
    pal = palette or _DEFAULT_PALETTE
    writer = GifWriter(width, height, pal)
    for f in range(frames):
        t = f / max(1, frames - 1)
        scale = 1.0 + (zoom - 1.0) * t
        crop_w = max(1, int(width / scale))
        crop_h = max(1, int(height / scale))
        x0 = (width - crop_w) // 2
        y0 = (height - crop_h) // 2
        frame_pixels = []
        for y in range(height):
            sy = y0 + int(y * crop_h / height)
            for x in range(width):
                sx = x0 + int(x * crop_w / width)
                frame_pixels.append(pixels[sy * width + sx])
        writer.add_frame(quantize_frame(frame_pixels, pal), delay_cs=12)
    return writer.to_bytes()


def sequence_gif(images: list[tuple[int, int, list[tuple[int, int, int]]]],
                 delay_cs: int = 40,
                 palette: list[tuple[int, int, int]] | None = None) -> bytes:
    """Combine decoded images (same size) into one GIF."""
    if not images:
        raise ValueError("no images")
    pal = palette or _DEFAULT_PALETTE
    width, height = images[0][0], images[0][1]
    writer = GifWriter(width, height, pal)
    for w, h, pixels in images:
        if (w, h) != (width, height):
            raise ValueError("all frames must share dimensions")
        writer.add_frame(quantize_frame(pixels, pal), delay_cs=delay_cs)
    return writer.to_bytes()
