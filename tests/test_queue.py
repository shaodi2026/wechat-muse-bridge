import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from wechat_muse_bridge.queue import MessageQueue, QueuedMessage


def msg(mid, sender="u1", text="hi"):
    return QueuedMessage(msg_id=mid, sender=sender, text=text)


class TestQueue(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.q = MessageQueue(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_enqueue_and_pending(self):
        self.assertTrue(self.q.enqueue(msg("a")))
        self.assertEqual(self.q.depth(), 1)
        self.assertEqual(self.q.pending()[0].msg_id, "a")

    def test_dedupe_same_id(self):
        self.assertTrue(self.q.enqueue(msg("a")))
        self.assertFalse(self.q.enqueue(msg("a")))
        self.assertEqual(self.q.depth(), 1)

    def test_fifo_order(self):
        for mid in ("a", "b", "c"):
            self.q.enqueue(msg(mid))
        self.assertEqual([m.msg_id for m in self.q.pending()], ["a", "b", "c"])

    def test_ack_removes(self):
        self.q.enqueue(msg("a"))
        self.q.enqueue(msg("b"))
        self.assertEqual(self.q.ack(["a"]), 1)
        self.assertEqual([m.msg_id for m in self.q.pending()], ["b"])

    def test_ack_unknown_id_noop(self):
        self.q.enqueue(msg("a"))
        self.assertEqual(self.q.ack(["zzz"]), 0)
        self.assertEqual(self.q.depth(), 1)

    def test_ack_twice_counts_once(self):
        self.q.enqueue(msg("a"))
        self.assertEqual(self.q.ack(["a"]), 1)
        self.assertEqual(self.q.ack(["a"]), 0)

    def test_seen(self):
        self.q.enqueue(msg("a"))
        self.assertTrue(self.q.seen("a"))
        self.assertFalse(self.q.seen("b"))

    def test_next_batch_limit(self):
        for i in range(10):
            self.q.enqueue(msg(f"m{i}"))
        self.assertEqual(len(self.q.next_batch(limit=3)), 3)

    def test_persistence_across_instances(self):
        self.q.enqueue(msg("a"))
        self.q.enqueue(msg("b"))
        q2 = MessageQueue(self.tmp.name)
        self.assertEqual([m.msg_id for m in q2.pending()], ["a", "b"])

    def test_acked_not_redelivered_after_restart(self):
        self.q.enqueue(msg("a"))
        self.q.enqueue(msg("b"))
        self.q.ack(["a"])
        q2 = MessageQueue(self.tmp.name)
        self.assertEqual([m.msg_id for m in q2.pending()], ["b"])

    def test_unacked_redelivered_after_restart(self):
        self.q.enqueue(msg("a"))
        q2 = MessageQueue(self.tmp.name)
        self.assertEqual(q2.depth(), 1)

    def test_dedupe_survives_restart(self):
        self.q.enqueue(msg("a"))
        q2 = MessageQueue(self.tmp.name)
        self.assertFalse(q2.enqueue(msg("a")))

    def test_torn_last_line_tolerated(self):
        self.q.enqueue(msg("a"))
        with open(self.q.log_path, "a", encoding="utf-8") as fh:
            fh.write('{"msg_id": "torn", "sen')
        q2 = MessageQueue(self.tmp.name)
        self.assertEqual([m.msg_id for m in q2.pending()], ["a"])

    def test_stats(self):
        self.q.enqueue(msg("a"))
        self.q.enqueue(msg("b"))
        self.q.ack(["a"])
        s = self.q.stats()
        self.assertEqual(s["pending"], 1)
        self.assertEqual(s["seen_total"], 2)
        self.assertEqual(s["acked_total"], 1)

    def test_prune_bounds_acked(self):
        for i in range(20):
            self.q.enqueue(msg(f"m{i}"))
        self.q.ack([f"m{i}" for i in range(20)])
        self.q.prune(keep_acked=5)
        self.assertLessEqual(self.q.stats()["acked_total"], 5)

    def test_message_roundtrip_fields(self):
        m = QueuedMessage(msg_id="x", sender="u9", text="你好", context_token="ctx",
                          received_at=123.5, raw={"k": 1})
        d = m.to_dict()
        m2 = QueuedMessage.from_dict(d)
        self.assertEqual(m2.sender, "u9")
        self.assertEqual(m2.text, "你好")
        self.assertEqual(m2.context_token, "ctx")
        self.assertEqual(m2.raw, {"k": 1})


if __name__ == "__main__":
    unittest.main()
