"""Bridge supervisor injection tests (LOP-118, 2026-12-11).

The independent supervisor must keep checking on its own cadence
even when cron rounds are coalesced away, and its systemd unit
must pin HOME (the watchdog resolves all bridge paths from
$HOME; a root service without HOME wrote to /.wechat-muse-bridge
and never saw the real heartbeat).
"""
import os
import subprocess
import sys
import tempfile
import time
import unittest

REPO = os.path.join(os.path.dirname(__file__), "..")
SUP = os.path.join(REPO, "tools", "wmb_supervisor.py")
UNIT = os.path.join(REPO, "tools", "wmb-supervisor.service")


class BridgeSupervisorTests(unittest.TestCase):
    def test_unit_pins_home(self):
        with open(UNIT, encoding="utf-8") as f:
            unit = f.read()
        self.assertIn("Environment=HOME=/home/hatch", unit)
        self.assertIn("Restart=always", unit)

    def test_once_mode_runs_watchdog_cmd(self):
        with tempfile.TemporaryDirectory() as td:
            marker = os.path.join(td, "ran.txt")
            log = os.path.join(td, "sup.log")
            env = dict(os.environ,
                       WMB_SUP_ONCE="1",
                       WMB_SUP_LOG=log,
                       WMB_WATCHDOG_CMD=f"touch {marker}")
            r = subprocess.run([sys.executable, SUP], env=env,
                               capture_output=True, text=True, timeout=30)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertTrue(os.path.exists(marker))
            with open(log, encoding="utf-8") as f:
                self.assertIn("check done rc= 0", f.read())

    def test_loop_cadence_without_cron(self):
        # Coalescing simulation: no cron rounds at all; the loop
        # alone must produce repeated checks at its interval.
        with tempfile.TemporaryDirectory() as td:
            calls = os.path.join(td, "calls.txt")
            log = os.path.join(td, "sup.log")
            env = dict(os.environ,
                       WMB_SUP_INTERVAL="1",
                       WMB_SUP_LOG=log,
                       WMB_WATCHDOG_CMD=f"date +%s >> {calls}")
            proc = subprocess.Popen([sys.executable, SUP], env=env,
                                    stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL)
            try:
                time.sleep(3.5)
            finally:
                proc.terminate()
                proc.wait(timeout=10)
            with open(calls, encoding="utf-8") as f:
                stamps = [int(x) for x in f.read().split()]
            self.assertGreaterEqual(len(stamps), 3)
            gaps = [b - a for a, b in zip(stamps, stamps[1:])]
            self.assertTrue(all(g <= 2 for g in gaps), gaps)


if __name__ == "__main__":
    unittest.main()
