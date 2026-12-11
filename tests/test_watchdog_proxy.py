"""Watchdog egress-proxy env tests (LOP-121, 2026-12-11).

A daemon launched without https_proxy died on every poll with
SSL WRONG_VERSION_NUMBER while its heartbeat stayed fresh.
The watchdog must (a) snapshot proxy env to proxy.env when its
own environment carries it, and (b) source that snapshot when
its environment lacks it, so daemon launches always inherit
working egress settings.
"""
import os
import subprocess
import tempfile
import unittest

REPO = os.path.join(os.path.dirname(__file__), "..")
WATCHDOG = os.path.join(REPO, "tools", "wmb_watchdog.sh")


class WatchdogProxyTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.home = self.td.name
        self.proxy_env = os.path.join(self.home, "proxy.env")
        self.marker = os.path.join(self.home, "restart-env.txt")

    def tearDown(self):
        self.td.cleanup()

    def run_watchdog(self, extra_env):
        env = {
            "PATH": os.environ["PATH"],
            "HOME": self.home,
            "WMB_HB": os.path.join(self.home, "heartbeat.txt"),
            "WMB_LOG": os.path.join(self.home, "watchdog.log"),
            "WMB_LOCK": os.path.join(self.home, "watchdog.lock"),
            "WMB_PROXY_ENV": self.proxy_env,
            "WMB_ALIVE_CMD": "false",
            "WMB_RESTART_CMD": f'env | grep -i proxy > {self.marker}',
            "WMB_GRACE_SECONDS": "0",
        }
        env.update(extra_env)
        return subprocess.run(["bash", WATCHDOG], env=env,
                              capture_output=True, text=True, timeout=60)

    def test_snapshots_proxy_env_when_present(self):
        r = self.run_watchdog({"https_proxy": "http://proxy.example:3128"})
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(self.proxy_env, encoding="utf-8") as f:
            content = f.read()
        self.assertIn("https_proxy=http://proxy.example:3128", content)
        self.assertEqual(oct(os.stat(self.proxy_env).st_mode)[-3:], "600")

    def test_sources_proxy_env_when_absent(self):
        with open(self.proxy_env, "w", encoding="utf-8") as f:
            f.write("https_proxy=http://proxy.example:3128\n")
        r = self.run_watchdog({})
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(self.marker, encoding="utf-8") as f:
            seen = f.read()
        self.assertIn("https_proxy=http://proxy.example:3128", seen)


if __name__ == "__main__":
    unittest.main()
