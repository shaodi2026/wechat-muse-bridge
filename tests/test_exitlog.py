"""Exit-reason logging injection tests (LOP-113).

2026-12-11 13:31 CST the daemon and guard stopped after a poll
timeout / remote close with no stack trace and no exit line; the
watchdog inferred the death 23 minutes later. Every exit path must
now write exactly one reason line.
"""
import unittest

from wechat_muse_bridge.exitlog import (
    ExitLogger, format_exit_line, install_exit_logging, unhandled_reason)


class ExitLogTests(unittest.TestCase):
    def test_format_line(self):
        self.assertEqual(format_exit_line("signal:15"),
                         "daemon exit reason=signal:15")
        self.assertEqual(format_exit_line(""), "daemon exit reason=unknown")
        self.assertNotIn("\n", format_exit_line("a\nb"))

    def test_write_once(self):
        lines = []
        lg = ExitLogger(lines.append)
        lg.set_reason("signal:15")
        self.assertTrue(lg.write())
        self.assertFalse(lg.write())
        self.assertEqual(lines, ["daemon exit reason=signal:15"])

    def test_default_reason_unknown(self):
        lines = []
        ExitLogger(lines.append).write()
        self.assertEqual(lines, ["daemon exit reason=unknown"])

    def test_unhandled_reason(self):
        r = unhandled_reason(RuntimeError("remote closed"))
        self.assertEqual(r, "unhandled:RuntimeError:remote closed")

    def test_install_registers_and_writes(self):
        lines = []
        lg = install_exit_logging(lines.append)
        lg.set_reason("systemexit:0")
        self.assertTrue(lg.write())
        self.assertEqual(lines, ["daemon exit reason=systemexit:0"])

    def test_log_failure_never_raises(self):
        def boom(_):
            raise OSError("disk full")
        lg = ExitLogger(boom)
        self.assertTrue(lg.write())


if __name__ == "__main__":
    unittest.main()
