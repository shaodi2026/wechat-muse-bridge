"""Injection tests for the watchdog restart brake (LOP-051) and the
single-flight round lock (L029).

The watchdog under test is goals/muse-7/hidden_files/wmb_watchdog.sh.
Every run points HB/LOG/LOCK at a temp dir and replaces the liveness
probe and the kill+launch sequence with fakes (WMB_ALIVE_CMD /
WMB_RESTART_CMD), so the real daemon is never touched.

Cases:
(a) 2 restarts already inside the last hour + stale heartbeat:
    the brake must suppress the restart (restarted lines +0,
    "ALERT braked" lines +1, restart command never runs).
(b) 0 restarts inside the last hour (one older line outside the
    window) + stale heartbeat + fake live daemon: the normal
    restart path must fire (restart command runs, restarted +1).
(c) lock already held by another round: skip line +1, no restart.
(d) healthy heartbeat: no log lines at all.
(e) lock-fd leak guard (2026-12-10 13:23 CST incident): the daemon
    launch must close the single-flight lock fd 9 (9>&- on the
    launch invocation and os.close(9) inside the launcher), or the
    daemon inherits watchdog.lock and every later round skips.
(f) after a restart round the lock is free again (no leaked holder).
"""
import fcntl
import os
import re
import shutil
import subprocess
import tempfile
import time
import unittest
from datetime import datetime, timedelta

WATCHDOG = os.path.normpath(os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "wmb_watchdog.sh"))

RESTARTED_RE = re.compile(r"(^| )restarted( |$|\()")


def ts(seconds_ago):
    return (datetime.now() - timedelta(seconds=seconds_ago)).strftime("%Y-%m-%d %H:%M:%S")


@unittest.skipUnless(os.path.isfile(WATCHDOG) and shutil.which("flock") and shutil.which("bash"),
                     "watchdog script or flock/bash unavailable")
class WatchdogBrakeTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="wmb-watchdog-test-")
        self.hb = os.path.join(self.dir, "heartbeat.txt")
        self.log = os.path.join(self.dir, "watchdog.log")
        self.lock = os.path.join(self.dir, "watchdog.lock")
        self.alive_flag = os.path.join(self.dir, "alive.flag")
        self.marker = os.path.join(self.dir, "restart-ran.marker")
        open(self.alive_flag, "w").write("1")

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def seed_log(self, lines):
        with open(self.log, "w") as f:
            for line in lines:
                f.write(line + "\n")

    def set_heartbeat_age(self, age_seconds):
        with open(self.hb, "w") as f:
            f.write(str(int(time.time()) - age_seconds))

    def run_watchdog(self, daemon_log=None):
        env = dict(os.environ)
        env.update({
            "WMB_HB": self.hb,
            "WMB_LOG": self.log,
            "WMB_LOCK": self.lock,
            "WMB_BRIDGE_HOME": self.dir,
            "WMB_HEALTH_FIVE": os.path.join(self.dir, "health-five.log"),
            "WMB_EXT_LOG": os.path.join(self.dir, "external-starts.log"),
            "WMB_EXT_SEEN": os.path.join(self.dir, "external-starts.seen"),
            "WMB_GUARD_HB": os.path.join(self.dir, "guard-hb.txt"),
            "WMB_ROUNDS_LOG": os.path.join(self.dir, "watchdog-rounds.log"),
            "WMB_DAEMON_LOG": daemon_log or os.path.join(self.dir, "no-daemon.log"),
            "WMB_ALIVE_CMD": f"test -f {self.alive_flag}",
            "WMB_RESTART_CMD": f"touch {self.marker}",
            "WMB_GRACE_SECONDS": "0",
        })
        return subprocess.run(["bash", WATCHDOG], env=env,
                              capture_output=True, text=True, timeout=60)

    def log_lines(self):
        if not os.path.isfile(self.log):
            return []
        with open(self.log) as f:
            return [ln.rstrip("\n") for ln in f if ln.strip()]

    def count_restarted(self):
        return sum(1 for ln in self.log_lines() if RESTARTED_RE.search(ln))

    def count_braked(self):
        return sum(1 for ln in self.log_lines() if "ALERT braked" in ln)

    def count_skip(self):
        return sum(1 for ln in self.log_lines() if " skip:" in ln)

    def test_a_braked_when_two_restarts_in_last_hour(self):
        self.seed_log([f"{ts(600)} restarted", f"{ts(300)} restarted"])
        self.set_heartbeat_age(1000)  # stale: restart would be needed
        before = self.count_restarted()
        result = self.run_watchdog()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.count_restarted(), before)  # zero new restarts
        self.assertEqual(self.count_braked(), 1)           # exactly one braked line
        self.assertFalse(os.path.exists(self.marker))      # restart path never ran

    def test_g_brake_override_long_death(self):
        # 2 restarts in the last hour, but the daemon is dead with a
        # >900s heartbeat: the brake must not lock out recovery.
        self.seed_log([f"{ts(600)} restarted", f"{ts(300)} restarted"])
        self.set_heartbeat_age(1000)
        os.remove(self.alive_flag)  # daemon not alive
        result = self.run_watchdog()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(os.path.exists(self.marker))  # restart fired
        joined = "\n".join(self.log_lines())
        self.assertIn("ALERT brake-override long-death", joined)

    def test_b_restart_path_fires_when_below_brake_threshold(self):
        # One restarted line 2 hours ago is outside the window: count 0 < 2.
        self.seed_log([f"{ts(7200)} restarted"])
        self.set_heartbeat_age(1000)
        result = self.run_watchdog()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(os.path.exists(self.marker))       # restart path triggered
        self.assertEqual(self.count_restarted(), 2)        # old line + 1 new
        self.assertEqual(self.count_braked(), 0)

    def test_c_single_flight_skip_when_lock_held(self):
        self.seed_log([])
        self.set_heartbeat_age(1000)
        fd = os.open(self.lock, os.O_CREAT | os.O_RDWR)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            result = self.run_watchdog()
        finally:
            os.close(fd)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.count_skip(), 1)
        self.assertEqual(self.count_restarted(), 0)
        self.assertFalse(os.path.exists(self.marker))

    def test_d_healthy_heartbeat_writes_nothing(self):
        self.seed_log([f"{ts(600)} restarted", f"{ts(300)} restarted"])
        self.set_heartbeat_age(5)  # fresh: no restart needed, brake not consulted
        result = self.run_watchdog()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(self.log_lines()), 2)
        self.assertEqual(self.count_braked(), 0)
        self.assertFalse(os.path.exists(self.marker))

    def test_g_external_restarts_counted_from_daemon_log(self):
        # LOP-051 second-proof fix: external controlled restarts write
        # daemon.log "daemon started" lines but no watchdog.log
        # "restarted" line. The brake count must include them: two
        # external starts inside the hour + stale heartbeat -> braked,
        # restarted lines +0, restart command never runs.
        dlog = os.path.join(self.dir, "daemon.log")
        now = datetime.now()
        with open(dlog, "w") as f:
            for ago in (600, 300):
                t = (now - timedelta(seconds=ago)).strftime("%H:%M:%S")
                f.write(f"{t} daemon started, seq 52\n")
        self.seed_log([])  # watchdog.log holds no restarted lines at all
        self.set_heartbeat_age(1000)
        result = self.run_watchdog(daemon_log=dlog)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.count_restarted(), 0)
        self.assertEqual(self.count_braked(), 1)
        self.assertFalse(os.path.exists(self.marker))

    def test_e_daemon_launch_closes_lock_fd(self):
        with open(WATCHDOG) as f:
            script = f.read()
        # The launcher snippet must close fd 9 before exec'ing the daemon.
        self.assertIn("os.close(9)", script)
        # The launch invocation itself must not pass fd 9 to the child.
        launch_lines = [ln for ln in script.splitlines() if "9>&-" in ln]
        self.assertTrue(launch_lines, "daemon launch must close lock fd 9 (9>&-)")

    def test_f_lock_free_after_restart_round(self):
        self.seed_log([f"{ts(7200)} restarted"])
        self.set_heartbeat_age(1000)
        result = self.run_watchdog()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(os.path.exists(self.marker))
        # No leaked holder: the lock must be takeable right after the round.
        fd = os.open(self.lock, os.O_CREAT | os.O_RDWR)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        finally:
            os.close(fd)


if __name__ == "__main__":
    unittest.main()
