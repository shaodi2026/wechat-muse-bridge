"""Fuzzy intent understanding: reply first, then act on the most
likely meaning of an imprecise request.

Policy (v1.1.0): every inbound message gets an immediate reply that
carries a preliminary understanding of the need (never a bare "收到").
When the wording is imprecise, the bridge acts on the most likely
capability instead of staying silent or demanding a rephrase. When
confidence is low it offers 2-3 guessed options the user can pick
with one word. This module is pure text analysis: fast, offline,
deterministic, and unit-testable against a naive reference.
"""

from __future__ import annotations

from dataclasses import dataclass, field

# Capability labels shown in instant replies and option lists.
LABELS = {
    "watermark": "去水印",
    "weather": "查天气",
    "calc": "算一下",
    "translate": "翻译",
    "ledger": "记账",
    "memo": "设提醒",
    "gif": "做动图",
    "draw": "画图",
    "copy": "写文案",
    "love": "写情话",
    "chat": "聊天",
    "help": "看帮助",
    "call_recording": "分析录音",
    "call_live": "通话陪跑",
    "advisor": "当参谋出主意",
    "group_advice": "群里接话",
    "tidy": "整理表格",
    "clean_csv": "清洗数据",
    "briefing": "看每日简报",
    "qrcard": "做名片",
    "birthday": "记生日",
}

# Fuzzy synonyms per capability: imprecise everyday phrasings that map
# to a capability even when no exact command word is present.
FUZZY = {
    "watermark": ("图上的字", "图片上的字", "去掉字", "把字去掉", "去字",
                  "消除水印", "印子去掉", "logo去掉", "去掉logo",
                  "视频上的字", "字幕去掉", "抹掉字", "p掉字"),
    "weather": ("下雨", "冷不冷", "热不热", "穿什么", "气温", "带伞",
                "会不会下雨", "温度多少"),
    "calc": ("算一下", "算算", "一共多少", "加起来", "多少钱一共",
             "乘以", "除以", "等于多少"),
    "translate": ("英文怎么说", "中文什么意思", "翻译成", "译成",
                  "用英文说", "这句话什么意思"),
    "ledger": ("花了", "支出", "收入", "记一笔", "消费了", "账单"),
    "memo": ("别忘了", "记得提醒", "提醒我", "到时候叫我", "记一下时间"),
    "gif": ("表情包", "动态图", "闪图"),
    "draw": ("画一张", "画个", "生成图片", "做张图", "画幅"),
    "copy": ("朋友圈文案", "写一段话", "帮我写", "广告词",
             "宣传文案", "写个文案"),
    "love": ("情话", "哄她", "哄他", "表白", "怎么追", "土味"),
    "call_recording": ("分析录音", "录音转文字", "通话记录整理",
                       "会议录音整理"),
    "advisor": ("怎么回", "怎么回复", "回她什么", "回他什么", "帮我看看她",
                "帮我看看他", "她这话什么意思", "他这话什么意思"),
    "tidy": ("整理表格", "处理表格", "整理数据", "做个表格", "处理excel"),
    "clean_csv": ("清洗数据", "数据清洗"),
    "briefing": ("今天有什么", "今日简报", "晨报"),
    "qrcard": ("二维码名片", "做个名片"),
    "birthday": ("生日提醒", "记生日"),
}

# Conversational signals: the user wants to chat, not run a capability.
CHAT_SIGNALS = ("你好", "在吗", "随便聊聊", "聊聊天", "无聊", "讲个笑话",
                "陪我聊", "想你", "早上好", "晚上好", "hi", "hello",
                "谢谢", "哈哈", "睡不着", "心情不好")

# Request-like signals: the user wants something done; if no capability
# matches, offer guessed options instead of going quiet.
REQUEST_SIGNALS = ("帮我", "能不能", "可以吗", "怎么", "去掉", "查一下",
                   "看看", "处理", "弄一下", "搞一下", "做一下", "给我",
                   "想要", "需要", "把", "弄", "搞", "查", "做")

# Partial-signal option guesses for unclear requests.
_OPTION_HINTS = (
    (("图", "照片", "视频"), ("watermark", "draw", "gif")),
    (("字", "文字", "文案"), ("watermark", "translate", "copy")),
    (("钱", "账", "花"), ("ledger", "calc", "memo")),
    (("天", "雨", "冷", "热"), ("weather", "memo", "briefing")),
    (("她", "他", "回"), ("advisor", "love", "copy")),
    (("表", "数据", "文件"), ("tidy", "calc", "memo")),
)

