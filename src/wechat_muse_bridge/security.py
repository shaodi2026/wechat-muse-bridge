"""Security layer: owner binding, access tiers, pending list, audit log.

Rules enforced here (reply policy v1.1.0):
- Tiered access. The Owner gets every feature. Senders on the allow
  list are trusted. Everyone else is a *public* user and still gets
  substantive replies (free tier), rate-limited and guarded — silence
  by whitelist alone is no longer the default.
- Strict mode (`strict_mode`, default off, owner opt-in): unknown
  senders fall back to the old pending-only behaviour (recorded,
  never replied to) until approved.
- Owner binding: during a time-boxed bind window, the first sender to
  message the bot becomes the Owner and is added to the allow list.
- Unknown senders are recorded on a pending list (id + count + first/last
  seen) so the owner can review, approve, or block them. Approval
  happens out-of-band (from the main chat / CLI), never because a
  WeChat message asked nicely.
- The bot token lives in `session.json` with 0600 permissions and is never
  written to the audit log. Audit lines record direction, sender, length and
  a short hash of the text — enough to trace delivery, not enough to leak
  content or credentials.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path


class SecurityError(Exception):
    pass


def _atomic_write_json(path: Path, data: dict, mode: int = 0o600) -> None:
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    try:
        os.write(fd, json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8"))
        os.fsync(fd)
    finally:
        os.close(fd)
    os.replace(tmp, path)
    os.chmod(path, mode)


class SessionStore:
    """Persists bot_token / base_url / account_id with 0600 permissions."""

    def __init__(self, data_dir: str | Path):
        self.dir = Path(data_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.path = self.dir / "session.json"

    def save(self, bot_token: str, base_url: str, account_id: str) -> None:
        if not bot_token:
            raise SecurityError("refusing to save an empty bot_token")
        _atomic_write_json(self.path, {
            "bot_token": bot_token,
            "base_url": base_url,
            "account_id": account_id,
            "saved_at": time.time(),
        })

    def load(self) -> dict | None:
        if not self.path.exists():
            return None
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return None
        if not data.get("bot_token"):
            return None
        return data

    def clear(self) -> None:
        if self.path.exists():
            self.path.unlink()

    def permissions_ok(self) -> bool:
        if not self.path.exists():
            return False
        return (self.path.stat().st_mode & 0o777) == 0o600


class AccessControl:
    """Owner + allow list + pending list, persisted as JSON."""

    def __init__(self, data_dir: str | Path, clock=time.time):
        self.dir = Path(data_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.path = self.dir / "access.json"
        self._clock = clock
        self.owner: str = ""
        self.allow_from: list[str] = []
        self.pending: dict[str, dict] = {}
        self.strict_mode: bool = False
        self.welcomed: list[str] = []
        self.greeted: list[str] = []
        self._bind_deadline: float = 0.0
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return
        self.owner = str(d.get("owner", ""))
        self.allow_from = [str(x) for x in d.get("allow_from", [])]
        self.pending = dict(d.get("pending", {}))
        self.strict_mode = bool(d.get("strict_mode", False))
        self.welcomed = [str(x) for x in d.get("welcomed", [])]
        self.greeted = [str(x) for x in d.get("greeted", [])]

    def _save(self) -> None:
        _atomic_write_json(self.path, {
            "owner": self.owner,
            "allow_from": self.allow_from,
            "pending": self.pending,
            "strict_mode": self.strict_mode,
            "welcomed": self.welcomed,
            "greeted": self.greeted,
        })

    # -- owner binding ---------------------------------------------------

    def open_bind_window(self, seconds: float = 600) -> float:
        self._bind_deadline = self._clock() + seconds
        return self._bind_deadline

    def bind_window_open(self) -> bool:
        return self._clock() < self._bind_deadline

    def try_bind_owner(self, sender: str) -> bool:
        """First sender inside an open bind window becomes Owner."""
        if self.owner or not self.bind_window_open():
            return False
        self.owner = sender
        if sender not in self.allow_from:
            self.allow_from.append(sender)
        self._bind_deadline = 0.0
        self._save()
        return True

    # -- allow / pending ---------------------------------------------------

    def is_allowed(self, sender: str) -> bool:
        return sender in self.allow_from

    def note_unknown(self, sender: str) -> dict:
        now = self._clock()
        rec = self.pending.get(sender)
        if rec is None:
            rec = {"count": 0, "first_seen": now, "last_seen": now}
            self.pending[sender] = rec
        rec["count"] += 1
        rec["last_seen"] = now
        self._save()
        return rec

    def approve(self, sender: str) -> bool:
        """Approve a pending sender. Called from CLI/main chat, not WeChat."""
        if sender in self.allow_from:
            return False
        self.allow_from.append(sender)
        self.pending.pop(sender, None)
        self._save()
        return True

    def revoke(self, sender: str) -> bool:
        if sender == self.owner:
            raise SecurityError("cannot revoke the owner; rebind instead")
        if sender not in self.allow_from:
            return False
        self.allow_from.remove(sender)
        self._save()
        return True

    # -- reply-policy tiers ------------------------------------------------

    def is_owner(self, sender: str) -> bool:
        return bool(sender) and sender == self.owner

    def role_of(self, sender: str) -> str:
        """Side-effect-free role: owner | allowed | public | denied."""
        if self.is_owner(sender):
            return "owner"
        if self.is_allowed(sender):
            return "allowed"
        return "denied" if self.strict_mode else "public"

    def set_strict_mode(self, on: bool) -> None:
        """Strict mode restores pending-only handling for strangers."""
        self.strict_mode = bool(on)
        self._save()

    def mark_greeted(self, sender: str) -> bool:
        """Record bind greeting sent; True only the first time."""
        if sender in self.greeted:
            return False
        self.greeted.append(sender)
        self._save()
        return True

    def has_greeted(self, sender: str) -> bool:
        return sender in self.greeted

    def mark_welcomed(self, sender: str) -> bool:
        """Record first contact; True only the first time (send welcome)."""
        if sender in self.welcomed:
            return False
        self.welcomed.append(sender)
        self._save()
        return True

    def decide(self, sender: str) -> str:
        """Return 'allow', 'bind', 'public', or 'deny' (strict mode only).

        Default (strict mode off): unknown senders are public users and
        get substantive free-tier replies. Strict mode on: the old
        pending-only behaviour — recorded, never replied to.
        """
        if self.is_allowed(sender):
            return "allow"
        if self.try_bind_owner(sender):
            return "bind"
        self.note_unknown(sender)
        return "deny" if self.strict_mode else "public"


class AuditLog:
    """Append-only audit trail. Never contains tokens or full message text."""

    def __init__(self, data_dir: str | Path):
        self.dir = Path(data_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.path = self.dir / "audit.jsonl"

    @staticmethod
    def _fingerprint(text: str) -> str:
        return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]

    def record(self, direction: str, sender: str, text: str, extra: dict | None = None) -> None:
        entry = {
            "ts": time.time(),
            "dir": direction,
            "sender": sender,
            "len": len(text),
            "fp": self._fingerprint(text),
        }
        if extra:
            for k, v in extra.items():
                if "token" in k.lower():
                    continue  # credentials never enter the audit log
                entry[k] = v
        with open(self.path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def tail(self, n: int = 20) -> list[dict]:
        if not self.path.exists():
            return []
        lines = self.path.read_text(encoding="utf-8").splitlines()
        out = []
        for line in lines[-n:]:
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        return out
