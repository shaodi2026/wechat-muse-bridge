"""Regression: image replies must look at the image first (2026-12-10 complaint).

Case: user sent an OpenRouter verification-page screenshot; the bot replied
with the watermark template without looking. These tests pin the fix.
"""
import unittest

from wechat_muse_bridge.image_intent import (
    compose_content_reply,
    compose_watermark_opening,
    decide_image_action,
    wants_watermark,
)

WATERMARK_TEMPLATE = "收到图片了。我先看一下水印位置，然后处理"


class ImageIntentTests(unittest.TestCase):
    def test_verification_screenshot_answered_by_content(self):
        vision = {
            "kind": "screenshot",
            "summary": "OpenRouter 注册页面显示 Verifying your request，人机验证未通过",
            "has_watermark": False,
            "answer": "这是 OpenRouter 在做人机验证，验证没通过所以卡在注册。已停放明天重试，不用你管。",
        }
        action = decide_image_action(vision, user_text="", recent_texts=[])
        self.assertEqual(action, "answer_content")
        reply = compose_content_reply(vision)
        self.assertIn("验证", reply)
        self.assertNotIn(WATERMARK_TEMPLATE, reply)
        self.assertNotIn("水印位置", reply)

    def test_explicit_watermark_request_goes_watermark(self):
        vision = {"kind": "photo", "summary": "海报图", "has_watermark": True,
                  "watermark_where": "右下角", "answer": ""}
        action = decide_image_action(vision, user_text="去水印", recent_texts=[])
        self.assertEqual(action, "watermark")
        self.assertIn("右下角", compose_watermark_opening(vision))

    def test_photo_without_request_answers_content_not_template(self):
        vision = {"kind": "photo", "summary": "杭州财神庙晨光照片", "has_watermark": False,
                  "answer": "这是财神庙的晨光照片，拍得很好。需要我帮你处理什么吗？"}
        action = decide_image_action(vision, user_text="", recent_texts=[])
        self.assertEqual(action, "answer_content")
        self.assertNotIn(WATERMARK_TEMPLATE, compose_content_reply(vision))

    def test_screenshot_even_with_watermark_word_in_recent_answers_content(self):
        vision = {"kind": "screenshot", "summary": "验证页", "has_watermark": False,
                  "answer": "页面在验证请求。"}
        action = decide_image_action(vision, user_text="", recent_texts=["去水印处理好了没有"])
        self.assertEqual(action, "answer_content")

    def test_unknown_asks_intent_without_template(self):
        vision = {"kind": "unknown", "summary": "", "has_watermark": False, "answer": ""}
        action = decide_image_action(vision, user_text="", recent_texts=[])
        self.assertEqual(action, "ask_intent")
        self.assertNotIn(WATERMARK_TEMPLATE, compose_content_reply(vision))


if __name__ == "__main__":
    unittest.main()


class WatermarkMisroutingRegressionTests(unittest.TestCase):
    def test_negation_not_watermark(self):
        self.assertFalse(wants_watermark("不要去水印"))
        self.assertFalse(wants_watermark("不用去水印了"))

    def test_history_mention_not_watermark(self):
        self.assertFalse(wants_watermark("看看这张图", ["之前去水印好了吗"]))

    def test_vision_false_respected(self):
        v = {"kind": "photo", "has_watermark": False, "summary": "风景照", "answer": "山景"}
        self.assertEqual(decide_image_action(v, "去水印", ["去水印"]), "answer_content")

    def test_explicit_and_visible_watermark(self):
        v = {"kind": "photo", "has_watermark": True, "summary": "海报"}
        self.assertEqual(decide_image_action(v, "帮我去水印"), "watermark")
