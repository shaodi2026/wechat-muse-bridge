import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from wechat_muse_bridge.cases import STATUS_DELIVERED, STATUS_PROCESSING, CaseStore
from wechat_muse_bridge.supervisor import TimeSupervisor, daily_patrol_report


class TestTimeSupervisor(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.store = CaseStore(os.path.join(self.dir, "cases.json"))
        self.sent = []
        self.sup = TimeSupervisor(self.store, lambda c, t: self.sent.append((c, t)))

    def test_overdue_case_gets_progress_update(self):
        c = self.store.open_case("u1", "去水印")
        self.store.set_status(c.case_id, STATUS_PROCESSING)
        now = c.created_at + 10 * 60
        actions = self.sup.tick(now)
        self.assertEqual(actions, [(c.case_id, "progress_update")])
        self.assertIn("还在处理", self.sent[0][1])
        self.assertNotIn("下载失败", self.sent[0][1])

    def test_no_update_before_promised_time(self):
        c = self.store.open_case("u1", "去水印")
        self.store.set_status(c.case_id, STATUS_PROCESSING)
        actions = self.sup.tick(c.created_at + 60)
        self.assertEqual(actions, [])
        self.assertEqual(self.sent, [])

    def test_update_repeats_every_two_minutes(self):
        c = self.store.open_case("u1", "去水印")
        self.store.set_status(c.case_id, STATUS_PROCESSING)
        t0 = c.created_at + 10 * 60
        self.sup.tick(t0)
        self.sup.tick(t0 + 60)          # too soon
        self.sup.tick(t0 + 130)         # due again
        self.assertEqual(len(self.sent), 2)

    def test_delivered_case_gets_satisfaction_followup(self):
        c = self.store.open_case("u1", "去水印")
        self.store.set_status(c.case_id, STATUS_DELIVERED)
        now = c.last_update_at + 3 * 3600
        actions = self.sup.tick(now)
        self.assertEqual(actions, [(c.case_id, "satisfaction_followup")])
        self.assertIn("满意", self.sent[0][1])

    def test_daily_patrol_report_lists_overdue(self):
        c = self.store.open_case("u1", "去水印")
        self.store.set_status(c.case_id, STATUS_PROCESSING)
        report = daily_patrol_report(self.store, c.created_at + 30 * 60)
        self.assertIn("超时 1 个", report)
        self.assertIn("去水印", report)


if __name__ == "__main__":
    unittest.main()
