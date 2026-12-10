"""LOP-069: a correction supplement is a second customer-visible
message for one inbound. It must be claimed on disk before sending
and claimed at most once per inbound, so the exactly-one-reply rule
has a governed, auditable exception instead of an ad-hoc send."""
import json
import os
import tempfile
import unittest

from wechat_muse_bridge.resilience import claim_supplement


class ClaimSupplementTests(unittest.TestCase):
    def test_first_claim_wins_second_refused(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertTrue(claim_supplement(d, "7536754186493686920", "答非所问"))
            self.assertFalse(claim_supplement(d, "7536754186493686920", "答非所问"))
            rec = json.load(open(os.path.join(d, "7536754186493686920.json"),
                                 encoding="utf-8"))
            self.assertEqual(rec["reason"], "答非所问")
            self.assertEqual(rec["message_id"], "7536754186493686920")

    def test_claim_record_carries_trace_fields(self):
        # LOP-070 residual: the claim record is the audit trail for
        # the supplement; it must carry message_id, reason and time
        # so quality/privacy review can locate the sent supplement.
        with tempfile.TemporaryDirectory() as d:
            claim_supplement(d, "7536780948925649288", "seq58首答答非所问")
            rec = json.load(open(os.path.join(d, "7536780948925649288.json"),
                                 encoding="utf-8"))
            self.assertEqual(rec["message_id"], "7536780948925649288")
            self.assertEqual(rec["reason"], "seq58首答答非所问")
            self.assertGreater(rec["claimed_at"], 0)
            claim_supplement(d, "999", "r", "补发全文示例")
            rec2 = json.load(open(os.path.join(d, "999.json"), encoding="utf-8"))
            self.assertEqual(rec2["text"], "补发全文示例")

    def test_distinct_inbounds_claim_independently(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertTrue(claim_supplement(d, "111", "内部措辞"))
            self.assertTrue(claim_supplement(d, "222", "内部措辞"))


if __name__ == "__main__":
    unittest.main()
