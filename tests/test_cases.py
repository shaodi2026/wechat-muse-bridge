import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from wechat_muse_bridge.cases import (
    STATUS_DELIVERED, STATUS_DONE, STATUS_PROCESSING, STATUS_REWORK,
    CaseStore, answer_question, classify_question,
)


class TestCaseLifecycle(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.store = CaseStore(os.path.join(self.dir, "cases.json"))

    def test_open_case_reused_per_customer_task(self):
        a = self.store.open_case("u1", "去水印")
        b = self.store.open_case("u1", "去水印")
        self.assertEqual(a.case_id, b.case_id)

    def test_opening_message_is_task_specific(self):
        c = self.store.open_case("u1", "去水印")
        self.assertIn("重新下载图片", c.opening_message())
        self.assertIn("处理水印", c.opening_message())
        c2 = self.store.open_case("u2", "整理表格")
        self.assertIn("整理你发的表格", c2.opening_message())

    def test_case_stays_open_until_satisfied(self):
        c = self.store.open_case("u1", "去水印")
        self.store.set_status(c.case_id, STATUS_PROCESSING)
        self.assertTrue(self.store.latest_open("u1").is_open)
        self.store.set_status(c.case_id, STATUS_DELIVERED)
        self.assertTrue(self.store.latest_open("u1").is_open)
        answer_question("满意，谢谢", self.store, "u1")
        self.assertIsNone(self.store.latest_open("u1"))

    def test_dissatisfaction_reopens_rework(self):
        c = self.store.open_case("u1", "去水印")
        self.store.set_status(c.case_id, STATUS_DELIVERED)
        reply = answer_question("不满意，还是有水印", self.store, "u1")
        self.assertIn("继续改", reply)
        self.assertEqual(self.store.latest_open("u1").status, STATUS_REWORK)

    def test_overdue_needs_proactive_update(self):
        c = self.store.open_case("u1", "去水印")
        self.store.set_status(c.case_id, STATUS_PROCESSING)
        now = c.created_at + 10 * 60
        self.assertTrue(c.overdue(now))
        self.assertTrue(c.needs_update(now))
        msg = c.progress_message(now)
        self.assertIn("还在处理", msg)
        self.assertIn("好了马上发你", msg)
        self.assertNotIn("下载失败", msg)

    def test_persistence_across_restart(self):
        c = self.store.open_case("u1", "去水印")
        store2 = CaseStore(os.path.join(self.dir, "cases.json"))
        self.assertEqual(store2.latest_open("u1").case_id, c.case_id)


class TestAnswerWhatWasAsked(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.store = CaseStore(os.path.join(self.dir, "cases.json"))

    def test_progress_question_gets_progress(self):
        c = self.store.open_case("u1", "去水印")
        self.store.set_status(c.case_id, STATUS_PROCESSING)
        reply = answer_question("三分钟到了怎么还没处理好", self.store, "u1")
        self.assertIn("还在处理", reply)
        self.assertNotIn("去水印需要你把图片发我", reply)

    def test_reason_question_gets_reason(self):
        c = self.store.open_case("u1", "去水印")
        reply = answer_question("下载失败什么原因", self.store, "u1")
        self.assertIn("网络中途断了", reply)
        self.assertIn("不用你重发", reply)

    def test_price_and_feature(self):
        self.assertIn("10元", answer_question("多少钱", self.store, "u1"))
        self.assertIn("去水印", answer_question("你能做什么", self.store, "u1"))

    def test_clarify_returns_none_for_llm_direct_answer(self):
        reply = answer_question("帮我弄一下那个", self.store, "u1")
        self.assertIsNone(reply)
        self.assertEqual(classify_question("帮我弄一下那个"), "clarify")

    def test_watermark_question_with_open_case_gives_progress(self):
        c = self.store.open_case("u1", "去水印")
        self.store.set_status(c.case_id, STATUS_PROCESSING)
        reply = answer_question("水印处理好了没有", self.store, "u1")
        self.assertIn("还在处理", reply)


if __name__ == "__main__":
    unittest.main()
