"""L035 hard-deadline injection tests.

Every external call must sit behind a wall-clock deadline, not just a
per-read idle timeout: a slow-drip response resets idle timeouts
forever (seq53 vision hung >5min). Each test simulates a response
slower than the budget and asserts the caller returns within
budget x 1.1 with an honest fallback.
"""
import io
import json
import time
import unittest

from wechat_muse_bridge.resilience import hard_call, call_with_retry, remaining
from wechat_muse_bridge.llm_fallback import LLMFallback, LLMConfig, ProviderChain
from wechat_muse_bridge.solver import download_with_ladder


class _DripResponse:
    """Response whose read() drips: sleeps, then returns bytes."""

    def __init__(self, payload: bytes, delay: float):
        self._payload = payload
        self._delay = delay
        self.headers = {}

    def read(self, *a):
        time.sleep(self._delay)
        return self._payload

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _chat_payload(text="好的"):
    return json.dumps(
        {"choices": [{"message": {"content": text}}]}).encode()


class HardCallTests(unittest.TestCase):
    def test_slow_fn_cut_at_budget(self):
        t0 = time.time()
        with self.assertRaises(TimeoutError):
            hard_call(lambda: time.sleep(5), 0.4)
        self.assertLessEqual(time.time() - t0, 0.44 + 0.3)

    def test_fast_fn_returns(self):
        self.assertEqual(hard_call(lambda: 42, 2), 42)

    def test_remaining_goes_negative(self):
        self.assertLess(remaining(time.time() - 1), 0)


class LayerHardCapTests(unittest.TestCase):
    def test_drip_response_cut_by_hard_cap(self):
        calls = []

        def opener(req, timeout=None):
            calls.append(timeout)
            return _DripResponse(_chat_payload(), delay=5)

        layer = LLMFallback(
            LLMConfig(base_url="https://x.test/v1", api_key="k",
                      model="m", timeout=0.5),
            opener=opener)
        t0 = time.time()
        out = layer.answer("你好")
        elapsed = time.time() - t0
        self.assertIsNone(out)
        self.assertLessEqual(elapsed, 0.55 + 0.3)
        self.assertEqual(layer.failures, 1)


class ChainBudgetTests(unittest.TestCase):
    def test_chain_shares_one_budget(self):
        starts = []

        def opener(req, timeout=None):
            starts.append(time.time())
            return _DripResponse(_chat_payload(), delay=2)

        cfgs = [LLMConfig(base_url=f"https://l{i}.test/v1", api_key="k",
                          model="m", timeout=10) for i in range(3)]
        chain = ProviderChain(cfgs, opener=opener)
        t0 = time.time()
        out = chain.answer("你好", budget_seconds=1.0)
        elapsed = time.time() - t0
        self.assertIsNone(out)
        self.assertLessEqual(elapsed, 1.1 + 0.3)
        # Budget exhausted by layer 1's cut: later layers never start.
        self.assertEqual(len(starts), 1)


class RetryBudgetTests(unittest.TestCase):
    def test_retry_shares_budget(self):
        attempts = []

        def fn():
            attempts.append(time.time())
            time.sleep(2)
            raise RuntimeError("HTTP 500")

        t0 = time.time()
        with self.assertRaises((TimeoutError, RuntimeError)):
            call_with_retry(fn, retries=5, backoff_s=0.1,
                            budget_seconds=1.2)
        self.assertLessEqual(time.time() - t0, 1.32 + 0.3)
        self.assertLessEqual(len(attempts), 2)


class DownloadDeadlineTests(unittest.TestCase):
    def test_drip_chunk_cut_by_deadline(self):
        class _Opener:
            def open(self, req, timeout=None):
                return _DripResponse(b"x" * 100, delay=3)

        t0 = time.time()
        data, route = download_with_ladder(
            {"full_url": "https://cdn.test/obj"}, 1000,
            opener=_Opener(), deadline_seconds=2)
        elapsed = time.time() - t0
        self.assertLessEqual(elapsed, 2.2 + 0.5)
        self.assertIsNone(route)


if __name__ == "__main__":
    unittest.main()
