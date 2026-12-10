"""seq61/62 regression (2026-12-11): vision 503 outage must not
conclude 'no watermark' nor ask the customer to resend."""
import unittest

from wechat_muse_bridge.image_intent import decide_image_action
from wechat_muse_bridge.llm_fallback import reply_self_check


class VisionOutageTests(unittest.TestCase):
    def test_unknown_kind_explicit_watermark_enters_flow(self):
        vision = {"kind": "unknown", "summary": "", "has_watermark": False, "answer": ""}
        self.assertEqual(decide_image_action(vision, "去水印"), "watermark")

    def test_unknown_kind_no_request_asks_intent(self):
        vision = {"kind": "unknown", "summary": "", "has_watermark": False, "answer": ""}
        self.assertEqual(decide_image_action(vision, ""), "ask_intent")

    def test_resend_request_rejected(self):
        ok, reason = reply_self_check("图片没看清，请重新发一次。", "去水印")
        self.assertFalse(ok)
        self.assertIn("resend", reason)

    def test_no_resend_needed_phrasing_allowed(self):
        ok, _ = reply_self_check("图片收到了，正在处理，不用重新发。", "去水印")
        self.assertTrue(ok)

    # L049 injection trio: 503 / timeout / empty must all land on
    # the safe branch (explicit request -> watermark flow; no
    # request -> ask_intent), never a negative conclusion.
    def test_inject_503_unknown_dict(self):
        v = {"kind": "unknown", "summary": "", "has_watermark": False, "answer": ""}
        self.assertEqual(decide_image_action(v, "去水印"), "watermark")
        self.assertEqual(decide_image_action(v, ""), "ask_intent")

    def test_inject_timeout_dict(self):
        v = {"kind": "unknown", "summary": "", "has_watermark": False,
             "answer": "", "timed_out": True}
        self.assertEqual(decide_image_action(v, "去水印"), "watermark")
        self.assertEqual(decide_image_action(v, ""), "ask_intent")

    def test_inject_empty_and_none(self):
        self.assertEqual(decide_image_action({}, "去水印"), "watermark")
        self.assertEqual(decide_image_action(None, "去水印"), "watermark")
        self.assertEqual(decide_image_action(None, ""), "ask_intent")


if __name__ == "__main__":
    unittest.main()
