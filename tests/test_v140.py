import unittest
from wechat_muse_bridge.cases import faq_answer, FAQ_ANSWERS
from wechat_muse_bridge import ilink

class TestFaq(unittest.TestCase):
    def test_ban(self): self.assertIn("官方", faq_answer("会不会被封号？"))
    def test_vpn(self): self.assertIn("不用挂梯子", faq_answer("需要一直挂梯子吗"))
    def test_hours(self): self.assertIn("自动重连", faq_answer("能做到24小时不断吗"))
    def test_speed(self): self.assertIn("秒级", faq_answer("回复速度怎么样"))
    def test_accounts(self): self.assertIn("一个微信号", faq_answer("需要两个微信号吗"))
    def test_price(self): self.assertIn("60 天", faq_answer("这个收费吗"))
    def test_none(self): self.assertIsNone(faq_answer("今天天气怎么样"))
    def test_all_keys(self): self.assertEqual(len(FAQ_ANSWERS), 12)
    def test_capacity(self): self.assertIn("6 个视频", faq_answer("一天总共能生成多少个视频或者多少秒"))
    def test_capacity2(self): self.assertIn("60 秒", faq_answer("一天可以做多少视频生成"))

class TestMediaSend(unittest.TestCase):
    def test_methods_exist(self):
        c = ilink.IlinkClient.__new__(ilink.IlinkClient)
        for m in ("send_video", "send_file", "_send_items"):
            self.assertTrue(hasattr(c, m), m)

if __name__ == "__main__": unittest.main()
