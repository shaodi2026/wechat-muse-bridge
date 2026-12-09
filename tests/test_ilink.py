import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))


from wechat_muse_bridge.ilink import (AuthExpiredError, BackoffPolicy,
                                      IlinkClient, IlinkConfig, IlinkError,
                                      QrStatus)
from wechat_muse_bridge.mock_server import MockIlinkServer


class TestIlinkMock(unittest.TestCase):
    def setUp(self):
        self.server = MockIlinkServer()
        self.base = self.server.start()
        self.client = IlinkClient(IlinkConfig(base_url=self.base))

    def tearDown(self):
        self.server.stop()

    def login(self):
        qr = self.client.fetch_qrcode()
        return self.client.wait_for_login(qr["qrcode_id"], interval=0.01)

    def test_fetch_qrcode(self):
        qr = self.client.fetch_qrcode()
        self.assertEqual(qr["qrcode_id"], "qr-mock-1")

    def test_qr_status_scanned_then_confirmed(self):
        qr = self.client.fetch_qrcode()
        s1, _ = self.client.poll_qrcode_status(qr["qrcode_id"])
        self.assertEqual(s1, QrStatus.SCANNED)
        s2, result = self.client.poll_qrcode_status(qr["qrcode_id"])
        self.assertEqual(s2, QrStatus.CONFIRMED)
        self.assertEqual(result.bot_token, "mock-bot-token")
        self.assertEqual(result.account_id, "mock-bot-1")

    def test_wait_for_login_sets_token(self):
        self.login()
        self.assertEqual(self.client.bot_token, "mock-bot-token")
        self.assertGreater(self.client.login_at, 0)

    def test_get_updates_empty(self):
        self.login()
        self.assertEqual(self.client.get_updates(), [])

    def test_get_updates_parses_message(self):
        self.login()
        self.server.push_inbound("u1", "你好")
        msgs = self.client.get_updates()
        self.assertEqual(len(msgs), 1)
        self.assertEqual(msgs[0].sender, "u1")
        self.assertEqual(msgs[0].text, "你好")

    def test_cursor_advances(self):
        self.login()
        self.client.get_updates()
        c1 = self.client.cursor
        self.client.get_updates()
        self.assertNotEqual(c1, self.client.cursor)

    def test_context_token_cached(self):
        self.login()
        self.server.push_inbound("u1", "hi", context_token="ctx-9")
        self.client.get_updates()
        self.assertEqual(self.client.context_token_for("u1"), "ctx-9")

    def test_send_text_records_outbound(self):
        self.login()
        r = self.client.send_text("u1", "hello")
        self.assertTrue(r.message_id)
        self.assertEqual(len(self.server.outbound), 1)
        sent = self.server.outbound[0]
        self.assertEqual(sent["item_list"][0]["text_item"]["text"], "hello")

    def test_send_uses_cached_context_token(self):
        self.login()
        self.server.push_inbound("u1", "hi", context_token="ctx-7")
        self.client.get_updates()
        self.client.send_text("u1", "reply")
        self.assertEqual(self.server.outbound[0]["context_token"], "ctx-7")

    def test_send_without_login_raises(self):
        c = IlinkClient(IlinkConfig(base_url=self.base))
        with self.assertRaises(IlinkError):
            c.send_text("u1", "x")

    def test_proactive_without_context_raises(self):
        self.login()
        with self.assertRaises(IlinkError):
            self.client.proactive_text("nobody", "hi")

    def test_proactive_after_inbound(self):
        self.login()
        self.server.push_inbound("u1", "hi")
        self.client.get_updates()
        r = self.client.proactive_text("u1", "简报来了")
        self.assertTrue(r.message_id)

    def test_verify_echo(self):
        self.login()
        r = self.client.send_text("u1", "echo me")
        sent = self.server.outbound[0]
        self.assertEqual(sent["message_type"], 2)  # BOT per official iLink spec
        self.assertEqual(sent["from_user_id"], "")
        self.assertTrue(sent["client_id"].startswith("openclaw-weixin:"))
        ok = self.client.verify_echo(sent["client_id"], timeout=3)
        self.assertTrue(ok)

    def test_upload_media_encrypts(self):
        self.login()
        data = b"fake-png-bytes" * 10
        media = self.client.upload_media(data, filename="a.png")
        stored = self.server.uploads[media["filekey"]]
        self.assertNotEqual(stored, data)
        self.assertEqual(len(stored) % 16, 0)
        self.assertEqual(media["rawsize"], len(data))

    def test_send_media(self):
        self.login()
        r = self.client.send_media("u1", b"imgbytes", filename="a.png")
        self.assertTrue(r.message_id)
        item = self.server.outbound[0]["item_list"][0]
        self.assertEqual(item["type"], 2)  # IMAGE per official iLink spec

    def test_bad_token_auth_expired(self):
        c = IlinkClient(IlinkConfig(base_url=self.base), bot_token="wrong")
        with self.assertRaises(AuthExpiredError):
            c.get_updates()

    def test_poll_failure_counted(self):
        c = IlinkClient(IlinkConfig(base_url=self.base), bot_token="wrong")
        with self.assertRaises(IlinkError):
            c.get_updates()
        self.assertEqual(c.poll_failures, 1)

    def test_poll_success_resets_failures(self):
        self.login()
        self.client.poll_failures = 3
        self.client.get_updates()
        self.assertEqual(self.client.poll_failures, 0)


