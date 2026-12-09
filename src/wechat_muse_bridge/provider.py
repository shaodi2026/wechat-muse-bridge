"""Pluggable generation provider interface.

Generation-heavy features (image generation/editing, document summaries,
translation, voice) need a model. Two ways to supply one:
- Muse hook driver: the assistant itself does the work and returns media.
- Standalone daemon: any OpenAI-compatible endpoint configured by env.

When no provider is configured, features return an explicit degradation
message instead of pretending to generate.
"""

from __future__ import annotations

import json
import os
import urllib.request

NO_PROVIDER_MSG = ("这个功能需要生成模型：请在 Muse 里用 hook 驱动运行，"
                   "或为守护进程配置 LLM_API_KEY / LLM_BASE_URL 后再试。")


class ProviderError(Exception):
    pass


class Provider:
    """Base interface. Subclasses implement chat() and optionally image()."""

    name = "none"

    def available(self) -> bool:
        return False

    def chat(self, prompt: str, system: str = "") -> str:
        raise ProviderError(NO_PROVIDER_MSG)

    def image(self, prompt: str) -> bytes:
        raise ProviderError(NO_PROVIDER_MSG)

    def edit_image(self, image: bytes, instruction: str) -> bytes:
        raise ProviderError(NO_PROVIDER_MSG)


class OpenAICompatibleProvider(Provider):
    name = "openai-compatible"

    def __init__(self, base_url: str = "", api_key: str = "", model: str = "",
                 image_model: str = "", opener=None):
        self.base_url = (base_url or os.environ.get("LLM_BASE_URL", "https://api.openai.com/v1")).rstrip("/")
        self.api_key = api_key or os.environ.get("LLM_API_KEY", "")
        self.model = model or os.environ.get("LLM_MODEL", "gpt-4o-mini")
        self.image_model = image_model or os.environ.get("LLM_IMAGE_MODEL", "")
        self._opener = opener or urllib.request.build_opener()

    def available(self) -> bool:
        return bool(self.api_key)

    def _post(self, path: str, body: dict) -> dict:
        req = urllib.request.Request(f"{self.base_url}{path}",
                                     data=json.dumps(body).encode(), method="POST")
        req.add_header("Content-Type", "application/json")
        req.add_header("Authorization", f"Bearer {self.api_key}")
        try:
            with self._opener.open(req, timeout=90) as resp:
                return json.loads(resp.read().decode())
        except Exception as e:
            raise ProviderError(f"provider call failed: {e}")

    def chat(self, prompt: str, system: str = "") -> str:
        if not self.available():
            raise ProviderError(NO_PROVIDER_MSG)
        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})
        data = self._post("/chat/completions", {"model": self.model, "messages": messages})
        try:
            return data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            raise ProviderError("unexpected provider response shape")

    def image(self, prompt: str) -> bytes:
        if not self.available() or not self.image_model:
            raise ProviderError(NO_PROVIDER_MSG)
        data = self._post("/images/generations",
                          {"model": self.image_model, "prompt": prompt,
                           "response_format": "b64_json"})
        import base64
        try:
            return base64.b64decode(data["data"][0]["b64_json"])
        except (KeyError, IndexError, TypeError, ValueError):
            raise ProviderError("unexpected image response shape")


class HookProvider(Provider):
    """Muse hook driver: generation is delegated to the assistant.

    The hook writes a job file and waits for the assistant to drop a result
    file next to it. In tests a callable can be injected directly.
    """

    name = "muse-hook"

    def __init__(self, handler=None):
        self._handler = handler

    def available(self) -> bool:
        return self._handler is not None

    def chat(self, prompt: str, system: str = "") -> str:
        if not self.available():
            raise ProviderError(NO_PROVIDER_MSG)
        return str(self._handler("chat", {"prompt": prompt, "system": system}))

    def image(self, prompt: str) -> bytes:
        if not self.available():
            raise ProviderError(NO_PROVIDER_MSG)
        return bytes(self._handler("image", {"prompt": prompt}))

    def edit_image(self, image: bytes, instruction: str) -> bytes:
        if not self.available():
            raise ProviderError(NO_PROVIDER_MSG)
        return bytes(self._handler("edit_image",
                                   {"image": image, "instruction": instruction}))


def default_provider() -> Provider:
    p = OpenAICompatibleProvider()
    return p if p.available() else Provider()
