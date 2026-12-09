"""Office automation (local, deterministic): CSV/XLSX cleaning, invoice
reconciliation, meeting action extraction, payroll estimation, data tidy.

All processing is local standard-library code. Payroll output is an
estimation aid, not tax filing.
"""

from __future__ import annotations

import csv
import io
import re
import zipfile
from collections import Counter, OrderedDict
from decimal import Decimal, InvalidOperation
from xml.etree import ElementTree as ET

# ---------------------------------------------------------------- CSV clean

def clean_csv(text: str) -> tuple[str, dict]:
    """Dedupe rows, trim whitespace, drop fully-empty rows/columns.

    Returns (cleaned_csv_text, report).
    """
    reader = csv.reader(io.StringIO(text))
    rows = [[c.strip() for c in row] for row in reader]
    if not rows:
        return "", {"rows_in": 0, "rows_out": 0, "duplicates_removed": 0,
                    "empty_rows_removed": 0, "empty_cols_removed": 0}
    header = rows[0]
    body = rows[1:]
    empty_rows = sum(1 for r in body if all(not c for c in r))
    body = [r for r in body if any(r)]
    seen: set[tuple] = set()
    deduped = []
    dups = 0
    for r in body:
        key = tuple(r)
        if key in seen:
            dups += 1
            continue
        seen.add(key)
        deduped.append(r)
    width = max(len(header), max((len(r) for r in deduped), default=0))
    header = header + [""] * (width - len(header))
    deduped = [r + [""] * (width - len(r)) for r in deduped]
    keep_cols = [i for i in range(width)
                 if header[i] or any(r[i] for r in deduped)]
    empty_cols = width - len(keep_cols)
    out_rows = [[header[i] for i in keep_cols]] + [[r[i] for i in keep_cols] for r in deduped]
    buf = io.StringIO()
    csv.writer(buf).writerows(out_rows)
    report = {"rows_in": len(rows) - 1, "rows_out": len(deduped),
              "duplicates_removed": dups, "empty_rows_removed": empty_rows,
              "empty_cols_removed": empty_cols, "columns": len(keep_cols)}
    return buf.getvalue(), report


def read_xlsx(data: bytes) -> list[list[str]]:
    """Read the first sheet of an .xlsx via zip + XML (stdlib only)."""
    ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        names = zf.namelist()
        shared: list[str] = []
        if "xl/sharedStrings.xml" in names:
            root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            for si in root.findall("m:si", ns):
                shared.append("".join(t.text or "" for t in si.iterfind(".//m:t", ns)))
        sheet_name = next((n for n in names if n.startswith("xl/worksheets/sheet")), "")
        if not sheet_name:
            return []
        root = ET.fromstring(zf.read(sheet_name))
        rows: list[list[str]] = []
        for row in root.iterfind(".//m:row", ns):
            cells: dict[int, str] = {}
            for c in row.findall("m:c", ns):
                ref = c.get("r", "")
                col = 0
                for ch in ref:
                    if ch.isalpha():
                        col = col * 26 + (ord(ch.upper()) - 64)
                    else:
                        break
                col -= 1
                v = c.find("m:v", ns)
                if c.get("t") == "s" and v is not None and v.text is not None:
                    cells[col] = shared[int(v.text)]
                elif c.get("t") == "inlineStr":
                    cells[col] = "".join(t.text or "" for t in c.iterfind(".//m:t", ns))
                elif v is not None:
                    cells[col] = v.text or ""
                else:
                    cells[col] = ""
            width = (max(cells) + 1) if cells else 0
            rows.append([cells.get(i, "") for i in range(width)])
        return rows


def rows_to_csv(rows: list[list[str]]) -> str:
    buf = io.StringIO()
    csv.writer(buf).writerows(rows)
    return buf.getvalue()


# ------------------------------------------------------------ invoice recon

