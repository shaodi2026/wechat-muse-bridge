"""Regression LOP-047: injected handler failure still replies to customer."""
import unittest

from wechat_muse_bridge.resilience import call_with_retry, find_unreplied, run_with_fallback, startup_selfcheck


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

    def test_find_unreplied_after_restart(self):
        import os, tempfile
        with tempfile.TemporaryDirectory() as d:
            inbox, replied = os.path.join(d, "inbox"), os.path.join(d, "replied")
            os.makedirs(inbox); os.makedirs(replied)
            for seq, mid in ((1, "111"), (2, "222"), (3, "333")):
                open(os.path.join(inbox, f"{seq}-{mid}.json"), "w").write("{}")
            open(os.path.join(replied, "111.done"), "w").write("")
            open(os.path.join(replied, "333.done"), "w").write("")
            pending = find_unreplied(inbox, replied)
            self.assertEqual(len(pending), 1)
            self.assertTrue(pending[0].endswith("2-222.json"))

    def test_call_with_retry_recovers_from_500(self):
        calls = {"n": 0}
        def flaky():
            calls["n"] += 1
            if calls["n"] < 3:
                raise RuntimeError("HTTP Error 500: Internal Server Error")
            return "sent"
        self.assertEqual(call_with_retry(flaky, sleep=lambda s: None), "sent")
        self.assertEqual(calls["n"], 3)

    def test_call_with_retry_gives_up_after_retries(self):
        def always500():
            raise RuntimeError("HTTP Error 500")
        with self.assertRaises(RuntimeError):
            call_with_retry(always500, retries=1, sleep=lambda s: None)

    def test_smaller_complete_object_accepted(self):
        import io
        from wechat_muse_bridge.solver import download_with_ladder
        payload = b"\xff\xd8" + b"x" * 5000 + b"\xff\xd9"  # complete JPEG smaller than mid_size

        class Resp(io.BytesIO):
            def __init__(self, data, start):
                super().__init__(data)
                self.headers = {"Content-Range": f"bytes {start}-{start+len(data)-1}/{len(payload)}"}
            def __enter__(self): return self
            def __exit__(self, *a): return False

        class Opener:
            def open(self, req, timeout=60):
                rng = req.headers.get("Range", "bytes=0-")
                start = int(rng.split("=")[1].split("-")[0])
                return Resp(payload[start:start+2000], start)

        data, route = download_with_ladder(
            {"full_url": "https://cdn.example/x"}, expected_size=1_090_937,
            opener=Opener(), deadline_seconds=30, chunk=2000)
        self.assertEqual(data, payload)
        self.assertEqual(route, "full_url")

    def test_decrypt_failure_still_replies_exactly_once(self):
        sent = []
        def broken():
            raise ValueError("invalid PKCS#7 padding")
        for _ in range(2):  # handler invoked twice (e.g. restart catch-up)
            status, _ = run_with_fallback(
                broken,
                send_fallback=lambda: sent.append("图片没收到完整，请重新发一次原图，我马上处理。") if not sent else None,
                record=lambda r: None, retries=1)
            self.assertEqual(status, "fallback")
        self.assertEqual(len(sent), 1)

    def test_catchup_completed_zero_replay_unfinished_exactly_once(self):
        # LOP-048: restart catch-up must send zero for already-marked
        # messages and exactly one for unfinished ones. Mirrors the
        # daemon contract (wmb_daemon.py: marker written BEFORE send,
        # startup catch-up iterates find_unreplied).
        import os, tempfile
        from collections import Counter
        with tempfile.TemporaryDirectory() as d:
            inbox, replied = os.path.join(d, "inbox"), os.path.join(d, "replied")
            os.makedirs(inbox); os.makedirs(replied)
            for seq, mid in ((1, "111"), (2, "222"), (3, "333")):
                open(os.path.join(inbox, f"{seq}-{mid}.json"), "w").write("{}")
            # 111: reply completed before the restart (marker + sent).
            # 222: marker written, crash before send finished (in-flight).
            # 333: never touched.
            open(os.path.join(replied, "111.done"), "w").write("1")
            open(os.path.join(replied, "222.done"), "w").write("1")
            sends = Counter()

            def catchup():
                for path in find_unreplied(inbox, replied):
                    mid = os.path.basename(path).split("-", 1)[1][:-5]
                    open(os.path.join(replied, f"{mid}.done"), "w").write("1")
                    sends[mid] += 1

            catchup()
            self.assertEqual(sends["111"], 0)  # completed: zero replay
            self.assertEqual(sends["222"], 0)  # marked in-flight: zero replay
            self.assertEqual(sends["333"], 1)  # unfinished: exactly once
            catchup()  # second restart: nothing left to replay
            self.assertEqual(dict(sends), {"333": 1})

    def test_catchup_restart_mid_batch_no_duplicate(self):
        # LOP-048: a restart landing mid-batch must not duplicate the
        # message already sent in that batch; each message ends with
        # exactly one customer-facing send across both catch-ups.
        import os, tempfile
        from collections import Counter
        with tempfile.TemporaryDirectory() as d:
            inbox, replied = os.path.join(d, "inbox"), os.path.join(d, "replied")
            os.makedirs(inbox); os.makedirs(replied)
            for seq, mid in ((1, "111"), (2, "222"), (3, "333")):
                open(os.path.join(inbox, f"{seq}-{mid}.json"), "w").write("{}")
            sends = Counter()

            def process_one(path):
                mid = os.path.basename(path).split("-", 1)[1][:-5]
                open(os.path.join(replied, f"{mid}.done"), "w").write("1")
                sends[mid] += 1

            pending = find_unreplied(inbox, replied)
            process_one(pending[0])  # first batch sends 111, then "restarts"
            for path in find_unreplied(inbox, replied):  # post-restart catch-up
                process_one(path)
            self.assertEqual(dict(sends), {"111": 1, "222": 1, "333": 1})
            self.assertEqual(find_unreplied(inbox, replied), [])

    def test_startup_selfcheck_all_key_modules_import(self):
        results = startup_selfcheck()
        bad = {k: v for k, v in results.items() if v}
        self.assertEqual(bad, {})


if __name__ == "__main__":
    unittest.main()
