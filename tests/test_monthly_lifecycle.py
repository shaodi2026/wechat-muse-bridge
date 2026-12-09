import os
import random
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from wechat_muse_bridge.license import (GRACE_DAYS, MONTHLY_REMINDER_DAYS_BEFORE,
                                        UPGRADE_PROMPT_COOLDOWN_SECONDS,
                                        LicenseManager, verify_license_key)
from wechat_muse_bridge.tools_keygen import genkey, issue

DAY = 86400


class Clock:
    def __init__(self, t=1_800_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


class MonthlyBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.key = genkey(1024)
        cls.n, cls.e = cls.key["n"], cls.key["e"]

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.clock = Clock()
        self.mgr = LicenseManager(self.dir, clock=self.clock,
                                  public_n=self.n, public_e=self.e)

    def activate_monthly(self, days=30):
        k = issue(self.key, "personal_monthly", days=days)
        payload = verify_license_key(k, self.n, self.e)
        # Drive the injected clock relative to the key's real expiry.
        self.clock.t = payload.expires_at - days * DAY
        self.mgr.activate(k)
        return payload


class TestMonthlyReminders(MonthlyBase):
    def test_no_reminder_far_from_expiry(self):
        p = self.activate_monthly()
        self.clock.t = p.expires_at - 10 * DAY
        self.assertEqual(self.mgr.due_reminders(), [])

    def test_minus3_and_minus1_each_once(self):
        p = self.activate_monthly()
        self.clock.t = p.expires_at - 3 * DAY + 60
        due = self.mgr.due_reminders()
        self.assertEqual(len(due), 1)
        self.assertTrue(due[0].endswith("minus3"))
        self.assertEqual(self.mgr.due_reminders(), [])  # deduped
        self.clock.t = p.expires_at - 1 * DAY + 60
        due = self.mgr.due_reminders()
        self.assertEqual(len(due), 1)
        self.assertTrue(due[0].endswith("minus1"))
        self.assertEqual(self.mgr.due_reminders(), [])

    def test_jump_straight_to_minus1_fires_both(self):
        p = self.activate_monthly()
        self.clock.t = p.expires_at - 12 * 3600
        due = self.mgr.due_reminders()
        self.assertEqual(len(due), 2)

    def test_grace_daily_then_locked_notice(self):
        p = self.activate_monthly()
        self.clock.t = p.expires_at + 3600
        due = self.mgr.due_reminders()
        # Catch-up: both pre-expiry milestones + grace day 1.
        self.assertEqual(len(due), 3)
        grace = [d for d in due if "monthly-grace" in d]
        self.assertEqual(len(grace), 1)
        self.assertTrue(grace[0].endswith("day-1"))
        self.clock.t = p.expires_at + 2 * DAY + 3600
        due = self.mgr.due_reminders()
        self.assertTrue(due[0].endswith("day-3"))
        self.clock.t = p.expires_at + (GRACE_DAYS + 1) * DAY
        due = self.mgr.due_reminders()
        self.assertEqual(len(due), 1)
        self.assertIn("monthly-locked", due[0])
        self.assertEqual(self.mgr.due_reminders(), [])

    def test_lifetime_has_no_reminders(self):
        k = issue(self.key, "personal_lifetime")
        self.mgr.activate(k)
        self.clock.t += 400 * DAY
        self.assertEqual(self.mgr.due_reminders(), [])

    def test_reminder_texts_carry_links_and_activate(self):
        p = self.activate_monthly()
        self.clock.t = p.expires_at - 2 * DAY
        key = self.mgr.due_reminders()[0]
        text = self.mgr.reminder_text(key, pay_url_monthly="https://pay.example/m")
        self.assertIn("https://pay.example/m", text)
        self.assertIn("license activate", text)
        self.assertIn("3 天后到期", text)
        self.clock.t = p.expires_at + (GRACE_DAYS + 2) * DAY
        key = self.mgr.due_reminders()[0]
        text = self.mgr.reminder_text(key)
        self.assertIn("已自动锁定", text)
        self.assertIn("核心桥接", text)

    def test_randomized_schedule_matches_oracle(self):
        rng = random.Random(20261210)
        for _ in range(40):
            self.setUp()
            p = self.activate_monthly(days=rng.choice([7, 30, 90]))
            exp = p.expires_at
            fired = []
            t = exp - 5 * DAY
            while t < exp + 10 * DAY:
                t += rng.uniform(3600, 2 * DAY)
                self.clock.t = t
                fired.extend(self.mgr.due_reminders())
            self.assertEqual(len(fired), len(set(fired)), "duplicate reminder")
            for d in MONTHLY_REMINDER_DAYS_BEFORE:
                self.assertTrue(any(f.endswith(f"minus{d}") for f in fired),
                                f"missing minus{d} in {fired}")
            self.assertTrue(any("monthly-locked" in f for f in fired))


class TestGraceLockRenew(MonthlyBase):
    def test_state_machine(self):
        p = self.activate_monthly()
        self.clock.t = p.expires_at - DAY
        ent = self.mgr.entitlement()
        self.assertEqual((ent.state, ent.pro_enabled), ("licensed", True))
        self.clock.t = p.expires_at + DAY
        ent = self.mgr.entitlement()
        self.assertEqual((ent.state, ent.pro_enabled), ("grace", True))
        self.clock.t = p.expires_at + (GRACE_DAYS + 1) * DAY
        ent = self.mgr.entitlement()
        self.assertEqual((ent.state, ent.pro_enabled), ("locked", False))
        # Core features never lock.
        self.assertTrue(self.mgr.pro_enabled("chat"))
        self.assertFalse(self.mgr.pro_enabled("clean_csv"))

    def test_renewal_restores_without_reinstall(self):
        p = self.activate_monthly()
        self.clock.t = p.expires_at + (GRACE_DAYS + 5) * DAY
        self.assertFalse(self.mgr.entitlement().pro_enabled)
        # Renewal key issued later has a later expiry; align clock to it.
        k2 = issue(self.key, "personal_monthly", days=30)
        p2 = verify_license_key(k2, self.n, self.e)
        self.clock.t = p2.expires_at - 29 * DAY
        self.mgr.activate(k2)
        ent = self.mgr.entitlement()
        self.assertEqual((ent.state, ent.pro_enabled), ("licensed", True))
        self.assertTrue(self.mgr.pro_enabled("clean_csv"))

    def test_renewed_key_gets_fresh_reminder_schedule(self):
        p = self.activate_monthly()
        self.clock.t = p.expires_at - 2 * DAY
        self.assertEqual(len(self.mgr.due_reminders()), 1)
        k2 = issue(self.key, "personal_monthly", days=30)
        p2 = verify_license_key(k2, self.n, self.e)
        self.clock.t = p2.expires_at - 2 * DAY
        self.mgr.activate(k2)
        due = self.mgr.due_reminders()
        self.assertEqual(len(due), 1)
        self.assertTrue(due[0].endswith("minus3"))


class TestUpgradePrompt(MonthlyBase):
    def lock_pro(self):
        p = self.activate_monthly()
        self.clock.t = p.expires_at + (GRACE_DAYS + 1) * DAY
        return p

    def test_locked_feature_card_contents(self):
        self.lock_pro()
        card = self.mgr.upgrade_prompt(feature="clean_csv",
                                       pay_url_monthly="https://pay.example/m",
                                       pay_url_lifetime="https://pay.example/l")
        self.assertIn("升级提示", card)
        self.assertIn("当前档位", card)
        self.assertIn("个人版", card)
        self.assertIn("https://pay.example/m", card)
        self.assertIn("license activate", card)

    def test_prompt_throttled_24h_per_category(self):
        self.lock_pro()
        first = self.mgr.upgrade_prompt(feature="clean_csv")
        self.assertTrue(first)
        self.clock.t += 3600
        self.assertEqual(self.mgr.upgrade_prompt(feature="clean_csv"), "")
        # Different category still prompts.
        self.assertTrue(self.mgr.upgrade_prompt(feature="gif"))
        self.clock.t += UPGRADE_PROMPT_COOLDOWN_SECONDS
        self.assertTrue(self.mgr.upgrade_prompt(feature="clean_csv"))

    def test_no_prompt_when_unlocked_and_under_thresholds(self):
        self.activate_monthly()
        self.assertEqual(self.mgr.upgrade_prompt(feature="clean_csv"), "")
        self.assertEqual(self.mgr.upgrade_prompt(daily_messages=100,
                                                 sender_count=5), "")

    def test_usage_threshold_prompts_business(self):
        self.activate_monthly()
        card = self.mgr.upgrade_prompt(daily_messages=501,
                                       pay_url_business="https://pay.example/b")
        self.assertIn("商家版", card)
        self.assertIn("https://pay.example/b", card)
        card = self.mgr.upgrade_prompt(sender_count=21)
        self.assertIn("商家版", card)

    def test_multi_instance_prompts_enterprise(self):
        self.activate_monthly()
        card = self.mgr.upgrade_prompt(multi_instance=True,
                                       pay_url_enterprise="https://pay.example/e")
        self.assertIn("企业版", card)
        self.assertIn("https://pay.example/e", card)

    def test_randomized_prompt_oracle(self):
        rng = random.Random(99)
        self.lock_pro()
        last = {}
        for _ in range(60):
            self.clock.t += rng.uniform(0, 2 * DAY)
            feature = rng.choice(["clean_csv", "gif", "invoice"])
            got = self.mgr.upgrade_prompt(feature=feature)
            cat = f"locked:{feature}"
            expect = (self.clock.t - last.get(cat, -10**18)
                      >= UPGRADE_PROMPT_COOLDOWN_SECONDS)
            self.assertEqual(bool(got), expect, f"t={self.clock.t} {cat}")
            if got:
                last[cat] = self.clock.t


if __name__ == "__main__":
    unittest.main()
