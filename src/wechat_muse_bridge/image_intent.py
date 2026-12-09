"""Image understanding before replying (user rule 2026-12-10).

Every inbound image must be looked at first: what the image shows and what
the sender likely wants. Only an explicit watermark request (or a visible
watermark plus watermark-task context) enters the watermark flow.
Screenshots are answered by content: what the page says and what to do.
A templated "received your image, removing watermark" reply to an image
nobody looked at is a defect (the OpenRouter verification screenshot case).
"""
from __future__ import annotations

WATERMARK_WORDS = ("去水印", "水印", "watermark", "去掉水印", "除水印")
SCREENSHOT_HINTS = ("截图", "页面", "验证", "报错", "错误", "登录", "注册", "verification", "error", "verifying")


def wants_watermark(user_text: str, recent_texts: list[str] | None = None) -> bool:
    text = (user_text or "").lower()
    if any(w in text for w in WATERMARK_WORDS):
        return True
    joined = " ".join(recent_texts or []).lower()
    return any(w in joined for w in WATERMARK_WORDS)


def decide_image_action(vision: dict, user_text: str = "", recent_texts: list[str] | None = None) -> str:
    """Return 'watermark' | 'answer_content' | 'ask_intent'.

    vision: {"kind": "screenshot"|"photo"|"document"|"unknown",
             "summary": str, "has_watermark": bool, "answer": str}
    """
    kind = str(vision.get("kind", "unknown")).lower()
    has_wm = bool(vision.get("has_watermark"))
    explicit = wants_watermark(user_text, recent_texts)
    if explicit and (has_wm or kind in ("photo", "document")):
        return "watermark"
    if kind == "screenshot":
        return "answer_content"
    if explicit and has_wm:
        return "watermark"
    if kind in ("photo", "document"):
        # A photo with a watermark but no watermark request in context:
        # still answer content first; mention the watermark, don't assume.
        return "answer_content"
    return "ask_intent"


def compose_content_reply(vision: dict) -> str:
    answer = str(vision.get("answer", "")).strip()
    summary = str(vision.get("summary", "")).strip()
    if answer:
        return answer
    if summary:
        return f"我看了这张图：{summary}。你想让我帮你处理哪一部分？告诉我，我直接办。"
    return "图我收到了，正在看清内容。你想让我处理什么（比如去水印、看图里的问题、还是别的）？告诉我，我直接办。"


def compose_watermark_opening(vision: dict) -> str:
    where = str(vision.get("watermark_where", "")).strip()
    if where:
        return f"图我看过了，水印在{where}。我现在处理，大概需要1-3分钟，好了马上发你，原图不会破坏。"
    return "图我看过了，确认有水印。我现在处理，大概需要1-3分钟，好了马上发你，原图不会破坏。"
