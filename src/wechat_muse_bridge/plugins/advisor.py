"""Forward advisor (v1.1.0): help the owner reply well, in the open.

Boundary (also in README): the iLink/ClawBot bot only receives
messages sent to the bot itself. It cannot see the owner's private
chats with third parties, and this plugin never tries to: no
snooping on other people's chats, no cracking, no overlay reading.
Supported scenes only:

1. Forward advisor (main path): the owner forwards the other
   party's message (text, or a screenshot through a pluggable OCR
   provider) to the bot. The bot analyses tone, emotion and intent,
   and offers 3 reply options (温柔体贴 / 幽默调侃 / 土味情话, or a
   chosen style), each with a one-line rationale. The owner picks one
   and sends it themselves; on an explicit "帮我发" command the bot
   relays it *as the assistant*, always identity-marked, never
   impersonating the owner.
2. Group companion: in groups where the bot is present, on an
   explicit command/@mention it suggests a fitting line from group
   context. It never posts unprompted.
3. Direct chat: when the other party chats with the bot directly,
   replies carry context memory (reply policy). The owner may enable
   a "情话陪聊" persona for a specific contact; the bot chats as the
   assistant with transparent identity, never pretending to be the
   owner.
4. Signal alerts: birthdays, anniversaries, low mood and important
   agreements spotted in forwarded text trigger a reminder plus a
   fitting reply suggestion.

Conversation context and contact preferences are stored locally,
encrypted at rest (vault crypto), deletable per contact or in full.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

from ..provider import ProviderError
from .call_analysis import _local_key
from .privacy import EncryptedStore, VaultCryptoError

RELAY_MARKER = "【助手代发】"
RELAY_FOOTER = "（我是他的 AI 助手，代为转达这条消息）"
IDENTITY_LINE = ("先说明一下：我是他的 AI 助手，不是他本人。"
                 "他让我陪你聊聊，有想说的话我可以帮你转达。")

OCR_UNAVAILABLE = ("截图我还看不了（未配置 OCR/视觉模型）。"
                   "把对方的话复制成文字发我，分析效果一样；"
                   "或为守护进程配置 LLM_API_KEY 后再发截图。")

STYLES = ("温柔体贴", "幽默调侃", "土味情话")


class AdvisorError(Exception):
    pass


# ------------------------------------------------------------------- analysis

_EMOTION_LEXICON = {
    "开心": ("开心", "高兴", "哈哈", "太好了", "期待", "喜欢", "爱你", "想你", "幸福"),
    "低落": ("难过", "伤心", "哭", "累", "疲惫", "失眠", "压力", "委屈", "失望", "孤单"),
    "生气": ("生气", "烦", "讨厌", "气死", "凭什么", "过分", "失望透了"),
    "撒娇": ("嘛", "啦", "哼", "讨厌啦", "陪我", "抱抱", "亲亲", "人家"),
    "冷淡": ("哦", "嗯", "随便", "都行", "再说吧", "无所谓", "算了"),
    "焦虑": ("担心", "害怕", "紧张", "怎么办", "来不及", "怕", "焦虑"),
}
_INTENT_PATTERNS = (
    ("邀约", re.compile(r"(一起|出来|见面|吃饭|看电影|逛|喝咖啡|周末|明天).{0,6}(吗|吧|好吗|怎么样)?")),
    ("道歉", re.compile(r"(对不起|抱歉|我的错|我错了|原谅)")),
    ("求助", re.compile(r"(帮我|怎么办|能不能|可以帮|求你)")),
    ("试探", re.compile(r"(你觉得|是不是|会不会|你是不是|你在干嘛|忙吗)")),
    ("分享日常", re.compile(r"(今天|刚才|你看|我跟你说|分享|拍了|吃了)")),
    ("表达想念", re.compile(r"(想你|想见你|好久不见|梦到你)")),
    ("质问", re.compile(r"(为什么|怎么回事|你到底|解释一下)")),
)
_STOPWORDS = set("的了是我你他她它在有和就都而及与着或一个没有我们你们他们这那"
                 "吗呢吧啊呀哦嗯啦嘛么什怎为会能可以要想去来把被让给对从到也还")


@dataclass
class Signal:
    kind: str        # birthday | anniversary | low_mood | agreement
    text: str
    suggestion: str


@dataclass
class Analysis:
    emotion: str
    emotion_score: int
    intent: str
    tone_notes: list[str]
    topic: str
    signals: list[Signal] = field(default_factory=list)

    def summary(self) -> str:
        notes = "；".join(self.tone_notes) if self.tone_notes else "语气平稳"
        return f"情绪：{self.emotion}；意图：{self.intent}；语气：{notes}"


@dataclass
class Suggestion:
    style: str
    text: str
    rationale: str


def _topic(text: str) -> str:
    """Crude topic extraction: longest run of content characters."""
    cleaned = re.sub(r"[^一-鿿A-Za-z0-9]", "", text or "")
    best = ""
    run = ""
    for ch in cleaned:
        if ch in _STOPWORDS:
            if len(run) > len(best):
                best = run
            run = ""
        else:
            run += ch
    if len(run) > len(best):
        best = run
    return best[:8] if best else "这件事"


def detect_signals(text: str) -> list[Signal]:
    t = text or ""
    out: list[Signal] = []
    if "生日" in t:
        when = "今天" if "今天" in t else ("明天" if "明天" in t else "近期")
        out.append(Signal("birthday", f"对方提到生日（{when}）",
                          "记得送上生日祝福，可以约一顿饭或准备个小惊喜。"))
    if "纪念日" in t or "周年" in t:
        out.append(Signal("anniversary", "对方提到纪念日",
                          "纪念日别空手，提前准备一句走心的话或一个小安排。"))
    low = [w for w in _EMOTION_LEXICON["低落"] + _EMOTION_LEXICON["焦虑"]
           if w in t]
    if low:
        out.append(Signal("low_mood", f"对方情绪低落（提到「{low[0]}」）",
                          "先共情再解决问题：承认感受、陪伴、再问需要什么帮助。"))
    if re.search(r"(说好了|约定|答应我|别忘了|记得|不许反悔|拉钩)", t):
        out.append(Signal("agreement", "对方提到重要约定",
                          "明确回应并确认时间地点，答应的事记进备忘提醒。"))
    return out


def analyze_message(text: str, context: list[dict] | None = None) -> Analysis:
    t = (text or "").strip()
    scores: dict[str, int] = {}
    for label, words in _EMOTION_LEXICON.items():
        scores[label] = sum(t.count(w) for w in words)
    emotion = max(scores, key=lambda k: scores[k]) if any(scores.values()) \
        else "平稳"
    score = scores.get(emotion, 0)
    if emotion == "冷淡" and len(t) > 12:
        emotion = "平稳"      # long messages are rarely cold
    intent = "日常聊天"
    for label, pat in _INTENT_PATTERNS:
        if pat.search(t):
            intent = label
            break
    notes = []
    if t.endswith(("?", "？")) or "吗" in t:
        notes.append("在等你回应")
    if "！" in t or "!" in t:
        notes.append("情绪比较外放")
    if len(t) <= 4:
        notes.append("回复简短，可能忙或情绪不高")
    if any(w in t for w in ("哈哈", "😂", "🤣")):
        notes.append("带笑意，氛围轻松")
    if context:
        notes.append(f"结合前文 {len(context)} 轮上下文")
    return Analysis(emotion=emotion, emotion_score=score, intent=intent,
                    tone_notes=notes, topic=_topic(t),
                    signals=detect_signals(t))


# --------------------------------------------------------------- suggestions

def _seeded_pick(options: list[str], seed_text: str, salt: str = "") -> str:
    digest = hashlib.sha256((seed_text + salt).encode("utf-8")).digest()
    return options[digest[0] % len(options)]


def _template_suggestions(analysis: Analysis, text: str,
                          style: str | None) -> list[Suggestion]:
    topic = analysis.topic
    emotion = analysis.emotion
    gentle_openers = {
        "低落": "听起来你今天有点累，先靠一会儿，慢慢说，我陪你。",
        "生气": "我听出来你有点生气，先别气坏自己，慢慢说，我听着。",
        "焦虑": "别慌，这事我们一起想办法，一步一步来。",
        "撒娇": "好啦好啦，我在呢，你说什么我都听。",
        "开心": "看到你开心我也跟着开心，继续说，我爱听。",
        "冷淡": "感觉你今天话不多，是累了还是有心事？我陪你坐会儿。",
    }
    gentle = gentle_openers.get(
        emotion, f"「{topic}」这件事我认真想了想，想听听你完整的想法。")
    humor_pool = [
        f"关于{topic}，我的大脑已经开了个小会，结论是：先听你的。",
        f"{topic}这事吧，我投你一票，理由是：你说得对。",
        "我本来想装深沉的，但你一开口我就破功了，说吧，我洗耳恭听。",
    ]
    sweet_pool = [
        f"你一说{topic}，我脑子里就全是你了，这病大概治不好了。",
        "我怀疑你给我下了蛊，不然怎么你说什么我都觉得好听。",
        f"别人聊{topic}是聊天，你聊{topic}是往我心里种花。",
    ]
    by_style = {
        "温柔体贴": Suggestion(
            "温柔体贴", gentle,
            "先接住对方情绪再谈事情，对方会觉得被理解。"),
        "幽默调侃": Suggestion(
            "幽默调侃", _seeded_pick(humor_pool, text, "humor"),
            "用自嘲式幽默松弛气氛，又把话头递回去。"),
        "土味情话": Suggestion(
            "土味情话", _seeded_pick(sweet_pool, text, "sweet"),
            "土味但真诚，适合关系升温阶段拉近距离。"),
    }
    if style and style in by_style:
        base = by_style[style]
        variants = [base]
        pools = {"温柔体贴": [gentle,
                              f"「{topic}」我记在心里了，你慢慢说，我不催你。",
                              "不管这事最后怎么定，我都站你这边，先说说你的感受。"],
                 "幽默调侃": humor_pool, "土味情话": sweet_pool}
        for extra in pools[style]:
            if extra != base.text and len(variants) < 3:
                variants.append(Suggestion(style, extra, base.rationale))
        return variants[:3]
    return [by_style[s] for s in STYLES]


def suggest_replies(analysis: Analysis, text: str, style: str | None = None,
                    provider=None, context: list[dict] | None = None
                    ) -> list[Suggestion]:
    """3 reply options with rationales; provider-enhanced when available."""
    if provider is not None and provider.available():
        try:
            ctx_text = ""
            if context:
                ctx_text = "\n".join(
                    f"{c.get('role', '')}: {c.get('text', '')}"
                    for c in context[-6:])
            prompt = (f"对方消息：{text}\n情绪：{analysis.emotion}；"
                      f"意图：{analysis.intent}\n上下文：\n{ctx_text}\n"
                      "给出 3 条回复，风格依次为温柔体贴、幽默调侃、土味情话，"
                      "每条附一句为什么这么回。输出 JSON 数组，"
                      "元素含 style、text、rationale。")
            raw = provider.chat(prompt, system="你是聊天参谋，只输出 JSON。")
            parsed = json.loads(raw[raw.index("["):raw.rindex("]") + 1])
            out = [Suggestion(str(p.get("style", STYLES[i % 3])),
                              str(p.get("text", "")).strip(),
                              str(p.get("rationale", "")).strip())
                   for i, p in enumerate(parsed[:3])]
            out = [s for s in out if s.text]
            if len(out) == 3:
                return out
        except Exception:
            pass
    return _template_suggestions(analysis, text, style)


def relay_text(suggestion_text: str) -> str:
    """Assistant relay text: always identity-marked, never impersonation."""
    return f"{RELAY_MARKER}{suggestion_text}\n{RELAY_FOOTER}"


def group_suggestions(context_texts: list[str], provider=None) -> list[Suggestion]:
    """Fitting lines for a group the bot is present in (on command only)."""
    joined = "\n".join(context_texts[-8:])
    analysis = analyze_message(context_texts[-1] if context_texts else "")
    topic = analysis.topic
    lines = [
        Suggestion("接话", f"说到{topic}，我补充一句：大家的想法都很在点子上，"
                          "我站队先听完再表态。", "先肯定再表态，不抢话。"),
        Suggestion("接话", f"{topic}这事我有个小想法，不一定对，抛出来大家一起琢磨。",
                   "抛砖引玉式接话，留足讨论空间。"),
        Suggestion("接话", "我先记下这个话题，聊完正事我请大家喝奶茶，"
                          "边喝边聊。", "用请客收尾，气氛拉满不冷场。"),
    ]
    if provider is not None and provider.available():
        try:
            raw = provider.chat(
                f"群聊上下文：\n{joined}\n给出 3 条得体的接话建议，"
                "每条一句话。只输出 JSON 数组，元素含 text、rationale。",
                system="你是群聊参谋，只输出 JSON。")
            parsed = json.loads(raw[raw.index("["):raw.rindex("]") + 1])
            out = [Suggestion("接话", str(p.get("text", "")).strip(),
                              str(p.get("rationale", "")).strip())
                   for p in parsed[:3]]
            out = [s for s in out if s.text]
            if len(out) == 3:
                return out
        except Exception:
            pass
    return lines


# ---------------------------------------------------------------------- store

_PREF_PATTERNS = (
    ("称呼", re.compile(r"叫我(.{1,6}?)(?:就好|就行|吧|，|。|$)")),
    ("喜欢", re.compile(r"我喜欢(.{1,12}?)(?:，|。|$)")),
    ("不喜欢", re.compile(r"我不喜欢(.{1,12}?)(?:，|。|$)")),
    ("雷区", re.compile(r"(?:别提|不要提|讨厌聊)(.{1,12}?)(?:，|。|$)")),
)


def extract_preferences(text: str) -> dict:
    prefs = {}
    for key, pat in _PREF_PATTERNS:
        m = pat.search(text or "")
        if m:
            prefs[key] = m.group(1).strip()
    return prefs


class AdvisorStore:
    """Encrypted per-contact advisor context, preferences and personas."""

    def __init__(self, data_dir: str | Path, passphrase: str = "",
                 clock=time.time):
        self.dir = Path(data_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.store = EncryptedStore(self.dir, _local_key(self.dir, passphrase),
                                    name="advisor")
        self._clock = clock
        try:
            self.data = self.store.load()
        except VaultCryptoError:
            self.data = {}
        self.data.setdefault("threads", {})

    def _save(self) -> None:
        self.store.save(self.data)

    def _thread(self, contact: str) -> dict:
        return self.data["threads"].setdefault(contact, {
            "turns": [], "prefs": {}, "persona": False,
            "identity_disclosed": False, "last_suggestions": [],
            "sender_id": ""})

    def add_turn(self, contact: str, role: str, text: str) -> None:
        thread = self._thread(contact)
        thread["turns"].append({"role": role, "text": text,
                                "ts": self._clock()})
        thread["turns"] = thread["turns"][-60:]
        if role == "theirs":
            thread["prefs"].update(extract_preferences(text))
        self._save()

    def history(self, contact: str) -> list[dict]:
        thread = self.data["threads"].get(contact)
        return list(thread["turns"]) if thread else []

    def preferences(self, contact: str) -> dict:
        thread = self.data["threads"].get(contact)
        return dict(thread["prefs"]) if thread else {}

    def set_suggestions(self, contact: str, suggestions: list[Suggestion]) -> None:
        thread = self._thread(contact)
        thread["last_suggestions"] = [
            {"style": s.style, "text": s.text, "rationale": s.rationale}
            for s in suggestions]
        self._save()

    def last_suggestions(self, contact: str) -> list[dict]:
        thread = self.data["threads"].get(contact)
        return list(thread["last_suggestions"]) if thread else []

    def bind_sender(self, contact: str, sender_id: str) -> None:
        thread = self._thread(contact)
        thread["sender_id"] = sender_id
        self._save()

    def sender_id_for(self, contact: str) -> str:
        thread = self.data["threads"].get(contact)
        return str(thread.get("sender_id", "")) if thread else ""

    def set_persona(self, contact: str, on: bool) -> None:
        thread = self._thread(contact)
        thread["persona"] = bool(on)
        if on:
            thread["identity_disclosed"] = False
        self._save()

    def persona_on(self, contact: str) -> bool:
        thread = self.data["threads"].get(contact)
        return bool(thread and thread.get("persona"))

    def persona_for_sender(self, sender_id: str) -> str:
        for contact, thread in self.data["threads"].items():
            if thread.get("sender_id") == sender_id and thread.get("persona"):
                return contact
        return ""

    def disclose_identity(self, contact: str) -> bool:
        """True once: the first persona message must disclose identity."""
        thread = self._thread(contact)
        if thread.get("identity_disclosed"):
            return False
        thread["identity_disclosed"] = True
        self._save()
        return True

    def contacts(self) -> list[str]:
        return sorted(self.data["threads"])

    def delete_thread(self, contact: str) -> bool:
        if contact not in self.data["threads"]:
            return False
        del self.data["threads"][contact]
        self._save()
        return True

    def wipe(self) -> None:
        self.data = {"threads": {}}
        self.store.wipe()


def format_advice(analysis: Analysis, suggestions: list[Suggestion],
                  contact: str = "对方") -> str:
    lines = [f"【参谋分析】{analysis.summary()}"]
    for sig in analysis.signals:
        lines.append(f"信号提醒：{sig.text}。{sig.suggestion}")
    lines.append("可选回复（回「帮我发 序号」我以助手身份代发，或自己复制发送）：")
    for i, s in enumerate(suggestions, 1):
        lines.append(f"{i}. [{s.style}] {s.text}\n   为什么：{s.rationale}")
    return "\n".join(lines)
