import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))


from wechat_muse_bridge.alerts import AlertThrottler
from wechat_muse_bridge.health import check_health
from wechat_muse_bridge.ilink import IlinkClient, IlinkConfig
from wechat_muse_bridge.mock_server import MockIlinkServer
from wechat_muse_bridge.queue import MessageQueue, QueuedMessage
from wechat_muse_bridge.security import SessionStore


class TestAlerts(unittest.TestCase):
    def setUp(self):
        self.now = [0.0]
        self.a = AlertThrottler(auth_rereport_seconds=3600,
                                outage_threshold_seconds=600,
                                clock=lambda: self.now[0])

    def test_auth_first_alert(self):
        self.assertTrue(self.a.auth_expired())

    def test_auth_throttled(self):
        self.a.auth_expired()
        self.now[0] += 60
        self.assertFalse(self.a.auth_expired())

    def test_auth_rereport_hourly(self):
        self.a.auth_expired()
        self.now[0] += 3601
        self.assertTrue(self.a.auth_expired())

    def test_auth_recovered_resets(self):
        self.a.auth_expired()
        self.a.auth_recovered()
        self.assertTrue(self.a.auth_expired())

    def test_outage_not_alerted_early(self):
        self.assertFalse(self.a.poll_failed())
        self.now[0] += 300
        self.assertFalse(self.a.poll_failed())

    def test_outage_alerted_at_threshold(self):
        self.a.poll_failed()
        self.now[0] += 601
        self.assertTrue(self.a.poll_failed())

    def test_outage_alert_once(self):
        self.a.poll_failed()
        self.now[0] += 601
        self.a.poll_failed()
        self.now[0] += 601
        self.assertFalse(self.a.poll_failed())

    def test_recovery_note(self):
        self.a.poll_failed()
        self.now[0] += 601
        self.a.poll_failed()
        self.assertTrue(self.a.poll_recovered())

    def test_recovery_without_alert_silent(self):
        self.assertFalse(self.a.poll_recovered())


class TestHealth(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.server = MockIlinkServer()
        self.base = self.server.start()
        self.store = SessionStore(self.tmp.name)
        self.queue = MessageQueue(self.tmp.name)
        self.client = IlinkClient(IlinkConfig(base_url=self.base))

    def tearDown(self):
        self.server.stop()
        self.tmp.cleanup()

    def login(self):
        qr = self.client.fetch_qrcode()
        r = self.client.wait_for_login(qr["qrcode_id"], interval=0.01)
        self.store.save(r.bot_token, r.base_url, r.account_id)

    def test_down_when_not_logged_in(self):
        rep = check_health(self.client, self.queue, self.store)
        self.assertEqual(rep.exit_code, 2)
        self.assertEqual(rep.status, "down")

    def test_ok_when_logged_in(self):
        self.login()
        rep = check_health(self.client, self.queue, self.store)
        self.assertEqual(rep.exit_code, 0)
        self.assertTrue(rep.probe_ok)

    def test_degraded_on_backlog(self):
        self.login()
        for i in range(5):
            self.queue.enqueue(QueuedMessage(msg_id=f"m{i}", sender="u", text="x"))
        rep = check_health(self.client, self.queue, self.store, backlog_warn=3)
        self.assertEqual(rep.exit_code, 1)

    def test_down_on_bad_token(self):
        self.login()
        self.client.bot_token = "wrong"
        rep = check_health(self.client, self.queue, self.store)
        self.assertEqual(rep.exit_code, 2)

    def test_report_dict_fields(self):
        self.login()
        rep = check_health(self.client, self.queue, self.store)
        d = rep.to_dict()
        for k in ("status", "exit_code", "logged_in", "queue_depth",
                  "session_permissions_ok"):
            self.assertIn(k, d)

    def test_no_probe_still_ok(self):
        self.login()
        rep = check_health(self.client, self.queue, self.store, probe=False)
        self.assertEqual(rep.exit_code, 0)


if __name__ == "__main__":
    unittest.main()
