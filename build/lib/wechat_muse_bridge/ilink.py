"""iLink client core: QR login, long-poll receive, send, media upload.

Protocol facts this client is built on (public ClawBot/iLink behaviour):
- QR login: request a QR code, poll its status (waiting / scanned /
  confirmed / expired); on confirmation the gateway returns `bot_token`,
  `base_url` and `account_id` (the ilink bot id).
- Receive: `getupdates` long-poll; the server may hold the request up to
  ~35s and returns immediately when messages arrive. Responses carry a
  cursor (`get_updates_buf`) that must be echoed on the next call.
- Send: `sendmessage` with a text item; replies should carry the
  `context_token` from the incoming message so the conversation threads
  correctly, and proactive pushes reuse the cached context_token.
- Media: `getuploadurl` -> AES-128-ECB encrypt -> PUT to CDN -> sendmessage
  with a media item referencing the uploaded file.

Endpoint paths and field names are configurable (`IlinkConfig`) because the
gateway is the source of truth; any unexpected response raises a typed
error with the raw payload attached instead of guessing. Live verification
against a real QR scan is required before production use — see README.
"""

from __future__ import annotations

import base64
import hashlib
import json
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass, field
from enum import Enum

from . import aes
from .queue import QueuedMessage

DEFAULT_BASE_URL = "https://ilinkai.weixin.qq.com"
LONG_POLL_HOLD_SECONDS = 35


class IlinkError(Exception):
    def __init__(self, message: str, payload: object = None):
        super().__init__(message)
        self.payload = payload


class AuthExpiredError(IlinkError):
    pass


class QrStatus(Enum):
    WAITING = "waiting"
    SCANNED = "scanned"
    CONFIRMED = "confirmed"
    EXPIRED = "expired"


@dataclass
class IlinkConfig:
    base_url: str = DEFAULT_BASE_URL
    qr_path: str = "/ilink/bot/get_bot_qrcode"
    qr_status_path: str = "/ilink/bot/get_qrcode_status"
    get_updates_path: str = "/ilink/bot/getupdates"
    send_message_path: str = "/ilink/bot/sendmessage"
    get_upload_url_path: str = "/ilink/bot/getuploadurl"
    request_timeout: float = LONG_POLL_HOLD_SECONDS + 10
    channel_version: str = "wechat-muse-bridge/1.0.0"


@dataclass
class LoginResult:
    bot_token: str
    base_url: str
    account_id: str


@dataclass
class SendResult:
    message_id: str
    echoed: bool = False


