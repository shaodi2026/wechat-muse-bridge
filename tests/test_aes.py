import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from wechat_muse_bridge import aes


class TestAesKnownVectors(unittest.TestCase):
    def test_fips197_vector(self):
        key = bytes.fromhex("000102030405060708090a0b0c0d0e0f")
        pt = bytes.fromhex("00112233445566778899aabbccddeeff")
        ct = aes.encrypt_block(key, pt)
        self.assertEqual(ct.hex(), "69c4e0d86a7b0430d8cdb78070b4c55a")

    def test_zero_key_zero_block(self):
        ct = aes.encrypt_block(bytes(16), bytes(16))
        self.assertEqual(ct.hex(), "66e94bd4ef8a2c3b884cfa59ca342b2e")

    def test_all_ones_key(self):
        key = bytes.fromhex("2b7e151628aed2a6abf7158809cf4f3c")
        pt = bytes.fromhex("6bc1bee22e409f96e93d7e117393172a")
        ct = aes.encrypt_block(key, pt)
        self.assertEqual(ct.hex(), "3ad77bb40d7a3660a89ecaf32466ef97")

    def test_second_cbc_vector_block(self):
        key = bytes.fromhex("2b7e151628aed2a6abf7158809cf4f3c")
        pt = bytes.fromhex("ae2d8a571e03ac9c9eb76fac45af8e51")
        ct = aes.encrypt_block(key, pt)
        self.assertEqual(ct.hex(), "f5d3d58503b9699de785895a96fdbaaf")

    def test_bad_key_length(self):
        with self.assertRaises(ValueError):
            aes.encrypt_block(b"short", bytes(16))

    def test_bad_block_length(self):
        with self.assertRaises(ValueError):
            aes.encrypt_block(bytes(16), b"short")

    def test_ecb_padding_length(self):
        key = bytes(range(16))
        for n in (0, 1, 15, 16, 17, 31, 32, 100):
            ct = aes.encrypt_ecb(key, bytes(n))
            expected = (n // 16 + 1) * 16
            self.assertEqual(len(ct), expected, f"n={n}")

    def test_ecb_deterministic(self):
        key = bytes(range(16))
        data = b"hello wechat media payload"
        self.assertEqual(aes.encrypt_ecb(key, data), aes.encrypt_ecb(key, data))

    def test_ecb_different_keys_differ(self):
        data = b"same plaintext here!!"
        self.assertNotEqual(aes.encrypt_ecb(bytes(16), data),
                            aes.encrypt_ecb(bytes(range(16)), data))

    def test_pkcs7_pad_values(self):
        self.assertEqual(aes.pkcs7_pad(b""), bytes([16]) * 16)
        self.assertEqual(aes.pkcs7_pad(b"a" * 15), b"a" * 15 + b"\x01")
        self.assertEqual(aes.pkcs7_pad(b"a" * 16), b"a" * 16 + bytes([16]) * 16)

    def test_ecb_first_block_matches_block_api(self):
        key = bytes(range(16))
        data = bytes(range(16))
        ct = aes.encrypt_ecb(key, data)
        self.assertEqual(ct[:16], aes.encrypt_block(key, data))

    def test_ecb_repeated_blocks_repeat(self):
        key = bytes(range(16))
        block = b"A" * 16
        ct = aes.encrypt_ecb(key, block * 3)
        self.assertEqual(ct[0:16], ct[16:32])
        self.assertEqual(ct[16:32], ct[32:48])


if __name__ == "__main__":
    unittest.main()
