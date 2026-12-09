"""Creative features: image generation/editing routes, copywriting
templates, love-talk modes, document summaries.

Generation goes through the provider interface (Muse hook or an
OpenAI-compatible endpoint). Without a provider, every generation command
returns the explicit degradation message — never a fake result.
Copywriting/love-talk templates are local and deterministic, with tone
options; a provider, when present, polishes the template output.
"""

from __future__ import annotations

import re
import zlib

from ..provider import NO_PROVIDER_MSG, Provider, ProviderError
from ..router import Reply

# ------------------------------------------------------------- image routes

def draw_image(provider: Provider, description: str) -> Reply:
    if not description.strip():
        return Reply(text="用法：画图 <描述>，例如「画图 一只在窗边晒太阳的橘猫」")
    try:
        img = provider.image(description)
    except ProviderError:
        return Reply(text=NO_PROVIDER_MSG)
    return Reply(text=f"画好了：{description}", media=img,
                 media_type="image", filename="draw.png")


def edit_image(provider: Provider, image: bytes, instruction: str) -> Reply:
    if not image:
        return Reply(text="请先发一张图片，再发送修图指令，例如「修图 换成水彩风格」。")
    if not instruction.strip():
        return Reply(text="用法：修图 <指令>，例如「修图 去掉背景杂物，换成蓝天」")
    try:
        out = provider.edit_image(image, instruction)
    except ProviderError:
        return Reply(text=NO_PROVIDER_MSG)
    return Reply(text=f"修好了：{instruction}", media=out,
                 media_type="image", filename="edited.png")


# --------------------------------------------------------------- copywriting

_COPY_TEMPLATES = {
    "moments": {
        "warm": "{topic}，把日子过成喜欢的样子。愿你眼里有光，心里有暖。",
        "playful": "今日份快乐已送达：{topic}！快乐不打烊，笑容管够。",
        "literary": "{topic}。时光清浅，岁月安然，所遇皆温柔。",
    },
    "xiaohongshu": {
        "warm": "姐妹们！{topic}真的绝了✨ 亲测好用，细节拉满，闭眼冲不踩雷～ #好物分享 #日常记录",
        "playful": "救命！{topic}也太上头了吧！！用了就回不去，姐妹们快码住📌 #种草 #宝藏",
        "literary": "关于{topic}，想说的话都在图里。慢下来，感受生活的小确幸。#生活美学 #治愈系",
    },
    "ad": {
        "warm": "{topic}，用心做好每一件小事。现在下单，专享首单礼遇。",
        "playful": "{topic}，快乐不等待！限时活动进行中，手慢无！",
        "literary": "{topic}——把专业，藏进日常。品质之选，值得信赖。",
    },
    "blessing": {
        "warm": "愿{topic}：平安喜乐，万事顺遂，所求皆如愿。",
        "playful": "{topic}快乐！好运连连，笑口常开，红包拿到手软！",
        "literary": "值此{topic}，遥祝安康顺遂，岁岁常欢愉，年年皆胜意。",
    },
}
_TONES = ("warm", "playful", "literary")
_TONE_ALIASES = {"温馨": "warm", "俏皮": "playful", "文艺": "literary",
                 "warm": "warm", "playful": "playful", "literary": "literary"}


def copywriting(kind: str, topic: str, tone: str = "warm",
                provider: Provider | None = None) -> str:
    if kind not in _COPY_TEMPLATES:
        return "文案类型可选：朋友圈 / 小红书 / 广告 / 祝福"
    tone_key = _TONE_ALIASES.get(tone.strip(), "warm")
    base = _COPY_TEMPLATES[kind][tone_key].format(topic=topic.strip() or "生活")
    if provider is not None and provider.available():
        try:
            polished = provider.chat(
                f"把这条文案润色得更自然动人，保持原意，只输出文案本身：{base}")
            if polished.strip():
                return polished.strip()
        except ProviderError:
            pass
    return base


# ---------------------------------------------------------------- love talk

