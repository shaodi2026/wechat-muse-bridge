"""seq58 round138 fixes: public model-list FAQ wins over the
internal-count deflection; "我来帮您整理" counts as a processing
promise; RemoteDisconnected is a transient retryable error."""
import unittest

from wechat_muse_bridge.cases import detect_promise, faq_answer
from wechat_muse_bridge.resilience import call_with_retry


class Seq58FixTests(unittest.TestCase):
    def test_model_list_faq(self):
        a = faq_answer("给我10个大模型，然后大模型的字加粗加蓝😍字体，然后链接对应大模型")
        self.assertIsNotNone(a)
        self.assertIn("DeepSeek", a)
        self.assertIn("https://kimi.moonshot.cn", a)

    def test_internal_count_still_deflected(self):
        a = faq_answer("你接了几个大模型")
        self.assertIn("不方便透露", a)

    def test_organize_is_promise(self):
        self.assertEqual(detect_promise("好的，我来帮您整理。"), 2)

    def test_remote_disconnected_retries(self):
        calls = {"n": 0}

        def flaky():
            calls["n"] += 1
            if calls["n"] < 3:
                raise ConnectionError("Remote end closed connection without response")
            return "ok"

        self.assertEqual(call_with_retry(flaky, retries=3, sleep=lambda s: None), "ok")
        self.assertEqual(calls["n"], 3)


if __name__ == "__main__":
    unittest.main()
