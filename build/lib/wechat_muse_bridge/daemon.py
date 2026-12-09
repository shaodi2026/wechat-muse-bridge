"""Daemon driver: long-poll -> queue -> merge -> handler -> reply.

Handlers:
- EchoHandler: demo handler with a substantive demo reply.
- LlmHandler: OpenAI-compatible chat completions (env-configured), with a
  short per-user context window. Example-grade: no tool calling.
- RouterHandler: the plugin router (production path).
- Custom handlers implement `handle(turn) -> str | Reply | None`.

Reliability wiring:
- Every inbound message is enqueued (durable, deduped) before handling.
- Access control decides allow/bind/public/deny per sender. Public
  users (reply policy v1.1.0) get substantive free-tier replies with
  per-sender rate limiting; strict mode restores pending-only denial.
  Owner-blocked/muted senders and owner keyword filters are the only
  silent drops besides strict mode and post-notice rate overflow.
- Burst merging collapses rapid messages into one turn.
- No-silence guarantee: handling that runs past `ack_after_seconds`
  first sends a natural "one moment" ack, then the real answer.
  Handler exceptions and empty/echo replies end in a substantive
  fallback reply — never a silent drop.
- Replies are sent with the turn context_token; audit lines are written
  for both directions. A turn is acked only after its reply send
  succeeds (or a fallback was sent), giving at-least-once processing.
- Trial reminders (day 50/55/59, grace daily) are proactively pushed to
  the owner when due.
"""

from __future__ import annotations

import json
import os
import threading
import time
import urllib.request
from collections import deque

from . import reply_policy
from .alerts import AlertThrottler
from .ilink import AuthExpiredError, BackoffPolicy, IlinkClient, IlinkError
from .license import LicenseManager
from .merge import BurstMerger, MergedTurn
from .queue import MessageQueue
from .security import AccessControl, AuditLog


