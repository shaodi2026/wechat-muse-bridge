import os
import random
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from wechat_muse_bridge.license import LicenseManager
from wechat_muse_bridge.merge import MergedTurn
from wechat_muse_bridge.plugins import advisor
from wechat_muse_bridge.plugins.registry import build_router
from wechat_muse_bridge.queue import QueuedMessage
from wechat_muse_bridge.router import Context


class FakeOcrProvider:
    name = "fake-ocr"

    def available(self):
        return True

    def ocr(self, image):
        return "对方: 今天好累，不想说话"

    def chat(self, prompt, system=""):
        raise AssertionError("chat not expected")


class TestAnalysis(unittest.TestCase):
    def test_emotion_low(self):
        a = advisor.analyze_message("今天好累，心情很差，想哭")
        self.assertEqual(a.emotion, "低落")

    def test_emotion_happy(self):
        a = advisor.analyze_message("哈哈太好了，好开心，想你")
        self.assertIn(a.emotion, ("开心", "撒娇"))

    def test_intent_invitation(self):
        a = advisor.analyze_message("周末一起看电影吗")
        self.assertEqual(a.intent, "邀约")

    def test_intent_apology(self):
        a = advisor.analyze_message("对不起，昨天是我的错")
        self.assertEqual(a.intent, "道歉")

    def test_short_message_cold_note(self):
        a = advisor.analyze_message("哦")
        self.assertTrue(any("简短" in n for n in a.tone_notes))

    def test_signals_birthday(self):
        sigs = advisor.detect_signals("明天是我生日，你会来吗")
        self.assertTrue(any(s.kind == "birthday" for s in sigs))

    def test_signals_low_mood(self):
        sigs = advisor.detect_signals("最近压力好大，失眠好几天了")
        self.assertTrue(any(s.kind == "low_mood" for s in sigs))

    def test_signals_agreement(self):
        sigs = advisor.detect_signals("说好了周六见，别忘了")
        self.assertTrue(any(s.kind == "agreement" for s in sigs))

    def test_signals_anniversary(self):
        sigs = advisor.detect_signals("下周是我们一周年纪念日")
        self.assertTrue(any(s.kind == "anniversary" for s in sigs))

    def test_no_signal_plain(self):
        self.assertEqual(advisor.detect_signals("今天天气不错"), [])


class TestSuggestions(unittest.TestCase):
    def test_three_styles_with_rationales(self):
        a = advisor.analyze_message("今天好累，不想说话")
        out = advisor.suggest_replies(a, "今天好累，不想说话")
        self.assertEqual(len(out), 3)
        self.assertEqual([s.style for s in out], list(advisor.STYLES))
        for s in out:
            self.assertTrue(s.text)
            self.assertTrue(s.rationale)

    def test_style_specified_variants(self):
        a = advisor.analyze_message("想你了")
        out = advisor.suggest_replies(a, "想你了", style="土味情话")
        self.assertEqual(len(out), 3)
        self.assertTrue(all(s.style == "土味情话" for s in out))
        self.assertEqual(len({s.text for s in out}), 3)

    def test_randomized_always_three(self):
        rng = random.Random(99)
        fragments = ["今天", "累", "开心", "一起吃饭吗", "想你", "对不起",
                      "哈哈", "怎么办", "周末", "生日", "随便", "抱抱"]
        for _ in range(40):
            text = "".join(rng.sample(fragments, rng.randint(1, 4)))
            a = advisor.analyze_message(text)
            out = advisor.suggest_replies(a, text)
            self.assertEqual(len(out), 3, text)
            self.assertTrue(all(s.text and s.rationale for s in out), text)

    def test_gentle_reply_matches_low_mood(self):
        a = advisor.analyze_message("我好累，压力大")
        out = advisor.suggest_replies(a, "我好累，压力大")
        self.assertIn("陪你", out[0].text)

    def test_relay_marker(self):
        marked = advisor.relay_text("明天见")
        self.assertTrue(marked.startswith(advisor.RELAY_MARKER))
        self.assertIn("AI 助手", marked)

    def test_group_suggestions(self):
        out = advisor.group_suggestions(["今晚聚餐去哪", "火锅怎么样"])
        self.assertEqual(len(out), 3)
        self.assertTrue(all(s.text for s in out))


