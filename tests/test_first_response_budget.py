"""seq55 regression (2026-12-10 18:51): a simple "在吗" took 5.4s to
first response because the cross-model judge ran after a ~3s draft,
failed it, and regeneration added another model round. The judge is
an extra layer over the deterministic self-check + leak filter, so
it must fit inside the 3s first-response budget or not run at all.
Also: the first-response draft must not mutate the shared layer
order while the main handler is mid-call."""
import time
import unittest

from wechat_muse_bridge.llm_fallback import ProviderChain


class _Cfg:
    def __init__(self, url):
        self.base_url = url


class _Layer:
    def __init__(self, url, reply, delay=0.0):
        self.config = _Cfg(url)
        self._reply = reply
        self._delay = delay
        self.calls = []

    def answer(self, text, context=None, hard_cap=None):
        self.calls.append(hard_cap)
        if self._delay:
            time.sleep(min(self._delay, hard_cap or self._delay))
        return self._reply


def _chain():
    chain = ProviderChain.__new__(ProviderChain)
    chain.layers = [
        _Layer("https://api.groq.com/openai/v1", "在的，马上帮你看。"),
        _Layer("https://api.siliconflow.cn/v1", "FAIL 草稿没答对题"),
    ]
    chain.last_layer = "https://api.groq.com/openai/v1"
    chain.last_latency = 0.0
    chain.takeover_log = {}
    return chain


class JudgeWithinTests(unittest.TestCase):
    def test_judge_skipped_when_draft_ate_budget(self):
        chain = _chain()
        passed, judged = chain.judge_within("在的，马上帮你看。", "在吗", elapsed=3.0)
        self.assertTrue(passed)
        self.assertFalse(judged)
        self.assertEqual(chain.layers[1].calls, [])  # judge never called

    def test_judge_runs_with_capped_budget_when_room(self):
        chain = _chain()
        passed, judged = chain.judge_within("在的，马上帮你看。", "在吗", elapsed=0.5)
        self.assertTrue(judged)
        self.assertFalse(passed)  # fake judge replies FAIL
        self.assertEqual(len(chain.layers[1].calls), 1)
        self.assertLessEqual(chain.layers[1].calls[0], 2.3)  # 2.8 - 0.5

    def test_judge_skipped_at_boundary(self):
        chain = _chain()
        _, judged = chain.judge_within("在的，马上帮你看。", "在吗", elapsed=2.1)
        self.assertFalse(judged)  # remaining 0.7 < 0.8


class AnswerFastTests(unittest.TestCase):
    def test_answer_fast_uses_fast_layer_without_mutating_order(self):
        chain = _chain()
        before = list(chain.layers)
        out = chain.answer_fast("客户刚发来消息，原话：在吗。请用一句话对题首响")
        self.assertEqual(out, "在的，马上帮你看。")
        self.assertEqual(chain.layers, before)
        self.assertEqual(chain.layers[1].calls, [])  # slow layer untouched

    def test_answer_fast_rejects_menu_draft(self):
        chain = _chain()
        chain.layers[0] = _Layer("https://api.groq.com/openai/v1",
                                 "请选择：1 查看进度 2 新建任务？")
        self.assertIsNone(chain.answer_fast("在吗"))


if __name__ == "__main__":
    unittest.main()
