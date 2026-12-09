import io, json, unittest
from wechat_muse_bridge.llm_fallback import LLMConfig, LLMFallback, ReplyWatchdog, HONEST_FALLBACK, ProviderChain, DailyQuota, PROVIDER_PRESETS

class FakeResp:
    def __init__(self, payload): self._b = json.dumps(payload).encode()
    def read(self): return self._b
    def __enter__(self): return self
    def __exit__(self, *a): return False

def ok_opener(req, timeout=0):
    body = json.loads(req.data.decode())
    assert body["model"] == "muse"
    assert body["messages"][0]["role"] == "system"
    return FakeResp({"choices": [{"message": {"content": "在的，你的图正在去水印，大概2分钟发你。"}}]})

def boom_opener(req, timeout=0): raise OSError("down")

class TestLLM(unittest.TestCase):
    def test_disabled_without_key(self):
        llm = LLMFallback(LLMConfig(base_url="", api_key=""))
        self.assertIsNone(llm.answer("在吗"))

    def test_answer_ok(self):
        llm = LLMFallback(LLMConfig("https://api.example.com/v1", "k", "muse"), opener=ok_opener)
        self.assertIn("去水印", llm.answer("图好了吗", {"case_summary": "去水印处理中"}))

    def test_answer_failure_returns_none(self):
        llm = LLMFallback(LLMConfig("https://api.example.com/v1", "k"), opener=boom_opener)
        self.assertIsNone(llm.answer("在吗"))
        self.assertEqual(llm.failures, 1)

    def test_context_in_prompt(self):
        llm = LLMFallback(LLMConfig("https://x", "k"))
        msgs = llm.build_messages("好了吗", {"case_summary": "案件A", "recent": ["hi", "图"]})
        self.assertIn("案件A", msgs[1]["content"])
        self.assertIn("有问有答", msgs[0]["content"])

    def test_progress_fallback(self):
        llm = LLMFallback(LLMConfig("", ""))
        self.assertIn("还在处理中", llm.progress_message("去水印", 5))

class TestWatchdog(unittest.TestCase):
    def test_rule_reply_wins(self):
        wd = ReplyWatchdog(LLMFallback(LLMConfig("", "")))
        self.assertEqual(wd.ensure_reply("hi", lambda: "规则回复"), "规则回复")

    def test_rule_exception_takes_over(self):
        wd = ReplyWatchdog(LLMFallback(LLMConfig("", "")))
        def bad(): raise RuntimeError("x")
        self.assertEqual(wd.ensure_reply("hi", bad), HONEST_FALLBACK)

    def test_llm_takes_over_when_rule_silent(self):
        llm = LLMFallback(LLMConfig("https://api.example.com/v1", "k", "muse"), opener=ok_opener)
        wd = ReplyWatchdog(llm)
        self.assertIn("去水印", wd.ensure_reply("图好了吗", lambda: None))

    def test_never_empty(self):
        wd = ReplyWatchdog(LLMFallback(LLMConfig("", "")))
        self.assertTrue(wd.ensure_reply("", lambda: None))

if __name__ == "__main__": unittest.main()


class TestChain(unittest.TestCase):
    def test_failover_to_second(self):
        def opener(req, timeout=0):
            if req.full_url.startswith("https://a/"):
                raise OSError("down")
            return ok_opener(req, timeout)
        chain = ProviderChain([LLMConfig("https://a", "k"), LLMConfig("https://api.example.com/v1", "k", "muse")], opener=opener)
        self.assertIn("去水印", chain.answer("图好了吗"))

    def test_all_fail_none(self):
        chain = ProviderChain([LLMConfig("https://a", "k")], opener=boom_opener)
        self.assertIsNone(chain.answer("hi"))

    def test_presets(self):
        self.assertIn("groq", PROVIDER_PRESETS)
        self.assertIn("1000", PROVIDER_PRESETS["groq"]["free_note"])

class TestQuota(unittest.TestCase):
    def test_quota(self):
        q = DailyQuota(limit_per_day=3)
        for _ in range(3):
            self.assertTrue(q.allow("u1")); q.record("u1")
        self.assertFalse(q.allow("u1"))
        self.assertEqual(q.remaining("u1"), 0)
        self.assertTrue(q.allow("u2"))
