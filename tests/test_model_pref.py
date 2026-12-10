"""seq56/57: customer model choice must actually switch. Detection
covers named providers and reset-to-auto; the store persists per
customer; the parallel race gives the chosen layer a head start
while the others still protect the first-response budget."""
import os
import tempfile
import time
import unittest

from wechat_muse_bridge.llm_fallback import ProviderChain
from wechat_muse_bridge.model_pref import (
    ModelPreferenceStore, detect_switch, preferred_layer_index)


class DetectSwitchTests(unittest.TestCase):
    def test_named_switch(self):
        self.assertEqual(detect_switch("切换到 Gemini"), ("generativelanguage", "gemini"))
        self.assertEqual(detect_switch("用 DeepSeek 回答"), ("siliconflow", "deepseek"))
        self.assertEqual(detect_switch("改用智谱"), ("bigmodel", "智谱"))

    def test_reset_to_auto(self):
        self.assertEqual(detect_switch("模型自动选就行"), ("", "自动"))

    def test_no_switch_without_provider(self):
        self.assertIsNone(detect_switch("今天天气怎么样"))
        self.assertIsNone(detect_switch("用这个图片翻译一下"))


class StoreTests(unittest.TestCase):
    def test_roundtrip_and_reset(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "prefs.json")
            store = ModelPreferenceStore(path)
            store.set("cust1", "groq")
            self.assertEqual(ModelPreferenceStore(path).get("cust1"), "groq")
            store.set("cust1", "")
            self.assertEqual(store.get("cust1"), "")


class _Cfg:
    def __init__(self, url):
        self.base_url = url


class _Layer:
    def __init__(self, url, reply, delay=0.0):
        self.config = _Cfg(url)
        self._reply = reply
        self._delay = delay

    def answer(self, text, context=None, hard_cap=None):
        if self._delay:
            time.sleep(self._delay)
        return self._reply


def _chain():
    chain = ProviderChain.__new__(ProviderChain)
    chain.layers = [
        _Layer("https://api.groq.com/openai/v1", "快层回答", delay=0.05),
        _Layer("https://generativelanguage.googleapis.com/v1beta/openai",
               "客户选的模型回答", delay=0.3),
    ]
    chain.last_layer = ""
    chain.last_latency = 0.0
    chain.takeover_log = {}
    return chain


class PreferredRaceTests(unittest.TestCase):
    def test_preferred_layer_index(self):
        chain = _chain()
        self.assertEqual(preferred_layer_index(chain.layers, "generativelanguage"), 1)
        self.assertEqual(preferred_layer_index(chain.layers, "bigmodel"), -1)
        self.assertEqual(preferred_layer_index(chain.layers, ""), -1)

    def test_preferred_wins_with_head_start(self):
        chain = _chain()
        out = chain.answer_parallel("你好", {}, preferred_fragment="generativelanguage")
        self.assertEqual(out, "客户选的模型回答")

    def test_no_preference_fastest_wins(self):
        chain = _chain()
        out = chain.answer_parallel("你好", {})
        self.assertEqual(out, "快层回答")


if __name__ == "__main__":
    unittest.main()


class BareNameSwitchTests(unittest.TestCase):
    def test_bare_zhipu_typo(self):
        self.assertEqual(detect_switch("智普模型"), ("bigmodel", "智普"))

    def test_bare_name_short(self):
        self.assertEqual(detect_switch("deepseek"), ("siliconflow", "deepseek"))

    def test_long_mention_not_switch(self):
        self.assertIsNone(detect_switch("我昨天看了智谱的发布会，讲了很多模型的事情，挺有意思的"))
