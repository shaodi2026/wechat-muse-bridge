import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from wechat_muse_bridge.cases import CaseStore
from wechat_muse_bridge.solver import CaseSolver, candidate_urls


class TestSolver(unittest.TestCase):
    def test_full_url_preferred(self):
        desc = {"media": {"full_url": "https://cdn/full",
                          "encrypt_query_param": "abc"}}
        urls = candidate_urls(desc)
        self.assertEqual(urls[0][0], "full_url")
        self.assertEqual(urls[1][0], "encrypt_query_param")

    def test_ladder_escalates_until_solved(self):
        d = tempfile.mkdtemp()
        store = CaseStore(os.path.join(d, "c.json"))
        case = store.open_case("u1", "去水印")
        calls = []

        def fail(c):
            calls.append("fail")
            return False

        def boom(c):
            calls.append("boom")
            raise RuntimeError("route down")

        def ok(c):
            calls.append("ok")
            return True

        solver = CaseSolver(store, {"primary_route": fail,
                                    "alternate_route": boom,
                                    "degrade_deliver": ok})
        done, msg = solver.solve(case)
        self.assertTrue(done)
        self.assertEqual(calls, ["fail", "boom", "ok"])
        self.assertEqual(store.latest_open("u1").status, "delivered")
        self.assertEqual(store.latest_open("u1").attempts, 3)

    def test_ladder_exhausted_keeps_case_open(self):
        d = tempfile.mkdtemp()
        store = CaseStore(os.path.join(d, "c.json"))
        case = store.open_case("u1", "去水印")
        solver = CaseSolver(store, {"primary_route": lambda c: False})
        done, msg = solver.solve(case)
        self.assertFalse(done)
        self.assertIn("不用重发", msg)
        self.assertTrue(store.latest_open("u1").is_open)


if __name__ == "__main__":
    unittest.main()
