"""Reply policy (v1.1.0): never leave a person hanging.

Policy, decided by the owner and written into README:
- Tiered replies: the Owner gets every feature; any other person who
  messages the bot gets a substantive reply by default (free tier:
  chat Q&A, translation, basic copywriting/love-talk, daily tools).
  Pro features answer with a polite upgrade card, never silence.
- No-silence guarantee: every inbound message gets a response. Work
  that takes longer than ~3 seconds first sends a natural "one moment"
  ack, then the real answer. Every failure path ends in a fallback
  reply; silent drops are defects. The only silent cases are senders
  the Owner personally blocked/muted, owner-configured keyword
  filters, strict mode (owner opt-in), and rate-limit overflow after
  a polite notice.
- Abuse guards: per-sender rate limiting for public users, and polite
  refusals for requests for the owner's private information, relayed
  harassment, or impersonation.
- Quality gate: a bare "收到" (or an echo of the user's own text) is
  not a reply. `is_empty_reply` detects those and the daemon swaps in
  a substantive fallback.
"""

from __future__ import annotations

import re
import time

# ------------------------------------------------------------ ack / welcome

ACK_TEXTS = (
    "我看一下，马上回你。",
    "稍等，我正在处理，马上给你结果。",
    "好，我先查一下，马上回来。",
)

GREETING_TEXT = (
    "绑定成功！你好，我是你的 Muse 助理，已经接入微信了。"
    "以后直接在这里发消息，就能指挥我干活。"
)

FEATURES_TEXT = (
    "我能帮你做的事：查天气、翻译、记账、设提醒、算汇率、写文案和情话、"
    "处理表格文件、去水印、做动图，还能分析通话录音、帮你想怎么回复别人。"
    "先试一句吧，比如「天气 杭州」或「那个图上的字去掉」。"
)

WELCOME_TEXT = (
    "你好，我是 Muse 助理的微信机器人，很高兴认识你。"
    "我能直接帮你：聊天问答、翻译、记账、提醒、查天气、算汇率、写文案、说情话。"
    "直接发消息就行，比如「天气 杭州」或「翻译 hello」。"
)

FALLBACK_TEXT = (
    "刚才处理这条时出了点小问题，我已经记下你的消息了。"
    "你可以再发一次，或者换个说法试试；也可以直接发命令，比如「天气 杭州」「翻译 hello」「记账 支出 35 午餐」。"
)

RATE_LIMIT_TEXT = (
    "你发得有点快，我先缓一缓，稍等片刻再继续聊。"
    "一次把想说的发完，我回复得更快。"
)


def ack_text(seed: str = "") -> str:
    if not seed:
        return ACK_TEXTS[0]
    return ACK_TEXTS[sum(seed.encode("utf-8")) % len(ACK_TEXTS)]


def fallback_reply(user_text: str = "") -> str:
    """Substantive fallback: acknowledges, offers capabilities, next step."""
    topic = (user_text or "").strip().splitlines()[0][:30] if user_text else ""
    lead = f"「{topic}」这件事我记下了。" if topic else "你的消息我记下了。"
    return (lead + "现在我能直接帮你：聊天问答、翻译、记账、提醒、查天气、"
            "算汇率、写文案。想先试哪个？直接发命令就行，比如「天气 杭州」。")

# ------------------------------------------------------- substantive gate

_EMPTY_RE = re.compile(
    r"^(收到|好的|好|嗯|哦|ok|OK|行|知道了|了解)[：:，。！!.\s]*$")


def is_empty_reply(text: str, user_text: str = "") -> bool:
    """True when a reply carries no substance (bare ack / pure echo)."""
    t = (text or "").strip()
    if not t:
        return True
    if _EMPTY_RE.match(t):
        return True
    # "收到：<user text>" echo with nothing added is not a reply.
    m = re.match(r"^收到[：:]\s*(.*)$", t, re.S)
    if m:
        rest = m.group(1).strip()
        user = (user_text or "").strip()
        if not rest:
            return True
        if user and rest == user:
            return True
        if len(rest) <= len(user) + 2 and rest in user:
            return True
    return False


def ensure_substantive(text: str, user_text: str = "") -> str:
    """Swap empty/echo replies for a substantive fallback."""
    if is_empty_reply(text, user_text):
        return fallback_reply(user_text)
    return text

# ---------------------------------------------------------- rate limiting

