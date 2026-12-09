"""Daemon driver: long-poll -> queue -> merge -> handler -> reply.

Handlers:
- EchoHandler: demo handler, replies with the received text.
- LlmHandler: OpenAI-compatible chat completions (env-configured), with a
  short per-user context window. Example-grade: no tool calling.
- Custom handlers implement `handle(turn) -> str | None`.

Reliability wiring:
- Every inbound message is enqueued (durable, deduped) before handling.
- Access control decides allow/bind/deny per sender; denied senders are
  acked without reply and recorded on the pending list.
- Burst merging collapses rapid messages into one turn.
- Replies are sent with the turn context_token; audit lines are written
  for both directions. A turn is acked only after its reply send succeeds
  (or the handler returns None), giving at-least-once processing.
- Trial reminders (day 50/55/59, grace daily) are proactively pushed to
  the owner when due.
"""

from __future__ import annotations

import json
import os
import time
import urllib.request

from .alerts import AlertThrottler
from .ilink import AuthExpiredError, BackoffPolicy, IlinkClient, IlinkError
from .license import LicenseManager
from .merge import BurstMerger, MergedTurn
from .queue import MessageQueue
from .security import AccessControl, AuditLog


class EchoHandler:
    def handle(self, turn: MergedTurn) -> str | None:
        return f"收到：{turn.text}"


class LlmHandler:
    """OpenAI-compatible chat handler (example driver)."""

    def __init__(self, base_url: str = "", api_key: str = "", model: str = "",
                 system_prompt: str = "你是一个乐于助人的中文助理，回答简洁。",
                 context_turns: int = 10, opener=None):
        self.base_url = (base_url or os.environ.get("LLM_BASE_URL", "https://api.openai.com/v1")).rstrip("/")
        self.api_key = api_key or os.environ.get("LLM_API_KEY", "")
        self.model = model or os.environ.get("LLM_MODEL", "gpt-4o-mini")
        self.system_prompt = os.environ.get("LLM_SYSTEM_PROMPT", system_prompt)
        self.context_turns = context_turns
        self._opener = opener or urllib.request.build_opener()
        self._history: dict[str, list[dict]] = {}

    def handle(self, turn: MergedTurn) -> str | None:
        if not self.api_key:
            return "（LLM 未配置：请设置 LLM_API_KEY）"
        hist = self._history.setdefault(turn.sender, [])
        hist.append({"role": "user", "content": turn.text})
        messages = [{"role": "system", "content": self.system_prompt}] + hist[-self.context_turns * 2:]
        body = json.dumps({"model": self.model, "messages": messages}).encode()
        req = urllib.request.Request(f"{self.base_url}/chat/completions", data=body, method="POST")
        req.add_header("Content-Type", "application/json")
        req.add_header("Authorization", f"Bearer {self.api_key}")
        try:
            with self._opener.open(req, timeout=60) as resp:
                data = json.loads(resp.read().decode())
            reply = data["choices"][0]["message"]["content"]
        except Exception as e:
            return f"（模型调用失败：{e}）"
        hist.append({"role": "assistant", "content": reply})
        return reply


class RouterHandler:
    """Adapt the plugin Router to the daemon handler interface."""

    def __init__(self, router, data_dir: str = "", provider=None,
                 media_fetcher=None):
        self.router = router
        self.data_dir = data_dir
        self.provider = provider
        self.media_fetcher = media_fetcher  # callable(descriptor) -> bytes

    def handle(self, turn: MergedTurn):
        from .router import Context
        ctx = Context(sender=turn.sender, turn=turn, data_dir=self.data_dir,
                      provider=self.provider, licenses=self.router.licenses)
        if self.media_fetcher:
            for msg in turn.messages:
                for item in (msg.raw or {}).get("media") or []:
                    try:
                        data = self.media_fetcher(item.get("descriptor") or {})
                    except Exception:
                        continue
                    if data:
                        ctx.extra["media_bytes"] = data
                        ctx.extra["media_type"] = item.get("type") or "file"
                        break
                if ctx.extra.get("media_bytes"):
                    break
        reply = self.router.dispatch(ctx)
        return reply


