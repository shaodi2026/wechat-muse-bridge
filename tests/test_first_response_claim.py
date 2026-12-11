"""First-response claim/language/topic-gate tests (self-test
2026-12-11 round 2).

S12: the first-response ack landed AFTER the substantive answer
(both sends in flight, ordering inverted). S8: English customers
got a Chinese ack. S2: a generic greeting draft answered a
model-privacy question. Fixes: atomic send-slot claim, language-
matched ack, keyword-overlap draft gate.
"""
import importlib.util
import os
import shutil
import tempfile
import unittest

DAEMON = os.path.normpath(os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "wmb_daemon.py"))
REAL_BRIDGE = os.path.expanduser("~/.wechat-muse-bridge")


@unittest.skipUnless(os.path.isfile(DAEMON) and os.path.isfile(
    os.path.join(REAL_BRIDGE, "session.json")), "deployment daemon/session unavailable")
class FirstResponseClaimTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.home = tempfile.mkdtemp(prefix="wmb-claim-")
        bridge = os.path.join(cls.home, ".wechat-muse-bridge")
        os.makedirs(bridge)
        for n in ("session.json", "owner.json", "llm.env"):
            src = os.path.join(REAL_BRIDGE, n)
            if os.path.exists(src):
                shutil.copy(src, os.path.join(bridge, n))
        cls._old_home = os.environ.get("HOME")
        os.environ["HOME"] = cls.home
        spec = importlib.util.spec_from_file_location("wmb_daemon_claim", DAEMON)
        cls.d = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.d)

    @classmethod
    def tearDownClass(cls):
        if cls._old_home:
            os.environ["HOME"] = cls._old_home
        shutil.rmtree(cls.home, ignore_errors=True)

    def test_claim_exclusive(self):
        d = self.d
        self.assertTrue(d._claim_send("claim-1"))
        self.assertFalse(d._claim_send("claim-1"))  # already in flight
        d._release_send("claim-1")
        d.DISPATCHER.mark_replied("claim-1")
        self.assertFalse(d._claim_send("claim-1"))  # handler already replied

    def test_ack_language(self):
        d = self.d
        self.assertEqual(d._ack_language("Please help me with this table"), "en")
        self.assertEqual(d._ack_language("帮我处理这张表格"), "zh")
        self.assertEqual(d._ack_language(""), "zh")
        self.assertEqual(d._ack_language("OK 谢谢"), "zh")

    def test_dispatcher_duplicate_submit_deduped(self):
        from wechat_muse_bridge.concurrency import MessageDispatcher
        calls = []
        disp = MessageDispatcher(lambda m: calls.append(m["message_id"]),
                                 first_response=None, workers=2)
        msg = {"message_id": "dup-1", "from_user_id": "cust"}
        disp.submit(msg)
        disp.submit(msg)
        disp.shutdown(wait=True)
        self.assertEqual(calls, ["dup-1"])

    def test_draft_on_topic_gate(self):
        d = self.d
        q = "你是什么模型？后台有几个模型在轮换？"
        self.assertFalse(d._draft_on_topic("你好！请问有什么我可以帮您的？", q))
        self.assertTrue(d._draft_on_topic("收到，模型的问题我马上答复你。", q))
        self.assertTrue(d._draft_on_topic("你好！", "你好"))  # short msg skips gate
        self.assertTrue(d._draft_on_topic("Got it, checking your table now.",
                                          "Please clean my table data"))
        self.assertFalse(d._draft_on_topic("Hello, how can I help?",
                                           "Please clean my table data"))


if __name__ == "__main__":
    unittest.main()
