import os
import random
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from wechat_muse_bridge.plugins import watermark as wm
from wechat_muse_bridge.plugins.gif import decode_png, encode_png


def gradient(w, h):
    return [((x * 255) // max(1, w - 1), (y * 255) // max(1, h - 1), 128)
            for y in range(h) for x in range(w)]


def add_block(pixels, w, rect, color):
    out = list(pixels)
    for y in range(rect.y, rect.y + rect.h):
        for x in range(rect.x, rect.x + rect.w):
            out[y * w + x] = color
    return out


def mean_err(a, b, w, rect):
    total = 0.0
    n = 0
    for y in range(rect.y, rect.y + rect.h):
        for x in range(rect.x, rect.x + rect.w):
            pa, pb = a[y * w + x], b[y * w + x]
            total += sum(abs(pa[i] - pb[i]) for i in range(3)) / 3
            n += 1
    return total / n


class TestParseRegion(unittest.TestCase):
    def test_position_words(self):
        r = wm.parse_region("右下角", 100, 80)
        self.assertEqual((r.x, r.y), (70, 64))
        self.assertTrue(r.x + r.w <= 100 and r.y + r.h <= 80)

    def test_coords_and_percent(self):
        self.assertEqual(wm.parse_region("10,20,30,40", 100, 100),
                         wm.Rect(10, 20, 30, 40))
        self.assertEqual(wm.parse_region("10%,50%,20%,10%", 200, 100),
                         wm.Rect(20, 50, 40, 10))

    def test_clamp_and_bad(self):
        r = wm.parse_region("90,90,50,50", 100, 100)
        self.assertEqual((r.w, r.h), (10, 10))
        with self.assertRaises(wm.WatermarkError):
            wm.parse_region("中间", 100, 100)


class TestInpaint(unittest.TestCase):
    def test_outside_pixels_unchanged(self):
        w, h = 40, 30
        orig = gradient(w, h)
        rect = wm.Rect(25, 18, 10, 8)
        marked = add_block(orig, w, rect, (255, 0, 0))
        fixed = wm.inpaint(marked, w, h, rect)
        for y in range(h):
            for x in range(w):
                if not rect.contains(x, y):
                    self.assertEqual(fixed[y * w + x], orig[y * w + x])

    def test_repair_close_to_original_on_gradient(self):
        w, h = 60, 40
        orig = gradient(w, h)
        rect = wm.Rect(40, 28, 14, 9)
        marked = add_block(orig, w, rect, (10, 200, 30))
        fixed = wm.inpaint(marked, w, h, rect)
        self.assertLess(mean_err(fixed, orig, w, rect), 12)

    def test_randomized_solid_and_gradient(self):
        rng = random.Random(7)
        for trial in range(12):
            w, h = rng.randint(24, 60), rng.randint(18, 44)
            base = (rng.randint(0, 200), rng.randint(0, 200), rng.randint(0, 200))
            orig = [(min(255, base[0] + x), min(255, base[1] + y), base[2])
                    for y in range(h) for x in range(w)]
            rw, rh = rng.randint(4, w // 3), rng.randint(3, h // 3)
            rect = wm.Rect(rng.randint(1, w - rw - 1), rng.randint(1, h - rh - 1), rw, rh)
            marked = add_block(orig, w, rect, (255, 255, 0))
            fixed = wm.inpaint(marked, w, h, rect)
            self.assertLess(mean_err(fixed, orig, w, rect), 14, f"trial {trial}")
            for y in range(h):
                for x in range(w):
                    if not rect.contains(x, y):
                        self.assertEqual(fixed[y * w + x], orig[y * w + x])

    def test_full_image_region(self):
        w, h = 6, 5
        orig = gradient(w, h)
        fixed = wm.inpaint(orig, w, h, wm.Rect(0, 0, w, h))
        self.assertEqual(len(fixed), w * h)


class TestWeaken(unittest.TestCase):
    def test_alpha_inverse_recovers(self):
        w, h = 40, 30
        orig = gradient(w, h)
        rect = wm.Rect(28, 20, 10, 8)
        color, a = (240, 240, 240), 0.4
        marked = list(orig)
        for y in range(rect.y, rect.y + rect.h):
            for x in range(rect.x, rect.x + rect.w):
                b = orig[y * w + x]
                marked[y * w + x] = tuple(round(a * color[i] + (1 - a) * b[i])
                                          for i in range(3))
        out, grade, used = wm.weaken_alpha(marked, w, h, rect,
                                           color=color, alpha=a)
        self.assertLess(mean_err(out, orig, w, rect), 3)
        self.assertIn("完全去除", grade)
        self.assertEqual(used, a)

    def test_auto_estimate(self):
        w, h = 48, 36
        orig = [(100 + x, 80 + y, 60) for y in range(h) for x in range(w)]
        rect = wm.Rect(34, 24, 12, 10)
        color, a = (250, 250, 250), 0.35
        marked = list(orig)
        for y in range(rect.y, rect.y + rect.h):
            for x in range(rect.x, rect.x + rect.w):
                b = orig[y * w + x]
                marked[y * w + x] = tuple(round(a * color[i] + (1 - a) * b[i])
                                          for i in range(3))
        out, grade, used = wm.weaken_alpha(marked, w, h, rect)
        self.assertLess(mean_err(out, orig, w, rect), 16)
        self.assertGreater(used, 0.05)
        self.assertLess(used, 0.95)


class TestDetect(unittest.TestCase):
    def test_detects_busy_corner(self):
        w, h = 60, 40
        orig = [(120, 120, 120)] * (w * h)
        rect = wm.Rect(44, 30, 14, 9)
        marked = list(orig)
        rng = random.Random(3)
        for y in range(rect.y, rect.y + rect.h):
            for x in range(rect.x, rect.x + rect.w):
                v = 255 if (x + y) % 2 else 0
                marked[y * w + x] = (v, v, v)
        suggestions = wm.detect_corners(marked, w, h)
        self.assertTrue(suggestions)
        self.assertEqual(suggestions[0].name, "右下角")

    def test_clean_image_no_suggestion(self):
        w, h = 40, 30
        self.assertEqual(wm.detect_corners([(120, 120, 120)] * (w * h), w, h), [])


class TestPngCommand(unittest.TestCase):
    def test_png_roundtrip_region(self):
        w, h = 50, 36
        orig = gradient(w, h)
        rect = wm.parse_region("右下角", w, h)
        marked = add_block(orig, w, rect, (255, 0, 255))
        out, report = wm.remove_watermark_png(encode_png(w, h, marked), "右下角")
        w2, h2, fixed = decode_png(out)
        self.assertEqual((w2, h2), (w, h))
        self.assertLess(mean_err(fixed, orig, w, rect), 16)
        self.assertIn("自有或已获授权", report)

    def test_png_auto_detect(self):
        w, h = 60, 40
        orig = [(90, 110, 130)] * (w * h)
        marked = list(orig)
        for y in range(31, 39):
            for x in range(45, 58):
                v = 255 if (x * y) % 3 else 0
                marked[y * w + x] = (v, 255 - v, v)
        out, report = wm.remove_watermark_png(encode_png(w, h, marked), "")
        self.assertIn("自动检测", report)

    def test_bad_image(self):
        with self.assertRaises(wm.WatermarkError):
            wm.remove_watermark_png(b"not png", "右下角")


class TestVideo(unittest.TestCase):
    def make_frames(self, n=5):
        w, h = 36, 24
        frames = []
        rect = wm.Rect(26, 16, 8, 6)
        for i in range(n):
            frame = [(60 + x + i * 2, 70 + y, 90) for y in range(h) for x in range(w)]
            frames.append(add_block(frame, w, rect, (255, 255, 255)))
        return w, h, frames, rect

    def test_process_frames(self):
        w, h, frames, rect = self.make_frames()
        out, flicker = wm.process_frames(frames, w, h, rect)
        self.assertEqual(len(out), len(frames))
        self.assertLess(abs(flicker), 6)
        for i, frame in enumerate(out):
            orig = [(60 + x + i * 2, 70 + y, 90) for y in range(h) for x in range(w)]
            self.assertLess(mean_err(frame, orig, w, rect), 14)

    def test_gif_roundtrip(self):
        w, h, frames, rect = self.make_frames(4)
        gif = wm.encode_gif_frames(w, h, frames, [10, 10, 10, 10])
        w2, h2, decoded, delays = wm.decode_gif(gif)
        self.assertEqual((w2, h2), (w, h))
        self.assertEqual(len(decoded), 4)
        out, report = wm.remove_watermark_gif(gif, "右下角")
        w3, h3, fixed, _ = wm.decode_gif(out)
        self.assertEqual((w3, h3, len(fixed)), (w, h, 4))
        self.assertIn("4 帧", report)

    def test_frame_sequence(self):
        w, h, frames, rect = self.make_frames(3)
        pngs = [encode_png(w, h, f) for f in frames]
        out, report = wm.remove_watermark_frames(pngs, "26,16,8,6")
        self.assertEqual(len(out), 3)
        for blob in out:
            w2, h2, _ = decode_png(blob)
            self.assertEqual((w2, h2), (w, h))

    def test_mp4_without_ffmpeg_is_honest(self):
        with self.assertRaises(wm.WatermarkError) as cm:
            wm.remove_watermark_mp4(b"\x00\x00\x00\x18ftypmp42", "右下角",
                                    ffmpeg="/nonexistent/ffmpeg")
        self.assertIn("ffmpeg", str(cm.exception))

    def test_mp4_roundtrip_with_ffmpeg(self):
        import shutil
        import subprocess
        import tempfile
        exe = shutil.which("ffmpeg")
        if not exe:
            self.skipTest("ffmpeg not installed")
        w, h, frames, rect = self.make_frames(3)
        with tempfile.TemporaryDirectory() as tmp:
            for i, f in enumerate(frames):
                with open(os.path.join(tmp, f"f{i:05d}.png"), "wb") as fh:
                    fh.write(encode_png(w, h, f))
            src = os.path.join(tmp, "in.mp4")
            subprocess.run([exe, "-y", "-i", os.path.join(tmp, "f%05d.png"),
                            "-c:v", "libx264", "-pix_fmt", "yuv420p", src],
                           check=True, capture_output=True, timeout=120)
            with open(src, "rb") as fh:
                data = fh.read()
        out, report = wm.remove_watermark_mp4(data, "26,16,8,6")
        self.assertEqual(out[4:8], b"ftyp")
        self.assertIn("帧", report)


class TestCommandRouting(unittest.TestCase):
    def test_command_image(self):
        w, h = 40, 30
        orig = gradient(w, h)
        marked = add_block(orig, w, wm.parse_region("右下角", w, h), (0, 255, 0))
        out, mtype, name, report = wm.handle_watermark_command(
            encode_png(w, h, marked), "image", "右下角")
        self.assertEqual(mtype, "image")
        self.assertTrue(name.endswith(".png"))

    def test_command_no_media(self):
        with self.assertRaises(wm.WatermarkError):
            wm.handle_watermark_command(b"", "image", "")


if __name__ == "__main__":
    unittest.main()


class TestPreserveRemove(unittest.TestCase):
    def test_preserve_restores_covered_detail_and_keeps_outside(self):
        w, h = 60, 40
        orig = [(210, 205, 200) if (x + y) % 2 else (60, 65, 70)
                for y in range(h) for x in range(w)]
        marked = list(orig)
        rect = wm.Rect(30, 20, 25, 15)
        for y in range(rect.y, rect.y + rect.h):
            for x in range(rect.x, rect.x + rect.w):
                r, g, b = marked[y * w + x]
                marked[y * w + x] = (int(r * 0.5 + 70), int(g * 0.5 + 70), int(b * 0.5 + 70))
        for y in range(rect.y + 3, rect.y + 6):
            for x in range(rect.x + 3, rect.x + 10):
                marked[y * w + x] = (250, 250, 250)
        fixed = wm.preserve_remove(marked, w, h, rect)
        outside_same = all(fixed[i] == marked[i] for i in range(w * h)
                           if not (rect.x <= i % w < rect.x + rect.w and rect.y <= i // w < rect.y + rect.h))
        self.assertTrue(outside_same)
        # covered checker detail largely restored (not a flat smear)
        err = sum(abs(fixed[y * w + x][0] - orig[y * w + x][0])
                  for y in range(rect.y + 8, rect.y + rect.h)
                  for x in range(rect.x, rect.x + rect.w)) / (7 * rect.w)
        self.assertLess(err, 12)

    def test_default_mode_is_preserve(self):
        import inspect
        self.assertEqual(inspect.signature(wm.remove_watermark_png).parameters["mode"].default, "preserve")