class TestAdvisorStore(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = advisor.AdvisorStore(self.tmp.name, passphrase="pw")

    def tearDown(self):
        self.tmp.cleanup()

    def test_context_accumulates(self):
        self.store.add_turn("小美", "theirs", "今天去爬山了")
        self.store.add_turn("小美", "ours", "爬山好玩吗")
        self.store.add_turn("小美", "theirs", "山顶风景超好")
        hist = self.store.history("小美")
        self.assertEqual(len(hist), 3)
        self.assertEqual(hist[-1]["text"], "山顶风景超好")

    def test_preferences_extracted(self):
        self.store.add_turn("小美", "theirs", "叫我美美就好，我喜欢奶茶")
        prefs = self.store.preferences("小美")
        self.assertEqual(prefs.get("称呼"), "美美")
        self.assertIn("奶茶", prefs.get("喜欢", ""))

    def test_delete_thread_assertion(self):
        self.store.add_turn("小美", "theirs", "秘密聊天内容")
        self.assertTrue(self.store.delete_thread("小美"))
        self.assertEqual(self.store.history("小美"), [])
        raw = self.store.store.path.read_bytes()
        self.assertNotIn("秘密聊天内容".encode(), raw)
        # A fresh store instance also sees no thread.
        again = advisor.AdvisorStore(self.tmp.name, passphrase="pw")
        self.assertNotIn("小美", again.contacts())

    def test_persona_disclosure_once(self):
        self.store.set_persona("小美", True)
        self.store.bind_sender("小美", "wx-mei")
        self.assertEqual(self.store.persona_for_sender("wx-mei"), "小美")
        self.assertTrue(self.store.disclose_identity("小美"))
        self.assertFalse(self.store.disclose_identity("小美"))

    def test_encrypted_at_rest(self):
        self.store.add_turn("小美", "theirs", "私密内容测试")
        raw = self.store.store.path.read_bytes()
        self.assertNotIn("私密内容测试".encode(), raw)


class TestAdvisorPlugins(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.licenses = LicenseManager(self.tmp.name)
        self.licenses.record_first_binding()
        self.router = build_router(self.tmp.name, licenses=self.licenses)

    def tearDown(self):
        self.tmp.cleanup()

    def dispatch(self, text, owner=True, extra=None, sender="owner"):
        ctx = Context(sender=sender,
                      turn=MergedTurn(sender=sender, messages=[
                          QueuedMessage(msg_id="1", sender=sender,
                                        text=text)]),
                      data_dir=self.tmp.name, licenses=self.licenses,
                      is_owner=owner, extra=extra or {})
        return self.router.dispatch(ctx)

    def test_forward_text_advice(self):
        out = self.dispatch("参谋 @小美 今天好累，不想说话").text
        self.assertIn("参谋分析", out)
        self.assertIn("温柔体贴", out)
        self.assertIn("土味情话", out)
        self.assertIn("为什么", out)
        self.assertIn("信号提醒", out)

    def test_forward_screenshot_with_ocr(self):
        router = build_router(self.tmp.name, provider=FakeOcrProvider(),
                              licenses=self.licenses)
        ctx = Context(sender="owner",
                      turn=MergedTurn(sender="owner", messages=[
                          QueuedMessage(msg_id="1", sender="owner",
                                        text="参谋")]),
                      data_dir=self.tmp.name, licenses=self.licenses,
                      is_owner=True,
                      extra={"media_bytes": b"\x89PNG-fake",
                             "media_type": "image"})
        out = router.dispatch(ctx).text
        self.assertIn("参谋分析", out)

    def test_forward_screenshot_no_provider(self):
        out = self.dispatch("参谋", extra={"media_bytes": b"\x89PNG-fake",
                                           "media_type": "image"}).text
        self.assertIn("复制成文字", out)

    def test_multi_turn_context(self):
        self.dispatch("参谋 @小美 我喜欢爬山")
        out = self.dispatch("参谋 @小美 周末一起去爬山吗").text
        self.assertIn("偏好记忆", out)
        self.assertIn("爬山", out)

    def test_relay_requires_command_and_marks_identity(self):
        self.dispatch("参谋 @小美 想你了")
        reply = self.dispatch("帮我发 1 小美")
        self.assertIn(advisor.RELAY_MARKER, reply.text)
        # No direct-chat binding yet: owner copies it manually.
        self.assertEqual(reply.relay_to, "")

    def test_relay_to_bound_contact(self):
        self.dispatch("参谋记忆 绑定 小美 wx-mei")
        self.dispatch("参谋 @小美 想你了")
        reply = self.dispatch("帮我发 2 小美")
        self.assertEqual(reply.relay_to, "wx-mei")
        self.assertTrue(reply.relay_text.startswith(advisor.RELAY_MARKER))
        self.assertIn("AI 助手", reply.relay_text)

    def test_no_relay_without_suggestions(self):
        out = self.dispatch("帮我发 1 小美").text
        self.assertIn("先发", out)

    def test_context_delete_command(self):
        self.dispatch("参谋 @小美 今天去爬山了")
        out = self.dispatch("参谋记忆 删除 小美").text
        self.assertIn("已删除", out)
        out = self.dispatch("参谋记忆").text
        self.assertNotIn("小美", out)

    def test_persona_direct_chat_discloses(self):
        self.dispatch("参谋记忆 绑定 小美 wx-mei")
        self.dispatch("情话陪聊 开 小美")
        out = self.dispatch("今天好累", owner=False, sender="wx-mei").text
        self.assertIn("AI 助手", out)
        out2 = self.dispatch("陪我聊聊", owner=False, sender="wx-mei").text
        self.assertNotIn("先说明一下", out2)

    def test_group_advice_command(self):
        out = self.dispatch("接话", extra={
            "group_id": "g1",
            "group_context": ["今晚聚餐去哪吃", "火锅怎么样"]}).text
        self.assertIn("接话建议", out)

    def test_public_cannot_use_advisor(self):
        out = self.dispatch("参谋 你好", owner=False, sender="guest").text
        self.assertIn("只有主人", out)


if __name__ == "__main__":
    unittest.main()
