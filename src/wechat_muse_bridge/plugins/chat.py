"""Multi-turn chat memory: per-user sessions with TTL and caps."""

from __future__ import annotations

import time
from dataclasses import dataclass, field


@dataclass
class _Session:
    turns: list[dict] = field(default_factory=list)
    last_at: float = 0.0


class ChatMemory:
    def __init__(self, ttl_seconds: float = 1800, max_turns: int = 20,
                 max_users: int = 500, clock=time.time):
        self.ttl = ttl_seconds
        self.max_turns = max_turns
        self.max_users = max_users
        self._clock = clock
        self._sessions: dict[str, _Session] = {}

    def _evict_expired(self) -> None:
        now = self._clock()
        expired = [u for u, s in self._sessions.items() if now - s.last_at > self.ttl]
        for u in expired:
            del self._sessions[u]

    def add(self, user: str, role: str, text: str) -> None:
        self._evict_expired()
        if user not in self._sessions and len(self._sessions) >= self.max_users:
            oldest = min(self._sessions, key=lambda u: self._sessions[u].last_at)
            del self._sessions[oldest]
        sess = self._sessions.setdefault(user, _Session())
        sess.turns.append({"role": role, "content": text})
        sess.turns = sess.turns[-self.max_turns * 2:]
        sess.last_at = self._clock()

    def history(self, user: str) -> list[dict]:
        self._evict_expired()
        sess = self._sessions.get(user)
        return list(sess.turns) if sess else []

    def clear(self, user: str) -> bool:
        return self._sessions.pop(user, None) is not None

    def user_count(self) -> int:
        self._evict_expired()
        return len(self._sessions)


def chat_reply(memory: ChatMemory, user: str, text: str, provider=None) -> str:
    """Reply with memory context via provider; degrade gracefully offline."""
    memory.add(user, "user", text)
    if provider is not None and provider.available():
        from ..provider import ProviderError
        hist = memory.history(user)
        prompt = "\n".join(f"{h['role']}: {h['content']}" for h in hist)
        try:
            reply = provider.chat(prompt, system="你是微信里的中文助理，结合上下文简洁回复。")
        except ProviderError:
            reply = ""
        if reply:
            memory.add(user, "assistant", reply)
            return reply
    reply = f"收到：「{text}」。我已记下这轮对话（共 {len(memory.history(user))} 条上下文）。"
    memory.add(user, "assistant", reply)
    return reply
