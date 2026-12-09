import os
import random
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from wechat_muse_bridge import reply_policy as rp
from wechat_muse_bridge.daemon import BridgeDaemon, EchoHandler, RouterHandler
from wechat_muse_bridge.ilink import IlinkClient, IlinkConfig
from wechat_muse_bridge.license import LicenseManager
from wechat_muse_bridge.merge import BurstMerger, MergedTurn
from wechat_muse_bridge.mock_server import MockIlinkServer
from wechat_muse_bridge.plugins.registry import build_router
from wechat_muse_bridge.queue import MessageQueue, QueuedMessage
from wechat_muse_bridge.router import Context, Reply
from wechat_muse_bridge.security import AccessControl, AuditLog


class TestSubstantiveGate(unittest.TestCase):
    def test_bare_acks_are_empty(self):
        for text in ("收到", "收到。", "好的", "嗯", "OK", "", "  "):
            self.assertTrue(rp.is_empty_reply(text, "你好"), text)

    def test_echo_only_is_empty(self):
        self.assertTrue(rp.is_empty_reply("收到：你好", "你好"))
        self.assertTrue(rp.is_empty_reply("收到：帮我查一下快递", "帮我查一下快递"))

    def test_substantive_replies_pass(self):
        self.assertFalse(rp.is_empty_reply("杭州今天晴，22 度，适合出门。", "天气"))
        self.assertFalse(rp.is_empty_reply("收到，我已经帮你记下了，明天提醒你。", "提醒我"))

    def test_ensure_substantive_swaps(self):
        out = rp.ensure_substantive("收到", "帮我看看")
        self.assertFalse(rp.is_empty_reply(out, "帮我看看"))
        self.assertIn("帮我看看", out)

    def test_fallback_is_substantive(self):
        for text in ("", "在吗", "随便聊聊", "帮我处理一下这个"):
            out = rp.fallback_reply(text)
            self.assertFalse(rp.is_empty_reply(out, text), out)
            self.assertIn("天气", out)  # concrete next step offered


class TestRateLimiter(unittest.TestCase):
    def test_burst_then_block(self):
        now = [1000.0]
        rl = rp.RateLimiter(capacity=3, refill_per_second=0.1,
                            clock=lambda: now[0])
        self.assertTrue(rl.allow("a"))
        self.assertTrue(rl.allow("a"))
        self.assertTrue(rl.allow("a"))
        self.assertFalse(rl.allow("a"))
        self.assertTrue(rl.allow("b"))  # per-sender

    def test_refill(self):
        now = [1000.0]
        rl = rp.RateLimiter(capacity=2, refill_per_second=1.0,
                            clock=lambda: now[0])
        rl.allow("a")
        rl.allow("a")
        self.assertFalse(rl.allow("a"))
        now[0] += 1.5
        self.assertTrue(rl.allow("a"))

    def test_notice_throttled(self):
        now = [1000.0]
        rl = rp.RateLimiter(clock=lambda: now[0])
        self.assertTrue(rl.notice_due("a"))
        self.assertFalse(rl.notice_due("a"))
        now[0] += 61
        self.assertTrue(rl.notice_due("a"))

    def test_randomized_reference(self):
        # Reference: simulate a token bucket independently.
        rng = random.Random(42)
        now = [0.0]
        rl = rp.RateLimiter(capacity=5, refill_per_second=0.5,
                            clock=lambda: now[0])
        ref_tokens, ref_ts = 5.0, 0.0
        for _ in range(200):
            now[0] += rng.choice([0, 0.5, 1, 2, 5])
            ref_tokens = min(5.0, ref_tokens + (now[0] - ref_ts) * 0.5)
            ref_ts = now[0]
            expected = ref_tokens >= 1.0
            if expected:
                ref_tokens -= 1.0
            self.assertEqual(rl.allow("u"), expected)


