"""Social management: friend requests, welcome messages, blocking rules.

Compliance boundary (also in README): the bot only handles friend requests
that other people initiate. It never bulk-adds friends and never sends
marketing blasts. New friends land on the pending list (recorded, not
replied to) until the Owner approves them.

Blocking: per-sender block/mute, keyword filters, quiet hours (messages
are still stored to the queue; reminders/proactive pushes are suppressed).
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class FriendRequest:
    sender: str
    greeting: str = ""
    received_at: float = field(default_factory=time.time)


class SocialManager:
    def __init__(self, data_dir: str | Path, welcome_text: str = "",
                 auto_accept: bool = True, clock=time.time):
        self.dir = Path(data_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.path = self.dir / "social.json"
        self.welcome_text = welcome_text or (
            "你好，我是 Muse 助理的微信分身。发消息给我就能查日程、记备忘、处理文件。"
            "新好友需主人确认后才能开始对话，请稍等。")
        self.auto_accept = auto_accept
        self._clock = clock
        self.friends: dict[str, dict] = {}
        self.blocked: set[str] = set()
        self.muted: set[str] = set()
        self.keywords: list[str] = []
        self.quiet_hours: tuple[int, int] | None = None
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return
        self.friends = dict(d.get("friends", {}))
        self.blocked = set(d.get("blocked", []))
        self.muted = set(d.get("muted", []))
        self.keywords = list(d.get("keywords", []))
        qh = d.get("quiet_hours")
        self.quiet_hours = tuple(qh) if qh else None

    def _save(self) -> None:
        self.path.write_text(json.dumps({
            "friends": self.friends,
            "blocked": sorted(self.blocked),
            "muted": sorted(self.muted),
            "keywords": self.keywords,
            "quiet_hours": list(self.quiet_hours) if self.quiet_hours else None,
        }, ensure_ascii=False), encoding="utf-8")

    def handle_friend_request(self, req: FriendRequest) -> dict:
        if req.sender in self.blocked:
            return {"accepted": False, "reason": "blocked", "welcome": ""}
        rec = self.friends.get(req.sender)
        if rec is None:
            rec = {"added_at": self._clock(), "approved": False,
                   "greeting": req.greeting, "requests": 0}
            self.friends[req.sender] = rec
        rec["requests"] += 1
        self._save()
        if not self.auto_accept:
            return {"accepted": False, "reason": "manual", "welcome": ""}
        return {"accepted": True, "reason": "auto", "welcome": self.welcome_text}

    def approve_friend(self, sender: str) -> bool:
        rec = self.friends.get(sender)
        if rec is None or rec.get("approved"):
            return False
        rec["approved"] = True
        self._save()
        return True

    def is_approved_friend(self, sender: str) -> bool:
        rec = self.friends.get(sender)
        return bool(rec and rec.get("approved"))

    def pending_friends(self) -> list[str]:
        return [s for s, r in self.friends.items() if not r.get("approved")]

    def qr_card_text(self, bot_name: str = "Muse 助理", account_id: str = "") -> str:
        lines = [f"【{bot_name} · 微信名片】",
                 "扫码添加后发一条消息即可开始对话（新好友需主人确认）。",
                 "能做什么：查日程、记备忘、处理表格文件、生成文案与动图、每日简报。"]
        if account_id:
            lines.append(f"机器人ID: {account_id}")
        return "\n".join(lines)

    def block(self, sender: str) -> None:
        self.blocked.add(sender)
        self._save()

    def unblock(self, sender: str) -> bool:
        if sender not in self.blocked:
            return False
        self.blocked.discard(sender)
        self._save()
        return True

    def mute(self, sender: str) -> None:
        self.muted.add(sender)
        self._save()

    def unmute(self, sender: str) -> bool:
        if sender not in self.muted:
            return False
        self.muted.discard(sender)
        self._save()
        return True

    def add_keyword(self, word: str) -> None:
        if word and word not in self.keywords:
            self.keywords.append(word)
            self._save()

    def remove_keyword(self, word: str) -> bool:
        if word not in self.keywords:
            return False
        self.keywords.remove(word)
        self._save()
        return True

    def set_quiet_hours(self, start_hour: int, end_hour: int) -> None:
        if not (0 <= start_hour <= 23 and 0 <= end_hour <= 23):
            raise ValueError("hours must be 0-23")
        self.quiet_hours = (start_hour, end_hour)
        self._save()

    def clear_quiet_hours(self) -> None:
        self.quiet_hours = None
        self._save()

    def in_quiet_hours(self, ts: float | None = None) -> bool:
        if not self.quiet_hours:
            return False
        hour = time.localtime(ts if ts is not None else self._clock()).tm_hour
        start, end = self.quiet_hours
        if start <= end:
            return start <= hour < end
        return hour >= start or hour < end

    def should_drop(self, sender: str, text: str) -> tuple[bool, str]:
        """Silent cases (owner-configured only): block, mute, keywords.

        Reply policy v1.1.0: these are the only silent drops besides
        strict mode and rate-limit overflow after a polite notice.
        """
        if sender in self.blocked:
            return True, "blocked sender"
        if sender in self.muted:
            return True, "muted sender"
        for kw in self.keywords:
            if kw and kw in text:
                return True, f"keyword: {kw}"
        return False, ""

    def should_notify(self, sender: str) -> bool:
        if sender in self.muted:
            return False
        return not self.in_quiet_hours()

    def rules_summary(self) -> dict:
        return {
            "blocked": sorted(self.blocked),
            "muted": sorted(self.muted),
            "keywords": list(self.keywords),
            "quiet_hours": self.quiet_hours,
            "friends_total": len(self.friends),
            "friends_pending": self.pending_friends(),
        }
