"""Personal data vault (enterprise): contacts/SMS import, account balance
board from user-exported bill files, audit log, export & delete.

Privacy red lines: data enters only through files the user exports and
imports themselves (CSV / vCard / exported text). No third-party scraping,
no bank passwords, no automatic login harvesting. Everything is stored
locally (optionally passphrase-encrypted), auditable, exportable, and
deletable in one command.
"""

from __future__ import annotations

import csv
import io
import json
import re
import time
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from pathlib import Path

from .privacy import EncryptedStore, PrivacyMode


class VaultError(Exception):
    pass


# ------------------------------------------------------------------ imports

def parse_contacts_csv(text: str) -> list[dict]:
    rows = list(csv.DictReader(io.StringIO(text)))
    out = []
    for r in rows:
        name = (r.get("name") or r.get("姓名") or r.get("Name") or "").strip()
        phone = (r.get("phone") or r.get("电话") or r.get("手机") or
                 r.get("Phone") or "").strip()
        if name or phone:
            out.append({"name": name, "phone": phone,
                        "note": (r.get("note") or r.get("备注") or "").strip()})
    return out


def parse_vcard(text: str) -> list[dict]:
    out = []
    current: dict = {}
    for line in text.splitlines():
        line = line.strip()
        if line == "BEGIN:VCARD":
            current = {}
        elif line == "END:VCARD":
            if current:
                out.append({"name": current.get("name", ""),
                            "phone": current.get("phone", ""), "note": ""})
        elif line.startswith("FN:"):
            current["name"] = line[3:].strip()
        elif line.startswith("TEL"):
            current["phone"] = line.split(":", 1)[-1].strip()
    return out


_SMS_LINE = re.compile(
    r"^(?P<when>\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(?::\d{2})?)\s+"
    r"(?P<who>\S+)\s+(?P<text>.+)$")


def parse_sms_export(text: str) -> list[dict]:
    out = []
    for line in text.splitlines():
        m = _SMS_LINE.match(line.strip())
        if m:
            out.append({"when": m.group("when"), "who": m.group("who"),
                        "text": m.group("text")})
    return out


# -------------------------------------------------------------------- bills

_BILL_FIELDS = {
    "date": ("日期", "交易时间", "date", "time"),
    "amount": ("金额", "交易金额", "amount", "money"),
    "direction": ("收/支", "收支", "direction", "type"),
    "counterparty": ("交易对方", "对方", "counterparty", "merchant"),
    "note": ("备注", "商品", "note", "description"),
    "balance": ("余额", "balance"),
}


def _dec(s: str) -> Decimal | None:
    s = (s or "").replace(",", "").replace("¥", "").replace("￥", "").strip()
    try:
        return Decimal(s)
    except InvalidOperation:
        return None


def parse_bill_csv(text: str, account: str = "default") -> list[dict]:
    """Parse bank/Alipay/WeChat-style bill exports (header aliases)."""
    rows = list(csv.reader(io.StringIO(text)))
    if not rows:
        return []
    header = [h.strip() for h in rows[0]]
    colmap: dict[str, int] = {}
    for field_name, aliases in _BILL_FIELDS.items():
        for i, h in enumerate(header):
            if h in aliases or any(a == h for a in aliases):
                colmap[field_name] = i
                break
    out = []
    for row in rows[1:]:
        if not any(c.strip() for c in row):
            continue
        rec = {"account": account}
        for field_name, i in colmap.items():
            rec[field_name] = row[i].strip() if i < len(row) else ""
        amount = _dec(rec.get("amount", ""))
        if amount is None:
            continue
        direction = rec.get("direction", "")
        if "支" in direction or "out" in direction.lower():
            amount = -abs(amount)
        elif "收" in direction or "in" in direction.lower():
            amount = abs(amount)
        rec["amount_value"] = str(amount)
        out.append(rec)
    return out


