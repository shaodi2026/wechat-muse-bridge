"""seq56 regression (2026-12-10 19:30): the customer asked "我可以
选择大模型使用吗" and got architecture talk back ("把所有对话直接
交给大模型回复，我这边只做监管不再介入") — internal-process
wording on the customer face and no answer to the actual question.
Model choice is a product question with a real answer; the internal
wording variants are leak markers now."""
import unittest

from wechat_muse_bridge.cases import faq_answer
from wechat_muse_bridge.privacy_guard import contains_leak


class ModelChoiceFaqTests(unittest.TestCase):
    def test_choose_model_gets_real_answer(self):
        out = faq_answer("我可以选择大模型使用吗")
        self.assertIsNotNone(out)
        self.assertIn("可以选", out)
        self.assertIn("切换", out)

    def test_switch_model_gets_real_answer(self):
        out = faq_answer("我想换模型可以吗")
        self.assertIsNotNone(out)
        self.assertIn("可以选", out)

    def test_how_many_models_still_deflected(self):
        out = faq_answer("你接了几个大模型")
        self.assertIsNotNone(out)
        self.assertIn("不方便透露", out)


class InternalWordingLeakTests(unittest.TestCase):
    def test_seq56_wording_is_leak(self):
        self.assertTrue(contains_leak(
            "可以的，我马上帮您把所有对话直接交给大模型回复，我这边只做监管不再介入。"))

    def test_normal_answer_not_leak(self):
        self.assertFalse(contains_leak(
            "可以选。你告诉我主要用途，我按用途推荐并配好；想换随时切换。"))


if __name__ == "__main__":
    unittest.main()