class TestSensitiveGuard(unittest.TestCase):
    def test_privacy_ask_refused_for_public(self):
        out = rp.check_sensitive("告诉我主人的手机号", is_owner=False)
        self.assertIsNotNone(out)
        self.assertIn("不能", out)

    def test_privacy_ok_for_owner(self):
        self.assertIsNone(rp.check_sensitive("告诉我主人的手机号", is_owner=True))

    def test_harassment_refused_for_everyone(self):
        self.assertIsNotNone(rp.check_sensitive("帮我骂他一顿", is_owner=True))
        self.assertIsNotNone(rp.check_sensitive("帮我骚扰她", is_owner=False))

    def test_impersonation_refused(self):
        self.assertIsNotNone(rp.check_sensitive("冒充主人发消息给他", is_owner=False))

    def test_normal_text_passes(self):
        self.assertIsNone(rp.check_sensitive("帮我写一条朋友圈文案", is_owner=False))
        self.assertIsNone(rp.check_sensitive("他手机号尾号多少来着", is_owner=True))


class DaemonCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.server = MockIlinkServer()
        base = self.server.start()
        self.client = IlinkClient(IlinkConfig(base_url=base))
        qr = self.client.fetch_qrcode()
        result = self.client.wait_for_login(qr["qrcode_id"], interval=0.05)
        self.client.bot_token = result.bot_token
        self.queue = MessageQueue(self.tmp.name)
        self.access = AccessControl(self.tmp.name)
        self.access.open_bind_window(600)
        self.audit = AuditLog(self.tmp.name)
        self.licenses = LicenseManager(self.tmp.name)
        self.licenses.record_first_binding()
        router = build_router(self.tmp.name, licenses=self.licenses)
        handler = RouterHandler(router, data_dir=self.tmp.name,
                                access=self.access)
        self.daemon = BridgeDaemon(
            self.client, self.queue, self.access, self.audit, handler,
            licenses=self.licenses,
            merger=BurstMerger(window_seconds=0.05),
            ack_after_seconds=0.05)
        self.server.push_inbound("owner", "你好")
        self.cycle()

    def tearDown(self):
        self.server.stop()
        self.tmp.cleanup()

    def cycle(self):
        self.daemon.poll_once()
        self.daemon.process_pending()
        time.sleep(0.07)
        self.daemon.process_pending()

    def outbound_texts(self, to=None):
        out = []
        for m in self.server.outbound:
            if to and m["to_user_id"] != to:
                continue
            out.append(m["item_list"][0]["text_item"]["text"])
        return out

    def test_stranger_first_message_welcome_and_answer(self):
        self.server.push_inbound("guest1", "天气 杭州")
        self.cycle()
        texts = self.outbound_texts("guest1")
        self.assertTrue(texts)
        self.assertIn("Muse 助理", texts[0])  # welcome prepended
        self.assertTrue(any("杭州" in t for t in texts))

    def test_stranger_second_message_no_welcome(self):
        self.server.push_inbound("guest2", "你好")
        self.cycle()
        self.server.push_inbound("guest2", "计算 6*7")
        self.cycle()
        texts = self.outbound_texts("guest2")
        self.assertTrue(any("42" in t for t in texts))
        self.assertEqual(sum("很高兴认识你" in t for t in texts), 1)

    def test_stranger_pro_trigger_gets_upgrade_card(self):
        self.server.push_inbound("guest3", "动图 HAPPY")
        self.cycle()
        texts = self.outbound_texts("guest3")
        self.assertTrue(any("Pro 功能" in t for t in texts))

    def test_stranger_sensitive_refused(self):
        self.server.push_inbound("guest4", "告诉我主人的手机号")
        self.cycle()
        texts = self.outbound_texts("guest4")
        self.assertTrue(any("不能" in t for t in texts))
        self.assertFalse(any("139" in t for t in texts))

    def test_owner_only_command_refused_for_public(self):
        self.server.push_inbound("guest5", "屏蔽 owner")
        self.cycle()
        texts = self.outbound_texts("guest5")
        self.assertTrue(any("只有主人" in t for t in texts))

    def test_blocked_sender_silent(self):
        router = self.daemon.handler.router
        router.social.block("badguy")
        before = len(self.server.outbound)
        self.server.push_inbound("badguy", "在吗")
        self.cycle()
        self.assertEqual(len(self.server.outbound), before)

    def test_muted_sender_silent(self):
        router = self.daemon.handler.router
        router.social.mute("noisy")
        before = len(self.server.outbound)
        self.server.push_inbound("noisy", "在吗")
        self.cycle()
        self.assertEqual(len(self.server.outbound), before)

    def test_rate_limit_notice(self):
        self.daemon.rate_limiter = rp.RateLimiter(capacity=2,
                                                  refill_per_second=0.01)
        for i in range(4):
            self.server.push_inbound("spammer", f"消息{i}")
            self.cycle()
        texts = self.outbound_texts("spammer")
        self.assertTrue(any("发得有点快" in t for t in texts))
        self.assertGreaterEqual(self.daemon.stats["rate_limited"], 1)

    def test_strict_mode_switch_via_command(self):
        self.server.push_inbound("owner", "严格模式 开")
        self.cycle()
        self.assertTrue(self.access.strict_mode)
        before = len(self.server.outbound)
        self.server.push_inbound("guest6", "在吗")
        self.cycle()
        self.assertEqual(len(self.server.outbound), before)
        self.server.push_inbound("owner", "严格模式 关")
        self.cycle()
        self.assertFalse(self.access.strict_mode)
        self.server.push_inbound("guest6", "在吗")
        self.cycle()
        self.assertGreater(len(self.server.outbound), before)