class IlinkClient:
    def __init__(self, config: IlinkConfig | None = None, bot_token: str = "",
                 account_id: str = "", opener=None):
        self.config = config or IlinkConfig()
        self.bot_token = bot_token
        self.account_id = account_id
        self._opener = opener or urllib.request.build_opener()
        self.cursor: str = ""
        self._context_tokens: dict[str, str] = {}
        self._sent_ids: dict[str, float] = {}   # client_msg_id -> sent_at (echo check)
        self.login_at: float = 0.0
        self.last_poll_ok_at: float = 0.0
        self.last_error: str = ""
        self.poll_failures: int = 0

    # -- transport ---------------------------------------------------------

    def _request(self, path: str, payload: dict, timeout: float | None = None,
                 auth: bool = True) -> dict:
        url = self.config.base_url.rstrip("/") + path
        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(url, data=body, method="POST")
        req.add_header("Content-Type", "application/json")
        req.add_header("X-Channel-Version", self.config.channel_version)
        if auth and self.bot_token:
            req.add_header("Authorization", f"Bearer {self.bot_token}")
        try:
            with self._opener.open(req, timeout=timeout or self.config.request_timeout) as resp:
                raw = resp.read()
        except urllib.error.HTTPError as e:
            raw = e.read() if hasattr(e, "read") else b""
            if e.code in (401, 403):
                raise AuthExpiredError(f"gateway rejected credentials (HTTP {e.code})", raw[:500])
            raise IlinkError(f"HTTP {e.code} from {path}", raw[:500])
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise IlinkError(f"network error calling {path}: {e}")
        try:
            data = json.loads(raw.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            raise IlinkError(f"non-JSON response from {path}", raw[:500])
        if not isinstance(data, dict):
            raise IlinkError(f"unexpected response shape from {path}", data)
        ret = data.get("ret", data.get("code", 0))
        if ret not in (0, None):
            msg = str(data.get("errmsg") or data.get("msg") or f"ret={ret}")
            if ret in (401, 403, -14) or "token" in msg.lower() and "invalid" in msg.lower():
                raise AuthExpiredError(f"auth expired: {msg}", data)
            raise IlinkError(f"gateway error: {msg}", data)
        return data

    def _request_get(self, path: str, params: dict,
                     timeout: float | None = None) -> dict:
        """GET with query params (QR endpoints are GET-only on the real
        gateway; verified 2026-12-10: POST returns ret=1)."""
        url = (self.config.base_url.rstrip("/") + path + "?"
               + urllib.parse.urlencode(params))
        req = urllib.request.Request(url, method="GET")
        req.add_header("X-Channel-Version", self.config.channel_version)
        try:
            with self._opener.open(req, timeout=timeout or self.config.request_timeout) as resp:
                raw = resp.read()
        except urllib.error.HTTPError as e:
            raw = e.read() if hasattr(e, "read") else b""
            raise IlinkError(f"HTTP {e.code} from {path}", raw[:500])
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise IlinkError(f"network error calling {path}: {e}")
        try:
            data = json.loads(raw.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            raise IlinkError(f"non-JSON response from {path}", raw[:500])
        if not isinstance(data, dict):
            raise IlinkError(f"unexpected response shape from {path}", data)
        ret = data.get("ret", data.get("code", 0))
        if ret not in (0, None):
            msg = str(data.get("errmsg") or data.get("msg") or f"ret={ret}")
            raise IlinkError(f"gateway error: {msg}", data)
        return data

    def download_media(self, descriptor: dict) -> bytes:
        """Fetch inbound media bytes from its CDN descriptor.

        Descriptor fields follow the gateway media item shape (url /
        download_url plus optional aeskey for AES-128-ECB payloads).
        """
        if not isinstance(descriptor, dict):
            raise IlinkError("media descriptor is not an object")
        url = str(descriptor.get("url") or descriptor.get("download_url")
                  or descriptor.get("cdn_url") or "")
        if not url:
            raise IlinkError("media descriptor has no download URL", descriptor)
        req = urllib.request.Request(url, method="GET")
        try:
            with self._opener.open(req, timeout=self.config.request_timeout) as resp:
                data = resp.read()
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise IlinkError(f"media download failed: {e}")
        aeskey = descriptor.get("aeskey") or descriptor.get("aes_key") or ""
        if aeskey:
            try:
                key = base64.b64decode(str(aeskey))
            except Exception:
                key = str(aeskey).encode()
            if len(key) in (16, 24, 32):
                data = aes.pkcs7_unpad(aes.decrypt_ecb(key, data))
        return data

    # -- QR login ------------------------------------------------------------
    # Real-gateway shapes verified 2026-12-10:
    #   GET /ilink/bot/get_bot_qrcode?bot_type=3
    #     -> {qrcode, qrcode_img_content, ret: 0}
    #   GET /ilink/bot/get_qrcode_status?qrcode=<id>
    #     -> {status: confirmed, bot_token, ilink_bot_id, ...}

    def fetch_qrcode(self) -> dict:
        """Returns {qrcode_id, qrcode_url, qrcode_img_content}."""
        data = self._request_get(self.config.qr_path, {"bot_type": "3"})
        qid = data.get("qrcode") or data.get("qrcode_id")
        img = data.get("qrcode_img_content") or ""
        qurl = data.get("qrcode_url") or data.get("url") or ""
        if not qid:
            raise IlinkError("qrcode response missing qrcode", data)
        return {"qrcode_id": str(qid), "qrcode_url": str(qurl),
                "qrcode_img_content": str(img)}

    def poll_qrcode_status(self, qrcode_id: str) -> tuple[QrStatus, LoginResult | None]:
        data = self._request_get(self.config.qr_status_path, {"qrcode": qrcode_id})
        status_raw = str(data.get("status", "")).lower()
        if status_raw in ("confirmed", "success", "ok"):
            token = data.get("bot_token") or data.get("token") or ""
            if not token:
                raise IlinkError("confirmed login without bot_token", data)
            result = LoginResult(
                bot_token=str(token),
                base_url=str(data.get("base_url") or self.config.base_url),
                account_id=str(data.get("account_id") or data.get("ilink_bot_id") or ""),
            )
            self.bot_token = result.bot_token
            self.account_id = result.account_id
            if result.base_url:
                self.config.base_url = result.base_url
            self.login_at = time.time()
            return QrStatus.CONFIRMED, result
        if status_raw in ("scanned", "scaned"):
            return QrStatus.SCANNED, None
        if status_raw in ("expired", "expire", "timeout"):
            return QrStatus.EXPIRED, None
        return QrStatus.WAITING, None

    def wait_for_login(self, qrcode_id: str, timeout: float = 300,
                       interval: float = 2.0, sleep=time.sleep,
                       on_status=None) -> LoginResult:
        deadline = time.time() + timeout
        last = None
        while time.time() < deadline:
            status, result = self.poll_qrcode_status(qrcode_id)
            if on_status and status != last:
                on_status(status)
            last = status
            if status is QrStatus.CONFIRMED and result:
                return result
            if status is QrStatus.EXPIRED:
                raise IlinkError("QR code expired; fetch a new one")
            sleep(interval)
        raise IlinkError("login timed out waiting for scan confirmation")

    # -- receive -------------------------------------------------------------

    def get_updates(self, timeout: float | None = None) -> list[QueuedMessage]:
        payload = {"get_updates_buf": self.cursor, "timeout": LONG_POLL_HOLD_SECONDS}
        try:
            data = self._request(self.config.get_updates_path, payload,
                                 timeout=timeout or self.config.request_timeout)
        except IlinkError as e:
            self.poll_failures += 1
            self.last_error = str(e)
            raise
        self.poll_failures = 0
        self.last_poll_ok_at = time.time()
        new_cursor = data.get("get_updates_buf") or data.get("cursor") or ""
        if new_cursor:
            self.cursor = str(new_cursor)
        messages = []
        for item in data.get("msgs") or data.get("messages") or []:
            msg = self._parse_message(item)
            if msg is not None:
                messages.append(msg)
        return messages

    def _parse_message(self, item: dict) -> QueuedMessage | None:
        if not isinstance(item, dict):
            return None
        msg_id = str(item.get("msg_id") or item.get("message_id") or item.get("id") or "")
        if not msg_id:
            msg_id = "gen-" + hashlib.sha256(json.dumps(item, sort_keys=True).encode()).hexdigest()[:16]
        sender = str(item.get("from_user_id") or item.get("sender") or item.get("from") or "")
        text = ""
        media: list[dict] = []
        for part in item.get("item_list") or []:
            if not isinstance(part, dict):
                continue
            ptype = str(part.get("type") or "")
            if ptype == "text":
                text += str((part.get("text_item") or {}).get("text") or part.get("text") or "")
            elif ptype in ("image", "video", "file", "voice"):
                desc = part.get(f"{ptype}_item") or part.get("media") or part
                media.append({"type": ptype, "descriptor": desc})
        if not text:
            text = str(item.get("text") or item.get("content") or "")
        ctx = str(item.get("context_token") or "")
        if sender and ctx:
            self._context_tokens[sender] = ctx
        raw = dict(item)
        if media:
            raw["media"] = media
        group_id = str(item.get("group_id") or item.get("chatroom_id") or "")
        if group_id:
            raw["group_id"] = group_id
        return QueuedMessage(msg_id=msg_id, sender=sender, text=text,
                             context_token=ctx, raw=raw)

    def context_token_for(self, sender: str) -> str:
        return self._context_tokens.get(sender, "")

    def cache_context_token(self, sender: str, token: str) -> None:
        if sender and token:
            self._context_tokens[sender] = token

    # -- send ------------------------------------------------------------------

    def send_text(self, to_user: str, text: str, context_token: str = "") -> SendResult:
        if not self.bot_token:
            raise IlinkError("not logged in: bot_token missing")
        client_msg_id = uuid.uuid4().hex
        payload = {
            "msg": {
                "to_user_id": to_user,
                "client_msg_id": client_msg_id,
                "message_type": 1,
                "message_state": 2,
                "context_token": context_token or self.context_token_for(to_user),
                "item_list": [{"type": "text", "text_item": {"text": text}}],
            }
        }
        data = self._request(self.config.send_message_path, payload)
        server_id = str(data.get("message_id") or data.get("msg_id") or client_msg_id)
        self._sent_ids[client_msg_id] = time.time()
        return SendResult(message_id=server_id)

    def verify_echo(self, client_msg_id: str, timeout: float = 15,
                    sleep=time.sleep) -> bool:
        """Anti-duplicate guard: confirm our sent message echoes back.

        Some gateways echo the bot's own messages through getupdates. If the
        echo never arrives we report False so callers can audit instead of
        blindly resending (which would duplicate the message for the user).
        """
        deadline = time.time() + timeout
        while time.time() < deadline:
            for msg in self.get_updates(timeout=5):
                raw = msg.raw or {}
                if str(raw.get("client_msg_id") or "") == client_msg_id:
                    return True
            sleep(0.2)
        return False

    def proactive_text(self, to_user: str, text: str) -> SendResult:
        token = self.context_token_for(to_user)
        if not token:
            raise IlinkError(
                f"no context_token for {to_user}: user must message the bot first")
        return self.send_text(to_user, text, context_token=token)

    # -- media -------------------------------------------------------------------

    def upload_media(self, data: bytes, media_type: str = "image",
                     filename: str = "media.bin") -> dict:
        """getuploadurl -> AES-128-ECB encrypt -> CDN PUT -> media descriptor."""
        if not self.bot_token:
            raise IlinkError("not logged in: bot_token missing")
        aes_key = hashlib.sha256(uuid.uuid4().bytes + data[:64]).digest()[:16]
        file_md5 = hashlib.md5(data).hexdigest()
        encrypted = aes.encrypt_ecb(aes_key, data)
        req_payload = {
            "filekey": uuid.uuid4().hex,
            "media_type": media_type,
            "filename": filename,
            "rawsize": len(data),
            "rawfilemd5": file_md5,
            "filesize": len(encrypted),
            "aeskey": base64.b64encode(aes_key).decode(),
        }
        grant = self._request(self.config.get_upload_url_path, req_payload)
        upload_url = grant.get("upload_url") or grant.get("url") or ""
        if not upload_url:
            raise IlinkError("getuploadurl response missing upload_url", grant)
        put = urllib.request.Request(str(upload_url), data=encrypted, method="PUT")
        put.add_header("Content-Type", "application/octet-stream")
        try:
            with self._opener.open(put, timeout=60) as resp:
                resp.read()
        except (urllib.error.URLError, OSError) as e:
            raise IlinkError(f"CDN upload failed: {e}")
        return {
            "filekey": req_payload["filekey"],
            "media_type": media_type,
            "aeskey": req_payload["aeskey"],
            "rawsize": len(data),
            "filesize": len(encrypted),
            "download_url": str(grant.get("download_url") or ""),
        }

    def send_media(self, to_user: str, data: bytes, media_type: str = "image",
                   filename: str = "media.bin", context_token: str = "") -> SendResult:
        media = self.upload_media(data, media_type=media_type, filename=filename)
        item_type = {"image": "image", "video": "video", "file": "file"}.get(media_type, "file")
        payload = {
            "msg": {
                "to_user_id": to_user,
                "client_msg_id": uuid.uuid4().hex,
                "message_type": 1,
                "message_state": 2,
                "context_token": context_token or self.context_token_for(to_user),
                "item_list": [{
                    "type": item_type,
                    f"{item_type}_item": {
                        "media": {
                            "filekey": media["filekey"],
                            "aeskey": media["aeskey"],
                            "rawsize": media["rawsize"],
                            "filesize": media["filesize"],
                        }
                    },
                }],
            }
        }
        resp = self._request(self.config.send_message_path, payload)
        return SendResult(message_id=str(resp.get("message_id") or resp.get("msg_id") or ""))


@dataclass
class BackoffPolicy:
    """Exponential backoff with cap, for poll reconnects."""

    base: float = 1.0
    cap: float = 60.0
    factor: float = 2.0
    _failures: int = field(default=0, repr=False)

    def next_delay(self) -> float:
        delay = min(self.cap, self.base * (self.factor ** self._failures))
        self._failures += 1
        return delay

    def reset(self) -> None:
        self._failures = 0

    @property
    def failures(self) -> int:
        return self._failures
