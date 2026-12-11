"""Missing-inbox robustness (self-test 2026-12-11).

The bridge self-test ran the deployment daemon in an isolated HOME
without an inbox/ directory: recent_texts() raised
FileNotFoundError, every text handler died, and customers would
have received only the first-response ack. Context prep must
never take the reply down with it. Also covers the image
download-failure branch: it must not ask the customer to resend
(user rule 2026-12-10) and must open a background-retry case.
"""
import importlib.util
import json
import os
import shutil
import tempfile
import unittest

DAEMON = os.path.normpath(os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "wmb_daemon.py"))
REAL_BRIDGE = os.path.expanduser("~/.wechat-muse-bridge")


@unittest.skipUnless(os.path.isfile(DAEMON) and os.path.isfile(
    os.path.join(REAL_BRIDGE, "session.json")), "deployment daemon/session unavailable")
class MissingInboxTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.home = tempfile.mkdtemp(prefix="wmb-noinbox-")
        bridge = os.path.join(cls.home, ".wechat-muse-bridge")
        os.makedirs(bridge)
        for n in ("session.json", "owner.json", "llm.env"):
            src = os.path.join(REAL_BRIDGE, n)
            if os.path.exists(src):
                shutil.copy(src, os.path.join(bridge, n))
        cls._old_home = os.environ.get("HOME")
        os.environ["HOME"] = cls.home
        spec = importlib.util.spec_from_file_location("wmb_daemon_noinbox", DAEMON)
        cls.d = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.d)
        cls.sent = []
        cls.d.send_text = lambda to, text, ctx, fast=False: (
            cls.sent.append(text), True)[1]

    @classmethod
    def tearDownClass(cls):
        if cls._old_home:
            os.environ["HOME"] = cls._old_home
        shutil.rmtree(cls.home, ignore_errors=True)

    def setUp(self):
        self.sent.clear()
        inbox = os.path.join(self.d.HOME, "inbox")
        if os.path.isdir(inbox):
            shutil.rmtree(inbox)

    def test_recent_texts_missing_inbox(self):
        self.assertEqual(self.d.recent_texts(self.d.OWNER), [])

    def test_latest_ctx_missing_inbox(self):
        self.assertEqual(self.d.latest_ctx(self.d.OWNER), "")

    def test_handle_text_survives_missing_inbox(self):
        msg = {"message_id": "noinbox-1", "from_user_id": self.d.OWNER,
               "context_token": "ctx",
               "item_list": [{"type": 1, "text_item": {"text": "这个服务多少钱一个月？"}}]}
        self.d.handle(msg)  # must not raise
        self.assertTrue(self.sent, "no reply produced without inbox dir")

    def test_image_download_failure_no_resend_ask(self):
        self.d.download = lambda item: None
        self.d.handle_image(self.d.OWNER, "ctx", {"aeskey": "x"}, "整理一下")
        self.assertTrue(self.sent)
        joined = "\n".join(self.sent)
        self.assertNotIn("重新发", joined)
        self.assertNotIn("没收到完整", joined)
        cases = self.d.STORE.open_cases(self.d.OWNER)
        self.assertTrue(any(c.task == "image-retry" for c in cases))


if __name__ == "__main__":
    unittest.main()
