import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))


from wechat_muse_bridge.daemon import BridgeDaemon, EchoHandler, RouterHandler
from wechat_muse_bridge.ilink import IlinkClient, IlinkConfig
from wechat_muse_bridge.license import LicenseManager
from wechat_muse_bridge.merge import BurstMerger
from wechat_muse_bridge.mock_server import MockIlinkServer
from wechat_muse_bridge.plugins.registry import build_router
from wechat_muse_bridge.queue import MessageQueue
from wechat_muse_bridge.security import AccessControl, AuditLog, SessionStore


class TestDaemon(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.server = MockIlinkServer()
        self.base = self.server.start()
        self.client = IlinkClient(IlinkConfig(base_url=self.base))
        qr = self.client.fetch_qrcode()
        self.client.wait_for_login(qr["qrcode_id"], interval=0.01)
        self.queue = MessageQueue(self.tmp.name)
        self.access = AccessControl(self.tmp.name)
        self.audit = AuditLog(self.tmp.name)
        self.licenses = LicenseManager(self.tmp.name)
        self.access.open_bind_window(600)
        self.daemon = BridgeDaemon(
            self.client, self.queue, self.access, self.audit, EchoHandler(),
            licenses=self.licenses, merger=BurstMerger(window_seconds=0.05))

    def tearDown(self):
        self.server.stop()
        self.tmp.cleanup()

    def cycle(self):
        import time
        self.daemon.poll_once()
        self.daemon.process_pending()
        time.sleep(0.08)
        self.daemon.process_pending()

    def test_bind_flow(self):
        self.server.push_inbound("owner", "hi")
        self.cycle()
        self.assertEqual(self.access.owner, "owner")
        texts = [m["item_list"][0]["text_item"]["text"] for m in self.server.outbound]
        self.assertTrue(any("绑定成功" in t for t in texts))

    def test_echo_reply(self):
        self.server.push_inbound("owner", "你好")
        self.cycle()
        texts = [m["item_list"][0]["text_item"]["text"] for m in self.server.outbound]
        self.assertTrue(any("演示模式" in t for t in texts))

    def test_stranger_gets_public_reply(self):
        # Reply policy v1.1.0: strangers get a substantive reply.
        self.server.push_inbound("owner", "hi")
        self.cycle()
        before = len(self.server.outbound)
        self.server.push_inbound("stranger", "在吗")
        self.cycle()
        self.assertGreater(len(self.server.outbound), before)
        self.assertIn("stranger", self.access.pending)

    def test_stranger_denied_in_strict_mode(self):
        self.access.set_strict_mode(True)
        self.server.push_inbound("owner", "hi")
        self.cycle()
        before = len(self.server.outbound)
        self.server.push_inbound("stranger", "在吗")
        self.cycle()
        self.assertEqual(len(self.server.outbound), before)
        self.assertIn("stranger", self.access.pending)

    def test_burst_merged_one_reply(self):
        self.server.push_inbound("owner", "第一条")
        self.cycle()
        before = len(self.server.outbound)
        self.server.push_inbound("owner", "第二条")
        self.server.push_inbound("owner", "第三条")
        self.daemon.poll_once()
        self.daemon.process_pending()
        import time
        time.sleep(0.08)
        self.daemon.process_pending()
        new = self.server.outbound[before:]
        # One merged turn: an instant reply first, then one answer.
        self.assertEqual(len(new), 2)
        self.assertIn("收到", new[0]["item_list"][0]["text_item"]["text"])
        self.assertIn("第二条\n第三条", new[1]["item_list"][0]["text_item"]["text"])

    def test_queue_acked_after_reply(self):
        self.server.push_inbound("owner", "hi")
        self.cycle()
        self.assertEqual(self.queue.depth(), 0)

    def test_trial_starts_on_bind(self):
        self.server.push_inbound("owner", "hi")
        self.cycle()
        self.assertEqual(self.licenses.entitlement().state, "trial")

    def test_audit_written(self):
        self.server.push_inbound("owner", "hi")
        self.cycle()
        rows = self.audit.tail()
        self.assertTrue(any(r["dir"] == "in" for r in rows))
        self.assertTrue(any(r["dir"] == "out" for r in rows))

    def test_router_handler_calc(self):
        router = build_router(self.tmp.name, licenses=self.licenses)
        handler = RouterHandler(router, data_dir=self.tmp.name)
        self.daemon.handler = handler
        self.server.push_inbound("owner", "计算 6*7")
        self.cycle()
        texts = [m["item_list"][0]["text_item"]["text"] for m in self.server.outbound]
        self.assertTrue(any("42" in t for t in texts))

    def test_router_pro_gated_when_locked(self):
        import time as _t
        self.licenses.record_first_binding()
        locked = LicenseManager(self.tmp.name,
                                clock=lambda: _t.time() + 365 * 86400)
        router = build_router(self.tmp.name, licenses=locked)
        handler = RouterHandler(router, data_dir=self.tmp.name)
        self.daemon.handler = handler
        self.server.push_inbound("owner", "hi")
        self.cycle()
        self.server.push_inbound("owner", "动图 HAPPY")
        self.cycle()
        texts = [m["item_list"][0]["text_item"]["text"] for m in self.server.outbound]
        self.assertTrue(any("Pro 功能" in t for t in texts))

    def test_blocked_sender_dropped(self):
        router = build_router(self.tmp.name, licenses=self.licenses)
        handler = RouterHandler(router, data_dir=self.tmp.name)
        self.daemon.handler = handler
        self.server.push_inbound("owner", "hi")
        self.cycle()
        router.social.block("owner")
        before = len(self.server.outbound)
        self.server.push_inbound("owner", "还在吗")
        self.cycle()
        self.assertEqual(len(self.server.outbound), before)

    def test_run_forever_max_cycles(self):
        self.daemon.run_forever(max_cycles=2)
        self.assertGreaterEqual(self.daemon.stats["received"], 0)

    def test_stats_counters(self):
        self.server.push_inbound("owner", "hi")
        self.cycle()
        self.assertEqual(self.daemon.stats["received"], 1)
        self.assertGreaterEqual(self.daemon.stats["replied"], 1)


if __name__ == "__main__":
    unittest.main()
