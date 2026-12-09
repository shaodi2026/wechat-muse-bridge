import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))


from wechat_muse_bridge.plugins import gif


def count_frames(data: bytes) -> int:
    return data.count(b"\x21\xf9")


class TestGifWriter(unittest.TestCase):
    def test_header_and_trailer(self):
        w = gif.GifWriter(4, 4, [(255, 255, 255), (0, 0, 0)])
        w.add_frame(bytes(16))
        data = w.to_bytes()
        self.assertTrue(data.startswith(b"GIF89a"))
        self.assertTrue(data.endswith(b"\x3b"))

    def test_loop_extension_present(self):
        w = gif.GifWriter(2, 2, [(0, 0, 0), (255, 255, 255)], loop=0)
        w.add_frame(bytes(4))
        self.assertIn(b"NETSCAPE2.0", w.to_bytes())

    def test_frame_count(self):
        w = gif.GifWriter(2, 2, [(0, 0, 0), (255, 255, 255)])
        for _ in range(3):
            w.add_frame(bytes(4))
        self.assertEqual(count_frames(w.to_bytes()), 3)

    def test_dimensions_in_header(self):
        w = gif.GifWriter(17, 9, [(0, 0, 0)])
        w.add_frame(bytes(17 * 9))
        data = w.to_bytes()
        self.assertEqual(data[6:8], (17).to_bytes(2, "little"))
        self.assertEqual(data[8:10], (9).to_bytes(2, "little"))

    def test_bad_frame_size_rejected(self):
        w = gif.GifWriter(4, 4, [(0, 0, 0)])
        with self.assertRaises(ValueError):
            w.add_frame(bytes(3))

    def test_bad_palette_rejected(self):
        with self.assertRaises(ValueError):
            gif.GifWriter(2, 2, [])

    def test_lzw_roundtrip_small(self):
        indices = bytes([0, 1, 1, 0, 1, 0, 0, 1] * 8)
        enc = gif._lzw_encode(indices, 2)
        self.assertTrue(len(enc) > 0)
        self.assertNotEqual(enc, indices)

    def test_quantize_nearest(self):
        pal = [(0, 0, 0), (255, 255, 255)]
        out = gif.quantize_frame([(10, 10, 10), (250, 250, 250)], pal)
        self.assertEqual(out, bytes([0, 1]))


class TestPng(unittest.TestCase):
    def test_encode_decode_roundtrip(self):
        pixels = [(255, 0, 0), (0, 255, 0), (0, 0, 255), (9, 9, 9)]
        data = gif.encode_png(2, 2, pixels)
        w, h, out = gif.decode_png(data)
        self.assertEqual((w, h), (2, 2))
        self.assertEqual(out, pixels)

    def test_not_png_rejected(self):
        with self.assertRaises(gif.PngError):
            gif.decode_png(b"not a png")

    def test_png_signature(self):
        data = gif.encode_png(1, 1, [(1, 2, 3)])
        self.assertTrue(data.startswith(b"\x89PNG"))


class TestTextRender(unittest.TestCase):
    def test_render_dimensions(self):
        w, h, idx = gif.render_text_indices("AB", scale=2)
        self.assertEqual(len(idx), w * h)
        self.assertGreater(w, 10)

    def test_render_has_foreground(self):
        _, _, idx = gif.render_text_indices("A", scale=1)
        self.assertIn(1, idx)

    def test_chinese_placeholder(self):
        g = gif.glyph("中")
        self.assertEqual(g, gif._PLACEHOLDER)

    def test_lowercase_uppercased(self):
        self.assertEqual(gif.glyph("a"), gif.glyph("A"))

    def test_heart_glyph(self):
        self.assertIn("#", "".join(gif.glyph("♥")))


class TestAnimations(unittest.TestCase):
    def test_text_gif_valid(self):
        data = gif.text_gif("HI")
        self.assertTrue(data.startswith(b"GIF89a"))
        self.assertGreaterEqual(count_frames(data), 3)

    def test_countdown_gif_frames(self):
        data = gif.countdown_gif((3, 2, 1))
        self.assertEqual(count_frames(data), 4)

    def test_ken_burns_frames(self):
        pixels = [(i % 256, 100, 150) for i in range(16 * 16)]
        data = gif.ken_burns_gif(pixels, 16, 16, frames=5)
        self.assertEqual(count_frames(data), 5)

    def test_sequence_gif(self):
        img = (2, 2, [(255, 0, 0)] * 4)
        data = gif.sequence_gif([img, img], delay_cs=20)
        self.assertEqual(count_frames(data), 2)

    def test_sequence_size_mismatch(self):
        with self.assertRaises(ValueError):
            gif.sequence_gif([(2, 2, [(0, 0, 0)] * 4), (3, 3, [(0, 0, 0)] * 9)])

    def test_sequence_empty_rejected(self):
        with self.assertRaises(ValueError):
            gif.sequence_gif([])


if __name__ == "__main__":
    unittest.main()
