"""Burst merging: collapse rapid-fire messages from one sender into one turn.

When a user sends several WeChat messages in a row ("在吗" / "帮我查一下" /
"就是那个快递"), answering each fragment separately feels robotic and can
produce contradictory replies. The merger buffers messages per sender for a
short quiet window; when the window expires (or a max batch size is hit) the
buffer is flushed as a single combined turn.

The clock is injectable so tests and benchmarks are deterministic.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from .queue import QueuedMessage


@dataclass
class MergedTurn:
    sender: str
    messages: list[QueuedMessage]
    context_token: str = ""
    # Reply-policy flags, set by the daemon before handling.
    is_owner: bool = False
    is_public: bool = False
    first_contact: bool = False
    group_id: str = ""
    group_context: list = field(default_factory=list)

    @property
    def text(self) -> str:
        return "\n".join(m.text for m in self.messages if m.text)

    @property
    def msg_ids(self) -> list[str]:
        return [m.msg_id for m in self.messages]


@dataclass
class _Buffer:
    messages: list[QueuedMessage] = field(default_factory=list)
    last_at: float = 0.0


class BurstMerger:
    def __init__(self, window_seconds: float = 1.5, max_batch: int = 20, clock=time.monotonic):
        if window_seconds <= 0:
            raise ValueError("window_seconds must be positive")
        if max_batch < 1:
            raise ValueError("max_batch must be >= 1")
        self.window = window_seconds
        self.max_batch = max_batch
        self._clock = clock
        self._buffers: dict[str, _Buffer] = {}

    def add(self, msg: QueuedMessage) -> list[MergedTurn]:
        """Buffer a message; returns any turns flushed by size limit."""
        buf = self._buffers.setdefault(msg.sender, _Buffer())
        buf.messages.append(msg)
        buf.last_at = self._clock()
        if len(buf.messages) >= self.max_batch:
            return [self._flush(msg.sender)]
        return []

    def poll(self) -> list[MergedTurn]:
        """Flush buffers whose quiet window has expired."""
        now = self._clock()
        ready = [s for s, b in self._buffers.items() if b.messages and now - b.last_at >= self.window]
        return [self._flush(s) for s in ready]

    def flush_all(self) -> list[MergedTurn]:
        return [self._flush(s) for s in list(self._buffers) if self._buffers[s].messages]

    def pending_senders(self) -> int:
        return sum(1 for b in self._buffers.values() if b.messages)

    def _flush(self, sender: str) -> MergedTurn:
        buf = self._buffers.pop(sender)
        token = ""
        for m in reversed(buf.messages):
            if m.context_token:
                token = m.context_token
                break
        return MergedTurn(sender=sender, messages=buf.messages, context_token=token)
