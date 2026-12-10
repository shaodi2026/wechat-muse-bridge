"""seq59 regression (round140): after a supplement delivers the
promised result, the supervisor tick must send zero progress updates
for that case. Before the fix the case stayed processing and the
customer got three false "still processing" messages."""
import os
import tempfile
import time
import unittest

from wechat_muse_bridge.cases import CaseStore
from wechat_muse_bridge.supervisor import TimeSupervisor


class SupplementCaseCloseTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.store = CaseStore(os.path.join(self.dir, "cases.json"))
        self.sent = []
        self.sup = TimeSupervisor(
            self.store, lambda cust, text: self.sent.append((cust, text)) or True)

    def _open_overdue_case(self):
        case = self.store.open_case("cust1", "kimi", 2, "7536781805582850824")
        self.store.set_status(case.case_id, "processing")
        case.created_at = time.time() - 600
        case.last_update_at = time.time() - 600
        return case

    def test_processing_case_gets_progress_control(self):
        self._open_overdue_case()
        actions = self.sup.tick()
        self.assertTrue(any(a[1] == "progress_update" for a in actions))

    def test_supplement_delivered_case_gets_zero_progress(self):
        case = self._open_overdue_case()
        # What send_supplement now does on success (daemon v1.8.33):
        found = self.store.case_by_message("7536781805582850824")
        self.assertIsNotNone(found)
        self.store.set_status(found.case_id, "delivered",
                              "supplement delivered 7536781805582850824")
        actions = self.sup.tick()
        progress = [a for a in actions if a[1] == "progress_update"]
        self.assertEqual(progress, [])
        self.assertEqual([s for s in self.sent if "还在处理" in s[1]], [])

    def test_external_delivered_write_honored_by_tick(self):
        case = self._open_overdue_case()
        other = CaseStore(os.path.join(self.dir, "cases.json"))
        other.set_status(case.case_id, "delivered", "external write")
        actions = self.sup.tick()
        self.assertEqual([a for a in actions if a[1] == "progress_update"], [])


if __name__ == "__main__":
    unittest.main()
