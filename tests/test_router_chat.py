import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))


from wechat_muse_bridge.license import LicenseManager
from wechat_muse_bridge.merge import MergedTurn
from wechat_muse_bridge.plugins.chat import ChatMemory, chat_reply
from wechat_muse_bridge.plugins.registry import build_router
from wechat_muse_bridge.queue import QueuedMessage
from wechat_muse_bridge.router import Context, Plugin, Router


def turn(text, sender="u1"):
    return MergedTurn(sender=sender,
                      messages=[QueuedMessage(msg_id="1", sender=sender, text=text)])


class TestRouter(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.licenses = LicenseManager(self.tmp.name)
        self.licenses.record_first_binding()
        self.router = build_router(self.tmp.name, licenses=self.licenses)

    def tearDown(self):
        self.tmp.cleanup()

    def dispatch(self, text):
        ctx = Context(sender="u1", turn=turn(text), data_dir=self.tmp.name,
                      licenses=self.licenses, is_owner=True)
        return self.router.dispatch(ctx)

    def test_calc_route(self):
        self.assertIn("42", self.dispatch("计算 6*7").text)

    def test_ledger_route(self):
        self.assertIn("已记账", self.dispatch("记账 支出 35 午餐").text)
        self.assertIn("35", self.dispatch("记账 汇总").text)

    def test_memo_route(self):
        self.assertIn("提醒", self.dispatch("提醒 明天15:00 开会").text)

    def test_translate_route(self):
        self.assertEqual(self.dispatch("翻译 谢谢").text, "thank you")

    def test_phone_route(self):
        self.assertIn("tel:", self.dispatch("电话 张三 13900000000").text)

    def test_rate_route(self):
        self.assertIn("USD", self.dispatch("汇率 100 USD CNY").text)

    def test_weather_route_degrades(self):
        self.assertIn("未配置", self.dispatch("天气 杭州").text)

    def test_help_route(self):
        out = self.dispatch("帮助").text
        self.assertIn("计算", out)
        self.assertIn("Pro", out)

    def test_gif_route_pro_trial(self):
        r = self.dispatch("动图 HAPPY")
        self.assertTrue(r.media.startswith(b"GIF89a"))

    def test_gif_countdown_route(self):
        r = self.dispatch("动图 倒计时")
        self.assertTrue(r.media.startswith(b"GIF89a"))

    def test_clean_route_returns_file(self):
        r = self.dispatch("清洗 a,b\n1,2\n1,2")
        self.assertEqual(r.filename, "cleaned.csv")
        self.assertIn(b"a,b", r.media)

    def test_invoice_route(self):
        out = self.dispatch("对账 发票号码,金额\n001,100").text
        self.assertIn("100", out)

    def test_meeting_route(self):
        out = self.dispatch("纪要 张三负责写方案").text
        self.assertIn("张三", out)

    def test_payroll_route(self):
        out = self.dispatch("薪资 20000").text
        self.assertIn("到手估算", out)

    def test_tidy_route(self):
        r = self.dispatch("整理 a,b\n1,2")
        self.assertEqual(r.filename, "tidy.csv")

    def test_copy_route(self):
        out = self.dispatch("文案 小红书 温馨 橘猫").text
        self.assertIn("橘猫", out)

    def test_love_route(self):
        out = self.dispatch("情话 温柔 小美").text
        self.assertIn("小美", out)

    def test_draw_route_degrades_without_provider(self):
        out = self.dispatch("画图 一只猫").text
        self.assertIn("生成模型", out)

    def test_block_route(self):
        self.assertIn("已屏蔽", self.dispatch("屏蔽 badguy").text)
        self.assertIn("badguy", self.dispatch("屏蔽").text)

    def test_quiet_route(self):
        self.assertIn("免打扰时段", self.dispatch("免打扰 23-8").text)

    def test_qrcard_route(self):
        self.assertIn("名片", self.dispatch("名片").text)

    def test_birthday_route(self):
        self.assertIn("已记录", self.dispatch("生日 张三 3-5").text)

    def test_briefing_route(self):
        self.assertIn("每日简报", self.dispatch("简报").text)

    def test_fallback_chat(self):
        out = self.dispatch("随便聊聊").text
        # Reply policy: substantive reply, never a bare "收到".
        self.assertIn("随便聊聊", out)
        self.assertNotEqual(out.strip(), "收到")
        self.assertIn("天气", out)

    def test_pro_locked_message(self):
        import time as _t
        locked = LicenseManager(self.tmp.name, clock=lambda: _t.time() + 365 * 86400)
        router = build_router(self.tmp.name, licenses=locked)
        ctx = Context(sender="u1", turn=turn("动图 HI"), data_dir=self.tmp.name,
                      licenses=locked)
        out = router.dispatch(ctx).text
        self.assertIn("Pro 功能", out)
        self.assertIn("license activate", out)

    def test_free_still_works_when_locked(self):
        import time as _t
        locked = LicenseManager(self.tmp.name, clock=lambda: _t.time() + 365 * 86400)
        router = build_router(self.tmp.name, licenses=locked)
        ctx = Context(sender="u1", turn=turn("计算 1+1"), data_dir=self.tmp.name,
                      licenses=locked)
        self.assertIn("2", router.dispatch(ctx).text)

    def test_match_prefix_with_colon(self):
        plugin, arg = self.router.match("计算：3+4")
        self.assertEqual(plugin.name, "calc")
        self.assertEqual(arg, "3+4")

    def test_match_none(self):
        plugin, _ = self.router.match("今天天气怎么样")
        self.assertIsNone(plugin)


class TestChatMemory(unittest.TestCase):
    def setUp(self):
        self.now = [1000.0]
        self.mem = ChatMemory(ttl_seconds=100, max_turns=2, clock=lambda: self.now[0])

    def test_add_and_history(self):
        self.mem.add("u1", "user", "hi")
        self.assertEqual(len(self.mem.history("u1")), 1)

    def test_users_isolated(self):
        self.mem.add("u1", "user", "a")
        self.mem.add("u2", "user", "b")
        self.assertEqual(self.mem.history("u1")[0]["content"], "a")
        self.assertEqual(self.mem.history("u2")[0]["content"], "b")

    def test_ttl_expiry(self):
        self.mem.add("u1", "user", "hi")
        self.now[0] += 101
        self.assertEqual(self.mem.history("u1"), [])

    def test_max_turns_cap(self):
        for i in range(10):
            self.mem.add("u1", "user", str(i))
        self.assertLessEqual(len(self.mem.history("u1")), 4)

    def test_clear(self):
        self.mem.add("u1", "user", "hi")
        self.assertTrue(self.mem.clear("u1"))
        self.assertEqual(self.mem.history("u1"), [])

    def test_user_cap_evicts_oldest(self):
        mem = ChatMemory(max_users=2, clock=lambda: self.now[0])
        mem.add("u1", "user", "a")
        self.now[0] += 1
        mem.add("u2", "user", "b")
        self.now[0] += 1
        mem.add("u3", "user", "c")
        self.assertEqual(mem.user_count(), 2)
        self.assertEqual(mem.history("u1"), [])

    def test_chat_reply_offline(self):
        out = chat_reply(self.mem, "u1", "你好")
        self.assertIn("你好", out)
        self.assertEqual(len(self.mem.history("u1")), 2)


if __name__ == "__main__":
    unittest.main()
