import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))


import io
from contextlib import redirect_stdout

from wechat_muse_bridge import cli


class TestCli(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.args = ["--data-dir", self.tmp.name]

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, *argv):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = cli.main(self.args + list(argv))
        return code, buf.getvalue()

    def test_demo(self):
        code, out = self.run_cli("demo")
        self.assertEqual(code, 0)
        self.assertIn("绑定成功", out)
        self.assertIn("owner=owner-wx", out)

    def test_license_status(self):
        code, out = self.run_cli("license", "status")
        self.assertEqual(code, 0)
        self.assertIn("State:", out)

    def test_license_scenario(self):
        code, out = self.run_cli("license", "scenario", "business")
        self.assertEqual(code, 0)
        self.assertIn("business", out)

    def test_license_activate_bad_key(self):
        code, _ = self.run_cli("license", "activate", "bad.key")
        self.assertEqual(code, 1)

    def test_stats(self):
        code, out = self.run_cli("stats")
        self.assertEqual(code, 0)
        self.assertIn("queue", out)

    def test_health_down_exit_code(self):
        code, out = self.run_cli("health", "--no-probe")
        self.assertEqual(code, 2)

    def test_approve(self):
        code, out = self.run_cli("approve", "bob")
        self.assertEqual(code, 0)

    def test_bind_already_owner_message(self):
        code, out = self.run_cli("bind")
        self.assertEqual(code, 0)
        self.assertIn("绑定窗口", out)

    def test_parser_has_all_commands(self):
        parser = cli.build_parser()
        help_text = parser.format_help()
        for cmd in ("qrcode", "login", "bind", "poll", "send", "proactive",
                    "health", "stats", "license", "demo"):
            self.assertIn(cmd, help_text)


if __name__ == "__main__":
    unittest.main()
