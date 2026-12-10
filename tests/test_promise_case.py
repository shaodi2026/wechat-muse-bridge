"""LOP-070: seq57's reply promised ~2 minutes of processing but no
case was opened, so the time supervisor had nothing to follow up
and the promise silently expired. Promise-type replies now open a
case with the promised minutes; pure Q&A opens nothing."""
import os
import tempfile
import time
import unittest

from wechat_muse_bridge.cases import CaseStore, detect_promise
from wechat_muse_bridge.supervisor import TimeSupervisor


class DetectPromiseTests(unittest.TestCase):
    def test_seq57_promise_detected(self):
        self.assertEqual(detect_promise(
            "收到，我马上按您的要求调整大模型设置。我正在后台处理，大概需要2分钟，好了马上发您。"), 2)

    def test_promise_without_number_defaults_two(self):
        self.assertEqual(detect_promise("正在处理，好了马上发你。"), 2)

    def test_pure_qa_no_promise(self):
        self.assertIsNone(detect_promise("在的。此前任务均已全部交付，请问是哪一件没收到？"))
        self.assertIsNone(detect_promise(
            "可以选。你告诉我主要用途，我按用途推荐并配好；想换随时切换。"))


class PromiseCaseFlowTests(unittest.TestCase):
    def test_promise_opens_case_and_supervisor_follows_up(self):
        with tempfile.TemporaryDirectory() as d:
            store = CaseStore(os.path.join(d, "cases.json"))
            mins = detect_promise("正在处理，大概需要2分钟，好了马上发您。")
            case = store.open_case("cust1", "设置大模型切换", promised_minutes=mins)
            store.set_status(case.case_id, "processing")
            self.assertEqual(case.promised_minutes, 2)
            sent = []
            sup = TimeSupervisor(store, lambda c, t: sent.append((c, t)) or True)
            later = case.created_at + 3 * 60  # past the promised time
            actions = sup.tick(now=later)
            self.assertTrue(any(a[1] == "progress_update" for a in actions))
            self.assertEqual(len(sent), 1)
            self.assertIn("设置大模型切换", sent[0][1])

    def test_supplement_delivery_closes_promise_case_by_message(self):
        # seq59 regression (2026-12-10): the supplement delivered the
        # promised result but the case stayed processing, so the
        # supervisor kept sending false progress updates. A supplement
        # for the exact inbound that opened the case must close it.
        with tempfile.TemporaryDirectory() as d:
            store = CaseStore(os.path.join(d, "cases.json"))
            case = store.open_case("cust1", "kimi", promised_minutes=2,
                                   message_id="7536781805582850824")
            store.set_status(case.case_id, "processing")
            found = store.case_by_message("7536781805582850824")
            self.assertEqual(found.case_id, case.case_id)
            store.set_status(found.case_id, "delivered",
                             "supplement delivered 7536781805582850824")
            sent = []
            sup = TimeSupervisor(store, lambda c, t: sent.append((c, t)) or True)
            actions = sup.tick(now=case.created_at + 10 * 60)
            self.assertEqual([a for a in actions if a[1] == "progress_update"], [])
            self.assertEqual(sent, [])
            self.assertIsNone(store.case_by_message("0000000000000000000"))

    def test_pure_qa_opens_no_case(self):
        with tempfile.TemporaryDirectory() as d:
            store = CaseStore(os.path.join(d, "cases.json"))
            self.assertIsNone(detect_promise("在的，有什么需要我帮你处理？"))
            self.assertEqual(store.open_cases(), [])


if __name__ == "__main__":
    unittest.main()
