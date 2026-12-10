"""Regression: real 06:53 evidence phrases must get direct answers.

- "又没有让弄水印" was answered with a 1/2 menu about extracting frames.
- "你能看出什么" was answered with a counter-question, no answer.
- The template complaint was answered by looping back to watermark talk.
Self-check must reject menu counter-questions and ignored negations.
"""
import unittest

from wechat_muse_bridge.llm_fallback import reply_self_check


class SelfCheckTests(unittest.TestCase):
    def test_menu_counter_question_rejected(self):
        bad = "明白，您不需要处理水印。您是想让我从视频中提取图片对吗？请确认：1. 提取视频全部帧 2. 按每秒X张"
        ok, _ = reply_self_check(bad, "又没有让弄水印")
        self.assertFalse(ok)

    def test_counter_question_without_answer_rejected(self):
        bad = "您是想让我分析图片内容，还是确认图片处理效果？"
        ok, _ = reply_self_check(bad, "你能看出什么")
        self.assertFalse(ok)

    def test_direct_answer_with_negation_acknowledged_passes(self):
        good = "好的，水印不弄了，已停。这张图我看过了：室内逆光照片，窗帘透光，没有水印。你想让我帮你处理什么直接说。"
        ok, _ = reply_self_check(good, "又没有让弄水印")
        self.assertTrue(ok)

    def test_direct_image_answer_passes(self):
        good = "我看出来了：这是一张K线行情截图，近期下跌后在3455附近触底反弹，均线在修复。需要我帮你解读哪一部分？"
        ok, _ = reply_self_check(good, "你能看出什么")
        self.assertTrue(ok)

    def test_ignoring_negation_rejected(self):
        bad = "水印正在处理中，请稍等，好了马上发你。"
        ok, _ = reply_self_check(bad, "又没有让弄水印")
        self.assertFalse(ok)


if __name__ == "__main__":
    unittest.main()


class ThreeCheckPromptTests(unittest.TestCase):
    def test_prompt_carries_emotion_first_and_wait_rules(self):
        from wechat_muse_bridge.llm_fallback import SYSTEM_PROMPT
        self.assertIn("先用一句话接住情绪", SYSTEM_PROMPT)
        self.assertIn("等待时说清大概多久", SYSTEM_PROMPT)
        self.assertIn("顺客户的表达习惯", SYSTEM_PROMPT)
