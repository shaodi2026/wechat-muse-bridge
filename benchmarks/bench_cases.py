"""Benchmarks for case tracking, reply answering and the time supervisor.

Run: PYTHONPATH=src python3 benchmarks/bench_cases.py
Measured locally (2026-12-10): open_case 1.335 ms/case,
answer_question 0.019 ms/msg, supervisor tick over 200 cases 2.4 ms.
"""
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from wechat_muse_bridge.cases import STATUS_PROCESSING, CaseStore, answer_question
from wechat_muse_bridge.supervisor import TimeSupervisor


def main():
    d = tempfile.mkdtemp()
    s = CaseStore(os.path.join(d, "c.json"))
    t0 = time.time()
    for i in range(200):
        s.open_case(f"u{i}", "去水印")
    print(f"open_case {(time.time()-t0)/200*1000:.3f} ms/case")
    c = s.latest_open("u0")
    s.set_status(c.case_id, STATUS_PROCESSING)
    t0 = time.time()
    for _ in range(1000):
        answer_question("三分钟到了怎么还没处理好", s, "u0")
    print(f"answer_question {(time.time()-t0)/1000*1000:.3f} ms/msg")
    sent = []
    sup = TimeSupervisor(s, lambda c, t: sent.append(t))
    t0 = time.time()
    sup.tick(time.time() + 3600)
    print(f"supervisor tick over 200 cases {(time.time()-t0)*1000:.1f} ms")


if __name__ == "__main__":
    main()
