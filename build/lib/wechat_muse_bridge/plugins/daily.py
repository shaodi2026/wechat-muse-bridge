"""Daily assistant toolbox: accounting, memos/reminders, translation,
calculator, exchange rates, weather briefing, birthdays, daily briefing,
phone-call cards, voice interfaces.

External data (rates, weather) comes from configurable providers; offline
or unconfigured states return an explicit hint instead of stale guesses.
Phone cards are tel: links — WeChat does not expose automatic voice/video
dialing to bots, and this module never claims otherwise.
"""

from __future__ import annotations

import ast
import json
import operator
import re
import time
from datetime import datetime, timedelta
from pathlib import Path

from ..provider import NO_PROVIDER_MSG, Provider, ProviderError


class Ledger:
    def __init__(self, data_dir: str | Path, clock=time.time):
        self.dir = Path(data_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.path = self.dir / "ledger.json"
        self._clock = clock
        self.entries: list[dict] = []
        if self.path.exists():
            try:
                self.entries = json.loads(self.path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                self.entries = []

    def _save(self) -> None:
        self.path.write_text(json.dumps(self.entries, ensure_ascii=False), encoding="utf-8")

    def add(self, amount: float, note: str = "", kind: str = "expense") -> dict:
        entry = {"amount": float(amount), "note": note, "kind": kind,
                 "ts": self._clock()}
        self.entries.append(entry)
        self._save()
        return entry

    def month_summary(self, year: int, month: int) -> dict:
        income = expense = 0.0
        count = 0
        for e in self.entries:
            dt = datetime.fromtimestamp(e["ts"])
            if dt.year == year and dt.month == month:
                count += 1
                if e["kind"] == "income":
                    income += e["amount"]
                else:
                    expense += e["amount"]
        return {"year": year, "month": month, "income": round(income, 2),
                "expense": round(expense, 2), "net": round(income - expense, 2),
                "count": count}

    def recent(self, n: int = 10) -> list[dict]:
        return self.entries[-n:]


class MemoStore:
    def __init__(self, data_dir: str | Path, clock=time.time):
        self.dir = Path(data_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.path = self.dir / "memos.json"
        self._clock = clock
        self.memos: list[dict] = []
        if self.path.exists():
            try:
                self.memos = json.loads(self.path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                self.memos = []

    def _save(self) -> None:
        self.path.write_text(json.dumps(self.memos, ensure_ascii=False), encoding="utf-8")

    def add(self, text: str, remind_at: float | None = None) -> dict:
        memo = {"text": text, "created_at": self._clock(),
                "remind_at": remind_at, "done": False, "reminded": False}
        self.memos.append(memo)
        self._save()
        return memo

    def due(self) -> list[dict]:
        now = self._clock()
        out = []
        for m in self.memos:
            if (not m["done"] and not m["reminded"] and m["remind_at"]
                    and m["remind_at"] <= now):
                m["reminded"] = True
                out.append(m)
        if out:
            self._save()
        return out

    def pending(self) -> list[dict]:
        return [m for m in self.memos if not m["done"]]

    def complete(self, index: int) -> bool:
        pending = self.pending()
        if not (0 <= index < len(pending)):
            return False
        pending[index]["done"] = True
        self._save()
        return True


def parse_remind_time(text: str, now: float | None = None) -> float | None:
    base = datetime.fromtimestamp(now or time.time())
    m = re.search(r"(\d+)\s*分钟后", text)
    if m:
        return (base + timedelta(minutes=int(m.group(1)))).timestamp()
    m = re.search(r"(\d+)\s*小时后", text)
    if m:
        return (base + timedelta(hours=int(m.group(1)))).timestamp()
    m = re.search(r"(\d{4})-(\d{1,2})-(\d{1,2})(?:\s+(\d{1,2}):(\d{2}))?", text)
    if m:
        dt = datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)),
                      int(m.group(4) or 9), int(m.group(5) or 0))
        return dt.timestamp()
    m = re.search(r"(明天|后天|今天)?\s*(\d{1,2})[:：](\d{2})", text)
    if m:
        day_offset = {"明天": 1, "后天": 2}.get(m.group(1) or "", 0)
        dt = (base + timedelta(days=day_offset)).replace(
            hour=int(m.group(2)), minute=int(m.group(3)), second=0, microsecond=0)
        if day_offset == 0 and dt.timestamp() <= base.timestamp():
            dt += timedelta(days=1)
        return dt.timestamp()
    return None


_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
        ast.Div: operator.truediv, ast.Mod: operator.mod, ast.Pow: operator.pow,
        ast.USub: operator.neg, ast.UAdd: operator.pos}


