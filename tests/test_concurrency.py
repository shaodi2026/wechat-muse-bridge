"""Regression: concurrent messages never block each other (2026-12-10 06:59)."""
import threading
import time
import unittest

from wechat_muse_bridge.concurrency import MessageDispatcher
from wechat_muse_bridge.resilience import find_unreplied


class ConcurrencyTests(unittest.TestCase):
    def test_two_slow_images_do_not_block_each_other(self):
        started, done = [], []
        lock = threading.Lock()

        def slow_image_handler(msg):
            with lock:
                started.append(msg["message_id"])
            time.sleep(1.5)  # vision/download latency
            with lock:
                done.append(msg["message_id"])

        d = MessageDispatcher(slow_image_handler, workers=4)
        t0 = time.time()
        f1 = d.submit({"message_id": "43", "from_user_id": "custA"})
        f2 = d.submit({"message_id": "44", "from_user_id": "custB"})
        f1.result(timeout=10); f2.result(timeout=10)
        elapsed = time.time() - t0
        d.shutdown()
        # Parallel: both finish in ~1.5s, not ~3s serial.
        self.assertLess(elapsed, 2.5)
        self.assertEqual(sorted(done), ["43", "44"])

    def test_same_customer_order_preserved(self):
        order = []
        def handler(msg):
            time.sleep(0.3 if msg["message_id"] == "1" else 0.05)
            order.append(msg["message_id"])
        d = MessageDispatcher(handler, workers=4)
        d.submit({"message_id": "1", "from_user_id": "same"})
        d.submit({"message_id": "2", "from_user_id": "same"})
        d.shutdown()
        self.assertEqual(order, ["1", "2"])

    def test_first_response_fires_when_handler_slow(self):
        first = []
        def slow(msg):
            time.sleep(1.2)
        d = MessageDispatcher(slow, first_response=lambda m: first.append(m["message_id"]),
                              workers=2, first_response_seconds=0.3)
        d.submit({"message_id": "99", "from_user_id": "c"})
        time.sleep(0.8)
        self.assertEqual(first, ["99"])
        d.shutdown()

    def test_restart_catchup_dispatches_unreplied(self):
        import os, tempfile
        handled = []
        with tempfile.TemporaryDirectory() as td:
            inbox, replied = os.path.join(td, "inbox"), os.path.join(td, "replied")
            os.makedirs(inbox); os.makedirs(replied)
            import json
            for seq, mid in ((43, "m43"), (44, "m44")):
                json.dump({"message_id": mid, "from_user_id": f"c{seq}"},
                          open(os.path.join(inbox, f"{seq}-{mid}.json"), "w"))
            open(os.path.join(replied, "m43.done"), "w").write("")
            pending = find_unreplied(inbox, replied)
            self.assertEqual(len(pending), 1)
            d = MessageDispatcher(lambda m: handled.append(m["message_id"]), workers=2)
            for path in pending:
                d.submit(json.load(open(path)))
            d.shutdown()
        self.assertEqual(handled, ["m44"])


if __name__ == "__main__":
    unittest.main()


class MarkerBeforeSendTests(unittest.TestCase):
    def test_marker_written_before_send_prevents_catchup_duplicate(self):
        import os, tempfile
        with tempfile.TemporaryDirectory() as td:
            inbox, replied = os.path.join(td, "inbox"), os.path.join(td, "replied")
            os.makedirs(inbox); os.makedirs(replied)
            open(os.path.join(inbox, "51-m51.json"), "w").write("{}")
            # daemon now writes the marker when the reply is decided, before
            # the network send completes; a restart in between must not
            # reprocess the message.
            open(os.path.join(replied, "m51.done"), "w").write("1")
            self.assertEqual(find_unreplied(inbox, replied), [])


class FirstResponseBudgetTests(unittest.TestCase):
    def test_first_response_within_3s_all_types(self):
        for kind, itype in (("text", 1), ("image", 2), ("video", 5)):
            fired = []
            def slow_handler(msg):
                time.sleep(5)
            d = MessageDispatcher(
                slow_handler,
                first_response=lambda m: fired.append(time.time()),
                workers=2, first_response_seconds=1.0)
            t0 = time.time()
            d.submit({"message_id": f"fr-{kind}", "from_user_id": "c",
                      "item_list": [{"type": itype}]})
            deadline = time.time() + 4
            while not fired and time.time() < deadline:
                time.sleep(0.05)
            self.assertTrue(fired, kind)
            self.assertLess(fired[0] - t0, 3.0, kind)
            d.shutdown(wait=False)


class ModelChainDownloadTests(unittest.TestCase):
    def test_slow_download_first_response_within_3s_and_final_reply(self):
        fired, final = [], []
        def handler(msg):
            time.sleep(4)  # slow download+decrypt inside the chain
            final.append(msg["message_id"])
        d = MessageDispatcher(handler, first_response=lambda m: fired.append(time.time()),
                              workers=2, first_response_seconds=1.0)
        t0 = time.time()
        fut = d.submit({"message_id": "img-slow", "from_user_id": "c",
                        "item_list": [{"type": 2}]})
        deadline = time.time() + 4
        while not fired and time.time() < deadline:
            time.sleep(0.05)
        self.assertTrue(fired)
        self.assertLess(fired[0] - t0, 3.0)
        fut.result(timeout=10)
        self.assertEqual(final, ["img-slow"])
        d.shutdown()

    def test_truncated_object_parallel_routes_complete(self):
        import io
        from wechat_muse_bridge.solver import download_parallel
        payload = b"\xff\xd8" + b"y" * 3000 + b"\xff\xd9"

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
                return Resp(payload[start:start+1500], start)

        data, route = download_parallel(
            {"full_url": "https://cdn.example/a", "url": "https://cdn.example/b"},
            expected_size=999_999, opener=Opener(), deadline_seconds=30, chunk=1500)
        self.assertEqual(data, payload)
        self.assertIsNotNone(route)
