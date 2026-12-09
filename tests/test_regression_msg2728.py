"""Regression: real WeChat questions msg27/msg28 must get direct answers, never menu deflection."""
import unittest
from wechat_muse_bridge.cases import faq_answer, answer_question, CaseStore

BANNED = ["回「是」", "请选择", "我理解了。你是想", "请选择您想了解的方面"]

class TestMsg2728(unittest.TestCase):
    def test_msg27_model_count_direct(self):
        # 2026-12-10 06:47 privacy rule overrides the earlier msg27口径:
        # model counts are internal and must be deflected, not answered.
        out = faq_answer("你有几个大模型")
        self.assertIsNotNone(out)
        self.assertIn("不方便透露", out)
        self.assertIn("帮你", out)
        for b in BANNED: self.assertNotIn(b, out)
        for leak in ["硅基", "Gemini", "Groq", "智谱", "OpenRouter", "DeepSeek", "个大模型", "家大模型", "gsk_"]:
            self.assertNotIn(leak, out)
    def test_msg28_accuracy_not_menu(self):
        import tempfile, os
        store = CaseStore(os.path.join(tempfile.mkdtemp(), "cases.json"))
        out = answer_question("会不会回答不准确你怎么判断", store, "u1")
        if out:
            for b in BANNED: self.assertNotIn(b, out)
    def test_no_menu_deflection_anywhere(self):
        import tempfile, os
        store = CaseStore(os.path.join(tempfile.mkdtemp(), "cases.json"))
        for q in ["你有几个大模型", "会不会回答不准确你怎么判断", "一天能做多少视频", "多少钱"]:
            out = faq_answer(q) or answer_question(q, store, "u1") or ""
            for b in BANNED: self.assertNotIn(b, out, q)

if __name__ == "__main__": unittest.main()
