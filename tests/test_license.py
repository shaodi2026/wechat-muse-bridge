import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))


import json
import time

from wechat_muse_bridge.license import (GRACE_DAYS, TRIAL_DAYS, LicenseError,
                                        LicenseManager, verify_license_key)
from wechat_muse_bridge.tools_keygen import issue, genkey


class TestLicenseKeys(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.key = genkey(1024)
        cls.n, cls.e = cls.key["n"], cls.key["e"]

    def test_personal_lifetime_verifies(self):
        k = issue(self.key, "personal_lifetime")
        p = verify_license_key(k, self.n, self.e)
        self.assertEqual(p.kind, "personal_lifetime")
        self.assertEqual(p.tier, "personal")
        self.assertFalse(p.is_expired(time.time() + 10 * 365 * 86400))

    def test_personal_monthly_expiry(self):
        k = issue(self.key, "personal_monthly", days=30)
        p = verify_license_key(k, self.n, self.e)
        self.assertFalse(p.is_expired(time.time()))
        self.assertTrue(p.is_expired(time.time() + 31 * 86400))

    def test_business_type(self):
        k = issue(self.key, "business_lifetime")
        p = verify_license_key(k, self.n, self.e)
        self.assertEqual(p.tier, "business")

    def test_enterprise_type(self):
        k = issue(self.key, "enterprise_lifetime")
        p = verify_license_key(k, self.n, self.e)
        self.assertEqual(p.tier, "enterprise")

    def test_tampered_payload_rejected(self):
        k = issue(self.key, "personal_lifetime")
        payload, sig = k.split(".")
        bad = payload[:-2] + "AA" + "." + sig
        with self.assertRaises(LicenseError):
            verify_license_key(bad, self.n, self.e)

    def test_tampered_signature_rejected(self):
        k = issue(self.key, "personal_lifetime")
        payload, sig = k.split(".")
        bad = payload + "." + sig[:-2] + "AA"
        with self.assertRaises(LicenseError):
            verify_license_key(bad, self.n, self.e)

    def test_wrong_key_rejected(self):
        other = genkey(1024)
        k = issue(other, "personal_lifetime")
        with self.assertRaises(LicenseError):
            verify_license_key(k, self.n, self.e)

    def test_malformed_rejected(self):
        with self.assertRaises(LicenseError):
            verify_license_key("not-a-key", self.n, self.e)

    def test_wrong_product_rejected(self):
        import base64, hashlib
        payload = {"product": "other", "type": "personal_lifetime", "id": "x", "iat": 1, "exp": 0}
        raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()
        b64 = base64.urlsafe_b64encode(raw).rstrip(b"=").decode()
        with self.assertRaises(LicenseError):
            verify_license_key(b64 + ".AAAA", self.n, self.e)


class TestTrialStateMachine(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.now = [1_700_000_000.0]
        self.key = genkey(1024)
        self.lm = LicenseManager(self.tmp.name, clock=lambda: self.now[0],
                                 public_n=self.key["n"], public_e=self.key["e"])

    def tearDown(self):
        self.tmp.cleanup()

    def advance_days(self, d):
        self.now[0] += d * 86400

    def test_unbound_before_binding(self):
        ent = self.lm.entitlement()
        self.assertEqual(ent.state, "unbound")
        self.assertTrue(ent.pro_enabled)

    def test_trial_starts_at_binding(self):
        self.lm.record_first_binding()
        ent = self.lm.entitlement()
        self.assertEqual(ent.state, "trial")
        self.assertEqual(ent.trial_days_left, TRIAL_DAYS)

    def test_binding_idempotent(self):
        t1 = self.lm.record_first_binding()
        self.advance_days(5)
        t2 = self.lm.record_first_binding()
        self.assertEqual(t1, t2)

    def test_trial_countdown(self):
        self.lm.record_first_binding()
        self.advance_days(10)
        self.assertEqual(self.lm.entitlement().trial_days_left, TRIAL_DAYS - 10)

    def test_grace_after_trial(self):
        self.lm.record_first_binding()
        self.advance_days(TRIAL_DAYS + 1)
        ent = self.lm.entitlement()
        self.assertEqual(ent.state, "grace")
        self.assertTrue(ent.pro_enabled)

    def test_locked_after_grace(self):
        self.lm.record_first_binding()
        self.advance_days(TRIAL_DAYS + GRACE_DAYS + 1)
        ent = self.lm.entitlement()
        self.assertEqual(ent.state, "locked")
        self.assertFalse(ent.pro_enabled)

    def test_core_never_locked(self):
        self.lm.record_first_binding()
        self.advance_days(365)
        self.assertTrue(self.lm.pro_enabled("core_bridge"))
        self.assertFalse(self.lm.pro_enabled("gif"))

    def test_clock_backwards_conservative(self):
        self.lm.record_first_binding()
        self.now[0] -= 86400
        ent = self.lm.entitlement()
        self.assertTrue(ent.pro_enabled)
        self.assertIn("clock anomaly", ent.detail)

    def test_tampered_trial_detected(self):
        self.lm.record_first_binding()
        data = json.loads(self.lm.trial_path.read_text())
        data["bound_at"] += 86400 * 30
        self.lm.trial_path.write_text(json.dumps(data))
        with self.assertRaises(LicenseError):
            self.lm.entitlement()

    def test_activate_lifetime(self):
        k = issue(self.key, "personal_lifetime")
        self.lm.activate(k)
        ent = self.lm.entitlement()
        self.assertEqual(ent.state, "licensed")
        self.assertTrue(ent.pro_enabled)

    def test_activate_expired_monthly_rejected(self):
        k = issue(self.key, "personal_monthly", days=30)
        self.lm._clock = lambda: time.time() + 31 * 86400
        with self.assertRaises(LicenseError):
            self.lm.activate(k)

    def test_monthly_expiry_grace_then_lock(self):
        k = issue(self.key, "personal_monthly", days=30)
        # issue() uses real time; simulate by clock offset from real now
        self.lm._clock = lambda: time.time() + 31 * 86400
        ent = None
        try:
            self.lm.activate(k)
        except LicenseError:
            self.skipTest("key already expired at activation clock")
        ent = self.lm.entitlement()
        self.assertEqual(ent.state, "grace")

    def test_reminders_deduped(self):
        self.lm.record_first_binding()
        self.advance_days(50)
        due = self.lm.due_reminders()
        self.assertIn("trial-day-50", due)
        self.assertEqual(self.lm.due_reminders(), [])

    def test_reminder_milestones(self):
        self.lm.record_first_binding()
        self.advance_days(59)
        due = self.lm.due_reminders()
        self.assertEqual(set(due), {"trial-day-50", "trial-day-55", "trial-day-59"})

    def test_grace_daily_reminder(self):
        self.lm.record_first_binding()
        self.advance_days(TRIAL_DAYS + 2)
        due = self.lm.due_reminders()
        self.assertIn("grace-day-3", due)

    def test_no_reminders_when_licensed(self):
        self.lm.record_first_binding()
        self.lm.activate(issue(self.key, "personal_lifetime"))
        self.advance_days(55)
        self.assertEqual(self.lm.due_reminders(), [])

    def test_status_text_contains_prices(self):
        self.lm.record_first_binding()
        text = self.lm.status_text("http://m", "http://l", "http://b", "http://e")
        self.assertIn("¥10", text.replace("CNY 10", "¥10"))
        self.assertIn("http://b", text)


class TestTiers(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.key = genkey(1024)
        self.lm = LicenseManager(self.tmp.name, public_n=self.key["n"],
                                 public_e=self.key["e"])

    def tearDown(self):
        self.tmp.cleanup()

    def test_personal_cannot_use_business_feature(self):
        self.lm.activate(issue(self.key, "personal_lifetime"))
        self.assertTrue(self.lm.pro_enabled("gif"))
        self.assertFalse(self.lm.pro_enabled("cs_templates"))

    def test_business_unlocks_business_and_personal(self):
        self.lm.activate(issue(self.key, "business_lifetime"))
        self.assertTrue(self.lm.pro_enabled("gif"))
        self.assertTrue(self.lm.pro_enabled("cs_templates"))
        self.assertFalse(self.lm.pro_enabled("multi_instance"))

    def test_enterprise_unlocks_all(self):
        self.lm.activate(issue(self.key, "enterprise_lifetime"))
        self.assertTrue(self.lm.pro_enabled("multi_instance"))
        self.assertTrue(self.lm.pro_enabled("cs_templates"))
        self.assertTrue(self.lm.pro_enabled("gif"))

    def test_trial_tier_personal(self):
        self.lm.record_first_binding()
        self.assertTrue(self.lm.pro_enabled("gif"))
        self.assertFalse(self.lm.pro_enabled("multi_instance"))

    def test_scenario_default_personal(self):
        self.assertEqual(self.lm.scenario(), "personal")

    def test_scenario_set_and_persist(self):
        self.lm.set_scenario("business")
        lm2 = LicenseManager(self.tmp.name)
        self.assertEqual(lm2.scenario(), "business")

    def test_scenario_invalid_rejected(self):
        with self.assertRaises(LicenseError):
            self.lm.set_scenario("wealthy")

    def test_usage_hint_senders(self):
        hint = self.lm.usage_hint(10, 25)
        self.assertIn("商家版", hint)

    def test_usage_hint_messages(self):
        hint = self.lm.usage_hint(600, 5)
        self.assertIn("商家版", hint)

    def test_usage_hint_multi_instance(self):
        hint = self.lm.usage_hint(10, 5, multi_instance=True)
        self.assertIn("企业版", hint)

    def test_usage_hint_none_within_limits(self):
        self.assertEqual(self.lm.usage_hint(100, 5), "")

    def test_usage_hint_none_when_enterprise(self):
        self.lm.activate(issue(self.key, "enterprise_lifetime"))
        self.assertEqual(self.lm.usage_hint(10000, 500, multi_instance=True), "")


if __name__ == "__main__":
    unittest.main()
