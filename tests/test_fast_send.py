"""Fast first-response send cap (seq63 regression, LOP-113 round).

seq63 first response took 23.0s: send_text's 30s retry budget let
one slow send blow the 3s first-response deadline. The fast path
must make ONE attempt under a 1.2s hard cap, then queue pending
text and return False quickly.
"""
import importlib.util
import json
import os
import tempfile
import time
import unittest

DAEMON = os.path.normpath(os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "wmb_daemon.py"))


@unittest.skipUnless(os.path.isfile(DAEMON), "deployment daemon script unavailable")
class FastSendTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location("wmb_daemon_fastsend", DAEMON)
        cls.d = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.d)

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="wmb-fastsend-")
        self.d.HOME = self.tmp
        self.lines = []
        self.d.log = lambda *a: self.lines.append(" ".join(str(x) for x in a))
        self._orig_call = self.d.call

    def tearDown(self):
        self.d.call = self._orig_call

    def test_fast_send_caps_hanging_call(self):
        def hang(path, payload, timeout=40):
            time.sleep(5)
            return {"ret": 0}
        self.d.call = hang
        t0 = time.time()
        ok = self.d.send_text("cust@im.wechat", "首响测试", "ctx", fast=True)
        elapsed = time.time() - t0
        self.assertFalse(ok)
        self.assertLess(elapsed, 2.5)
        pending = json.load(open(os.path.join(self.tmp, "pending_text.json")))
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0]["text"], "首响测试")

    def test_fast_send_success_quick(self):
        self.d.call = lambda path, payload, timeout=40: {"ret": 0}
        t0 = time.time()
        ok = self.d.send_text("cust@im.wechat", "首响测试", "ctx", fast=True)
        self.assertTrue(ok)
        self.assertLess(time.time() - t0, 1.0)

    def test_fast_send_failure_queues_once(self):
        def boom(path, payload, timeout=40):
            raise ConnectionError("remote closed")
        self.d.call = boom
        ok = self.d.send_text("cust@im.wechat", "首响测试", "ctx", fast=True)
        self.assertFalse(ok)
        pending = json.load(open(os.path.join(self.tmp, "pending_text.json")))
        self.assertEqual(len(pending), 1)


if __name__ == "__main__":
    unittest.main()
