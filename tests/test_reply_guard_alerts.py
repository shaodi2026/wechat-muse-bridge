"""Reply-guard coverage alerts are rate-limited (v1.8.38).

Regression: the 10s scan loop re-alerted the same stale pending
item every cycle, flooding reply-guard.log (332KB of identical
lines on 2026-12-11) and burying real signals.
"""
import importlib.util
import json
import os
import tempfile
import time
import unittest

TOOLS = os.path.join(os.path.dirname(__file__), "..", "tools", "wmb_reply_guard.py")


def load_guard():
    spec = importlib.util.spec_from_file_location("wmb_reply_guard", TOOLS)
    g = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(g)
    return g


class TestAlertRateLimit(unittest.TestCase):
    def setUp(self):
        self.g = load_guard()
        self.tmp = tempfile.mkdtemp()
        self.g.HOME = self.tmp
        self.g.LOG = os.path.join(self.tmp, "guard.log")
        self.now = time.time()
        json.dump([{"customer": "c1", "queued_at": self.now - 3600}],
                  open(os.path.join(self.tmp, "pending_text.json"), "w"))
        json.dump({"case1": {"status": "processing", "created_at": self.now - 3600,
                             "promised_minutes": 2, "task": "t"}},
                  open(os.path.join(self.tmp, "cases.json"), "w"))

    def alert_lines(self, needle):
        if not os.path.exists(self.g.LOG):
            return []
        return [l for l in open(self.g.LOG).read().splitlines() if needle in l]

    def test_stale_alert_once_per_interval(self):
        self.g.scan_coverage(self.now)
        self.g.scan_coverage(self.now + 10)
        self.g.scan_coverage(self.now + 20)
        self.assertEqual(len(self.alert_lines("pending_text stale")), 1)
        self.assertEqual(len(self.alert_lines("case overdue")), 1)

    def test_alert_repeats_after_interval(self):
        self.g.scan_coverage(self.now)
        self.g.scan_coverage(self.now + self.g.ALERT_INTERVAL_S + 1)
        self.assertEqual(len(self.alert_lines("pending_text stale")), 2)

    def test_fresh_pending_never_alerts(self):
        json.dump([{"customer": "c2", "queued_at": self.now - 10}],
                  open(os.path.join(self.tmp, "pending_text.json"), "w"))
        json.dump({}, open(os.path.join(self.tmp, "cases.json"), "w"))
        self.g.scan_coverage(self.now)
        self.assertEqual(self.alert_lines("stale"), [])


if __name__ == "__main__":
    unittest.main()
