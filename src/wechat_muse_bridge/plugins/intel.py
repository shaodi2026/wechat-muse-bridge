"""Money-intelligence service (enterprise): channel screening briefings and
keyword subscription matching over public demand sources.

Ground rules (same as our screening line): only actionable items, paid
gates stated plainly, no income promises. Data sources are public channels
and user-supplied subscription feeds — never private data.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Opportunity:
    platform: str
    title: str
    threshold: str          # entry barrier, plainly stated
    expectation: str        # realistic expectation, no promises
    risk: str
    first_step: str
    paid_gate: bool = False
    industry: str = ""
    keywords: tuple[str, ...] = ()


def screening_briefing(opportunities: list[Opportunity], industry: str = "",
                       limit: int = 5) -> str:
    """Render a screening report. Paid gates are flagged, never hidden."""
    items = opportunities
    if industry:
        items = [o for o in items if industry in o.industry or not o.industry]
    items = items[:limit]
    if not items:
        return "本期筛选暂无可行动项（宁可少报，不凑数）。"
    lines = ["【赚钱渠道筛选简报】（只报可行动项，不承诺收益）"]
    for i, o in enumerate(items, 1):
        gate = "⚠ 有付费门槛" if o.paid_gate else "免费起步"
        lines.append(f"{i}. {o.platform} · {o.title}（{gate}）")
        lines.append(f"   门槛：{o.threshold}")
        lines.append(f"   预期：{o.expectation}")
        lines.append(f"   风险：{o.risk}")
        lines.append(f"   第一步：{o.first_step}")
    return "\n".join(lines)


# Built-in starter catalogue (publicly known channels, conservative wording).
STARTER_CATALOGUE = [
    Opportunity("Fiverr", "数据清洗/自动化服务", "免费注册，首单前需绑收款",
                "新号冷启动慢，靠作品集与响应速度", "钓鱼询盘多，需甄别",
                "上架 1 个数据清洗 Gig 并备好演示文件", industry="数据服务",
                keywords=("数据清洗", "excel", "自动化")),
    Opportunity("GitHub", "开源工具引流接单", "免费，需要持续产出",
                "星标不等于收入，转化周期长", "同质化竞争",
                "发布 1 个带基准数字的零依赖工具", industry="开发",
                keywords=("开源", "工具", "github")),
    Opportunity("CSDN", "付费资源与专栏", "资源需 500 粉，专栏需 5000 粉+20 万阅读",
                "头部作者收入可观，长尾靠积累", "涨粉周期长",
                "先发 5 篇实测教程积累粉丝", industry="内容",
                keywords=("教程", "专栏", "写作")),
    Opportunity("Getly/Gumroad", "数字产品上架", "免费上架，平台抽成",
                "无流量则无销量，需站外引流", "审核与定位风险",
                "把现有工具打包成 1 个数字产品上架", industry="数字产品",
                keywords=("数字产品", "模板", "提示词")),
    Opportunity("PeoplePerHour", "海外接单", "会员 £11.95/月（付费门槛）",
                "有首单证据再付费更稳妥", "零收入阶段付费回本不确定",
                "先完善资料与作品集，暂不付费", paid_gate=True,
                industry="接单", keywords=("海外接单", "freelance")),
]


@dataclass
class Subscription:
    keyword: str
    industry: str = ""
    created_at: float = field(default_factory=time.time)


class SubscriptionEngine:
    """Keyword subscriptions matched against public demand items."""

    def __init__(self, data_dir: str | Path):
        self.dir = Path(data_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.path = self.dir / "subscriptions.json"
        self.subs: list[Subscription] = []
        self._notified: set[str] = set()
        if self.path.exists():
            try:
                d = json.loads(self.path.read_text(encoding="utf-8"))
                self.subs = [Subscription(**s) for s in d.get("subs", [])]
                self._notified = set(d.get("notified", []))
            except (json.JSONDecodeError, OSError, TypeError):
                pass

    def _save(self) -> None:
        self.path.write_text(json.dumps({
            "subs": [s.__dict__ for s in self.subs],
            "notified": sorted(self._notified)}, ensure_ascii=False),
            encoding="utf-8")

    def subscribe(self, keyword: str, industry: str = "") -> Subscription:
        sub = Subscription(keyword=keyword.strip(), industry=industry)
        self.subs.append(sub)
        self._save()
        return sub

    def unsubscribe(self, keyword: str) -> bool:
        before = len(self.subs)
        self.subs = [s for s in self.subs if s.keyword != keyword]
        if len(self.subs) != before:
            self._save()
            return True
        return False

    @staticmethod
    def _matches(sub: Subscription, item: dict) -> bool:
        haystack = " ".join(str(item.get(k, "")) for k in
                            ("title", "text", "industry", "platform")).lower()
        kw = sub.keyword.lower()
        if kw not in haystack:
            return False
        if sub.industry and sub.industry not in haystack:
            return False
        return True

    def match(self, items: list[dict]) -> list[dict]:
        """Return newly matched items (deduped across calls)."""
        out = []
        for item in items:
            item_id = str(item.get("id") or item.get("title", ""))
            if item_id in self._notified:
                continue
            for sub in self.subs:
                if self._matches(sub, item):
                    out.append({**item, "matched_keyword": sub.keyword})
                    self._notified.add(item_id)
                    break
        if out:
            self._save()
        return out

    def alert_text(self, matched: list[dict]) -> str:
        if not matched:
            return ""
        lines = ["【商机提醒】有新的公开需求匹配你的订阅："]
        for m in matched:
            lines.append(f"- [{m.get('matched_keyword', '')}] {m.get('title', '')}"
                         f"（{m.get('platform', '公开渠道')}）")
        lines.append("提示：先核实需求真实性与付款方式，再决定是否跟进。")
        return "\n".join(lines)


def match_catalogue(subs: list[Subscription],
                    catalogue: list[Opportunity] | None = None) -> list[Opportunity]:
    items = catalogue or STARTER_CATALOGUE
    out = []
    for o in items:
        haystack = (o.platform + o.title + o.industry + " ".join(o.keywords)).lower()
        if any(s.keyword.lower() in haystack for s in subs):
            out.append(o)
    return out
