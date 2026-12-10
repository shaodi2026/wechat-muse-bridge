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

    def test_failed_followup_send_retries_instead_of_marking_sent(self):
        sup = TimeSupervisor(self.store, lambda c, t: False)
        c = self.store.open_case("u1", "去水印")
        self.store.set_status(c.case_id, STATUS_DELIVERED)
        now = c.last_update_at + 3 * 3600
        actions = sup.tick(now)
        self.assertEqual(actions, [(c.case_id, "satisfaction_followup_send_failed")])
        # Rescheduled 10 min out, not marked sent for another 2h.
        self.assertEqual(sup.tick(now + 599), [])
        # Second failure retries (backed off 20 min, reported deferred),
        # still not marked sent.
        actions = sup.tick(now + 601)
        self.assertEqual(actions, [(c.case_id, "satisfaction_followup_deferred")])
        self.assertEqual(sup.tick(now + 601 + 1199), [])
        self.assertNotEqual(sup.tick(now + 601 + 1201), [])

    def test_consecutive_followup_failures_back_off_to_hourly(self):
        # Stale-token scenario (2026-12-10): repeated prepare-failed sends
        # must back off 10m -> 20m -> 40m -> 60m cap and surface as
        # deferred, not churn every 10 minutes forever.
        sup = TimeSupervisor(self.store, lambda c, t: False)
        c = self.store.open_case("u1", "去水印")
        self.store.set_status(c.case_id, STATUS_DELIVERED)
        t = c.last_update_at + 3 * 3600
        self.assertEqual(sup.tick(t),
                         [(c.case_id, "satisfaction_followup_send_failed")])
        t += 601
        # Second failure already backs off 20 min, reported as deferred.
        self.assertEqual(sup.tick(t),
                         [(c.case_id, "satisfaction_followup_deferred")])
        self.assertEqual(sup.tick(t + 19 * 60), [])
        t += 20 * 60 + 1
        self.assertEqual(sup.tick(t),
                         [(c.case_id, "satisfaction_followup_deferred")])
        # Third failure backs off 40 min.
        self.assertEqual(sup.tick(t + 39 * 60), [])
        t += 40 * 60 + 1
        self.assertEqual(sup.tick(t),
                         [(c.case_id, "satisfaction_followup_deferred")])
        # Fourth failure caps at 60 min.
        self.assertEqual(sup.tick(t + 59 * 60), [])
        self.assertEqual(sup.tick(t + 60 * 60 + 1),
                         [(c.case_id, "satisfaction_followup_deferred")])
        self.assertEqual(self.store.cases[c.case_id].attempts, 5)

    def test_successful_followup_resets_failure_attempts(self):
        outcomes = iter([False, True])
        sup = TimeSupervisor(self.store, lambda c, t: next(outcomes))
        c = self.store.open_case("u1", "去水印")
        self.store.set_status(c.case_id, STATUS_DELIVERED)
        t = c.last_update_at + 3 * 3600
        sup.tick(t)
        self.assertEqual(self.store.cases[c.case_id].attempts, 1)
        self.assertEqual(sup.tick(t + 601),
                         [(c.case_id, "satisfaction_followup")])
        self.assertEqual(self.store.cases[c.case_id].attempts, 0)

    def test_failed_progress_send_retries_next_tick(self):
        sup = TimeSupervisor(self.store, lambda c, t: False)
        c = self.store.open_case("u1", "去水印")
        self.store.set_status(c.case_id, STATUS_PROCESSING)
        t0 = c.created_at + 10 * 60
        self.assertEqual(sup.tick(t0), [(c.case_id, "progress_update_send_failed")])
        self.assertEqual(sup.tick(t0 + 60), [(c.case_id, "progress_update_send_failed")])

    def test_same_customer_two_due_cases_send_one_followup(self):
        a = self.store.open_case("u1", "去水印")
        b = self.store.open_case("u1", "翻译")
        self.store.set_status(a.case_id, STATUS_DELIVERED)
        self.store.set_status(b.case_id, STATUS_DELIVERED)
        now = max(a.last_update_at, b.last_update_at) + 3 * 3600
        actions = self.sup.tick(now)
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.sent[0][0], "u1")
        self.assertIn((a.case_id, "satisfaction_followup"), actions)
        self.assertIn((b.case_id, "satisfaction_followup_merged"), actions)

    def test_successful_followup_defers_near_due_case_same_customer(self):
        # Dues minutes apart (2026-12-10: 10:47/10:51 CST) must not
        # send the identical followup text twice to one customer.
        a = self.store.open_case("u1", "去水印")
        b = self.store.open_case("u1", "翻译")
        self.store.set_status(a.case_id, STATUS_DELIVERED)
        self.store.set_status(b.case_id, STATUS_DELIVERED)
        t = a.last_update_at + 3 * 3600
        self.store.touch(a.case_id, t - 7200)        # due at t
        self.store.touch(b.case_id, t - 7200 + 240)  # due at t+240
        self.assertEqual(self.sup.tick(t),
                         [(a.case_id, "satisfaction_followup")])
        self.assertEqual(self.sup.tick(t + 300), [])
        self.assertEqual(len(self.sent), 1)

    def test_different_customers_each_get_followup(self):
        a = self.store.open_case("u1", "去水印")
        b = self.store.open_case("u2", "去水印")
        self.store.set_status(a.case_id, STATUS_DELIVERED)
        self.store.set_status(b.case_id, STATUS_DELIVERED)
        now = max(a.last_update_at, b.last_update_at) + 3 * 3600
        self.sup.tick(now)
        self.assertEqual(sorted(c for c, _ in self.sent), ["u1", "u2"])

    def test_daily_patrol_report_lists_overdue(self):
        c = self.store.open_case("u1", "去水印")
        self.store.set_status(c.case_id, STATUS_PROCESSING)
        report = daily_patrol_report(self.store, c.created_at + 30 * 60)
        self.assertIn("超时 1 个", report)
        self.assertIn("去水印", report)


if __name__ == "__main__":
    unittest.main()
