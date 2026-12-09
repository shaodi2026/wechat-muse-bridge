"""Time supervisor: watches every open case and keeps customers informed.

The supervisor ticks on a fixed interval (default 60s):
- Processing cases past their promised time: send a progress update with
  the reason and a new estimate, then repeat every ~2 minutes. The
  customer never has to chase us, and we never say "download failed".
- Delivered cases awaiting confirmation: after a follow-up delay, ask
  whether the customer is satisfied. Buyers get follow-up service, not
  silence.
- Rework cases: keep them visible; they stay open until satisfied.

Product update cadence (owner-defined): daily health/case patrol,
at least one feature release per week, same-day patch releases for fixes.
"""
from __future__ import annotations

import time

from .cases import STATUS_DELIVERED, STATUS_PROCESSING, STATUS_REWORK

FOLLOWUP_AFTER_SECONDS = 2 * 3600   # delivered -> ask satisfaction after 2h
UPDATE_INTERVAL_SECONDS = 120       # overdue progress update every ~2 min


class TimeSupervisor:
    def __init__(self, store, send, ctx_lookup=None,
                 followup_after=FOLLOWUP_AFTER_SECONDS,
                 update_interval=UPDATE_INTERVAL_SECONDS):
        self.store = store
        self.send = send            # send(customer, text)
        self.ctx_lookup = ctx_lookup or (lambda customer: None)
        self.followup_after = followup_after
        self.update_interval = update_interval

    def tick(self, now=None):
        """Run one supervision pass. Returns list of (case_id, action)."""
        now = now or time.time()
        actions = []
        for case in list(self.store.cases.values()):
            if not case.is_open:
                continue
            if case.status in (STATUS_PROCESSING, STATUS_REWORK):
                if case.needs_update(now, self.update_interval):
                    self.send(case.customer, case.progress_message(now))
                    self.store.touch(case.case_id, now)
                    actions.append((case.case_id, "progress_update"))
            elif case.status == STATUS_DELIVERED:
                if now - case.last_update_at >= self.followup_after:
                    self.send(case.customer,
                              "你之前让我处理的东西已经发你了，用得还满意吗？"
                              "有问题告诉我，我继续改；没问题回一句「满意」我就结案。")
                    self.store.touch(case.case_id, now)
                    actions.append((case.case_id, "satisfaction_followup"))
        return actions

    def run_forever(self, interval_seconds=60, stop_after=None):
        ticks = 0
        while True:
            self.tick()
            ticks += 1
            if stop_after and ticks >= stop_after:
                return ticks
            time.sleep(interval_seconds)


def daily_patrol_report(store, now=None):
    """Daily patrol summary: open cases by status, overdue list."""
    now = now or time.time()
    opens = store.open_cases()
    overdue = [c for c in opens if c.overdue(now)]
    by_status = {}
    for c in opens:
        by_status[c.status] = by_status.get(c.status, 0) + 1
    lines = [f"开放案件 {len(opens)} 个（{by_status}），超时 {len(overdue)} 个"]
    for c in overdue:
        lines.append(f"- {c.customer} {c.task} 已 {c.elapsed_minutes(now)} 分钟，尝试 {c.attempts} 次")
    return "\n".join(lines)
