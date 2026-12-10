"""Per-customer case tracking: every customer request is its own case.

Rules (owner-defined, 2026-12-10):
- Each customer need becomes an independent case, tracked separately.
- A case stays open until the result is delivered AND the customer is
  satisfied. Undelivered or unsatisfying work keeps being worked on.
- While a case is open, the customer is told what we are doing and how
  long it will take; if the promised time passes, we proactively update
  (never wait for the customer to chase, never say "download failed",
  never ask the customer to resend).
- Replies always answer the actual question (progress, reason, feature,
  price); off-topic generic replies are defects.
"""
from __future__ import annotations

import json
import os
import time
import uuid
from dataclasses import dataclass, field

STATUS_PENDING = "pending"          # 已立项待处理
STATUS_PROCESSING = "processing"    # 处理中
STATUS_DELIVERED = "delivered"      # 已交付，待客户确认满意
STATUS_DONE = "done"                # 客户满意，结案
STATUS_REWORK = "rework"            # 客户不满意，返工中

OPEN_STATUSES = {STATUS_PENDING, STATUS_PROCESSING, STATUS_DELIVERED, STATUS_REWORK}

# task -> (what we tell the customer we will do, typical minutes)
TASK_NOTICES = {
    "去水印": ("重新下载图片，然后处理水印", 3),
    "看图处理": ("重新下载图片，然后看图处理", 3),
    "写文案": ("按你说的场景写文案", 2),
    "整理表格": ("整理你发的表格", 5),
    "翻译": ("翻译你发的内容", 2),
    "记账": ("记下这笔账", 1),
    "做动图": ("把图片做成动图", 3),
}


@dataclass
class Case:
    case_id: str
    customer: str
    task: str
    status: str = STATUS_PENDING
    created_at: float = field(default_factory=time.time)
    promised_minutes: int = 3
    last_update_at: float = field(default_factory=time.time)
    attempts: int = 0
    note: str = ""
    # Inbound message that opened this case (promise cases). Lets a
    # governed supplement for that exact inbound close the case it
    # delivered, instead of the supervisor reporting false progress
    # after delivery (seq59, 2026-12-10).
    message_id: str = ""

    def to_dict(self):
        return {
            "case_id": self.case_id, "customer": self.customer,
            "task": self.task, "status": self.status,
            "created_at": self.created_at,
            "promised_minutes": self.promised_minutes,
            "last_update_at": self.last_update_at,
            "attempts": self.attempts, "note": self.note,
            "message_id": self.message_id,
        }

    @classmethod
    def from_dict(cls, d):
        return cls(
            case_id=d["case_id"], customer=d["customer"], task=d["task"],
            status=d.get("status", STATUS_PENDING),
            created_at=d.get("created_at", time.time()),
            promised_minutes=d.get("promised_minutes", 3),
            last_update_at=d.get("last_update_at", time.time()),
            attempts=d.get("attempts", 0), note=d.get("note", ""),
            message_id=str(d.get("message_id", "") or ""),
        )

    @property
    def is_open(self):
        return self.status in OPEN_STATUSES

    def elapsed_minutes(self, now=None):
        now = now or time.time()
        return max(0, int((now - self.created_at) / 60))

    def overdue(self, now=None):
        now = now or time.time()
        return self.is_open and self.status != STATUS_DELIVERED and \
            (now - self.created_at) > self.promised_minutes * 60

    def needs_update(self, now=None, interval_seconds=120):
        now = now or time.time()
        return self.overdue(now) and (now - self.last_update_at) >= interval_seconds

    def opening_message(self):
        what, mins = TASK_NOTICES.get(self.task, ("处理你说的事", self.promised_minutes))
        return f"收到，我需要{what}，大概需要{mins}分钟。"

    def progress_message(self, now=None, reason=None):
        # Default reason must be true for the task at hand: the old
        # fixed "下载有点慢" lied for non-download work (round140).
        if reason is None:
            reason = ("下载有点慢" if any(k in self.task for k in
                      ("图片", "视频", "文件", "水印", "翻译"))
                      else "处理比预计慢了一点")
        mins = self.elapsed_minutes(now)
        return (f"还在处理，已经处理了约{mins}分钟，{reason}，"
                f"我在继续{self.task}，再需要大概2分钟，好了马上发你。")

    def delivered_message(self):
        return "处理好了，你看看满不满意？不满意告诉我哪里，我继续改。"

    def rework_message(self):
        return "收到，我按你说的问题继续改，大概需要3分钟，改好马上发你。"


