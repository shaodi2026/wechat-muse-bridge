"""Regression: msg29-32 quantity questions must route to the right capacity answer.

msg29 "处理水印每天可以处理多少个" fell through to the LLM, which invented
"1000 videos/day". msg30 "图片一天可以处理多少" hit the generic video
capacity keys. Both must now get deterministic, on-topic FAQ answers.
"""
import unittest
from wechat_muse_bridge.cases import faq_answer

class TestMsg2932(unittest.TestCase):
    def test_msg29_watermark_quantity(self):
        out = faq_answer("处理水印每天可以处理多少个")
        self.assertIsNotNone(out)
        self.assertIn("水印", out)
        self.assertIn("没有设每日张数上限", out)
        self.assertNotIn("1000", out)
        self.assertNotIn("视频生成", out)

    def test_msg30_image_quantity_not_video(self):
        out = faq_answer("图片一天可以处理多少")
        self.assertIsNotNone(out)
        self.assertIn("图片", out)
        self.assertNotIn("视频生成", out)
        self.assertNotIn("6 个视频", out)

    def test_msg32_image_count(self):
        out = faq_answer("你回答的是视频问题我后面问你能出来多少张图片")
        self.assertIsNotNone(out)
        self.assertIn("图片", out)
        self.assertNotIn("视频生成", out)

    def test_video_quantity_still_routes_to_video(self):
        out = faq_answer("一天能做多少视频")
        self.assertIsNotNone(out)
        self.assertIn("视频生成", out)

if __name__ == "__main__": unittest.main()