class TestBackoff(unittest.TestCase):
    def test_grows_and_caps(self):
        b = BackoffPolicy(base=1.0, cap=8.0)
        delays = [b.next_delay() for _ in range(6)]
        self.assertEqual(delays[:4], [1.0, 2.0, 4.0, 8.0])
        self.assertEqual(delays[4], 8.0)

    def test_reset(self):
        b = BackoffPolicy()
        b.next_delay()
        b.reset()
        self.assertEqual(b.next_delay(), 1.0)

    def test_failures_count(self):
        b = BackoffPolicy()
        b.next_delay()
        b.next_delay()
        self.assertEqual(b.failures, 2)


class TestQrGetEndpoints(unittest.TestCase):
    """Real gateway QR endpoints are GET-only (verified 2026-12-10)."""

    def setUp(self):
        self.server = MockIlinkServer()
        self.server.start()
        self.client = IlinkClient(IlinkConfig(base_url=self.server.base_url))

    def tearDown(self):
        self.server.stop()

    def test_fetch_qrcode_uses_get_shape(self):
        qr = self.client.fetch_qrcode()
        self.assertEqual(qr["qrcode_id"], "qr-mock-1")
        self.assertIn("qrcode_img_content", qr)
        self.assertTrue(qr["qrcode_img_content"].endswith(".png"))

    def test_post_qrcode_rejected_like_real_gateway(self):
        with self.assertRaises(IlinkError):
            self.client._request("/ilink/bot/get_bot_qrcode",
                                 {"bot_type": "3"}, auth=False)

    def test_status_confirmed_maps_ilink_bot_id(self):
        qr = self.client.fetch_qrcode()
        result = self.client.wait_for_login(qr["qrcode_id"], interval=0.01)
        self.assertEqual(result.account_id, "mock-bot-1")
        self.assertTrue(result.bot_token)

    def test_media_items_parsed_and_downloadable(self):
        self.client.wait_for_login(
            self.client.fetch_qrcode()["qrcode_id"], interval=0.01)
        self.server.push_raw({
            "msg_id": "m-media-1", "from_user_id": "owner-wx",
            "context_token": "ctx-1",
            "item_list": [
                {"type": "text", "text_item": {"text": "去水印 右下角"}},
                {"type": "image",
                 "image_item": {"url": self.server.base_url + "/cdn/test.png"}},
            ]})
        msgs = self.client.get_updates()
        media = [m for m in msgs if (m.raw or {}).get("media")]
        self.assertEqual(len(media), 1)
        desc = media[0].raw["media"][0]["descriptor"]
        data = self.client.download_media(desc)
        self.assertTrue(data.startswith(b"\x89PNG"))


if __name__ == "__main__":
    unittest.main()
