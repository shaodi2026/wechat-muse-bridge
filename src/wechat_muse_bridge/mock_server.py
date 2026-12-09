"""Local mock iLink gateway for tests, demos and benchmarks.

Implements the same endpoint shapes the client expects, using only
http.server. Behaviour knobs:
- QR flow: first status poll -> scanned, second -> confirmed (configurable).
- getupdates: returns queued inbound messages, echoes cursor, optionally
  holds briefly to simulate the long-poll.
- sendmessage: records outbound messages, returns a message_id, and echoes
  the bot's own message back through getupdates (for echo verification).
- getuploadurl: returns a local PUT URL; the mock stores uploaded bytes so
  tests can verify the AES-ECB ciphertext length and content hash.
- auth: requests without the expected Bearer token get HTTP 401.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class MockIlinkServer:
    def __init__(self, token: str = "mock-bot-token", qr_confirm_after: int = 2,
                 hold_seconds: float = 0.0):
        self.token = token
        self.qr_confirm_after = qr_confirm_after
        self.hold_seconds = hold_seconds
        self.inbound: list[dict] = []
        self.outbound: list[dict] = []
        self.uploads: dict[str, bytes] = {}
        self._qr_polls = 0
        self._cursor = 0
        self._lock = threading.Lock()
        self._server: ThreadingHTTPServer | None = None
        self.base_url = ""

    # test helpers ---------------------------------------------------------

    def push_inbound(self, sender: str, text: str, msg_id: str = "",
                     context_token: str = "ctx-1") -> str:
        mid = msg_id or f"m{uuid.uuid4().hex[:10]}"
        with self._lock:
            self.inbound.append({
                "msg_id": mid,
                "from_user_id": sender,
                "context_token": context_token,
                "item_list": [{"type": "text", "text_item": {"text": text}}],
            })
        return mid

    def push_raw(self, item: dict) -> None:
        with self._lock:
            self.inbound.append(item)

    def start(self) -> str:
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):  # silence
                pass

            def _json(self, code: int, obj: dict):
                body = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _body(self) -> dict:
                length = int(self.headers.get("Content-Length") or 0)
                if not length:
                    return {}
                try:
                    return json.loads(self.rfile.read(length).decode())
                except (json.JSONDecodeError, UnicodeDecodeError):
                    return {}

            def _authed(self) -> bool:
                return self.headers.get("Authorization") == f"Bearer {outer.token}"

            def do_PUT(self):
                length = int(self.headers.get("Content-Length") or 0)
                data = self.rfile.read(length) if length else b""
                key = self.path.rsplit("/", 1)[-1]
                with outer._lock:
                    outer.uploads[key] = data
                self._json(200, {"ret": 0})

            def do_GET(self):
                # Real gateway QR endpoints are GET-only (verified
                # 2026-12-10); POST returns ret=1 there and here.
                path = self.path.split("?")[0]
                if path.endswith("/get_bot_qrcode"):
                    self._json(200, {"ret": 0, "qrcode": "qr-mock-1",
                                     "qrcode_img_content": "https://example.invalid/qr.png"})
                    return
                if path.endswith("/get_qrcode_status"):
                    with outer._lock:
                        outer._qr_polls += 1
                        polls = outer._qr_polls
                    if polls >= outer.qr_confirm_after:
                        self._json(200, {"ret": 0, "status": "confirmed",
                                         "bot_token": outer.token,
                                         "base_url": outer.base_url,
                                         "ilink_bot_id": "mock-bot-1"})
                    elif polls == 1:
                        self._json(200, {"ret": 0, "status": "scanned"})
                    else:
                        self._json(200, {"ret": 0, "status": "waiting"})
                    return
                if path.startswith("/cdn/"):
                    from .plugins.gif import encode_png
                    data = encode_png(4, 4, [(200, 100, 50)] * 16)
                    self.send_response(200)
                    self.send_header("Content-Type", "image/png")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return
                self._json(404, {"ret": 404, "errmsg": "not found"})

            def do_POST(self):
                path = self.path
                payload = self._body()
                if path.endswith("/get_bot_qrcode") or path.endswith("/get_qrcode_status"):
                    self._json(200, {"ret": 1, "errmsg": "method not allowed"})
                    return
                if not self._authed():
                    self._json(401, {"ret": 401, "errmsg": "invalid token"})
                    return
                if path.endswith("/getupdates"):
                    if outer.hold_seconds:
                        time.sleep(outer.hold_seconds)
                    with outer._lock:
                        msgs = outer.inbound[:]
                        outer.inbound.clear()
                        outer._cursor += 1
                        cursor = str(outer._cursor)
                    self._json(200, {"ret": 0, "msgs": msgs,
                                     "get_updates_buf": cursor})
                    return
                if path.endswith("/sendmessage"):
                    msg = payload.get("msg") or {}
                    server_id = f"s{uuid.uuid4().hex[:10]}"
                    with outer._lock:
                        outer.outbound.append(msg)
                        # echo own message back for echo-verification tests
                        outer.inbound.append({
                            "msg_id": server_id,
                            "from_user_id": "bot-self",
                            "client_msg_id": msg.get("client_msg_id", ""),
                            "context_token": msg.get("context_token", ""),
                            "item_list": msg.get("item_list", []),
                        })
                    self._json(200, {"ret": 0, "message_id": server_id})
                    return
                if path.endswith("/getuploadurl"):
                    filekey = payload.get("filekey") or uuid.uuid4().hex
                    self._json(200, {"ret": 0,
                                     "upload_url": f"{outer.base_url}/cdn/{filekey}",
                                     "download_url": f"{outer.base_url}/cdn/{filekey}"})
                    return
                self._json(404, {"ret": 404, "errmsg": "unknown path"})

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        port = self._server.server_address[1]
        self.base_url = f"http://127.0.0.1:{port}"
        thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        thread.start()
        return self.base_url

    def stop(self) -> None:
        if self._server:
            self._server.shutdown()
            self._server.server_close()
            self._server = None

    def uploaded_md5(self, filekey: str) -> str:
        return hashlib.md5(self.uploads.get(filekey, b"")).hexdigest()