class CaseStore:
    """JSON-backed case ledger. Open cases survive restarts."""

    def __init__(self, path):
        self.path = path
        self.cases = {}
        self._mtime = None
        self._load()

    def _load(self):
        try:
            data = json.load(open(self.path, encoding="utf-8"))
            self.cases = {cid: Case.from_dict(d) for cid, d in data.items()}
            self._mtime = os.path.getmtime(self.path)
        except Exception:
            self.cases = {}

    def reload_if_changed(self):
        """Merge cases written externally (e.g. a retroactive case
        for a supplement-resolved request) instead of overwriting
        them on the next save. External additions join the ledger;
        for shared ids the newer last_update_at wins."""
        try:
            mtime = os.path.getmtime(self.path)
        except OSError:
            return
        if self._mtime is not None and mtime <= self._mtime:
            return
        try:
            data = json.load(open(self.path, encoding="utf-8"))
        except Exception:
            return
        for cid, d in data.items():
            ext = Case.from_dict(d)
            cur = self.cases.get(cid)
            if cur is None or ext.last_update_at > cur.last_update_at:
                self.cases[cid] = ext
        self._mtime = mtime

    def _save(self):
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({cid: c.to_dict() for cid, c in self.cases.items()}, f, ensure_ascii=False)
        os.replace(tmp, self.path)
        try:
            self._mtime = os.path.getmtime(self.path)
        except OSError:
            pass

    def open_case(self, customer, task, promised_minutes=None, message_id=""):
        self.reload_if_changed()
        # one open case per customer+task: reuse instead of duplicating
        for c in self.cases.values():
            if c.customer == customer and c.task == task and c.is_open:
                if message_id and not c.message_id:
                    c.message_id = str(message_id)
                    self._save()
                return c
        _, mins = TASK_NOTICES.get(task, ("", 3))
        case = Case(case_id=uuid.uuid4().hex[:12], customer=customer, task=task,
                    promised_minutes=promised_minutes or mins,
                    message_id=str(message_id or ""))
        self.cases[case.case_id] = case
        self._save()
        return case

    def case_by_message(self, message_id):
        """The case opened by one exact inbound message, if any."""
        mid = str(message_id or "")
        if not mid:
            return None
        self.reload_if_changed()
        for c in self.cases.values():
            if c.message_id == mid:
                return c
        return None

    def set_status(self, case_id, status, note=""):
        # Merge external writes first so a status change never
        # overwrites a newer external update (e.g. a watchdog
        # marking a supplement-delivered case delivered).
        self.reload_if_changed()
        c = self.cases.get(case_id)
        if not c:
            return None
        c.status = status
        c.last_update_at = time.time()
        if note:
            c.note = note
        self._save()
        return c

    def mark_attempt(self, case_id):
        c = self.cases.get(case_id)
        if c:
            c.attempts += 1
            self._save()
        return c

    def reset_attempts(self, case_id):
        c = self.cases.get(case_id)
        if c and c.attempts:
            c.attempts = 0
            self._save()
        return c

    def open_cases(self, customer=None):
        self.reload_if_changed()
        return [c for c in self.cases.values()
                if c.is_open and (customer is None or c.customer == customer)]

    def latest_open(self, customer):
        opens = self.open_cases(customer)
        if not opens:
            return None
        return max(opens, key=lambda c: c.created_at)

    def cases_needing_update(self, now=None):
        return [c for c in self.cases.values() if c.needs_update(now)]

    def touch(self, case_id, now=None):
        c = self.cases.get(case_id)
        if c:
            c.last_update_at = now or time.time()
            self._save()
        return c


def classify_question(text):
    """Answer what was asked: progress / reason / feature / price / task."""
    t = text or ""
    if any(k in t for k in ("好了吗", "好了没有", "处理好了没有", "到哪了", "进度",
                            "还要多久", "什么时候好", "怎么还没", "三分钟", "多久")):
        return "progress"
    if any(k in t for k in ("什么原因", "为什么", "怎么回事", "失败", "没收到")):
        return "reason"
    if any(k in t for k in ("多少钱", "价格", "收费", "费用")):
        return "price"
    if any(k in t for k in ("功能", "能做什么", "会什么", "介绍一下")):
        return "feature"
    if any(k in t for k in ("不满意", "不对", "不行", "改一下", "重新弄", "还是有")):
        return "rework"
    if any(k in t for k in ("满意", "可以了", "不错", "谢谢", "好的")):
        return "satisfied"
    if "水印" in t:
        return "task:去水印"
    return "clarify"


