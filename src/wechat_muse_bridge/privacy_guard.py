"""Customer-facing privacy guard (user rule 2026-12-10 06:47).

Customers hear only what serves them: direct answers and done work.
Internal information is never disclosed: how many models are connected,
which providers/models, keys, system architecture, internal processes,
other customers' information, account or authorization details. Such
questions get a polite deflection that neither confirms nor denies
specifics and points at what we can do for them.
"""
from __future__ import annotations

INTERNAL_TOPICS = (
    "几个大模型", "几个模型", "多少个模型", "大模型数量", "用的什么模型",
    "哪家模型", "哪个模型", "什么大模型", "模型名称", "密钥", "api key",
    "apikey", "系统架构", "架构", "内部流程", "怎么实现的", "后台怎么",
    "其他客户", "别的客户", "二维码授权", "授权账号", "你的账号",
    "groq", "gemini", "deepseek", "硅基流动", "智谱", "openrouter",
    "gpt", "模型供应商", "接了几个", "接入几个",
)

LEAK_MARKERS = (
    "groq", "gemini", "deepseek", "硅基流动", "智谱", "openrouter",
    "gsk_", "api_key", "apikey", "密钥是", "接入了", "个大模型",
    "gpt-oss", "glm-4", "qwen",
)

DEFLECTION = "这个不方便透露。我能直接帮你办事：翻译图片文字、去水印、生成图片和视频、整理文件这些都可以，你说要处理什么，我马上办。"


def is_internal_question(text: str) -> bool:
    t = (text or "").lower()
    return any(k in t for k in INTERNAL_TOPICS)


def privacy_reply(text: str) -> str | None:
    if is_internal_question(text):
        return DEFLECTION
    return None


def contains_leak(reply: str) -> bool:
    t = (reply or "").lower()
    return any(k in t for k in LEAK_MARKERS)
