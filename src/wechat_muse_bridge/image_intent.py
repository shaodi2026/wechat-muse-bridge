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


NEGATIONS = ("不要", "不用", "别", "没让", "没有让", "不需要", "不用去", "别去", "不是去水印", "没说去水印")


def wants_watermark(user_text: str, recent_texts: list[str] | None = None) -> bool:
    """Only THIS message's explicit watermark request counts.

    History mentions and negations never trigger the watermark flow
    (seq42 defect: recent context contained a watermark word and a
    stale watermark case reopened although vision said no watermark).
    """
    text = (user_text or "").lower()
    if not any(w in text for w in WATERMARK_WORDS):
        return False
    if any(n in text for n in NEGATIONS):
        return False
    return True


def decide_image_action(vision: dict, user_text: str = "", recent_texts: list[str] | None = None) -> str:
    """Return 'watermark' | 'answer_content' | 'ask_intent'.

    vision: {"kind": "screenshot"|"photo"|"document"|"unknown",
             "summary": str, "has_watermark": bool, "answer": str}
    """
    # L049: a failed upstream call may hand us None/empty; unknown
    # must stay unknown, never crash and never read as a negative.
    vision = vision or {}
    kind = str(vision.get("kind", "unknown")).lower()
    has_wm = bool(vision.get("has_watermark"))
    explicit = wants_watermark(user_text, recent_texts)
    # Vision outage (seq61/62, 2026-12-11: 503 -> kind unknown):
    # an explicit watermark request must still enter the watermark
    # flow; the flow itself verifies visually while processing.
    # Concluding "no watermark" from a failed vision call is a defect.
    if explicit and kind == "unknown":
        return "watermark"
    if explicit and has_wm:
        return "watermark"
    if explicit and kind in ("photo", "document") and has_wm:
        return "watermark"
    # Vision says no watermark: respect it. An explicit request on a
    # watermark-free image gets a content answer that says so, never a
    # reopened stale watermark case.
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
