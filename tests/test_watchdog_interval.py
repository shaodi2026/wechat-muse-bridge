"""Injection tests for the watchdog round-interval ALERT (LOP-113).

2026-12-11: round299 (12:00) to round300 (13:55) gap was 115
minutes (scheduling coalescing); inside that gap the daemon and
guard died silently at ~13:31 and were only found 23 minutes
later. A round whose predecessor line is >15 minutes old must
write an ALERT round-interval line before anything else.

Also covered: died-without-exit-line inference. That branch lives
in the real restart path (no WMB_RESTART_CMD), so it is asserted
statically against the script text plus the exitlog unit tests.
"""
import os
import shutil
import subprocess
import tempfile
import time
import unittest
from datetime import datetime, timedelta

WATCHDOG = os.path.normpath(os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "wmb_watchdog.sh"))


def ts(seconds_ago):
    # Rounds log lines are written by the cron worker in CST; the
    # watchdog parses them as Asia/Shanghai (round312 TZ fix).
    from zoneinfo import ZoneInfo
    now = datetime.now(ZoneInfo("Asia/Shanghai"))
    return (now - timedelta(seconds=seconds_ago)).strftime("%Y-%m-%d %H:%M:%S")


@unittest.skipUnless(os.path.isfile(WATCHDOG) and shutil.which("flock") and shutil.which("bash"),
                     "watchdog script or flock/bash unavailable")
class WatchdogIntervalTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="wmb-watchdog-interval-")
        self.hb = os.path.join(self.dir, "heartbeat.txt")
        self.log = os.path.join(self.dir, "watchdog.log")
        self.lock = os.path.join(self.dir, "watchdog.lock")
        self.rounds = os.path.join(self.dir, "watchdog-rounds.log")
        self.alive_flag = os.path.join(self.dir, "alive.flag")
        self.marker = os.path.join(self.dir, "restart-ran.marker")
        open(self.alive_flag, "w").write("1")
        open(self.hb, "w").write(str(int(time.time())))  # healthy: no restart

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def run_watchdog(self, now_epoch=None):
        env = dict(os.environ)
        if now_epoch is not None:
            env["WMB_NOW_EPOCH"] = str(now_epoch)
        env.update({
            "WMB_HB": self.hb,
            "WMB_LOG": self.log,
            "WMB_LOCK": self.lock,
            "WMB_ROUNDS_LOG": self.rounds,
            "WMB_ROUND_ALERT_STATE": os.path.join(self.dir, "round-alert.state"),
            "WMB_BRIDGE_HOME": self.dir,
            "WMB_HEALTH_FIVE": os.path.join(self.dir, "health-five.log"),
            "WMB_EXT_LOG": os.path.join(self.dir, "external-starts.log"),
            "WMB_EXT_SEEN": os.path.join(self.dir, "external-starts.seen"),
            "WMB_GUARD_HB": os.path.join(self.dir, "guard-hb.txt"),
            "WMB_DAEMON_LOG": os.path.join(self.dir, "no-daemon.log"),
            "WMB_ALIVE_CMD": f"test -f {self.alive_flag}",
            "WMB_RESTART_CMD": f"touch {self.marker}",
            "WMB_GRACE_SECONDS": "0",
        })
        return subprocess.run(["bash", WATCHDOG], env=env,
                              capture_output=True, text=True, timeout=60)

    def log_text(self):
        if not os.path.isfile(self.log):
            return ""
        return open(self.log).read()

    def seed_rounds(self, seconds_ago):
        with open(self.rounds, "w") as f:
            f.write(f"{ts(seconds_ago)} CST round=1 hb_age_s=3 inbox=1 replied=1\n")

    def test_gap_over_900s_alerts(self):
        self.seed_rounds(3600)
        result = self.run_watchdog()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("ALERT round-interval gap_s=", self.log_text())
        self.assertFalse(os.path.exists(self.marker))  # healthy hb: no restart

    def test_first_read_line_does_not_mask_gap(self):
        # round306 regression: the cron worker writes this round's
        # first-read line before invoking the watchdog; comparing
        # against that fresh line hid a real 1084s gap.
        with open(self.rounds, "w") as f:
            f.write(f"{ts(3600)} CST round=1 hb_age_s=3 inbox=1 replied=1\n")
            f.write(f"{ts(5)} CST round=2_first_read hb_age_s=3 inbox=1 replied=1\n")
        result = self.run_watchdog()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("ALERT round-interval gap_s=", self.log_text())

    def test_gap_under_900s_silent(self):
        self.seed_rounds(180)
        result = self.run_watchdog()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("ALERT round-interval", self.log_text())

    def test_missing_rounds_log_silent(self):
        result = self.run_watchdog()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("ALERT round-interval", self.log_text())

    def test_gap_alert_rate_limited_per_round(self):
        # 2026-12-12 daily patrol: the supervisor invokes the
        # watchdog every ~30s, so the gap alert repeated on every
        # invocation (287 identical lines). Same last_round must
        # alert at most once per 600s, then alert again.
        self.seed_rounds(3600)
        now = int(time.time())
        self.assertEqual(self.run_watchdog(now).returncode, 0)
        self.assertEqual(self.run_watchdog(now + 30).returncode, 0)
        self.assertEqual(self.log_text().count("ALERT round-interval"), 1)
        self.assertEqual(self.run_watchdog(now + 601).returncode, 0)
        self.assertEqual(self.log_text().count("ALERT round-interval"), 2)

    def test_died_without_exit_line_branch_present(self):
        src = open(WATCHDOG).read()
        self.assertIn("daemon died without exit line", src)
        self.assertIn("daemon exit reason=", src)


if __name__ == "__main__":
    unittest.main()