_LOVE_TALK = {
    "cheesy": (
        "{name}，你知道吗？我最近在学游泳，因为我想游进你的心海。",
        "{name}，我本来想戒糖的，看到你之后，我觉得甜一点也没关系。",
        "{name}，你是不是会魔法？不然为什么我一看到你就心跳加速。",
    ),
    "gentle": (
        "{name}，今天路过花店，觉得这束花的颜色很像你笑起来的样子。",
        "{name}，不用赶路，慢慢走，我会一直在你身边陪你看风景。",
        "{name}，累了就靠一靠，我的肩膀永远为你留着。",
    ),
    "literary": (
        "{name}，山河远阔，人间烟火，无一是你，无一不是你。",
        "{name}，我寄清风与明月，愿你岁岁皆安然。",
        "{name}，此生有幸，遇见你，是我写过最短的情诗。",
    ),
}
_LOVE_ALIASES = {"土味": "cheesy", "温柔": "gentle", "文艺": "literary",
                 "cheesy": "cheesy", "gentle": "gentle", "literary": "literary"}


def love_talk(name: str = "你", mode: str = "gentle", seed: int = 0) -> str:
    key = _LOVE_ALIASES.get(mode.strip(), "gentle")
    lines = _LOVE_TALK[key]
    return lines[abs(seed) % len(lines)].format(name=name.strip() or "你")


# ---------------------------------------------------------- document summary

class PdfError(Exception):
    pass


def extract_pdf_text(data: bytes) -> str:
    """Extract text-layer strings from a PDF (FlateDecode streams, Tj/TJ).

    Scanned/image-only PDFs have no text layer: raise PdfError saying so.
    """
    if not data.startswith(b"%PDF"):
        raise PdfError("not a PDF file")
    texts: list[str] = []
    for m in re.finditer(rb"stream\r?\n(.*?)endstream", data, re.S):
        raw = m.group(1)
        try:
            content = zlib.decompressobj().decompress(raw)
        except zlib.error:
            continue
        for s in re.findall(rb"\((?:\\.|[^()\\])*\)\s*Tj", content):
            texts.append(_pdf_unescape(s))
        for arr in re.findall(rb"\[(.*?)\]\s*TJ", content, re.S):
            parts = re.findall(rb"\((?:\\.|[^()\\])*\)", arr)
            texts.append("".join(_pdf_unescape(p) for p in parts))
    joined = "\n".join(t for t in texts if t.strip())
    if not joined.strip():
        raise PdfError("该 PDF 没有可提取的文本层（可能是扫描件），暂不支持 OCR")
    return joined


def _pdf_unescape(s: bytes) -> str:
    s = s.replace(b"\\n", b"\n").replace(b"\\r", b"").replace(b"\\(", b"(") \
         .replace(b"\\)", b")").replace(b"\\\\", b"\\")
    try:
        return s.decode("utf-8")
    except UnicodeDecodeError:
        return s.decode("latin-1")


def summarize_text(text: str, provider: Provider | None = None,
                   max_points: int = 5) -> str:
    """Structured summary: provider-polished when available, else extractive."""
    text = text.strip()
    if not text:
        return "没有可摘要的内容。"
    if provider is not None and provider.available():
        try:
            out = provider.chat(
                f"用中文把下面内容总结成结构化摘要：先一句话结论，再列最多{max_points}条要点：\n\n{text[:8000]}")
            if out.strip():
                return out.strip()
        except ProviderError:
            pass
    sentences = [s.strip() for s in re.split(r"[。！？.!?\n]", text) if len(s.strip()) >= 8]
    scored = sorted(sentences, key=lambda s: -len(s))[:max_points]
    ordered = [s for s in sentences if s in scored]
    conclusion = sentences[0] if sentences else text[:60]
    lines = [f"一句话结论：{conclusion}", "要点："]
    lines += [f"- {s}" for s in ordered[:max_points]]
    return "\n".join(lines)