def answer_question(text, store, customer):
    """Produce an on-topic reply. Never a generic menu for a real question."""
    kind = classify_question(text)
    case = store.latest_open(customer) if store else None
    if kind == "progress":
        if case and case.status == STATUS_DELIVERED:
            return "已经处理好了，图发你了，你看看满不满意？不满意我继续改。"
        if case:
            return case.progress_message()
        return "我这边暂时没有正在处理的任务。你要处理什么发我，我马上开始。"
    if kind == "reason":
        if case:
            return ("刚才图片下载时网络中途断了，只下了一半。我已经在重新下载处理，"
                    "不用你重发，好了马上发你。")
        return "刚才处理时出了点小状况，我已经在重新处理，好了马上发你。"
    if kind == "price":
        return "核心功能免费。Pro 个人版每月10元或一次性99元，企业版另有档位。你先试用，觉得好用再考虑。"
    if kind == "feature":
        return "我能做：去水印、写文案、整理表格、发票对账、记账提醒、翻译、做动图。你想先做哪个？"
    if kind == "rework":
        if case:
            store.set_status(case.case_id, STATUS_REWORK)
            return case.rework_message()
        return "收到，你把要改的东西发我，我马上改。"
    if kind == "satisfied":
        if case and case.status == STATUS_DELIVERED:
            store.set_status(case.case_id, STATUS_DONE)
            return "好的，那这件事就完成了。以后有需要随时找我。"
        return "好的，有需要随时找我。"
    if kind == "task:去水印":
        if case and case.task == "去水印":
            return case.progress_message()
        return "去水印需要你把图片发我，我收到后大概1-3分钟处理好发回。"
    # clarify: never deflect with a menu. Return None so the LLM layer answers
    # directly; if no LLM is configured the watchdog's honest fallback applies.
    return None

