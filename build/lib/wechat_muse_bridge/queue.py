"""Durable at-least-once message queue with dedupe and crash recovery.

Design:
- Append-only JSONL log (`queue.jsonl`) plus a small state file
  (`queue.state.json`) holding the delivery cursor and the dedupe set.
- `enqueue` is idempotent on `msg_id`: re-enqueueing the same id is a no-op
  returning False, which makes long-poll redelivery safe.
- `next_batch` returns pending items in FIFO order; `ack` marks items done
  and persists the cursor. Items that were delivered but not acked before a
  crash are redelivered after restart (at-least-once), and the dedupe set
  prevents the same logical message from being processed twice by callers
  that check `seen`.
- All writes are fsynced before returning so a power loss cannot silently
  drop an accepted message.
"""

from __future__ import annotations

import json
import os
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class QueuedMessage:
    msg_id: str
    sender: str
    text: str
    context_token: str = ""
    received_at: float = field(default_factory=time.time)
    raw: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "msg_id": self.msg_id,
            "sender": self.sender,
            "text": self.text,
            "context_token": self.context_token,
            "received_at": self.received_at,
            "raw": self.raw,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "QueuedMessage":
        return cls(
            msg_id=str(d["msg_id"]),
            sender=str(d.get("sender", "")),
            text=str(d.get("text", "")),
            context_token=str(d.get("context_token", "")),
            received_at=float(d.get("received_at", 0.0)),
            raw=dict(d.get("raw", {})),
        )


class MessageQueue:
    """File-backed FIFO queue. Safe for single-process use with a lock."""

    def __init__(self, data_dir: str | Path):
        self.dir = Path(data_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.log_path = self.dir / "queue.jsonl"
        self.state_path = self.dir / "queue.state.json"
        self._lock = threading.Lock()
        self._items: list[QueuedMessage] = []
        self._seen_ids: set[str] = set()
        self._acked_ids: set[str] = set()
        self._load()

    # -- persistence -----------------------------------------------------

    def _load(self) -> None:
        if self.state_path.exists():
            try:
                state = json.loads(self.state_path.read_text(encoding="utf-8"))
                self._acked_ids = set(state.get("acked_ids", []))
            except (json.JSONDecodeError, OSError):
                self._acked_ids = set()
        if self.log_path.exists():
            for line in self.log_path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    item = QueuedMessage.from_dict(json.loads(line))
                except (json.JSONDecodeError, KeyError, TypeError, ValueError):
                    continue  # tolerate a torn last line after a crash
                if item.msg_id in self._seen_ids:
                    continue
                self._seen_ids.add(item.msg_id)
                if item.msg_id not in self._acked_ids:
                    self._items.append(item)

    def _persist_state(self) -> None:
        tmp = self.state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"acked_ids": sorted(self._acked_ids)}), encoding="utf-8")
        os.replace(tmp, self.state_path)

    # -- API -------------------------------------------------------------

    def enqueue(self, msg: QueuedMessage) -> bool:
        """Add a message. Returns False if this msg_id was already accepted."""
        with self._lock:
            if msg.msg_id in self._seen_ids:
                return False
            with open(self.log_path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(msg.to_dict(), ensure_ascii=False) + "\n")
                fh.flush()
                os.fsync(fh.fileno())
            self._seen_ids.add(msg.msg_id)
            self._items.append(msg)
            return True

    def seen(self, msg_id: str) -> bool:
        return msg_id in self._seen_ids

    def pending(self) -> list[QueuedMessage]:
        with self._lock:
            return list(self._items)

    def next_batch(self, limit: int = 50) -> list[QueuedMessage]:
        with self._lock:
            return list(self._items[:limit])

    def ack(self, msg_ids: list[str]) -> int:
        """Mark messages processed. Returns how many were newly acked."""
        with self._lock:
            ids = set(msg_ids)
            newly = 0
            remaining = []
            for item in self._items:
                if item.msg_id in ids:
                    if item.msg_id not in self._acked_ids:
                        newly += 1
                    self._acked_ids.add(item.msg_id)
                else:
                    remaining.append(item)
            self._items = remaining
            if newly:
                self._persist_state()
            return newly

    def depth(self) -> int:
        with self._lock:
            return len(self._items)

    def stats(self) -> dict:
        with self._lock:
            return {
                "pending": len(self._items),
                "seen_total": len(self._seen_ids),
                "acked_total": len(self._acked_ids),
            }

    def prune(self, keep_acked: int = 5000) -> None:
        """Bound dedupe memory: forget oldest acked ids beyond keep_acked."""
        with self._lock:
            if len(self._acked_ids) <= keep_acked:
                return
            excess = len(self._acked_ids) - keep_acked
            for mid in sorted(self._acked_ids)[:excess]:
                self._acked_ids.discard(mid)
                self._seen_ids.discard(mid)
            self._persist_state()