def calculate(expr: str) -> float:
    expr = expr.replace("×", "*").replace("÷", "/").replace("，", "").replace(",", "")
    tree = ast.parse(expr, mode="eval")

    def ev(node):
        if isinstance(node, ast.Expression):
            return ev(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return float(node.value)
        if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
            if isinstance(node.op, ast.Pow) and abs(ev(node.right)) > 1000:
                raise ValueError("exponent too large")
            return _OPS[type(node.op)](ev(node.left), ev(node.right))
        if isinstance(node, ast.UnaryOp) and type(node.op) in _OPS:
            return _OPS[type(node.op)](ev(node.operand))
        raise ValueError(f"unsupported expression: {expr}")

    return ev(tree)


class RateProvider:
    SAMPLE_RATES = {"USD": 7.20, "EUR": 7.80, "JPY": 0.048, "GBP": 9.10,
                    "HKD": 0.92, "CNY": 1.0}

    def __init__(self, rates: dict | None = None, live: bool = False):
        self.rates = rates or dict(self.SAMPLE_RATES)
        self.live = live

    def convert(self, amount: float, src: str, dst: str) -> str:
        src, dst = src.upper(), dst.upper()
        if src not in self.rates or dst not in self.rates:
            return f"暂不支持 {src}/{dst} 汇率（可配置数据源后重试）"
        result = amount * self.rates[src] / self.rates[dst]
        tag = "实时汇率" if self.live else "示例汇率（未接实时数据源）"
        return f"{amount:g} {src} ≈ {result:.2f} {dst}（{tag}）"


class WeatherProvider:
    def __init__(self, fetcher=None):
        self._fetcher = fetcher

    def briefing(self, city: str = "") -> str:
        if self._fetcher is None:
            return "天气数据源未配置：设置天气接口后可生成简报（离线不猜测天气）。"
        try:
            data = self._fetcher(city)
        except Exception as e:
            return f"天气获取失败：{e}"
        return (f"{city or '本地'}：{data.get('condition', '')}，"
                f"{data.get('temp_low', '?')}~{data.get('temp_high', '?')}℃，"
                f"{data.get('advice', '')}")


class BirthdayStore:
    def __init__(self, data_dir: str | Path):
        self.dir = Path(data_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.path = self.dir / "birthdays.json"
        self.items: list[dict] = []
        if self.path.exists():
            try:
                self.items = json.loads(self.path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                self.items = []

    def _save(self) -> None:
        self.path.write_text(json.dumps(self.items, ensure_ascii=False), encoding="utf-8")

    def add(self, name: str, month: int, day: int, kind: str = "生日") -> dict:
        item = {"name": name, "month": int(month), "day": int(day), "kind": kind}
        self.items.append(item)
        self._save()
        return item

    def upcoming(self, days: int = 7, now: float | None = None) -> list[dict]:
        base = datetime.fromtimestamp(now or time.time()).date()
        out = []
        for item in self.items:
            try:
                target = base.replace(month=item["month"], day=item["day"])
            except ValueError:
                continue
            if target < base:
                target = target.replace(year=base.year + 1)
            delta = (target - base).days
            if delta <= days:
                out.append({**item, "in_days": delta, "date": str(target)})
        return sorted(out, key=lambda x: x["in_days"])


def daily_briefing(memos: MemoStore, birthdays: BirthdayStore,
                   weather: WeatherProvider | None = None,
                   ledger: Ledger | None = None, now: float | None = None) -> str:
    ts = now or time.time()
    dt = datetime.fromtimestamp(ts)
    lines = [f"【每日简报】{dt.strftime('%Y-%m-%d')}"]
    pending = memos.pending()
    if pending:
        lines.append("待办：")
        lines += [f"- {m['text']}" for m in pending[:10]]
    else:
        lines.append("待办：无")
    ups = birthdays.upcoming(days=7, now=ts)
    if ups:
        lines.append("近期生日/纪念日：")
        lines += [f"- {u['name']} {u['kind']}（{u['date']}，还有{u['in_days']}天）" for u in ups]
    if weather:
        lines.append(weather.briefing())
    if ledger:
        s = ledger.month_summary(dt.year, dt.month)
        lines.append(f"本月记账：支出 ¥{s['expense']}，收入 ¥{s['income']}，净 ¥{s['net']}")
    return "\n".join(lines)


def phone_card(name: str, number: str) -> str:
    digits = re.sub(r"[^\d+]", "", number)
    if not digits:
        return "号码无效：请提供手机号，例如「电话 张三 13900000000」"
    return (f"📞 呼叫 {name}：{number}\n"
            f"点按拨打：tel:{digits}\n"
            "说明：微信未向机器人开放自动语音/视频拨打，此卡片为点按拨号与提醒用途。")


def call_reminder(name: str, number: str, at_text: str) -> str:
    ts = parse_remind_time(at_text)
    when = datetime.fromtimestamp(ts).strftime("%m-%d %H:%M") if ts else at_text
    return f"已设置呼叫提醒：{when} 提醒你给 {name}（{number}）打电话。"


_DICT = {"你好": "hello", "谢谢": "thank you", "明天": "tomorrow",
         "开会": "meeting", "hello": "你好", "thanks": "谢谢",
         "thank you": "谢谢", "meeting": "会议", "tomorrow": "明天"}


def translate(text: str, provider: Provider | None = None) -> str:
    text = text.strip()
    if provider is not None and provider.available():
        try:
            return provider.chat(f"把下面文字翻译成另一种语言（中译英/英译中），只输出译文：{text}")
        except ProviderError:
            pass
    lowered = text.lower()
    if lowered in _DICT:
        return _DICT[lowered]
    if text in _DICT:
        return _DICT[text]
    return f"离线词典无此条目。{NO_PROVIDER_MSG}"


def speech_to_text(audio: bytes, provider: Provider | None = None) -> str:
    if provider is not None and hasattr(provider, "transcribe"):
        return provider.transcribe(audio)
    return f"语音转文字需要语音模型。{NO_PROVIDER_MSG}"


def text_to_speech(text: str, provider: Provider | None = None) -> bytes | str:
    if provider is not None and hasattr(provider, "synthesize"):
        return provider.synthesize(text)
    return f"文字转语音需要语音模型。{NO_PROVIDER_MSG}"
