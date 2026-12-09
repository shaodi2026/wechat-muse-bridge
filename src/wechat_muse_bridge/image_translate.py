"""Image translation: recognize text, translate, render back onto the image.

User rule (2026-12-10 06:45): when a customer asks for translation, send
the translated *image* (text recognized, translated, rendered back) plus
the text translation. A text-only reply or a bare acknowledgement is a
defect. Also: the same template sentence must never be sent twice for the
same case/intent (template-level dedupe).
"""
from __future__ import annotations

import hashlib


def render_translated_image(img, blocks, font_path=None):
    """Draw translated text over the original text regions.

    blocks: [{x, y, w, h, translated}] with coordinates normalized 0-1000.
    Each region is covered with a sampled background colour and the
    translation is drawn fitted to the box. Returns a new PIL image.
    """
    from PIL import Image, ImageDraw, ImageFont

    out = img.convert("RGB").copy()
    W, H = out.size
    draw = ImageDraw.Draw(out)
    for b in blocks or []:
        text = str(b.get("translated", "")).strip()
        if not text:
            continue
        x = int(b.get("x", 0) / 1000 * W); y = int(b.get("y", 0) / 1000 * H)
        w = max(10, int(b.get("w", 0) / 1000 * W)); h = max(10, int(b.get("h", 0) / 1000 * H))
        x = max(0, min(x, W - 10)); y = max(0, min(y, H - 10))
        w = min(w, W - x); h = min(h, H - y)
        # background: median of the region border pixels
        border = []
        for px in range(x, x + w, max(1, w // 20)):
            border.append(out.getpixel((px, y))); border.append(out.getpixel((px, y + h - 1)))
        border.sort()
        bg = border[len(border) // 2] if border else (255, 255, 255)
        draw.rectangle([x, y, x + w, y + h], fill=bg)
        lum = 0.299 * bg[0] + 0.587 * bg[1] + 0.114 * bg[2]
        fg = (20, 20, 20) if lum > 140 else (245, 245, 245)
        text = " ".join(text.split())
        size = max(10, int(h * 0.72))
        font = None
        while size >= 9:
            try:
                font = ImageFont.truetype(font_path, size) if font_path else ImageFont.load_default()
            except Exception:
                font = ImageFont.load_default()
            if draw.textlength(text, font=font) <= w - 4:
                break
            size -= 2
        # wrap into lines if still too wide at the smallest size
        lines, cur = [], ""
        for ch in text:
            if draw.textlength(cur + ch, font=font) <= w - 4:
                cur += ch
            else:
                lines.append(cur); cur = ch
        if cur:
            lines.append(cur)
        total_h = size * len(lines)
        yy = y + max(0, (h - total_h) // 2)
        for line in lines:
            draw.text((x + 2, yy), line, fill=fg, font=font)
            yy += size
    return out


class TemplateDeduper:
    """Same template sentence, same customer+case: send at most once."""

    def __init__(self, sent: set | None = None):
        self.sent = set(sent or ())

    @staticmethod
    def key(customer: str, case_key: str, text: str) -> str:
        h = hashlib.sha256((text or "").strip().encode()).hexdigest()[:16]
        return f"{customer}|{case_key}|{h}"

    def allow(self, customer: str, case_key: str, text: str) -> bool:
        k = self.key(customer, case_key, text)
        if k in self.sent:
            return False
        self.sent.add(k)
        return True
