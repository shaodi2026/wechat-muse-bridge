"""External case writes (retroactive cases for supplement-resolved
requests) must merge into the running store instead of being
overwritten by the next save."""
import json
import os
import tempfile
import time
import unittest

from wechat_muse_bridge.cases import Case, CaseStore


class ReloadIfChangedTests(unittest.TestCase):
    def test_external_case_merges_and_survives_save(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "cases.json")
            store = CaseStore(path)
            mine = store.open_case("cust1", "translate")
            time.sleep(0.02)
            # external writer adds a retroactive delivered case
            data = json.load(open(path, encoding="utf-8"))
            ext = Case(case_id="retro0000001", customer="cust1",
                       task="设置大模型切换", status="delivered")
            data[ext.case_id] = ext.to_dict()
            json.dump(data, open(path, "w", encoding="utf-8"), ensure_ascii=False)
            opens = store.open_cases("cust1")
            ids = {c.case_id for c in opens}
            self.assertIn("retro0000001", ids)
            self.assertIn(mine.case_id, ids)
            store.set_status(mine.case_id, "processing")
            data2 = json.load(open(path, encoding="utf-8"))
            self.assertIn("retro0000001", data2)

    def test_newer_external_update_wins(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "cases.json")
            store = CaseStore(path)
            case = store.open_case("cust1", "watermark")
            time.sleep(0.02)
            data = json.load(open(path, encoding="utf-8"))
            data[case.case_id]["status"] = "delivered"
            data[case.case_id]["last_update_at"] = time.time() + 100
            json.dump(data, open(path, "w", encoding="utf-8"), ensure_ascii=False)
            store.reload_if_changed()
            self.assertEqual(store.cases[case.case_id].status, "delivered")


if __name__ == "__main__":
    unittest.main()
