"""Speed: model routing + parallel race (2026-12-10 07:01)."""
import time
import unittest

from wechat_muse_bridge.llm_fallback import LLMConfig, ProviderChain


class _FakeLayer:
    def __init__(self, base_url, delay, reply):
        self.config = LLMConfig(base_url=base_url, api_key="x", model="m")
        self.delay, self.reply = delay, reply
    def answer(self, text, context=None, hard_cap=None):
        time.sleep(self.delay)
        return self.reply


class SpeedTests(unittest.TestCase):
    def _chain(self):
        c = ProviderChain.__new__(ProviderChain)
        c.layers = [
            _FakeLayer("https://api.siliconflow.cn/v1", 2.0, "慢模型的回答"),
            _FakeLayer("https://generativelanguage.googleapis.com/v1beta/openai", 0.2, "快模型的回答"),
        ]
        return c

    def test_simple_question_uses_fast_layer(self):
        out = self._chain().answer_routed("你好")
        self.assertEqual(out, "快模型的回答")

    def test_complex_question_keeps_quality_order(self):
        out = self._chain().answer_routed("帮我分析一下这个方案为什么不行")
        self.assertEqual(out, "慢模型的回答")

    def test_parallel_first_good_answer_wins(self):
        t0 = time.time()
        out = self._chain().answer_parallel("你好")
        self.assertEqual(out, "快模型的回答")
        self.assertLess(time.time() - t0, 1.5)


if __name__ == "__main__":
    unittest.main()


class CrossCheckTests(unittest.TestCase):
    def test_cross_check_uses_other_model(self):
        c = ProviderChain.__new__(ProviderChain)
        c.last_layer = "https://api.siliconflow.cn/v1"
        c.last_latency = 0.0
        c.layers = [
            _FakeLayer("https://api.siliconflow.cn/v1", 0.0, "FAIL 不该被选作裁判"),
            _FakeLayer("https://generativelanguage.googleapis.com/v1beta/openai", 0.0, "PASS"),
        ]
        self.assertTrue(c.cross_check("直接回答的回复", "客户的问题"))

    def test_cross_check_fail_rejects(self):
        c = ProviderChain.__new__(ProviderChain)
        c.last_layer = "https://generativelanguage.googleapis.com/v1beta/openai"
        c.last_latency = 0.0
        c.layers = [
            _FakeLayer("https://api.siliconflow.cn/v1", 0.0, "FAIL 有菜单反问"),
            _FakeLayer("https://generativelanguage.googleapis.com/v1beta/openai", 0.0, "PASS"),
        ]
        self.assertFalse(c.cross_check("请选择：1 还是 2？", "客户的问题"))


class TakeoverTests(unittest.TestCase):
    def test_stuck_primary_takeover_within_3s(self):
        c = ProviderChain.__new__(ProviderChain)
        c.last_layer = ""; c.last_latency = 0.0; c.takeover_log = {}
        c.layers = [
            _FakeLayer("https://api.siliconflow.cn/v1", 5.0, "卡死主模型的迟到回答"),
            _FakeLayer("https://generativelanguage.googleapis.com/v1beta/openai", 0.4, "接管模型的回答"),
        ]
        t0 = time.time()
        out = c.answer_parallel("客户的问题")
        elapsed = time.time() - t0
        self.assertEqual(out, "接管模型的回答")
        self.assertLess(elapsed, 3.0)
        self.assertTrue(c.takeover_log.get("takeover"))
        self.assertIn("siliconflow", c.takeover_log["still_running_past_deadline"][0])
