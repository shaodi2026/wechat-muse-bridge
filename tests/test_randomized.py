import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))


import random
import time

from wechat_muse_bridge import aes
from wechat_muse_bridge.license import LicenseManager
from wechat_muse_bridge.merge import BurstMerger
from wechat_muse_bridge.queue import MessageQueue, QueuedMessage


class TestRandomizedQueue(unittest.TestCase):
    def test_dedupe_matches_naive_reference(self):
        rng = random.Random(42)
        with tempfile.TemporaryDirectory() as d:
            q = MessageQueue(d)
            reference = []
            for _ in range(300):
                mid = f"m{rng.randrange(50)}"
                accepted = q.enqueue(QueuedMessage(msg_id=mid, sender="u", text="x"))
                if mid not in reference:
                    reference.append(mid)
                    self.assertTrue(accepted)
                else:
                    self.assertFalse(accepted)
            self.assertEqual([m.msg_id for m in q.pending()], reference)

    def test_ack_random_subset(self):
        rng = random.Random(7)
        with tempfile.TemporaryDirectory() as d:
            q = MessageQueue(d)
            ids = [f"m{i}" for i in range(100)]
            for mid in ids:
                q.enqueue(QueuedMessage(msg_id=mid, sender="u", text="x"))
            acked = rng.sample(ids, 40)
            q.ack(acked)
            remaining = [m.msg_id for m in q.pending()]
            self.assertEqual(remaining, [i for i in ids if i not in set(acked)])

    def test_crash_recovery_random(self):
        rng = random.Random(99)
        with tempfile.TemporaryDirectory() as d:
            q = MessageQueue(d)
            ids = [f"m{i}" for i in range(60)]
            for mid in ids:
                q.enqueue(QueuedMessage(msg_id=mid, sender="u", text="x"))
            acked = set(rng.sample(ids, 25))
            q.ack(list(acked))
            q2 = MessageQueue(d)
            self.assertEqual([m.msg_id for m in q2.pending()],
                             [i for i in ids if i not in acked])


class TestRandomizedMerge(unittest.TestCase):
    def test_merge_matches_naive_grouping(self):
        rng = random.Random(123)
        now = [0.0]
        merger = BurstMerger(window_seconds=10, max_batch=1000, clock=lambda: now[0])
        expected = {}
        for i in range(200):
            sender = f"u{rng.randrange(5)}"
            now[0] += rng.choice([0.1, 0.5, 1.0])
            merger.add(QueuedMessage(msg_id=str(i), sender=sender, text=f"t{i}"))
            expected.setdefault(sender, []).append(f"t{i}")
        turns = merger.flush_all()
        got = {t.sender: [m.text for m in t.messages] for t in turns}
        self.assertEqual(got, expected)


class TestRandomizedAes(unittest.TestCase):
    def test_ecb_length_formula(self):
        rng = random.Random(5)
        key = bytes(range(16))
        for _ in range(50):
            n = rng.randrange(0, 300)
            ct = aes.encrypt_ecb(key, bytes(n))
            self.assertEqual(len(ct), (n // 16 + 1) * 16)

    def test_block_deterministic_random(self):
        rng = random.Random(6)
        for _ in range(30):
            key = bytes(rng.randrange(256) for _ in range(16))
            block = bytes(rng.randrange(256) for _ in range(16))
            self.assertEqual(aes.encrypt_block(key, block),
                             aes.encrypt_block(key, block))


class TestRandomizedTrial(unittest.TestCase):
    def test_trial_state_matches_reference(self):
        rng = random.Random(2026)
        with tempfile.TemporaryDirectory() as d:
            now = [1_700_000_000.0]
            lm = LicenseManager(d, clock=lambda: now[0])
            bound = lm.record_first_binding()
            for _ in range(60):
                delta = rng.choice([0, 1, 7, 30, 61, 68, 200]) * 86400
                now[0] = bound + delta
                ent = lm.entitlement()
                elapsed = delta / 86400
                if elapsed < 60:
                    self.assertEqual(ent.state, "trial")
                    self.assertTrue(ent.pro_enabled)
                elif elapsed < 67:
                    self.assertEqual(ent.state, "grace")
                    self.assertTrue(ent.pro_enabled)
                else:
                    self.assertEqual(ent.state, "locked")
                    self.assertFalse(ent.pro_enabled)

    def test_usage_hint_thresholds_random(self):
        rng = random.Random(11)
        with tempfile.TemporaryDirectory() as d:
            lm = LicenseManager(d)
            for _ in range(80):
                msgs = rng.randrange(0, 1200)
                senders = rng.randrange(0, 60)
                hint = lm.usage_hint(msgs, senders)
                if senders > 20 or msgs > 500:
                    self.assertNotEqual(hint, "")
                else:
                    self.assertEqual(hint, "")


class TestRandomizedCursor(unittest.TestCase):
    def test_cursor_monotonic(self):
        from wechat_muse_bridge.ilink import IlinkClient, IlinkConfig
        from wechat_muse_bridge.mock_server import MockIlinkServer
        server = MockIlinkServer()
        base = server.start()
        try:
            c = IlinkClient(IlinkConfig(base_url=base))
            qr = c.fetch_qrcode()
            c.wait_for_login(qr["qrcode_id"], interval=0.01)
            cursors = []
            for i in range(10):
                server.push_inbound("u", f"m{i}")
                c.get_updates()
                cursors.append(int(c.cursor))
            self.assertEqual(cursors, sorted(cursors))
            self.assertEqual(len(set(cursors)), 10)
        finally:
            server.stop()


if __name__ == "__main__":
    unittest.main()
