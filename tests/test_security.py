import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))


import json
import os
import stat

from wechat_muse_bridge.security import (AccessControl, AuditLog, SecurityError,
                                         SessionStore)


class TestSessionStore(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = SessionStore(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_save_load_roundtrip(self):
        self.store.save("tok", "https://x", "bot1")
        d = self.store.load()
        self.assertEqual(d["bot_token"], "tok")
        self.assertEqual(d["account_id"], "bot1")

    def test_permissions_0600(self):
        self.store.save("tok", "https://x", "bot1")
        mode = stat.S_IMODE(os.stat(self.store.path).st_mode)
        self.assertEqual(mode, 0o600)
        self.assertTrue(self.store.permissions_ok())

    def test_empty_token_rejected(self):
        with self.assertRaises(SecurityError):
            self.store.save("", "https://x", "bot1")

    def test_load_missing_returns_none(self):
        self.assertIsNone(self.store.load())

    def test_clear(self):
        self.store.save("tok", "https://x", "bot1")
        self.store.clear()
        self.assertIsNone(self.store.load())

    def test_corrupt_file_returns_none(self):
        self.store.path.write_text("not json", encoding="utf-8")
        self.assertIsNone(self.store.load())


class TestAccessControl(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.now = [1000.0]
        self.ac = AccessControl(self.tmp.name, clock=lambda: self.now[0])

    def tearDown(self):
        self.tmp.cleanup()

    def test_default_public(self):
        # Reply policy v1.1.0: strangers are public users by default.
        self.assertEqual(self.ac.decide("stranger"), "public")

    def test_strict_mode_denies(self):
        self.ac.set_strict_mode(True)
        self.assertEqual(self.ac.decide("stranger"), "deny")
        self.assertIn("stranger", self.ac.pending)

    def test_unknown_recorded_pending(self):
        self.ac.decide("stranger")
        self.assertIn("stranger", self.ac.pending)
        self.assertEqual(self.ac.pending["stranger"]["count"], 1)

    def test_pending_count_increments(self):
        self.ac.decide("s")
        self.ac.decide("s")
        self.assertEqual(self.ac.pending["s"]["count"], 2)

    def test_bind_first_sender_becomes_owner(self):
        self.ac.open_bind_window(600)
        self.assertEqual(self.ac.decide("alice"), "bind")
        self.assertEqual(self.ac.owner, "alice")
        self.assertTrue(self.ac.is_allowed("alice"))

    def test_second_sender_not_owner(self):
        self.ac.open_bind_window(600)
        self.ac.decide("alice")
        self.assertEqual(self.ac.decide("bob"), "public")
        self.assertNotEqual(self.ac.owner, "bob")

    def test_bind_window_expires(self):
        self.ac.open_bind_window(10)
        self.now[0] += 11
        self.assertEqual(self.ac.decide("alice"), "public")
        self.assertEqual(self.ac.owner, "")

    def test_owner_allowed_after_bind(self):
        self.ac.open_bind_window(600)
        self.ac.decide("alice")
        self.assertEqual(self.ac.decide("alice"), "allow")

    def test_approve_pending(self):
        self.ac.decide("bob")
        self.assertTrue(self.ac.approve("bob"))
        self.assertTrue(self.ac.is_allowed("bob"))
        self.assertNotIn("bob", self.ac.pending)

    def test_approve_twice_false(self):
        self.ac.decide("bob")
        self.ac.approve("bob")
        self.assertFalse(self.ac.approve("bob"))

    def test_revoke(self):
        self.ac.decide("bob")
        self.ac.approve("bob")
        self.assertTrue(self.ac.revoke("bob"))
        self.assertFalse(self.ac.is_allowed("bob"))

    def test_revoke_owner_raises(self):
        self.ac.open_bind_window(600)
        self.ac.decide("alice")
        with self.assertRaises(SecurityError):
            self.ac.revoke("alice")

    def test_persistence(self):
        self.ac.open_bind_window(600)
        self.ac.decide("alice")
        ac2 = AccessControl(self.tmp.name, clock=lambda: self.now[0])
        self.assertEqual(ac2.owner, "alice")
        self.assertTrue(ac2.is_allowed("alice"))


class TestAuditLog(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.audit = AuditLog(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_record_and_tail(self):
        self.audit.record("in", "u1", "hello")
        rows = self.audit.tail()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["dir"], "in")
        self.assertEqual(rows[0]["len"], 5)

    def test_no_plaintext_in_log(self):
        self.audit.record("in", "u1", "secret message body")
        raw = self.audit.path.read_text(encoding="utf-8")
        self.assertNotIn("secret message body", raw)

    def test_token_keys_filtered(self):
        self.audit.record("out", "u1", "hi", {"bot_token": "LEAK", "msg_id": "m1"})
        raw = self.audit.path.read_text(encoding="utf-8")
        self.assertNotIn("LEAK", raw)
        self.assertIn("m1", raw)

    def test_tail_empty(self):
        self.assertEqual(self.audit.tail(), [])

    def test_fingerprint_stable(self):
        self.audit.record("in", "u1", "same")
        self.audit.record("in", "u2", "same")
        rows = self.audit.tail()
        self.assertEqual(rows[0]["fp"], rows[1]["fp"])


if __name__ == "__main__":
    unittest.main()
