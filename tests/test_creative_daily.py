import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))


import time
import zlib

from wechat_muse_bridge.provider import HookProvider, Provider
from wechat_muse_bridge.plugins import creative, daily


class TestCreative(unittest.TestCase):
    def test_draw_without_provider_degrades(self):
        r = creative.draw_image(Provider(), "一只猫")
        self.assertIn("生成模型", r.text)
        self.assertEqual(r.media, b"")

    def test_draw_with_hook_provider(self):
        p = HookProvider(handler=lambda kind, arg: b"PNGDATA")
        r = creative.draw_image(p, "一只猫")
        self.assertEqual(r.media, b"PNGDATA")

    def test_draw_empty_description(self):
        r = creative.draw_image(Provider(), "  ")
        self.assertIn("用法", r.text)

    def test_edit_without_image(self):
        r = creative.edit_image(Provider(), b"", "换风格")
        self.assertIn("先发一张图片", r.text)

    def test_edit_with_hook(self):
        p = HookProvider(handler=lambda kind, arg: b"EDITED")
        r = creative.edit_image(p, b"img", "换水彩")
        self.assertEqual(r.media, b"EDITED")

    def test_copywriting_kinds(self):
        for kind in ("moments", "xiaohongshu", "ad", "blessing"):
            out = creative.copywriting(kind, "橘猫")
            self.assertIn("橘猫", out)

    def test_copywriting_tones_differ(self):
        a = creative.copywriting("moments", "春天", "warm")
        b = creative.copywriting("moments", "春天", "playful")
        self.assertNotEqual(a, b)

    def test_copywriting_bad_kind(self):
        self.assertIn("可选", creative.copywriting("nope", "x"))

    def test_copywriting_provider_polish(self):
        p = HookProvider(handler=lambda kind, arg: "润色后文案")
        self.assertEqual(creative.copywriting("ad", "鞋", provider=p), "润色后文案")

    def test_love_talk_modes(self):
        for mode in ("土味", "温柔", "文艺"):
            out = creative.love_talk("小美", mode, seed=1)
            self.assertIn("小美", out)

    def test_love_talk_seed_rotates(self):
        outs = {creative.love_talk("你", "gentle", seed=i) for i in range(3)}
        self.assertEqual(len(outs), 3)

    def test_summarize_extractive(self):
        text = "第一句话是结论部分比较长一些。第二句补充细节内容。第三句说明影响范围。第四句给出后续建议。"
        out = creative.summarize_text(text)
        self.assertIn("一句话结论", out)
        self.assertIn("要点", out)

    def test_summarize_empty(self):
        self.assertIn("没有", creative.summarize_text("  "))

    def test_summarize_provider(self):
        p = HookProvider(handler=lambda kind, arg: "AI摘要")
        self.assertEqual(creative.summarize_text("长文本内容", provider=p), "AI摘要")


def make_pdf(text: str) -> bytes:
    stream = f"BT ({text}) Tj ET".encode()
    comp = zlib.compress(stream)
    return (b"%PDF-1.4\n1 0 obj<</Length " + str(len(comp)).encode() +
            b"/Filter/FlateDecode>>stream\n" + comp + b"\nendstream endobj\n%%EOF")


class TestPdf(unittest.TestCase):
    def test_extract_text(self):
        out = creative.extract_pdf_text(make_pdf("Hello WeChat"))
        self.assertIn("Hello WeChat", out)

    def test_not_pdf(self):
        with self.assertRaises(creative.PdfError):
            creative.extract_pdf_text(b"hello")

    def test_scanned_pdf_message(self):
        pdf = b"%PDF-1.4\n1 0 obj<</Length 4>>stream\nxxxx\nendstream endobj\n%%EOF"
        with self.assertRaises(creative.PdfError) as cm:
            creative.extract_pdf_text(pdf)
        self.assertIn("扫描件", str(cm.exception))