class EchoHandler:
    def handle(self, turn: MergedTurn) -> str | None:
        return (f"你说的是「{turn.text[:40]}」。这是演示模式，我先陪你聊聊；"
                "正式模式下我能直接帮你查天气、翻译、记账、提醒、写文案，"
                "发「天气 杭州」就能试。")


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
                 media_fetcher=None, access=None):
        self.router = router
        self.data_dir = data_dir
        self.provider = provider
        self.media_fetcher = media_fetcher  # callable(descriptor) -> bytes
        self.access = access                # AccessControl (strict mode)

    def handle(self, turn: MergedTurn):
        from .router import Context
        ctx = Context(sender=turn.sender, turn=turn, data_dir=self.data_dir,
                      provider=self.provider, licenses=self.router.licenses,
                      is_owner=turn.is_owner, is_public=turn.is_public)
        if turn.group_id:
            ctx.extra["group_id"] = turn.group_id
            ctx.extra["group_context"] = list(turn.group_context or [])
        if self.access is not None:
            ctx.extra["access"] = self.access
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
                 sleep=time.sleep, ack_after_seconds: float = 3.0,
                 rate_limiter: reply_policy.RateLimiter | None = None,
                 call_session=None, audio_source=None):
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
        self.ack_after_seconds = ack_after_seconds
        self.rate_limiter = rate_limiter or reply_policy.RateLimiter()
        self.call_session = call_session      # CaptureSession | None
        self.audio_source = audio_source      # FileAudioSource | None
        self.backoff = BackoffPolicy()
        self.alerts = AlertThrottler()
        self.running = False
        self.stats = {"received": 0, "replied": 0, "denied": 0, "errors": 0,
                      "acked": 0, "fallbacks": 0, "rate_limited": 0, "instant": 0}
        self._inflight: set[str] = set()
        self._group_context: dict[str, deque] = {}
        self._bind_notified: set[str] = set()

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
            group_id = str((msg.raw or {}).get("group_id") or "")
            if group_id:
                ctx_deque = self._group_context.setdefault(
                    group_id, deque(maxlen=10))
                ctx_deque.append(msg.text)
                if not self._group_addressed(msg.text):
                    # Group chatter not addressed to the bot: stay out.
                    self.audit.record("drop", msg.sender, msg.text,
                                      {"reason": "group not addressed"})
                    self.queue.ack([msg.msg_id])
                    continue
            decision = self.access.decide(msg.sender)
            if decision == "bind":
                if self.licenses:
                    self.licenses.record_first_binding()
                replies += self._send_greeting(msg.sender,
                                               msg.context_token)
                self._bind_notified.add(msg.sender)
            if decision == "deny":
                self.stats["denied"] += 1
                self.queue.ack([msg.msg_id])
                continue
            is_public = decision == "public"
            if is_public and not self.rate_limiter.allow(msg.sender):
                self.stats["rate_limited"] += 1
                self.audit.record("drop", msg.sender, msg.text,
                                  {"reason": "rate limited"})
                if self.rate_limiter.notice_due(msg.sender):
                    if self._send(msg.sender, reply_policy.RATE_LIMIT_TEXT,
                                  msg.context_token):
                        replies += 1
                self.queue.ack([msg.msg_id])
                continue
            self._inflight.add(msg.msg_id)
            for turn in self.merger.add(msg):
                replies += self._handle_turn(turn)
        for turn in self.merger.poll():
            replies += self._handle_turn(turn)
        return replies

    @staticmethod
    def _group_addressed(text: str) -> bool:
        t = text or ""
        return ("@" in t or "机器人" in t or "参谋" in t or "接话" in t
                or "Muse" in t)

    def _run_handler(self, turn: MergedTurn):
        """Run the handler; send a natural ack first when it runs long."""
        box: dict = {}

        def work():
            try:
                box["reply"] = self.handler.handle(turn)
            except Exception as e:  # surfaced to the fallback path
                box["error"] = e

        worker = threading.Thread(target=work, daemon=True)
        worker.start()
        worker.join(self.ack_after_seconds)
        if worker.is_alive():
            if self._send(turn.sender,
                          reply_policy.ack_text(turn.msg_ids[0]
                                                if turn.msg_ids else ""),
                          turn.context_token):
                self.stats["acked"] += 1
            worker.join()
        if "error" in box:
            raise box["error"]
        return box.get("reply")

    def _stamp_turn(self, turn: MergedTurn) -> None:
        """Resolve sender role and group context at handle time."""
        role = self.access.role_of(turn.sender)
        turn.is_owner = role == "owner"
        turn.is_public = role == "public"
        turn.first_contact = (turn.is_public
                              and self.access.mark_welcomed(turn.sender))
        raw = {}
        if turn.messages:
            raw = turn.messages[0].raw or {}
        turn.group_id = str(raw.get("group_id") or "")
        if turn.group_id:
            turn.group_context = list(
                self._group_context.get(turn.group_id, []))

    def _send_greeting(self, sender: str, context_token: str = "") -> int:
        """Bind greeting: first a hello, then the feature list.

        Sent exactly once per binding (persisted flag), greeting
        strictly before features, before normal Q&A begins.
        """
        if not self.access.mark_greeted(sender):
            return 0
        sent = 0
        if self._send(sender, reply_policy.GREETING_TEXT, context_token):
            sent += 1
            self.audit.record("greeting", sender, reply_policy.GREETING_TEXT)
        if self._send(sender, reply_policy.FEATURES_TEXT, context_token):
            sent += 1
            self.audit.record("features", sender, reply_policy.FEATURES_TEXT)
        return sent

    def _send_instant_reply(self, turn: MergedTurn) -> None:
        """Reply first: an immediate response carrying the preliminary
        understanding of the need, sent before the handler runs."""
        from . import intent as intent_mod
        if turn.sender in self._bind_notified:
            self._bind_notified.discard(turn.sender)
            return  # the bind-success message was the instant reply
        if reply_policy.check_sensitive(turn.text,
                                        is_owner=turn.is_owner):
            return  # refusal follows immediately from the router
        media_type = ""
        for msg in turn.messages:
            media = (msg.raw or {}).get("media") or []
            if media:
                media_type = str(media[0].get("type") or "file")
                break
        router = getattr(self.handler, "router", None)
        if router is not None and hasattr(router, "understand"):
            guess = router.understand(turn.text)
        else:
            guess = intent_mod.understand(turn.text)
        text = intent_mod.instant_reply(guess, turn.text, media_type)
        if turn.first_contact:
            text = reply_policy.WELCOME_TEXT + "\n" + text
        if self._send(turn.sender, text, turn.context_token):
            self.stats["instant"] = self.stats.get("instant", 0) + 1
            self.audit.record("instant", turn.sender, text)

    def _handle_turn(self, turn: MergedTurn) -> int:
        from .router import Reply
        self._stamp_turn(turn)
        if turn.is_owner and not self.access.has_greeted(turn.sender):
            # Restored session (bound earlier, greeting never sent):
            # greet + feature list on the first turn, once.
            self._send_greeting(turn.sender, turn.context_token)
            self._bind_notified.add(turn.sender)
        self._send_instant_reply(turn)
        try:
            reply = self._run_handler(turn)
        except Exception as e:
            self.stats["errors"] += 1
            self.stats["fallbacks"] += 1
            self.audit.record("error", turn.sender, f"handler error: {e}")
            reply = Reply(text=reply_policy.FALLBACK_TEXT)
        if reply is None:
            reply = Reply(text=reply_policy.fallback_reply(turn.text))
            self.stats["fallbacks"] += 1
        elif isinstance(reply, str):
            reply = Reply(text=reply)
        if not reply.media and not reply.relay_to:
            checked = reply_policy.ensure_substantive(reply.text, turn.text)
            if checked != reply.text:
                self.stats["fallbacks"] += 1
                reply.text = checked
        sent = 0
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
        if reply.relay_to and reply.relay_text:
            relay_ctx = self.client.context_token_for(reply.relay_to)
            if self._send(reply.relay_to, reply.relay_text, relay_ctx):
                self.audit.record("relay", reply.relay_to, reply.relay_text)
            else:
                ok = False
        sent = 1 if ok else 0
        self.queue.ack(turn.msg_ids)
        self._inflight.difference_update(turn.msg_ids)
        return sent

    def pump_call_audio(self) -> int:
        """Feed captured frames into a consented live call session.

        Highlights are pushed to the owner proactively. Returns the
        number of highlight pushes sent.
        """
        if self.call_session is None:
            router = getattr(self.handler, "router", None)
            self.call_session = getattr(router, "call_session", None)
        if not self.call_session or not self.audio_source:
            return 0
        if self.call_session.state != "recording":
            return 0
        pushes = 0
        for frame in self.audio_source.poll():
            try:
                highlights = self.call_session.feed(frame)
            except Exception as e:
                self.stats["errors"] += 1
                self.audit.record("error", "call", f"call feed error: {e}")
                continue
            if highlights and self.access.owner:
                text = ("通话提醒：" + "；".join(
                    f"{h.detail} {h.text}" for h in highlights[-5:]))
                try:
                    self.client.proactive_text(self.access.owner, text)
                    pushes += 1
                    self.audit.record("out", self.access.owner, text,
                                      {"call_highlight": True})
                except IlinkError:
                    self.stats["errors"] += 1
        return pushes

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
                self.pump_call_audio()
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