_INVOICE_FIELDS = {
    "invoice_no": ("发票号码", "发票号", "invoice_no", "invoice number", "no."),
    "date": ("开票日期", "日期", "date"),
    "seller": ("销售方", "卖方", "seller", "vendor"),
    "buyer": ("购买方", "买方", "buyer"),
    "amount": ("金额", "合计", "total", "amount"),
    "tax": ("税额", "tax"),
}


def _to_decimal(s: str) -> Decimal | None:
    s = s.replace(",", "").replace("¥", "").replace("￥", "").strip()
    try:
        return Decimal(s)
    except InvalidOperation:
        return None


def reconcile_invoices(text: str) -> dict:
    """Parse CSV-ish invoice rows (Chinese/English headers), flag duplicates."""
    rows = list(csv.reader(io.StringIO(text)))
    if not rows:
        return {"count": 0, "duplicates": [], "total": "0", "rows": []}
    header = [h.strip().lower() for h in rows[0]]
    colmap: dict[str, int] = {}
    for field_name, aliases in _INVOICE_FIELDS.items():
        for i, h in enumerate(header):
            if any(a.lower() == h or a.lower() in h for a in aliases):
                colmap[field_name] = i
                break
    parsed = []
    seen: dict[str, int] = {}
    duplicates = []
    total = Decimal("0")
    for idx, row in enumerate(rows[1:], start=2):
        if not any(c.strip() for c in row):
            continue
        rec = {}
        for field_name, i in colmap.items():
            rec[field_name] = row[i].strip() if i < len(row) else ""
        rec["line"] = idx
        amount = _to_decimal(rec.get("amount", ""))
        rec["amount_value"] = str(amount) if amount is not None else ""
        if amount is not None:
            total += amount
        key = (rec.get("invoice_no", ""), rec.get("seller", ""))
        if key[0]:
            if key in seen:
                rec["duplicate_of_line"] = seen[key]
                duplicates.append(idx)
            else:
                seen[key] = idx
        parsed.append(rec)
    return {"count": len(parsed), "duplicates": duplicates,
            "total": str(total), "rows": parsed}


# ------------------------------------------------------------- meeting notes

_ACTION_PATTERNS = (
    re.compile(r"(?P<owner>[\u4e00-\u9fffA-Za-z]{2,10}?)\s*(?:负责|跟进|完成|提交|准备)\s*(?P<task>[^，。；;]+)"),
    re.compile(r"(?P<task>[^，。；;]+?)\s*(?:由|让)\s*(?P<owner>[\u4e00-\u9fffA-Za-z]{2,10}?)\s*(?:负责|跟进)"),
)
_DEADLINE_RE = re.compile(
    r"(?:截止|期限|deadline)?\s*[:：]?\s*(\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}月\d{1,2}日|"
    r"明天|后天|下周[一二三四五六日天]?|本周[一二三四五六日天]?|月底|周[一二三四五六日天])")


def extract_actions(text: str) -> list[dict]:
    """Extract owner/task/deadline triples from meeting minutes text."""
    actions = []
    for line in re.split(r"[\n。；;]", text):
        line = line.strip()
        if not line:
            continue
        for pat in _ACTION_PATTERNS:
            m = pat.search(line)
            if m:
                dl = _DEADLINE_RE.search(line)
                actions.append({
                    "owner": m.group("owner").strip(),
                    "task": m.group("task").strip(" ，,"),
                    "deadline": dl.group(1) if dl else "",
                })
                break
    return actions


# ------------------------------------------------------------------ payroll

# China monthly withholding brackets (cumulative method simplified to a
# single-month estimate): (upper bound of taxable income, rate, quick deduction)
_TAX_BRACKETS = (
    (36000, Decimal("0.03"), Decimal("0")),
    (144000, Decimal("0.10"), Decimal("2520")),
    (300000, Decimal("0.20"), Decimal("16920")),
    (420000, Decimal("0.25"), Decimal("31920")),
    (660000, Decimal("0.30"), Decimal("52920")),
    (960000, Decimal("0.35"), Decimal("85920")),
    (Decimal("Infinity"), Decimal("0.45"), Decimal("181920")),
)


