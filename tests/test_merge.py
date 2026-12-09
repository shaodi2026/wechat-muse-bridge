import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))


from wechat_muse_bridge.merge import BurstMerger, MergedTurn
from wechat_muse_bridge.queue import QueuedMessage


def m(mid, sender="u1", text="x", ctx=""):
    return QueuedMessage(msg_id=mid, sender=sender, text=text, context_token=ctx)


class FakeClock:
    def __init__(self):
        self.t = 1000.0
    def __call__(self):
        return self.t
    def advance(self, s):
        self.t += s


class TestMerge(unittest.TestCase):
    def setUp(self):
        self.clock = FakeClock()
        self.merger = BurstMerger(window_seconds=1.5, max_batch=3, clock=self.clock)

    def test_single_message_flushes_after_window(self):
        self.merger.add(m("1"))
        self.assertEqual(self.merger.poll(), [])
        self.clock.advance(1.5)
        turns = self.merger.poll()
        self.assertEqual(len(turns), 1)
        self.assertEqual(turns[0].msg_ids, ["1"])

    def test_burst_merges_in_order(self):
        self.merger.add(m("1", text="a"))
        self.clock.advance(0.5)
        self.merger.add(m("2", text="b"))
        self.clock.advance(1.5)
        turns = self.merger.poll()
        self.assertEqual(turns[0].text, "a\nb")

    def test_window_resets_on_new_message(self):
        self.merger.add(m("1"))
        self.clock.advance(1.4)
        self.merger.add(m("2"))
        self.clock.advance(1.4)
        self.assertEqual(self.merger.poll(), [])
        self.clock.advance(0.2)
        self.assertEqual(len(self.merger.poll()), 1)

    def test_max_batch_flushes_immediately(self):
        self.merger.add(m("1"))
        self.merger.add(m("2"))
        turns = self.merger.add(m("3"))
        self.assertEqual(len(turns), 1)
        self.assertEqual(turns[0].msg_ids, ["1", "2", "3"])

    def test_senders_isolated(self):
        self.merger.add(m("1", sender="u1"))
        self.merger.add(m("2", sender="u2"))
        self.clock.advance(2)
        turns = self.merger.poll()
        self.assertEqual(len(turns), 2)
        self.assertEqual({t.sender for t in turns}, {"u1", "u2"})

    def test_context_token_latest_wins(self):
        self.merger.add(m("1", ctx="old"))
        self.merger.add(m("2", ctx="new"))
        self.clock.advance(2)
        turn = self.merger.poll()[0]
        self.assertEqual(turn.context_token, "new")

    def test_context_token_falls_back(self):
        self.merger.add(m("1", ctx="tok"))
        self.merger.add(m("2", ctx=""))
        self.clock.advance(2)
        self.assertEqual(self.merger.poll()[0].context_token, "tok")

    def test_flush_all(self):
        self.merger.add(m("1"))
        turns = self.merger.flush_all()
        self.assertEqual(len(turns), 1)
        self.assertEqual(self.merger.pending_senders(), 0)

    def test_pending_senders_count(self):
        self.merger.add(m("1", sender="u1"))
        self.merger.add(m("2", sender="u2"))
        self.assertEqual(self.merger.pending_senders(), 2)

    def test_bad_window_rejected(self):
        with self.assertRaises(ValueError):
            BurstMerger(window_seconds=0)

    def test_bad_max_batch_rejected(self):
        with self.assertRaises(ValueError):
            BurstMerger(max_batch=0)

    def test_turn_text_skips_empty(self):
        t = MergedTurn(sender="u", messages=[m("1", text=""), m("2", text="hi")])
        self.assertEqual(t.text, "hi")

    def test_poll_empty(self):
        self.assertEqual(self.merger.poll(), [])


if __name__ == "__main__":
    unittest.main()