def balance_board(bills: list[dict], privacy: PrivacyMode | None = None) -> str:
    """Balance overview + income/expense summary (amounts masked by default)."""
    per_account: dict[str, dict] = defaultdict(
        lambda: {"income": Decimal("0"), "expense": Decimal("0"), "count": 0,
                 "last_balance": ""})
    for b in bills:
        acc = per_account[b.get("account", "default")]
        amount = _dec(b.get("amount_value", "0")) or Decimal("0")
        if amount >= 0:
            acc["income"] += amount
        else:
            acc["expense"] += -amount
        acc["count"] += 1
        if b.get("balance"):
            acc["last_balance"] = b["balance"]
    lines = ["【账户余额看板】"]
    total_net = Decimal("0")
    for name, acc in sorted(per_account.items()):
        net = acc["income"] - acc["expense"]
        total_net += net
        bal = acc["last_balance"] or "未提供"
        lines.append(
            f"- {name}: 收入 ¥{acc['income']}，支出 ¥{acc['expense']}，"
            f"净 ¥{net}（{acc['count']} 笔），最新余额 ¥{bal}")
    lines.append(f"合计净流入：¥{total_net}")
    text = "\n".join(lines)
    return privacy.render(text) if privacy else text


# -------------------------------------------------------------------- vault

class DataVault:
    """Encrypted local vault with audit trail, export and one-shot delete."""

    def __init__(self, data_dir: str | Path, passphrase: str, clock=time.time):
        self.dir = Path(data_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.store = EncryptedStore(self.dir, passphrase, name="data-vault")
        self.audit_path = self.dir / "vault-audit.jsonl"
        self._clock = clock
        try:
            self.data = self.store.load()
        except Exception:
            self.data = {}
        self.data.setdefault("contacts", [])
        self.data.setdefault("sms", [])
        self.data.setdefault("bills", [])

    def _audit(self, action: str, detail: str = "") -> None:
        entry = {"ts": self._clock(), "action": action, "detail": detail}
        with open(self.audit_path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def _save(self) -> None:
        self.store.save(self.data)

    def import_contacts_csv(self, text: str) -> int:
        items = parse_contacts_csv(text)
        self.data["contacts"].extend(items)
        self._save()
        self._audit("import_contacts_csv", f"{len(items)} contacts")
        return len(items)

    def import_vcard(self, text: str) -> int:
        items = parse_vcard(text)
        self.data["contacts"].extend(items)
        self._save()
        self._audit("import_vcard", f"{len(items)} contacts")
        return len(items)

    def import_sms(self, text: str) -> int:
        items = parse_sms_export(text)
        self.data["sms"].extend(items)
        self._save()
        self._audit("import_sms", f"{len(items)} messages")
        return len(items)

    def import_bill(self, text: str, account: str) -> int:
        items = parse_bill_csv(text, account=account)
        self.data["bills"].extend(items)
        self._save()
        self._audit("import_bill", f"{account}: {len(items)} rows")
        return len(items)

    def add_balance_manual(self, account: str, balance: float) -> None:
        self.data["bills"].append({
            "account": account, "date": "", "amount": "0",
            "amount_value": "0", "balance": str(balance),
            "counterparty": "手动录入", "note": "manual balance"})
        self._save()
        self._audit("manual_balance", account)

    def board(self, privacy: PrivacyMode | None = None) -> str:
        self._audit("view_board")
        return balance_board(self.data["bills"], privacy)

    def summary(self) -> dict:
        return {"contacts": len(self.data["contacts"]),
                "sms": len(self.data["sms"]),
                "bills": len(self.data["bills"])}

    def export_json(self) -> str:
        self._audit("export")
        return json.dumps(self.data, ensure_ascii=False, indent=2)

    def delete_all(self) -> None:
        self.data = {"contacts": [], "sms": [], "bills": []}
        self.store.wipe()
        self._audit("delete_all")

    def audit_trail(self) -> list[dict]:
        if not self.audit_path.exists():
            return []
        out = []
        for line in self.audit_path.read_text(encoding="utf-8").splitlines():
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        return out