def estimate_payroll(gross_monthly: float, social_base: float | None = None,
                     special_deduction: float = 0.0) -> dict:
    """Estimate net pay. Estimation only — not tax filing advice."""
    gross = Decimal(str(gross_monthly))
    base = Decimal(str(social_base if social_base is not None else gross_monthly))
    pension = base * Decimal("0.08")
    medical = base * Decimal("0.02")
    unemployment = base * Decimal("0.005")
    housing = base * Decimal("0.07")
    social_total = pension + medical + unemployment + housing
    taxable = (gross - social_total - Decimal("5000")
               - Decimal(str(special_deduction))) * 12
    tax_annual = Decimal("0")
    if taxable > 0:
        for upper, rate, quick in _TAX_BRACKETS:
            if taxable <= upper:
                tax_annual = taxable * rate - quick
                break
    tax_monthly = tax_annual / 12
    net = gross - social_total - tax_monthly
    return {
        "gross": str(gross),
        "pension": str(pension.quantize(Decimal("0.01"))),
        "medical": str(medical.quantize(Decimal("0.01"))),
        "unemployment": str(unemployment.quantize(Decimal("0.01"))),
        "housing_fund": str(housing.quantize(Decimal("0.01"))),
        "social_total": str(social_total.quantize(Decimal("0.01"))),
        "tax_monthly_estimate": str(tax_monthly.quantize(Decimal("0.01"))),
        "net_estimate": str(net.quantize(Decimal("0.01"))),
        "note": "估算结果，仅供参考，不构成报税依据",
    }


# ---------------------------------------------------------------- data tidy

def tidy_data(text: str) -> dict:
    """Structure arbitrary CSV/TSV-ish text: dedupe, sort, pivot summary."""
    sample = text[:2048]
    delimiter = "\t" if sample.count("\t") > sample.count(",") else ","
    rows = [r for r in csv.reader(io.StringIO(text), delimiter=delimiter)
            if any(c.strip() for c in r)]
    if not rows:
        return {"csv": "", "markdown": "", "summary": "空数据", "rows": 0}
    header = [h.strip() or f"col{i + 1}" for i, h in enumerate(rows[0])]
    body = [[c.strip() for c in r] for r in rows[1:]]
    seen: set[tuple] = set()
    deduped = []
    for r in body:
        key = tuple(r)
        if key not in seen:
            seen.add(key)
            deduped.append(r)
    deduped.sort()
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(header)
    w.writerows(deduped)
    md_lines = ["| " + " | ".join(header) + " |",
                "| " + " | ".join("---" for _ in header) + " |"]
    for r in deduped[:50]:
        md_lines.append("| " + " | ".join(r) + " |")
    # pivot: count by first column
    counter = Counter(r[0] for r in deduped if r)
    top = counter.most_common(3)
    top_text = "、".join(f"{k}×{v}" for k, v in top) if top else "无"
    summary = (f"共 {len(deduped)} 行（去重 {len(body) - len(deduped)} 行），"
               f"{len(header)} 列；首列分布 Top: {top_text}。")
    return {"csv": out.getvalue(), "markdown": "\n".join(md_lines),
            "summary": summary, "rows": len(deduped),
            "duplicates_removed": len(body) - len(deduped)}


def pivot_sum(text: str, group_col: int = 0, value_col: int = 1) -> "OrderedDict[str, Decimal]":
    rows = list(csv.reader(io.StringIO(text)))
    result: OrderedDict[str, Decimal] = OrderedDict()
    for r in rows[1:]:
        if len(r) <= max(group_col, value_col):
            continue
        val = _to_decimal(r[value_col])
        if val is None:
            continue
        result[r[group_col].strip()] = result.get(r[group_col].strip(), Decimal("0")) + val
    return result
