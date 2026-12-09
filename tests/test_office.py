import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))


import io
import zipfile

from wechat_muse_bridge.plugins import office


class TestCleanCsv(unittest.TestCase):
    def test_dedupe_rows(self):
        cleaned, r = office.clean_csv("a,b\n1,2\n1,2\n3,4\n")
        self.assertEqual(r["duplicates_removed"], 1)
        self.assertEqual(r["rows_out"], 2)

    def test_trim_whitespace(self):
        cleaned, r = office.clean_csv("a,b\n 1 , 2 \n")
        self.assertIn("1,2", cleaned)

    def test_empty_rows_removed(self):
        cleaned, r = office.clean_csv("a,b\n1,2\n,\n3,4\n")
        self.assertEqual(r["empty_rows_removed"], 1)

    def test_empty_cols_removed(self):
        cleaned, r = office.clean_csv("a,,b\n1,,2\n")
        self.assertEqual(r["empty_cols_removed"], 1)
        self.assertEqual(r["columns"], 2)

    def test_empty_input(self):
        cleaned, r = office.clean_csv("")
        self.assertEqual(r["rows_out"], 0)

    def test_header_kept(self):
        cleaned, r = office.clean_csv("name,age\nTom,3\n")
        self.assertTrue(cleaned.startswith("name,age"))


def make_xlsx(rows):
    def esc(s):
        return s.replace("&", "&amp;").replace("<", "&lt;")
    shared = []
    index = {}
    for row in rows:
        for c in row:
            if c not in index:
                index[c] = len(shared)
                shared.append(c)
    ss = "".join(f"<si><t>{esc(s)}</t></si>" for s in shared)
    sheet_rows = ""
    for ri, row in enumerate(rows, start=1):
        cells = ""
        for ci, c in enumerate(row):
            col = chr(65 + ci)
            cells += f'<c r="{col}{ri}" t="s"><v>{index[c]}</v></c>'
        sheet_rows += f'<row r="{ri}">{cells}</row>'
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("xl/sharedStrings.xml",
                   f'<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">{ss}</sst>')
        z.writestr("xl/worksheets/sheet1.xml",
                   f'<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>{sheet_rows}</sheetData></worksheet>')
    return buf.getvalue()


class TestXlsx(unittest.TestCase):
    def test_read_shared_strings(self):
        data = make_xlsx([["name", "age"], ["Tom", "3"], ["Ann", "4"]])
        rows = office.read_xlsx(data)
        self.assertEqual(rows[0], ["name", "age"])
        self.assertEqual(rows[1], ["Tom", "3"])

    def test_rows_to_csv(self):
        csv_text = office.rows_to_csv([["a", "b"], ["1", "2"]])
        self.assertIn("a,b", csv_text)

    def test_xlsx_then_clean(self):
        data = make_xlsx([["a", "b"], ["1", "2"], ["1", "2"]])
        rows = office.read_xlsx(data)
        cleaned, r = office.clean_csv(office.rows_to_csv(rows))
        self.assertEqual(r["duplicates_removed"], 1)


class TestInvoice(unittest.TestCase):
    CSV = ("发票号码,销售方,金额,开票日期\n"
           "001,甲公司,100.50,2026-12-01\n"
           "002,乙公司,200,2026-12-02\n"
           "001,甲公司,100.50,2026-12-01\n")

    def test_count_and_total(self):
        r = office.reconcile_invoices(self.CSV)
        self.assertEqual(r["count"], 3)
        self.assertEqual(r["total"], "401.00")

    def test_duplicate_flagged_with_line(self):
        r = office.reconcile_invoices(self.CSV)
        self.assertEqual(r["duplicates"], [4])
        dup = [x for x in r["rows"] if x["line"] == 4][0]
        self.assertEqual(dup["duplicate_of_line"], 2)

    def test_english_headers(self):
        r = office.reconcile_invoices("invoice_no,seller,amount\nA1,Acme,10\n")
        self.assertEqual(r["count"], 1)
        self.assertEqual(r["total"], "10")

    def test_empty(self):
        r = office.reconcile_invoices("")
        self.assertEqual(r["count"], 0)

    def test_bad_amount_ignored(self):
        r = office.reconcile_invoices("发票号码,金额\n001,abc\n")
        self.assertEqual(r["total"], "0")


class TestMeeting(unittest.TestCase):
    def test_extract_owner_task(self):
        actions = office.extract_actions("张三负责整理客户名单")
        self.assertEqual(len(actions), 1)
        self.assertEqual(actions[0]["owner"], "张三")
        self.assertIn("整理客户名单", actions[0]["task"])

    def test_extract_deadline(self):
        actions = office.extract_actions("李四负责提交报告，截止12月20日")
        self.assertEqual(actions[0]["deadline"], "12月20日")

    def test_extract_reverse_pattern(self):
        actions = office.extract_actions("发布新版由王五负责")
        self.assertEqual(actions[0]["owner"], "王五")

    def test_no_action(self):
        self.assertEqual(office.extract_actions("今天天气不错"), [])

    def test_multiple_lines(self):
        text = "张三负责写方案\n李四负责订会议室"
        self.assertEqual(len(office.extract_actions(text)), 2)


class TestPayroll(unittest.TestCase):
    def test_net_less_than_gross(self):
        r = office.estimate_payroll(20000)
        self.assertLess(float(r["net_estimate"]), 20000)

    def test_low_income_no_tax(self):
        r = office.estimate_payroll(5000)
        self.assertEqual(float(r["tax_monthly_estimate"]), 0.0)

    def test_social_components(self):
        r = office.estimate_payroll(10000)
        self.assertEqual(float(r["pension"]), 800.0)
        self.assertEqual(float(r["medical"]), 200.0)

    def test_higher_income_higher_tax(self):
        low = float(office.estimate_payroll(15000)["tax_monthly_estimate"])
        high = float(office.estimate_payroll(50000)["tax_monthly_estimate"])
        self.assertGreater(high, low)

    def test_note_present(self):
        self.assertIn("估算", office.estimate_payroll(10000)["note"])


class TestTidy(unittest.TestCase):
    def test_dedupe_and_sort(self):
        r = office.tidy_data("name,val\nb,2\na,1\nb,2\n")
        self.assertEqual(r["rows"], 2)
        self.assertEqual(r["duplicates_removed"], 1)
        self.assertTrue(r["csv"].index("a,1") < r["csv"].index("b,2"))

    def test_markdown_table(self):
        r = office.tidy_data("a,b\n1,2\n")
        self.assertIn("| a | b |", r["markdown"])

    def test_summary_mentions_rows(self):
        r = office.tidy_data("a\n1\n2\n")
        self.assertIn("2 行", r["summary"])

    def test_tsv_detected(self):
        r = office.tidy_data("a\tb\n1\t2\n")
        self.assertEqual(r["rows"], 1)

    def test_empty(self):
        r = office.tidy_data("")
        self.assertEqual(r["rows"], 0)

    def test_pivot_sum(self):
        r = office.pivot_sum("cat,amt\nx,10\ny,5\nx,3\n")
        self.assertEqual(str(r["x"]), "13")
        self.assertEqual(str(r["y"]), "5")


if __name__ == "__main__":
    unittest.main()