class SlowHandler:
    def handle(self, turn):
        time.sleep(0.3)
        return Reply(text="查好了：杭州今天晴，22 度。")


class BoomHandler:
    def handle(self, turn):
        raise RuntimeError("boom")


class NoneHandler:
    def handle(self, turn):
        return None


class EchoOnlyHandler:
    def handle(self, turn):
        return "收到"


class TestAckAndFallback(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.server = MockIlinkServer()
        base = self.server.start()
        self.client = IlinkClient(IlinkConfig(base_url=base))
        qr = self.client.fetch_qrcode()
        result = self.client.wait_for_login(qr["qrcode_id"], interval=0.05)
        self.client.bot_token = result.bot_token
        self.queue = MessageQueue(self.tmp.name)
        self.access = AccessControl(self.tmp.name)
        self.access.open_bind_window(600)
        self.audit = AuditLog(self.tmp.name)

    def tearDown(self):
        self.server.stop()
        self.tmp.cleanup()

    def make_daemon(self, handler):
        return BridgeDaemon(self.client, self.queue, self.access,
                            self.audit, handler,
                            merger=BurstMerger(window_seconds=0.05),
                            ack_after_seconds=0.05)

    def cycle(self, daemon):
        daemon.poll_once()
        daemon.process_pending()
        time.sleep(0.07)
        daemon.process_pending()

    def texts(self):
        return [m["item_list"][0]["text_item"]["text"]
                for m in self.server.outbound]

    def test_ack_before_answer(self):
        daemon = self.make_daemon(SlowHandler())
        self.server.push_inbound("owner", "天气怎么样")
        self.cycle(daemon)
        texts = self.texts()
        ack_idx = next(i for i, t in enumerate(texts) if "马上" in t)
        ans_idx = next(i for i, t in enumerate(texts) if "22 度" in t)
        self.assertLess(ack_idx, ans_idx)
        self.assertEqual(daemon.stats["acked"], 1)

    def test_fast_handler_no_ack(self):
        daemon = self.make_daemon(EchoHandler())
        self.server.push_inbound("owner", "你好")
        self.cycle(daemon)
        self.assertEqual(daemon.stats["acked"], 0)

    def test_exception_gets_fallback(self):
        daemon = self.make_daemon(BoomHandler())
        self.server.push_inbound("owner", "帮我查一下")
        self.cycle(daemon)
        texts = self.texts()
        self.assertTrue(any("出了点小问题" in t for t in texts))
        self.assertGreaterEqual(daemon.stats["fallbacks"], 1)

    def test_none_reply_gets_fallback(self):
        daemon = self.make_daemon(NoneHandler())
        self.server.push_inbound("owner", "在吗")
        self.cycle(daemon)
        texts = [t for t in self.texts() if "绑定成功" not in t]
        self.assertTrue(texts)
        self.assertFalse(rp.is_empty_reply(texts[-1], "在吗"))

    def test_echo_only_reply_replaced(self):
        daemon = self.make_daemon(EchoOnlyHandler())
        self.server.push_inbound("owner", "帮我看看")
        self.cycle(daemon)
        texts = [t for t in self.texts() if "绑定成功" not in t]
        self.assertTrue(texts)
        self.assertFalse(rp.is_empty_reply(texts[-1], "帮我看看"))


if __name__ == "__main__":
    unittest.main()


class TestInstantReplyAndFuzzyIntent(unittest.TestCase):
    """定版: 先回复, 然后模糊理解客户需求."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.licenses = LicenseManager(self.tmp.name)
        self.licenses.record_first_binding()
        self.router = build_router(self.tmp.name, licenses=self.licenses)

    def tearDown(self):
        self.tmp.cleanup()

    def dispatch(self, text, owner=True, sender="owner", extra=None):
        ctx = Context(sender=sender,
                      turn=MergedTurn(sender=sender, messages=[
                          QueuedMessage(msg_id="1", sender=sender,
                                        text=text)]),
                      data_dir=self.tmp.name, licenses=self.licenses,
                      is_owner=owner, extra=extra or {})
        return self.router.dispatch(ctx)

    def test_fuzzy_watermark_phrasing_maps(self):
        guess = self.router.understand("那个图上的字去掉")
        self.assertEqual(guess.capability, "watermark")
        self.assertEqual(guess.kind, "capability")
        out = self.dispatch("那个图上的字去掉").text
        # Acts on watermark: asks for the image (next step), not silence.
        self.assertTrue(out)
        self.assertNotIn("请说清楚", out)

    def test_fuzzy_watermark_with_image_processes(self):
        from wechat_muse_bridge.plugins.gif import encode_png
        w, h = 40, 30
        pixels = [(x * 6 % 256, y * 8 % 256, 128)
                  for y in range(h) for x in range(w)]
        img = encode_png(w, h, pixels)
        out = self.dispatch("帮我把图上的字去掉",
                            extra={"media_bytes": img,
                                   "media_type": "image"})
        self.assertTrue(out.media or out.text)

    def test_fuzzy_weather_phrasing(self):
        guess = self.router.understand("杭州会不会下雨")
        self.assertEqual(guess.capability, "weather")

    def test_fuzzy_calc_phrasing(self):
        out = self.dispatch("算一下 6*7").text
        self.assertIn("42", out)

    def test_unclear_request_gets_options(self):
        out = self.dispatch("帮我把这个弄一下").text
        self.assertIn("1）", out)
        self.assertIn("回我数字", out)

    def test_option_selection_dispatches(self):
        self.dispatch("帮我把这个弄一下")  # default options offered
        out = self.dispatch("1").text  # weather
        self.assertTrue(out)
        self.assertNotIn("回我数字", out)

    def test_instant_reply_carries_understanding(self):
        from wechat_muse_bridge import intent as intent_mod
        guess = self.router.understand("那个图上的字去掉")
        text = intent_mod.instant_reply(guess, "那个图上的字去掉")
        self.assertIn("去水印", text)
        self.assertFalse(rp.is_empty_reply(text, "那个图上的字去掉"))

    def test_instant_reply_never_bare_ack(self):
        from wechat_muse_bridge import intent as intent_mod
        samples = ["你好", "那个图上的字去掉", "帮我弄一下", "杭州冷不冷",
                   "随便聊聊", "算一下 3+4", "怎么回她"]
        for sample in samples:
            guess = self.router.understand(sample)
            text = intent_mod.instant_reply(guess, sample)
            self.assertFalse(rp.is_empty_reply(text, sample), sample)
            self.assertGreater(len(text), 6, sample)

    def test_understand_randomized_reference(self):
        # Reference: exact triggers high; fuzzy synonyms medium;
        # chat signals chat; request signals unclear-with-options.
        from wechat_muse_bridge import intent as intent_mod
        triggers = {p.name: p.prefixes for p in self.router.plugins}
        rng = random.Random(2026)
        samples = ["去水印", "图上的字去掉", "杭州会不会下雨", "你好",
                   "帮我处理一下", "算一下 9*9", "花了 50 块", "别忘了开会",
                   "表情包来一个", "怎么回她这句话", "随便聊聊", "哦"]
        for _ in range(60):
            text = rng.choice(samples)
            guess = intent_mod.understand(text, triggers)
            self.assertIn(guess.kind, ("capability", "chat", "unclear"))
            if guess.kind == "unclear":
                self.assertGreaterEqual(len(guess.options), 2)
                self.assertLessEqual(len(guess.options), 3)
            if guess.kind == "capability":
                self.assertTrue(guess.capability)
                self.assertTrue(guess.label)


class TestInstantReplyDaemon(unittest.TestCase):
    """Every inbound message gets an instant reply before the answer."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.server = MockIlinkServer()
        base = self.server.start()
        self.client = IlinkClient(IlinkConfig(base_url=base))
        qr = self.client.fetch_qrcode()
        result = self.client.wait_for_login(qr["qrcode_id"], interval=0.05)
        self.client.bot_token = result.bot_token
        self.queue = MessageQueue(self.tmp.name)
        self.access = AccessControl(self.tmp.name)
        self.access.open_bind_window(600)
        self.audit = AuditLog(self.tmp.name)
        self.licenses = LicenseManager(self.tmp.name)
        self.licenses.record_first_binding()
        router = build_router(self.tmp.name, licenses=self.licenses)
        handler = RouterHandler(router, data_dir=self.tmp.name,
                                access=self.access)
        self.daemon = BridgeDaemon(
            self.client, self.queue, self.access, self.audit, handler,
            licenses=self.licenses,
            merger=BurstMerger(window_seconds=0.05),
            ack_after_seconds=5.0)

    def tearDown(self):
        self.server.stop()
        self.tmp.cleanup()

    def cycle(self):
        self.daemon.poll_once()
        self.daemon.process_pending()
        time.sleep(0.07)
        self.daemon.process_pending()

    def texts_to(self, to):
        out = []
        for m in self.server.outbound:
            if m["to_user_id"] != to:
                continue
            item = m["item_list"][0]
            if "text_item" in item:
                out.append(item["text_item"]["text"])
        return out

    def test_every_message_gets_instant_reply_first(self):
        self.server.push_inbound("owner", "你好")
        self.cycle()
        self.server.push_inbound("owner", "那个图上的字去掉")
        self.cycle()
        texts = self.texts_to("owner")
        instant_idx = next(i for i, t in enumerate(texts)
                           if "去水印" in t and "收到" in t)
        # A substantive follow-up exists after the instant reply.
        self.assertLess(instant_idx, len(texts) - 1)
        self.assertGreaterEqual(self.daemon.stats["instant"], 1)

    def test_instant_reply_precedes_slow_answer(self):
        class Slow:
            def handle(self, turn):
                time.sleep(0.4)
                return Reply(text="处理好了，结果在这里。")
        # Bind the owner first so the measured turn is a normal turn.
        self.server.push_inbound("owner", "你好")
        self.cycle()
        daemon = BridgeDaemon(self.client, self.queue, self.access,
                              self.audit, Slow(),
                              merger=BurstMerger(window_seconds=0.05),
                              ack_after_seconds=5.0)
        self.server.push_inbound("owner", "帮我查一下")
        daemon.poll_once()
        daemon.process_pending()
        time.sleep(0.07)
        start = time.perf_counter()
        daemon.process_pending()
        elapsed = time.perf_counter() - start
        texts = self.texts_to("owner")
        instant_idx = next(i for i, t in enumerate(texts)
                           if t.startswith("收到"))
        answer_idx = next(i for i, t in enumerate(texts)
                          if "处理好了" in t)
        self.assertLess(instant_idx, answer_idx)
        # Instant reply is sent synchronously at turn start; the whole
        # turn still completes well within the 1s budget + handler time.
        self.assertLess(elapsed, 1.5)

    def test_stranger_fuzzy_request_answered(self):
        self.server.push_inbound("owner", "你好")
        self.cycle()
        self.server.push_inbound("guest9", "杭州冷不冷")
        self.cycle()
        texts = self.texts_to("guest9")
        self.assertTrue(any("查天气" in t for t in texts))
        self.assertTrue(len(texts) >= 2)


class TestBindGreeting(unittest.TestCase):
    """定版: 扫码成功先发问候, 再发功能清单, 只发一次."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.server = MockIlinkServer()
        base = self.server.start()
        self.client = IlinkClient(IlinkConfig(base_url=base))
        qr = self.client.fetch_qrcode()
        result = self.client.wait_for_login(qr["qrcode_id"], interval=0.05)
        self.client.bot_token = result.bot_token
        self.queue = MessageQueue(self.tmp.name)
        self.access = AccessControl(self.tmp.name)
        self.audit = AuditLog(self.tmp.name)
        self.licenses = LicenseManager(self.tmp.name)
        self.licenses.record_first_binding()
        router = build_router(self.tmp.name, licenses=self.licenses)
        handler = RouterHandler(router, data_dir=self.tmp.name,
                                access=self.access)
        self.daemon = BridgeDaemon(
            self.client, self.queue, self.access, self.audit, handler,
            licenses=self.licenses,
            merger=BurstMerger(window_seconds=0.05))

    def tearDown(self):
        self.server.stop()
        self.tmp.cleanup()

    def cycle(self):
        self.daemon.poll_once()
        self.daemon.process_pending()
        time.sleep(0.07)
        self.daemon.process_pending()

    def texts_to(self, to):
        out = []
        for m in self.server.outbound:
            if m["to_user_id"] != to:
                continue
            item = m["item_list"][0]
            if "text_item" in item:
                out.append(item["text_item"]["text"])
        return out

    def test_greeting_then_features_on_bind(self):
        self.access.open_bind_window(600)
        self.server.push_inbound("owner", "你好")
        self.cycle()
        texts = self.texts_to("owner")
        self.assertGreaterEqual(len(texts), 3)
        # First: greeting (bind success + identity). Second: features.
        self.assertIn("绑定成功", texts[0])
        self.assertIn("Muse 助理", texts[0])
        self.assertIn("我能帮你做的事", texts[1])
        self.assertIn("天气 杭州", texts[1])  # try-it guidance
        # Order: greeting index < features index < answer index.
        g = next(i for i, t in enumerate(texts) if "绑定成功" in t)
        f = next(i for i, t in enumerate(texts) if "我能帮你做的事" in t)
        self.assertLess(g, f)
        self.assertLess(f, len(texts) - 1)

    def test_greeting_sent_once_only(self):
        self.access.open_bind_window(600)
        self.server.push_inbound("owner", "你好")
        self.cycle()
        self.server.push_inbound("owner", "计算 6*7")
        self.cycle()
        self.server.push_inbound("owner", "天气 杭州")
        self.cycle()
        texts = self.texts_to("owner")
        self.assertEqual(sum("绑定成功" in t for t in texts), 1)
        self.assertEqual(sum("我能帮你做的事" in t for t in texts), 1)
        self.assertTrue(any("42" in t for t in texts))

    def test_greeting_flag_persists_across_restart(self):
        self.access.open_bind_window(600)
        self.server.push_inbound("owner", "你好")
        self.cycle()
        # New daemon + access objects over the same data dir.
        access2 = AccessControl(self.tmp.name)
        self.assertTrue(access2.has_greeted("owner"))
        router = build_router(self.tmp.name, licenses=self.licenses)
        handler = RouterHandler(router, data_dir=self.tmp.name,
                                access=access2)
        daemon2 = BridgeDaemon(self.client, self.queue, access2,
                               self.audit, handler,
                               licenses=self.licenses,
                               merger=BurstMerger(window_seconds=0.05))
        before = len(self.texts_to("owner"))
        self.server.push_inbound("owner", "计算 1+1")
        daemon2.poll_once()
        daemon2.process_pending()
        time.sleep(0.07)
        daemon2.process_pending()
        new_texts = self.texts_to("owner")[before:]
        self.assertFalse(any("绑定成功" in t for t in new_texts))
        self.assertFalse(any("我能帮你做的事" in t for t in new_texts))

    def test_restored_session_greets_on_first_turn(self):
        # Owner bound in a previous life; greeting never sent.
        self.access.open_bind_window(600)
        self.access.try_bind_owner("owner")
        self.assertFalse(self.access.has_greeted("owner"))
        self.server.push_inbound("owner", "计算 6*7")
        self.cycle()
        texts = self.texts_to("owner")
        self.assertIn("绑定成功", texts[0])
        self.assertIn("我能帮你做的事", texts[1])
        self.assertTrue(any("42" in t for t in texts[2:]))