_DEFAULT_OPTIONS = ("weather", "ledger", "copy")


@dataclass
class IntentGuess:
    capability: str = ""          # plugin name, "" when not a capability
    label: str = ""
    confidence: str = "low"       # high | medium | low
    kind: str = "unclear"         # capability | chat | unclear
    matched: str = ""             # trigger/synonym that matched
    options: list = field(default_factory=list)  # [(capability, label)]


def _options_for(text: str) -> list:
    for signals, caps in _OPTION_HINTS:
        if any(s in text for s in signals):
            return [(c, LABELS.get(c, c)) for c in caps]
    return [(c, LABELS.get(c, c)) for c in _DEFAULT_OPTIONS]


def understand(text: str, triggers: dict | None = None) -> IntentGuess:
    """Guess the most likely intent behind a message.

    ``triggers`` maps plugin name -> exact command triggers; an exact
    trigger hit is high confidence. Fuzzy synonyms are medium. Plain
    conversation is kind=chat. Anything else request-like is unclear
    and carries 2-3 guessed options.
    """
    t = (text or "").strip()
    if not t:
        return IntentGuess(kind="chat", confidence="medium")
    low = t.lower()
    # 1) Exact command triggers (longest match wins).
    best = None
    for name, trigs in (triggers or {}).items():
        for trig in trigs:
            if trig and trig.lower() in low:
                if best is None or len(trig) > len(best[1]):
                    best = (name, trig)
    if best is not None:
        name = best[0]
        return IntentGuess(capability=name, label=LABELS.get(name, name),
                           confidence="high", kind="capability",
                           matched=best[1])
    # 2) Fuzzy synonyms (longest synonym wins).
    best = None
    for name, syns in FUZZY.items():
        for syn in syns:
            if syn in low:
                if best is None or len(syn) > len(best[1]):
                    best = (name, syn)
    if best is not None:
        name = best[0]
        return IntentGuess(capability=name, label=LABELS.get(name, name),
                           confidence="medium", kind="capability",
                           matched=best[1])
    # 3) Conversation.
    if any(s in low for s in CHAT_SIGNALS):
        return IntentGuess(capability="chat", label="聊天",
                           confidence="medium", kind="chat")
    # 4) Request-like but unclear: offer guessed options.
    if any(s in t for s in REQUEST_SIGNALS):
        return IntentGuess(kind="unclear", confidence="low",
                           options=_options_for(t))
    # 5) Short or plain statements: treat as conversation.
    return IntentGuess(capability="chat", label="聊天",
                       confidence="low", kind="chat")


def instant_reply(guess: IntentGuess, text: str = "",
                  media_type: str = "") -> str:
    """The immediate first response: carries the preliminary
    understanding of the need, never a bare acknowledgement."""
    if media_type == "image":
        return "收到图片了，我看一下，马上给你结果。"
    if media_type in ("voice", "audio"):
        return "收到语音了，我听一下，马上回你。"
    if media_type == "file":
        return "收到文件了，我看一下，马上回你。"
    if media_type == "video":
        return "收到视频了，我看一下，马上给你结果。"
    if guess.kind == "capability" and guess.confidence == "high":
        return f"收到，你是想{guess.label}对吧，我来处理。"
    if guess.kind == "capability":
        return f"收到，你应该是想{guess.label}，我先按这个来处理。"
    if guess.kind == "chat":
        return "收到，我在呢，陪你聊。"
    return "收到，我先看看你需要什么，马上给你几个选项。"


def options_reply(guess: IntentGuess, text: str = "") -> str:
    """Low-confidence follow-up: guessed options, one-word selection."""
    lines = ["我先猜一下，你可能是想："]
    for i, (_cap, label) in enumerate(guess.options, 1):
        lines.append(f"{i}）{label}")
    lines.append("回我数字就行；都不是的话，直接说你想让我做什么，我马上办。")
    return "\n".join(lines)


def parse_selection(text: str, options: list) -> str:
    """Map a one-word selection ("1", "第二个") to a capability."""
    t = (text or "").strip()
    if not t or not options:
        return ""
    digits = {"1": 0, "2": 1, "3": 2, "一": 0, "二": 1, "三": 2}
    idx = None
    if t in digits:
        idx = digits[t]
    elif t.startswith("第") and len(t) >= 2 and t[1] in digits:
        idx = digits[t[1]]
    elif len(t) == 1 and t.isdigit():
        idx = int(t) - 1
    if idx is None or idx >= len(options):
        return ""
    return options[idx][0]
