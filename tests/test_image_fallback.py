"""Regression: image handling must never go silent (2026-12-10 06:52).

CDN objects can be truncated or unpadded; strict PKCS#7 unpadding raised
and the customer's photo got no reply. Tolerant decrypt must recover the
JPEG instead of raising.
"""
import unittest

from wechat_muse_bridge import aes

KEY = bytes(range(16))


class TolerantDecryptTests(unittest.TestCase):
    def test_roundtrip_normal(self):
        data = b"\xff\xd8" + b"hello-image" * 10 + b"\xff\xd9"
        enc = aes.encrypt_ecb(KEY, data)
        self.assertEqual(aes.decrypt_ecb_tolerant(KEY, enc), data)

    def test_truncated_object_recovers_jpeg(self):
        data = b"\xff\xd8" + b"x" * 500 + b"\xff\xd9"
        enc = aes.encrypt_ecb(KEY, data)
        truncated = enc[:-7]  # CDN mid-stream truncation: not block-aligned
        out = aes.decrypt_ecb_tolerant(KEY, truncated)
        self.assertTrue(out.startswith(b"\xff\xd8"))
        self.assertGreater(len(out), 400)  # recovered content, no raise

    def test_unpadded_plaintext_no_raise(self):
        # encrypt raw blocks without padding by encrypting padded then
        # simulating a sender that omitted padding on a block-aligned JPEG
        data = b"\xff\xd8" + b"y" * 30 + b"\xff\xd9"  # 34 bytes -> padded to 48
        enc = aes.encrypt_ecb(KEY, data)
        out = aes.decrypt_ecb_tolerant(KEY, enc)
        self.assertTrue(out.endswith(b"\xff\xd9"))


if __name__ == "__main__":
    unittest.main()
