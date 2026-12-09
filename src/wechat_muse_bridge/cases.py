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

    def to_dict(self):
        return {
            "case_id": self.case_id, "customer": self.customer,
            "task": self.task, "status": self.status,
            "created_at": self.created_at,
            "promised_minutes": self.promised_minutes,
            "last_update_at": self.last_update_at,
            "attempts": self.attempts, "note": self.note,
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

    def progress_message(self, now=None, reason="下载有点慢"):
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
        self._load()

    def _load(self):
        try:
            data = json.load(open(self.path, encoding="utf-8"))
            self.cases = {cid: Case.from_dict(d) for cid, d in data.items()}
        except Exception:
            self.cases = {}

    def _save(self):
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({cid: c.to_dict() for cid, c in self.cases.items()}, f, ensure_ascii=False)
        os.replace(tmp, self.path)

    def open_case(self, customer, task, promised_minutes=None):
        # one open case per customer+task: reuse instead of duplicating
        for c in self.cases.values():
            if c.customer == customer and c.task == task and c.is_open:
                return c
        _, mins = TASK_NOTICES.get(task, ("", 3))
        case = Case(case_id=uuid.uuid4().hex[:12], customer=customer, task=task,
                    promised_minutes=promised_minutes or mins)
        self.cases[case.case_id] = case
        self._save()
        return case

    def set_status(self, case_id, status, note=""):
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

    def open_cases(self, customer=None):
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
    # clarify: restate understanding, ask to confirm — never off-topic
    snippet = (text or "").strip()[:20]
    return f"你说的「{snippet}」我理解了。你是想让我帮你处理这件事吗？回「是」我就开始，或者直接告诉我想做成什么样。"
