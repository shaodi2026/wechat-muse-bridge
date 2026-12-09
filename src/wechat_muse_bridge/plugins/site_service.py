"""Website & promotion service desk (enterprise).

Software side: work-order intake (industry / goal / budget tier), status
tracking, site-data briefing templates, ad-creative routing via provider,
weekly progress reports. Actual site building, SEO and ad placement are
delivered by the service line; the enterprise tier includes one site build
plus first-month promotion assistance (beyond that, quoted separately).
"""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from ..provider import NO_PROVIDER_MSG, Provider, ProviderError

STATES = ("new", "scoping", "quoted", "in_progress", "delivered", "closed")
_TRANSITIONS = {
    "new": {"scoping", "closed"},
    "scoping": {"quoted", "closed"},
    "quoted": {"in_progress", "closed"},
    "in_progress": {"delivered", "closed"},
    "delivered": {"closed"},
    "closed": set(),
}
BUDGET_TIERS = ("included", "basic", "growth", "custom")


class WorkOrderError(Exception):
    pass


@dataclass
class WorkOrder:
    id: str
    kind: str                 # site | promotion
    industry: str
    goal: str
    budget_tier: str = "included"
    state: str = "new"
    created_at: float = field(default_factory=time.time)
    history: list[dict] = field(default_factory=list)

    def transition(self, target: str, note: str = "") -> None:
        if target not in _TRANSITIONS.get(self.state, set()):
            raise WorkOrderError(f"invalid transition {self.state} -> {target}")
        self.history.append({"from": self.state, "to": target,
                             "ts": time.time(), "note": note})
        self.state = target

    def summary(self) -> str:
        return (f"工单 {self.id}（{self.kind}）：{self.industry} · 目标「{self.goal}」· "
                f"预算档 {self.budget_tier} · 状态 {self.state}")


class WorkOrderDesk:
    def __init__(self, data_dir: str | Path):
        self.dir = Path(data_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.path = self.dir / "workorders.json"
        self.orders: dict[str, WorkOrder] = {}
        if self.path.exists():
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                for oid, d in raw.items():
                    self.orders[oid] = WorkOrder(**d)
            except (json.JSONDecodeError, OSError, TypeError):
                pass

    def _save(self) -> None:
        self.path.write_text(json.dumps(
            {oid: o.__dict__ for oid, o in self.orders.items()},
            ensure_ascii=False), encoding="utf-8")

    def create(self, kind: str, industry: str, goal: str,
               budget_tier: str = "included") -> WorkOrder:
        if kind not in ("site", "promotion"):
            raise WorkOrderError(f"unknown kind: {kind}")
        if budget_tier not in BUDGET_TIERS:
            raise WorkOrderError(f"unknown budget tier: {budget_tier}")
        if not industry.strip() or not goal.strip():
            raise WorkOrderError("industry and goal are required")
        order = WorkOrder(id="WO-" + uuid.uuid4().hex[:8], kind=kind,
                          industry=industry.strip(), goal=goal.strip(),
                          budget_tier=budget_tier)
        self.orders[order.id] = order
        self._save()
        return order

    def advance(self, order_id: str, target: str, note: str = "") -> WorkOrder:
        order = self.orders.get(order_id)
        if order is None:
            raise WorkOrderError(f"no such order: {order_id}")
        order.transition(target, note)
        self._save()
        return order

    def get(self, order_id: str) -> WorkOrder | None:
        return self.orders.get(order_id)

    def open_orders(self) -> list[WorkOrder]:
        return [o for o in self.orders.values() if o.state != "closed"]

    def intake_reply(self, order: WorkOrder) -> str:
        return (f"已收到{('建站' if order.kind == 'site' else '推广')}需求。\n"
                f"{order.summary()}\n"
                "下一步：我们会先做需求梳理（scoping），再回方案摘要与排期；"
                "企业版含一次建站与首月推广协助，超出部分另行报价。")


def site_data_briefing(stats: dict) -> str:
    """Site data briefing from collected stats (indexation/traffic/leads)."""
    lines = ["【站点数据简报】"]
    lines.append(f"- 收录页数：{stats.get('indexed_pages', '待采集')}")
    lines.append(f"- 昨日访问：{stats.get('visits_yesterday', '待采集')}")
    lines.append(f"- 本周询盘：{stats.get('leads_week', '待采集')}")
    lines.append(f"- AI 引用命中（20 问周测）：{stats.get('ai_citations', '待测')}")
    if stats.get("note"):
        lines.append(f"- 备注：{stats['note']}")
    return "\n".join(lines)


def weekly_report(desk: WorkOrderDesk, stats: dict | None = None) -> str:
    lines = ["【推广进度周报】"]
    open_orders = desk.open_orders()
    if open_orders:
        lines.append("进行中的工单：")
        lines += [f"- {o.summary()}" for o in open_orders]
    else:
        lines.append("进行中的工单：无")
    if stats:
        lines.append(site_data_briefing(stats))
    return "\n".join(lines)


def ad_creative(provider: Provider | None, product: str, style: str = "warm") -> str:
    """Ad copy via provider; explicit degradation without one."""
    if provider is None or not provider.available():
        return NO_PROVIDER_MSG
    try:
        return provider.chat(
            f"为「{product}」写一条 60 字以内的广告短文案，语气{style}，不夸大承诺。")
    except ProviderError:
        return NO_PROVIDER_MSG