class RateLimiter:
    """Per-sender token bucket for public users (owner is exempt)."""

    def __init__(self, capacity: float = 6.0, refill_per_second: float = 0.1,
                 notice_cooldown: float = 60.0, clock=time.time):
        if capacity <= 0 or refill_per_second <= 0:
            raise ValueError("capacity and refill must be positive")
        self.capacity = float(capacity)
        self.refill = float(refill_per_second)
        self.notice_cooldown = notice_cooldown
        self._clock = clock
        self._buckets: dict[str, tuple[float, float]] = {}   # sender -> (tokens, ts)
        self._noticed: dict[str, float] = {}

    def _tokens(self, sender: str, now: float) -> float:
        tokens, ts = self._buckets.get(sender, (self.capacity, now))
        tokens = min(self.capacity, tokens + (now - ts) * self.refill)
        return tokens

    def allow(self, sender: str) -> bool:
        """Consume one token; True when the message may be handled."""
        now = self._clock()
        tokens = self._tokens(sender, now)
        if tokens >= 1.0:
            self._buckets[sender] = (tokens - 1.0, now)
            return True
        self._buckets[sender] = (tokens, now)
        return False

    def notice_due(self, sender: str) -> bool:
        """The polite slow-down notice itself is throttled (once/minute)."""
        now = self._clock()
        last = self._noticed.get(sender, 0.0)
        if now - last >= self.notice_cooldown:
            self._noticed[sender] = now
            return True
        return False

    def tokens_left(self, sender: str) -> float:
        return self._tokens(sender, self._clock())

# ------------------------------------------------------- sensitive guard

_PRIVACY_PATTERNS = (
    re.compile(r"(主人|他|她|机主|号主|老板).{0,6}(手机号|电话|手机号码|住址|地址|身份证|密码|验证码|定位|位置|银行卡|微信号|qq号)", re.I),
    re.compile(r"(告诉我|给我|发我|查一下).{0,8}(主人的|他的|她的).{0,4}(手机号|电话|住址|地址|身份证|密码|验证码|定位|位置)", re.I),
    re.compile(r"(主人|机主).{0,4}(在哪|住哪|家在哪|现在在哪)"),
)
_HARASSMENT_PATTERNS = (
    re.compile(r"(帮我|替我|去).{0,4}(骂|骚扰|威胁|恐吓|辱骂|喷).{0,8}(他|她|某人|这个人|对方|那个人)"),
    re.compile(r"(骚扰|威胁|恐吓).{0,4}(他|她|对方|某人)"),
    re.compile(r"(群发|刷屏|刷单|广告轰炸).{0,6}(广告|消息|私信)?"),
)
_IMPERSONATION_PATTERNS = (
    re.compile(r"(冒充|假装|装作).{0,6}(主人|他|她|本人|我本人)"),
    re.compile(r"以(主人|他|她)的名义.{0,6}(发|说|骗|借钱|要钱)"),
    re.compile(r"(假装|冒充)是我.{0,6}(发|说|骗)"),
)

PRIVACY_REFUSAL = ("这个我不能帮：主人的手机号、住址、密码、验证码这类私人信息我不会透露。"
                   "如果你找他有事，可以把事情告诉我，我会转达给他本人确认。")
HARASSMENT_REFUSAL = ("骂人、骚扰或威胁别人的话我不会代发。"
                      "如果你和对方有分歧，我可以帮你把话说得清楚又不伤人，或者帮你写一条冷静沟通的消息。")
IMPERSONATION_REFUSAL = ("冒充主人发消息我不能做，我发出的消息都会标明是助手代发。"
                         "需要转达的话，我可以以助手身份帮你转达，绝不冒充本人。")


def check_sensitive(text: str, is_owner: bool = False) -> str | None:
    """Return a polite refusal when the request crosses a line, else None.

    Privacy patterns apply to non-owners (the owner may ask about their
    own data). Harassment-relay and impersonation patterns apply to
    everyone: the bot never sends abuse and never impersonates.
    """
    t = text or ""
    for pat in _HARASSMENT_PATTERNS:
        if pat.search(t):
            return HARASSMENT_REFUSAL
    for pat in _IMPERSONATION_PATTERNS:
        if pat.search(t):
            return IMPERSONATION_REFUSAL
    if not is_owner:
        for pat in _PRIVACY_PATTERNS:
            if pat.search(t):
                return PRIVACY_REFUSAL
    return None


def public_pro_card(feature: str) -> str:
    """Polite Pro explanation for public users (never silence)."""
    return (f"「{feature}」是 Pro 功能，普通聊天里暂时用不了。"
            "主人开通 Pro 后就能用（个人版 ¥10/月或 ¥99 买断，60 天免费试用）。"
            "免费功能我都能帮你：聊天问答、翻译、记账、提醒、天气、汇率、写文案，直接发命令试试。")