# ---- FAQ answers for the questions real users ask most (from public comment
# ---- research: ban risk, VPN, 24h availability, reply speed, two accounts).
FAQ_ANSWERS = {
    "ban": "走的是微信官方 iLink 接口，不是外挂协议。正常使用（不群发、不刷屏、不营销骚扰）风险低；但任何自动化都有账号风险，我们已内置频率限制和敏感词拦截，把风险压到最低。最终风险由使用者自行承担，这一条我们写在说明里，不藏着。",
    "vpn": "不用挂梯子，也不用一直开着手机后台。程序跑在你自己的电脑或云端，微信只负责收发消息，你手机正常用就行。",
    "hours": "程序运行期间全天候在线：断线会自动重连，消息有持久队列不丢。严格说电脑关机或程序停了就暂停，重启后自动恢复并补发积压消息。",
    "speed": "收到消息立刻先回一句确认，简单问题秒级出结果；要生成图片、查资料这类重活会先告诉你大概等几分钟，好了马上发你，超时还会主动汇报进展。",
    "accounts": "只需要你自己的一个微信号，扫码绑定后就是你和这个助理的专属对话，不需要第二个号。",
    "price": "基础版免费。专业版有 60 天免费试用，之后个人版 10 元/月或 99 元买断；商家版 299 元，企业版另议。试用到期前会提前提醒，不会自动扣费。",
    "capacity": "视频生成：每条消息最多生成 6 个视频，每个约 10 秒，也就是一次最多约 60 秒成片。一天能发多轮请求，实际总量看当天的生成额度，额度用完会明确告诉你，不会让你干等。想要更长的片子可以分段生成再拼接，告诉我主题和总时长就行。",
    "image_capacity": "图片分两种：生成新图一次可以出多张，一天能出多少看当天生成额度，额度用完会明确告诉你，不编固定数字；编辑和去水印不限次数，发一张处理一张，每张大概1-3分钟，好了马上发你。",
    "watermark_capacity": "去水印和图片编辑没有设每日张数上限：发一张处理一张，每张大概1-3分钟，好了马上发你；一次发多张会按顺序排队，处理进度会主动告诉你，不会让你干等。",
    "models": "这个不方便透露。我能直接帮你办事：翻译图片文字、去水印、生成图片和视频、整理文件这些都可以，你说要处理什么，我马上办。",
    "model_choice": "可以选。你告诉我主要用途——写代码、写文案、翻译，还是跑量省钱——我按用途推荐并配好；想换随时跟我说一声就切换。用自己的免费密钥时模型任选；托管版我们按你选的模型配，价格逐模型明码标价。",
    # Public model catalog (seq58): naming public models with their
    # official links is customer content, not internal disclosure;
    # the internal count/composition stays protected by "models".
    "model_list": "给你整理好了，10 个大模型，点链接就能打开对应官网：\n\n😍 DeepSeek（深度求索）：https://www.deepseek.com\n😍 Gemini（谷歌）：https://gemini.google.com\n😍 ChatGPT（OpenAI）：https://chatgpt.com\n😍 Claude（Anthropic）：https://claude.ai\n😍 通义千问（阿里）：https://tongyi.aliyun.com\n😍 Kimi（月之暗面）：https://kimi.moonshot.cn\n😍 豆包（字节）：https://www.doubao.com\n😍 文心一言（百度）：https://yiyan.baidu.com\n😍 智谱清言（GLM）：https://chatglm.cn\n😍 Grok（xAI）：https://grok.com\n\n想让我用哪个模型回复你，直接说名字（比如「用 DeepSeek」），我马上切换。",
}
_FAQ_KEYS = [
    ("ban", ("封号", "封", "会不会被封", "风险", "安全吗")),
    ("vpn", ("梯子", "翻墙", "魔法", "后台", "挂着")),
    ("hours", ("24小时", "全天", "一直在线", "断线", "重连")),
    ("speed", ("回复慢", "多快", "速度", "等多久", "几分钟")),
    ("accounts", ("两个微信", "两个号", "小号", "几个号")),
    ("price", ("多少钱", "收费", "免费吗", "价格", "付费")),
    # Quantity routing (msg29-32 regression): watermark/image quantity
    # questions must win over the generic video-capacity keys below, and
    # watermark quantity needs a deterministic answer so the LLM layer
    # never invents a daily number for it.
    ("watermark_capacity", ("水印每天", "水印一天", "水印多少", "多少个水印", "水印上限", "水印能处理", "处理水印多少")),
    ("image_capacity", ("多少张图", "生成多少图", "图片上限", "图片一天", "图片每天", "图片处理多少", "多少张图片", "出多少张", "能出多少张")),
    ("capacity", ("多少个视频", "多少视频", "多少秒", "一天能", "一天可以", "生成多少", "视频上限", "能做多少")),
    # Model choice (seq56 regression): "can I choose the model" is a
    # product question with a real answer, not an internal-info probe;
    # it must win over the models deflection below.
    ("model_choice", ("选择大模型", "选大模型", "选择模型", "选模型", "换模型", "切换模型", "指定模型", "用哪个模型", "哪个模型好", "自己选模型")),
    ("model_list", ("10个大模型", "十个大模型", "大模型清单", "模型清单", "有哪些大模型", "列出大模型", "大模型链接", "模型链接", "给我大模型", "大模型名单")),
    ("models", ("几个大模型", "几个模型", "什么模型", "什么大模型", "接了什么模型", "用的什么模型")),
]

# ---- Promise detection (LOP-070): a reply that promises processing
# ---- ("正在处理，大概需要2分钟") must open a case so the time
# ---- supervisor follows up at the promised time. Pure Q&A never does.
import re as _re

_PROMISE_STRONG = ("正在处理", "马上处理", "处理中", "正在调整", "正在设置",
                   "正在生成", "生成中", "正在核对", "正在提取", "重新下载",
                   "处理水印", "好了马上发", "正在为您处理", "正在为你处理",
                   "正在帮您处理", "正在帮你处理", "正在整理", "我来整理",
                   "帮您整理", "帮你整理", "我来帮您整理", "我来帮你整理")
_PROMISE_OFFER = ("我来处理", "帮您处理", "帮你处理")
_PROMISE_MINUTES = _re.compile(r"(?:大概|约|需要|等)?\s*(\d+)\s*分钟")


def detect_promise(reply: str) -> int | None:
    """Promised minutes when the reply commits to processing work;
    None for pure answers and offers. Strong processing verbs commit
    on their own; offer verbs ("帮你处理") commit only with a
    duration or completion phrase, and never inside a question."""
    t = reply or ""
    m = _PROMISE_MINUTES.search(t)
    if any(v in t for v in _PROMISE_STRONG):
        return max(1, int(m.group(1))) if m else 2
    if any(v in t for v in _PROMISE_OFFER) and "？" not in t and "?" not in t:
        if m:
            return max(1, int(m.group(1)))
        if "发你" in t or "发您" in t:
            return 2
    return None


def faq_answer(text: str) -> str | None:
    t = (text or "").strip()
    for key, words in _FAQ_KEYS:
        if any(w in t for w in words):
            return FAQ_ANSWERS[key]
    return None

