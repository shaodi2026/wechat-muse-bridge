"""Per-customer model choice: the customer picks, the bridge switches.

seq56/57 evidence (2026-12-10): the customer asked "我可以选择大模型
使用吗" and then asked for model switching to be set up. The FAQ now
promises choice + switching, so the product must honor it: a customer
says "用 DeepSeek" / "切换到 Gemini" and later answers prefer that
layer, with the parallel race as fallback so a slow preferred layer
never breaks the 3s first-response rule.

Customer-facing wording never lists our internal chain; it only
confirms the customer's own choice back to them.
"""
from __future__ import annotations

import json
import os
import threading

# Customer words -> layer base_url fragment. Only providers a customer
# can plausibly name; matching is substring on the customer's text.
PROVIDER_WORDS = (
    ("deepseek", "siliconflow"), ("硅基", "siliconflow"),
    ("gemini", "generativelanguage"), ("谷歌", "generativelanguage"),
    ("groq", "groq"),
    ("openrouter", "openrouter"),
    ("智谱", "bigmodel"), ("智普", "bigmodel"), ("glm", "bigmodel"),
    ("通义", "dashscope"), ("qwen", "dashscope"),
)

SWITCH_WORDS = ("切换", "换成", "换到", "改用", "用", "使用", "指定", "选")
RESET_WORDS = ("自动选", "自动选择", "你来选", "随便", "默认")


def detect_switch(text: str) -> tuple[str, str] | None:
    """Return (provider_fragment, customer_word) when the customer asks
    to use/switch to a named model; ("", word) for reset-to-auto."""
    t = (text or "").strip().lower()
    if not t:
        return None
    if any(w in t for w in RESET_WORDS) and ("模型" in t or "大模型" in t):
        return "", "自动"
    has_switch = any(w in t for w in SWITCH_WORDS)
    # Bare model name ("智普模型", seq60; "kimi", seq59) is switch
    # intent too: a short message naming a provider, or one ending
    # in 模型， asks to use that model — never deflect it as an
    # internal-info probe.
    bare = len(t) <= 12 or t.endswith("模型")
    if not has_switch and not bare:
        return None
    for word, frag in PROVIDER_WORDS:
        if word in t:
            return frag, word
    return None


class ModelPreferenceStore:
    """JSON-persisted per-customer preferred provider fragment."""

    def __init__(self, path: str):
        self.path = path
        self._lock = threading.Lock()
        self._prefs: dict[str, str] = {}
        if os.path.exists(path):
            try:
                self._prefs = json.load(open(path, encoding="utf-8"))
            except Exception:  # noqa: BLE001 - corrupt store starts empty
                self._prefs = {}

    def get(self, customer: str) -> str:
        with self._lock:
            return self._prefs.get(customer, "")

    def set(self, customer: str, fragment: str) -> None:
        with self._lock:
            if fragment:
                self._prefs[customer] = fragment
            else:
                self._prefs.pop(customer, None)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self._prefs, f, ensure_ascii=False)
            os.replace(tmp, self.path)


def preferred_layer_index(layers, fragment: str) -> int:
    if not fragment:
        return -1
    for i, layer in enumerate(layers):
        if fragment in (layer.config.base_url or ""):
            return i
    return -1
