import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))


import time

from wechat_muse_bridge.plugins.social import FriendRequest, SocialManager


class TestSocial(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.now = [time.mktime((2026, 12, 10, 12, 0, 0, 0, 0, -1))]
        self.sm = SocialManager(self.tmp.name, clock=lambda: self.now[0])

    def tearDown(self):
        self.tmp.cleanup()

    def test_auto_accept_with_welcome(self):
        r = self.sm.handle_friend_request(FriendRequest("new1", "你好"))
        self.assertTrue(r["accepted"])
        self.assertTrue(r["welcome"])

    def test_new_friend_pending_not_approved(self):
        self.sm.handle_friend_request(FriendRequest("new1"))
        self.assertFalse(self.sm.is_approved_friend("new1"))
        self.assertIn("new1", self.sm.pending_friends())

    def test_approve_friend(self):
        self.sm.handle_friend_request(FriendRequest("new1"))
        self.assertTrue(self.sm.approve_friend("new1"))
        self.assertTrue(self.sm.is_approved_friend("new1"))

    def test_blocked_friend_request_rejected(self):
        self.sm.block("bad")
        r = self.sm.handle_friend_request(FriendRequest("bad"))
        self.assertFalse(r["accepted"])

    def test_manual_mode_no_auto_accept(self):
        sm = SocialManager(self.tmp.name, auto_accept=False)
        r = sm.handle_friend_request(FriendRequest("n"))
        self.assertFalse(r["accepted"])
        self.assertEqual(r["reason"], "manual")

    def test_repeat_request_counts(self):
        self.sm.handle_friend_request(FriendRequest("n"))
        self.sm.handle_friend_request(FriendRequest("n"))
        self.assertEqual(self.sm.friends["n"]["requests"], 2)

    def test_qr_card_text(self):
        card = self.sm.qr_card_text(account_id="bot-1")
        self.assertIn("bot-1", card)
        self.assertIn("名片", card)

    def test_block_unblock(self):
        self.sm.block("x")
        self.assertTrue(self.sm.should_drop("x", "hi")[0])
        self.assertTrue(self.sm.unblock("x"))
        self.assertFalse(self.sm.should_drop("x", "hi")[0])

    def test_unblock_unknown_false(self):
        self.assertFalse(self.sm.unblock("ghost"))

    def test_mute_suppresses_notify(self):
        self.sm.mute("x")
        self.assertFalse(self.sm.should_notify("x"))
        self.sm.unmute("x")
        self.assertTrue(self.sm.should_notify("x"))

    def test_keyword_filter(self):
        self.sm.add_keyword("广告")
        drop, reason = self.sm.should_drop("u", "这是一条广告消息")
        self.assertTrue(drop)
        self.assertIn("广告", reason)

    def test_keyword_remove(self):
        self.sm.add_keyword("广告")
        self.assertTrue(self.sm.remove_keyword("广告"))
        self.assertFalse(self.sm.should_drop("u", "广告")[0])

    def test_quiet_hours_daytime(self):
        self.sm.set_quiet_hours(9, 18)
        self.assertTrue(self.sm.in_quiet_hours())  # clock at 12:00

    def test_quiet_hours_wrap_midnight(self):
        self.sm.set_quiet_hours(23, 8)
        self.assertFalse(self.sm.in_quiet_hours())  # 12:00 not in 23-8
        night = time.mktime((2026, 12, 10, 2, 0, 0, 0, 0, -1))
        self.assertTrue(self.sm.in_quiet_hours(night))

    def test_quiet_hours_invalid(self):
        with self.assertRaises(ValueError):
            self.sm.set_quiet_hours(24, 8)

    def test_quiet_suppresses_notify(self):
        self.sm.set_quiet_hours(9, 18)
        self.assertFalse(self.sm.should_notify("u"))

    def test_rules_summary(self):
        self.sm.block("x")
        s = self.sm.rules_summary()
        self.assertIn("x", s["blocked"])

    def test_persistence(self):
        self.sm.block("x")
        sm2 = SocialManager(self.tmp.name)
        self.assertIn("x", sm2.blocked)


if __name__ == "__main__":
    unittest.main()
