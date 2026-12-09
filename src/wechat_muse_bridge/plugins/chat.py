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


def chat_reply(memory: ChatMemory, user: str, text: str, provider=None,
               persona: str = "") -> str:
    """Reply with memory context via provider; degrade gracefully offline.

    Reply policy v1.1.0: the offline fallback is substantive (topic
    acknowledgement + concrete next steps), never a bare "收到".
    `persona="sweet"` is the owner-enabled companion persona for a
    specific contact; identity disclosure is handled by the caller.
    """
    memory.add(user, "user", text)
    if provider is not None and provider.available():
        from ..provider import ProviderError
        hist = memory.history(user)
        prompt = "\n".join(f"{h['role']}: {h['content']}" for h in hist)
        system = ("你是微信里的中文助理，结合上下文简洁回复。"
                  if persona != "sweet" else
                  "你是主人安排的 AI 陪聊助手，语气温柔体贴，结合上下文自然接话；"
                  "身份透明，不假装是主人本人。")
        try:
            reply = provider.chat(prompt, system=system)
        except ProviderError:
            reply = ""
        if reply:
            memory.add(user, "assistant", reply)
            return reply
    reply = _offline_reply(text, persona)
    memory.add(user, "assistant", reply)
    return reply


def _offline_reply(text: str, persona: str = "") -> str:
    t = (text or "").strip()
    if persona == "sweet":
        if any(w in t for w in ("累", "难过", "烦", "压力", "失眠", "哭")):
            return ("听起来你今天有点累，先靠一会儿，慢慢说。"
                    "我在这儿陪你聊聊，今天最烦的是哪件事？")
        if any(w in t for w in ("想你", "喜欢你", "爱你")):
            return ("这句话我替他记下了，他看到一定会笑。"
                    "要不要我帮你把这份心意转达给他？")
        return (f"「{t[:30]}」我听着呢，继续说，我陪你聊。"
                "想聊点轻松的，还是让我帮你想想怎么回他？")
    if t.endswith(("?", "？", "吗", "呢")):
        return (f"你问的「{t[:30]}」我记下了。"
                "这类问题我能直接答：发「翻译 <文字>」「天气 <城市>」「汇率 100 USD CNY」"
                "「计算 35*12」都能立刻出结果；想深聊就把问题再说具体一点，我接着答。")
    return (f"「{t[:30]}」这句我记下了，咱们接着聊。"
            "我能直接帮你：翻译、记账、提醒、查天气、算汇率、写文案。"
            "想先试哪个？直接发命令就行，比如「天气 杭州」。")
