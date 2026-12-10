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

    def transcribe(self, audio: bytes, filename: str = "audio.wav") -> list[dict]:
        """Speech-to-text: returns [{start, end, text, speaker}]."""
        raise ProviderError(NO_PROVIDER_MSG)

    def ocr(self, image: bytes) -> str:
        """Extract text from an image (chat screenshots)."""
        raise ProviderError(NO_PROVIDER_MSG)


class OpenAICompatibleProvider(Provider):
    name = "openai-compatible"

    def __init__(self, base_url: str = "", api_key: str = "", model: str = "",
                 image_model: str = "", asr_model: str = "",
                 vision_model: str = "", opener=None):
        self.base_url = (base_url or os.environ.get("LLM_BASE_URL", "https://api.openai.com/v1")).rstrip("/")
        self.api_key = api_key or os.environ.get("LLM_API_KEY", "")
        self.model = model or os.environ.get("LLM_MODEL", "gpt-4o-mini")
        self.image_model = image_model or os.environ.get("LLM_IMAGE_MODEL", "")
        self.asr_model = asr_model or os.environ.get("ASR_MODEL", "whisper-1")
        self.vision_model = (vision_model or os.environ.get("VISION_MODEL", "")
                             or self.model)
        self._opener = opener or urllib.request.build_opener()

    def available(self) -> bool:
        return bool(self.api_key)

    def _post(self, path: str, body: dict) -> dict:
        req = urllib.request.Request(f"{self.base_url}{path}",
                                     data=json.dumps(body).encode(), method="POST")
        req.add_header("Content-Type", "application/json")
        req.add_header("Authorization", f"Bearer {self.api_key}")
        try:
            from .resilience import hard_call
            def _fetch():
                with self._opener.open(req, timeout=90) as resp:
                    return json.loads(resp.read().decode())
            return hard_call(_fetch, 90)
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

    def _post_multipart(self, path: str, fields: dict,
                        file_field: str, filename: str,
                        file_bytes: bytes) -> dict:
        boundary = "----wmb-boundary-7d1a"
        chunks = []
        for name, value in fields.items():
            chunks.append(f"--{boundary}\r\nContent-Disposition: form-data; "
                          f'name="{name}"\r\n\r\n{value}\r\n'.encode())
        chunks.append(f"--{boundary}\r\nContent-Disposition: form-data; "
                      f'name="{file_field}"; filename="{filename}"\r\n'
                      "Content-Type: application/octet-stream\r\n\r\n".encode())
        chunks.append(file_bytes)
        chunks.append(f"\r\n--{boundary}--\r\n".encode())
        body = b"".join(chunks)
        req = urllib.request.Request(f"{self.base_url}{path}", data=body,
                                     method="POST")
        req.add_header("Content-Type",
                       f"multipart/form-data; boundary={boundary}")
        req.add_header("Authorization", f"Bearer {self.api_key}")
        try:
            from .resilience import hard_call
            def _fetch():
                with self._opener.open(req, timeout=180) as resp:
                    return json.loads(resp.read().decode())
            return hard_call(_fetch, 180)
        except Exception as e:
            raise ProviderError(f"provider call failed: {e}")

    def transcribe(self, audio: bytes, filename: str = "audio.wav") -> list[dict]:
        if not self.available():
            raise ProviderError(NO_PROVIDER_MSG)
        data = self._post_multipart(
            "/audio/transcriptions",
            {"model": self.asr_model, "response_format": "verbose_json"},
            "file", filename or "audio.wav", audio)
        segments = data.get("segments")
        if isinstance(segments, list) and segments:
            return [{"start": float(s.get("start", 0.0)),
                     "end": float(s.get("end", 0.0)),
                     "text": str(s.get("text", "")).strip(),
                     "speaker": str(s.get("speaker", ""))}
                    for s in segments]
        text = str(data.get("text", "")).strip()
        if not text:
            raise ProviderError("unexpected transcription response shape")
        return [{"start": 0.0, "end": float(data.get("duration", 0.0)),
                 "text": text, "speaker": ""}]

    def ocr(self, image: bytes) -> str:
        if not self.available():
            raise ProviderError(NO_PROVIDER_MSG)
        import base64
        mime = "image/png" if image[:4] == b"\x89PNG" else "image/jpeg"
        data_uri = f"data:{mime};base64," + base64.b64encode(image).decode()
        data = self._post("/chat/completions", {
            "model": self.vision_model,
            "messages": [{"role": "user", "content": [
                {"type": "text",
                 "text": "提取这张聊天截图里的全部文字，按发送顺序逐行输出，"
                         "每行格式：发送方: 内容。只输出文字，不要解释。"},
                {"type": "image_url", "image_url": {"url": data_uri}},
            ]}],
        })
        try:
            return data["choices"][0]["message"]["content"].strip()
        except (KeyError, IndexError, TypeError, AttributeError):
            raise ProviderError("unexpected ocr response shape")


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

    def transcribe(self, audio: bytes, filename: str = "audio.wav") -> list[dict]:
        if not self.available():
            raise ProviderError(NO_PROVIDER_MSG)
        result = self._handler("transcribe",
                               {"audio": audio, "filename": filename})
        return list(result)

    def ocr(self, image: bytes) -> str:
        if not self.available():
            raise ProviderError(NO_PROVIDER_MSG)
        return str(self._handler("ocr", {"image": image}))


def default_provider() -> Provider:
    p = OpenAICompatibleProvider()
    return p if p.available() else Provider()