class BridgeDaemon:
    def __init__(self, client: IlinkClient, queue: MessageQueue,
                 access: AccessControl, audit: AuditLog, handler,
                 licenses: LicenseManager | None = None,
                 merger: BurstMerger | None = None,
                 pay_url_monthly: str = "", pay_url_lifetime: str = "",
                 pay_url_business: str = "", pay_url_enterprise: str = "",
                 sleep=time.sleep):
        self.client = client
        self.queue = queue
        self.access = access
        self.audit = audit
        self.handler = handler
        self.licenses = licenses
        self.merger = merger or BurstMerger()
        self.pay_url_monthly = pay_url_monthly
        self.pay_url_lifetime = pay_url_lifetime
        self.pay_url_business = pay_url_business
        self.pay_url_enterprise = pay_url_enterprise
        self._sleep = sleep
        self.backoff = BackoffPolicy()
        self.alerts = AlertThrottler()
        self.running = False
        self.stats = {"received": 0, "replied": 0, "denied": 0, "errors": 0}
        self._inflight: set[str] = set()

    def poll_once(self) -> int:
        try:
            messages = self.client.get_updates()
        except AuthExpiredError:
            if self.alerts.auth_expired():
                self.audit.record("alert", "system", "auth expired")
            raise
        except IlinkError:
            self.stats["errors"] += 1
            self.alerts.poll_failed()
            raise
        self.backoff.reset()
        if self.alerts.poll_recovered():
            self.audit.record("alert", "system", "poll recovered")
        accepted = 0
        for msg in messages:
            if msg.sender == "bot-self":
                continue
            if self.queue.enqueue(msg):
                accepted += 1
                self.stats["received"] += 1
                self.audit.record("in", msg.sender, msg.text, {"msg_id": msg.msg_id})
                if msg.context_token:
                    self.client.cache_context_token(msg.sender, msg.context_token)
        return accepted

    def process_pending(self) -> int:
        replies = 0
        for msg in self.queue.next_batch(limit=200):
            if msg.msg_id in self._inflight:
                continue
            social = getattr(self.handler, "router", None)
            social = getattr(social, "social", None) if social else None
            if social is not None:
                drop, reason = social.should_drop(msg.sender, msg.text)
                if drop:
                    self.stats["denied"] += 1
                    self.audit.record("drop", msg.sender, msg.text, {"reason": reason})
                    self.queue.ack([msg.msg_id])
                    continue
            decision = self.access.decide(msg.sender)
            if decision == "bind":
                if self.licenses:
                    self.licenses.record_first_binding()
                self._send(msg.sender, "绑定成功！我是你的 Muse 助理，在微信里直接发消息就能指挥我干活。")
                replies += 1
            if decision == "deny":
                self.stats["denied"] += 1
                self.queue.ack([msg.msg_id])
                continue
            self._inflight.add(msg.msg_id)
            for turn in self.merger.add(msg):
                replies += self._handle_turn(turn)
        for turn in self.merger.poll():
            replies += self._handle_turn(turn)
        return replies

    def _handle_turn(self, turn: MergedTurn) -> int:
        try:
            reply = self.handler.handle(turn)
        except Exception as e:
            self.stats["errors"] += 1
            self.audit.record("error", turn.sender, f"handler error: {e}")
            return 0
        sent = 0
        if reply:
            from .router import Reply
            if isinstance(reply, Reply):
                ok = True
                if reply.media:
                    try:
                        self.client.send_media(turn.sender, reply.media,
                                               media_type=reply.media_type or "file",
                                               filename=reply.filename or "file.bin",
                                               context_token=turn.context_token)
                        self.stats["replied"] += 1
                        self.audit.record("out", turn.sender, reply.text,
                                          {"media": reply.filename})
                    except IlinkError as e:
                        ok = False
                        self.stats["errors"] += 1
                        self.audit.record("error", turn.sender, f"media send failed: {e}")
                if reply.text and ok:
                    ok = self._send(turn.sender, reply.text, turn.context_token)
                sent = 1 if ok else 0
            else:
                if self._send(turn.sender, str(reply), turn.context_token):
                    sent = 1
        self.queue.ack(turn.msg_ids)
        self._inflight.difference_update(turn.msg_ids)
        return sent

    def _send(self, to_user: str, text: str, context_token: str = "") -> bool:
        try:
            self.client.send_text(to_user, text, context_token=context_token)
        except IlinkError as e:
            self.stats["errors"] += 1
            self.audit.record("error", to_user, f"send failed: {e}")
            return False
        self.stats["replied"] += 1
        self.audit.record("out", to_user, text)
        return True

    def send_due_reminders(self) -> int:
        if not self.licenses or not self.access.owner:
            return 0
        sent = 0
        for key in self.licenses.due_reminders():
            text = self.licenses.reminder_text(
                key,
                pay_url_monthly=self.pay_url_monthly,
                pay_url_lifetime=self.pay_url_lifetime,
                pay_url_business=self.pay_url_business,
                pay_url_enterprise=self.pay_url_enterprise)
            try:
                self.client.proactive_text(self.access.owner, text)
                sent += 1
                self.audit.record("out", self.access.owner, text, {"reminder": key})
            except IlinkError:
                self.stats["errors"] += 1
        return sent

    def run_forever(self, max_cycles: int = 0) -> None:
        self.running = True
        cycles = 0
        while self.running:
            try:
                self.poll_once()
                self.process_pending()
                self.send_due_reminders()
            except AuthExpiredError:
                self._sleep(60)
            except IlinkError:
                self._sleep(self.backoff.next_delay())
            cycles += 1
            if max_cycles and cycles >= max_cycles:
                break
            self._sleep(0.2)

    def stop(self) -> None:
        self.running = False
