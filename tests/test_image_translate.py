"""Regression: image translation returns an image; templates never repeat.

Case (2026-12-10 06:45): user sent the OpenRouter verification screenshot
and asked for translation; the bot replied with the watermark template,
then only a stall acknowledgement. The fix: translation renders the
translated image back and sends image + text; the same template sentence
is never sent twice for one case.
"""
import importlib.util
import unittest

from wechat_muse_bridge.image_translate import TemplateDeduper, render_translated_image

try:
    HAS_PIL = importlib.util.find_spec("PIL") is not None
except (ImportError, ValueError):
    HAS_PIL = False

WATERMARK_TEMPLATE = "收到图片了。我先看一下水印位置，然后处理，大概需要1-3分钟，好了马上发你。"


class ImageTranslateTests(unittest.TestCase):
    @unittest.skipUnless(HAS_PIL, "Pillow not installed (optional render dependency)")
    def test_render_returns_image_with_text_drawn(self):
        from PIL import Image
        img = Image.new("RGB", (400, 200), (255, 255, 255))
        blocks = [{"x": 100, "y": 400, "w": 800, "h": 150,
                   "translated": "正在验证你的请求"}]
        out = render_translated_image(img, blocks)
        self.assertEqual(out.size, (400, 200))
        region = out.crop((40, 80, 360, 110))
        dark = sum(1 for p in region.getdata() if p[0] < 100)
        self.assertGreater(dark, 0, "translated text should be drawn in the region")

    @unittest.skipUnless(HAS_PIL, "Pillow not installed (optional render dependency)")
    def test_render_empty_blocks_keeps_image(self):
        from PIL import Image
        img = Image.new("RGB", (50, 50), (10, 20, 30))
        out = render_translated_image(img, [])
        self.assertEqual(out.getpixel((0, 0)), (10, 20, 30))

    def test_template_never_repeats_for_same_case(self):
        d = TemplateDeduper()
        self.assertTrue(d.allow("cust1", "case1", WATERMARK_TEMPLATE))
        self.assertFalse(d.allow("cust1", "case1", WATERMARK_TEMPLATE))
        self.assertTrue(d.allow("cust1", "case2", WATERMARK_TEMPLATE))
        self.assertTrue(d.allow("cust2", "case1", WATERMARK_TEMPLATE))


if __name__ == "__main__":
    unittest.main()
