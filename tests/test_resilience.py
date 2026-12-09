"""Regression LOP-047: injected handler failure still replies to customer."""
import unittest

from wechat_muse_bridge.resilience import run_with_fallback, startup_selfcheck


class ResilienceTests(unittest.TestCase):
    def test_exception_injection_sends_fallback_and_records_retry(self):
        sent, records = [], []

        def broken_handler():
            raise ImportError("cannot import name 'detect_corner_box'")

        status, _ = run_with_fallback(
            broken_handler,
            send_fallback=lambda: sent.append("图片收到了，正在处理，大概1-2分钟回复你"),
            record=records.append,
            retries=1,
        )
        self.assertEqual(status, "fallback")
        self.assertEqual(len(sent), 1)
        events = [r["event"] for r in records]
        self.assertEqual(events.count("handler_error"), 2)  # initial + 1 retry
        self.assertIn("fallback_sent", events)

    def test_retry_recovers_without_fallback(self):
        calls = {"n": 0}

        def flaky():
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("transient")
            return "done"

        status, result = run_with_fallback(flaky, lambda: None, lambda r: None)
        self.assertEqual((status, result), ("ok", "done"))

    def test_startup_selfcheck_all_key_modules_import(self):
        results = startup_selfcheck()
        bad = {k: v for k, v in results.items() if v}
        self.assertEqual(bad, {})


if __name__ == "__main__":
    unittest.main()
