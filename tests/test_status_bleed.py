"""seq58 (2026-12-10 21:16): the customer asked for a list of 10
models with links; the reply opened with task-status boilerplate
("没有进行中的案件…哪一个没收到") — context bleed, off-topic.
Self-check now rejects status talk unless the customer asked about
tasks or progress."""
import unittest

from wechat_muse_bridge.llm_fallback import reply_self_check


class StatusBleedTests(unittest.TestCase):
    def test_seq58_bleed_rejected(self):
        ok, reason = reply_self_check(
            "好的，我来帮您整理。\n\n目前没有进行中的案件，此前任务都已经交付了，请问您指的是哪一个没收到呢？",
            "给我10个大模型，然后大模型的字加粗加蓝😍字体，然后链接对应大模型")
        self.assertFalse(ok)
        self.assertIn("bleed", reason)

    def test_status_answer_allowed_when_asked(self):
        ok, _ = reply_self_check(
            "目前没有进行中的案件，此前任务都已经交付了，你看看是哪一个没收到？",
            "我之前的任务处理完了吗")
        self.assertTrue(ok)

    def test_model_list_passes(self):
        ok, _ = reply_self_check(
            "给你整理好了：😍 DeepSeek https://www.deepseek.com",
            "给我10个大模型，然后链接对应大模型")
        self.assertTrue(ok)


if __name__ == "__main__":
    unittest.main()