class TestDaily(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.now = [time.mktime((2026, 12, 10, 10, 0, 0, 0, 0, -1))]

    def tearDown(self):
        self.tmp.cleanup()

    def test_ledger_add_and_summary(self):
        led = daily.Ledger(self.tmp.name, clock=lambda: self.now[0])
        led.add(35, "午餐", "expense")
        led.add(5000, "工资", "income")
        s = led.month_summary(2026, 12)
        self.assertEqual(s["expense"], 35.0)
        self.assertEqual(s["income"], 5000.0)
        self.assertEqual(s["net"], 4965.0)

    def test_ledger_other_month_excluded(self):
        led = daily.Ledger(self.tmp.name, clock=lambda: self.now[0])
        led.add(10)
        self.assertEqual(led.month_summary(2026, 11)["count"], 0)

    def test_ledger_persistence(self):
        led = daily.Ledger(self.tmp.name, clock=lambda: self.now[0])
        led.add(10)
        led2 = daily.Ledger(self.tmp.name)
        self.assertEqual(len(led2.entries), 1)

    def test_memo_due_once(self):
        memos = daily.MemoStore(self.tmp.name, clock=lambda: self.now[0])
        memos.add("开会", remind_at=self.now[0] + 60)
        self.assertEqual(memos.due(), [])
        self.now[0] += 61
        self.assertEqual(len(memos.due()), 1)
        self.assertEqual(memos.due(), [])

    def test_memo_complete(self):
        memos = daily.MemoStore(self.tmp.name, clock=lambda: self.now[0])
        memos.add("买牛奶")
        self.assertTrue(memos.complete(0))
        self.assertEqual(memos.pending(), [])

    def test_parse_remind_minutes(self):
        ts = daily.parse_remind_time("30分钟后开会", now=self.now[0])
        self.assertEqual(ts, self.now[0] + 1800)

    def test_parse_remind_tomorrow(self):
        ts = daily.parse_remind_time("明天15:00开会", now=self.now[0])
        import datetime
        dt = datetime.datetime.fromtimestamp(ts)
        self.assertEqual((dt.day, dt.hour), (11, 15))

    def test_parse_remind_none(self):
        self.assertIsNone(daily.parse_remind_time("随便聊聊", now=self.now[0]))

    def test_calculate_basic(self):
        self.assertEqual(daily.calculate("6*7+8"), 50.0)

    def test_calculate_parens(self):
        self.assertEqual(daily.calculate("(3+4)*5"), 35.0)

    def test_calculate_rejects_names(self):
        with self.assertRaises(Exception):
            daily.calculate("open('x')")

    def test_calculate_power_guard(self):
        with self.assertRaises(Exception):
            daily.calculate("2**99999")

    def test_rate_convert(self):
        r = daily.RateProvider()
        out = r.convert(100, "USD", "CNY")
        self.assertIn("720.00", out)
        self.assertIn("示例汇率", out)

    def test_rate_unsupported(self):
        self.assertIn("暂不支持", daily.RateProvider().convert(1, "XXX", "CNY"))

    def test_weather_unconfigured(self):
        self.assertIn("未配置", daily.WeatherProvider().briefing("杭州"))

    def test_weather_with_fetcher(self):
        w = daily.WeatherProvider(fetcher=lambda c: {"condition": "晴", "temp_low": 5, "temp_high": 15, "advice": "穿外套"})
        out = w.briefing("杭州")
        self.assertIn("晴", out)

    def test_birthday_upcoming(self):
        store = daily.BirthdayStore(self.tmp.name)
        store.add("张三", 12, 12)
        ups = store.upcoming(days=7, now=self.now[0])
        self.assertEqual(ups[0]["in_days"], 2)

    def test_birthday_wraps_year(self):
        store = daily.BirthdayStore(self.tmp.name)
        store.add("李四", 1, 2)
        ups = store.upcoming(days=30, now=self.now[0])
        self.assertEqual(len(ups), 1)

    def test_daily_briefing_content(self):
        memos = daily.MemoStore(self.tmp.name, clock=lambda: self.now[0])
        memos.add("写周报")
        b = daily.BirthdayStore(self.tmp.name)
        out = daily.daily_briefing(memos, b, now=self.now[0])
        self.assertIn("写周报", out)
        self.assertIn("每日简报", out)

    def test_phone_card(self):
        out = daily.phone_card("张三", "13900000000")
        self.assertIn("tel:13900000000", out)
        self.assertIn("未向机器人开放", out)

    def test_phone_card_bad_number(self):
        self.assertIn("号码无效", daily.phone_card("张三", "abc"))

    def test_call_reminder(self):
        out = daily.call_reminder("张三", "13900000000", "明天15:00")
        self.assertIn("呼叫提醒", out)

    def test_translate_dict(self):
        self.assertEqual(daily.translate("谢谢"), "thank you")
        self.assertEqual(daily.translate("hello"), "你好")

    def test_translate_unknown_degrades(self):
        self.assertIn("离线词典无此条目", daily.translate("量子纠缠"))

    def test_voice_degrades(self):
        self.assertIn("语音模型", daily.speech_to_text(b"x"))
        self.assertIn("语音模型", daily.text_to_speech("hi"))


if __name__ == "__main__":
    unittest.main()
