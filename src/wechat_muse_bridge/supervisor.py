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
SEND_RETRY_SECONDS = 600            # failed send -> first retry after 10 min
SEND_RETRY_MAX_SECONDS = 3600       # consecutive failures back off to hourly


def send_retry_delay(attempts):
    """Exponential backoff for failed followup sends: 10m, 20m, 40m, 60m cap.

    A stale context token only refreshes on the customer's next inbound
    message, so retrying every 10 minutes forever just hammers the API
    (observed 2026-12-10 09:28/09:33/09:44 CST, three straight
    prepare-failed sends). Backing off to hourly keeps the followup
    alive without the futile churn; it lands within an hour of the
    customer writing again.
    """
    if attempts < 1:
        return SEND_RETRY_SECONDS
    return min(SEND_RETRY_SECONDS * (2 ** (attempts - 1)),
               SEND_RETRY_MAX_SECONDS)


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
        # Honor case updates written outside this process (watchdog
        # retroactive/delivered writes) before deciding anyone is
        # still processing: ticking from stale in-memory state sent
        # false "still processing" updates after a supplement had
        # already delivered (seq59, 2026-12-10).
        self.store.reload_if_changed()
        actions = []
        for case in list(self.store.cases.values()):
            if not case.is_open:
                continue
            if case.status in (STATUS_PROCESSING, STATUS_REWORK):
                if case.needs_update(now, self.update_interval):
                    ok = self.send(case.customer, case.progress_message(now))
                    if ok is False:
                        # Send failed (e.g. stale context token): do not
                        # touch, so the next tick retries instead of the
                        # update being silently marked as sent.
                        actions.append((case.case_id, "progress_update_send_failed"))
                    else:
                        self.store.touch(case.case_id, now)
                        actions.append((case.case_id, "progress_update"))
            elif case.status == STATUS_DELIVERED:
                # Delivered-case followups are grouped by customer below:
                # one generic "are you satisfied" message covers every
                # delivered case of that customer.
                continue
        due_by_customer = {}
        for case in list(self.store.cases.values()):
            if (case.is_open and case.status == STATUS_DELIVERED
                    and now - case.last_update_at >= self.followup_after):
                due_by_customer.setdefault(case.customer, []).append(case)
        for customer, group in due_by_customer.items():
            ok = self.send(customer,
                      "你之前让我处理的东西已经发你了，用得还满意吗？"
                      "有问题告诉我，我继续改；没问题回一句「满意」我就结案。")
            if ok is False:
                # Failed followup must not be recorded as sent
                # (2026-12-10 09:28 CST: stale context token,
                # prepare failed, touch masked the failure).
                # Reschedule with exponential backoff (10m, 20m,
                # 40m, hourly cap); a fresh customer message
                # refreshes the token and the retry then lands.
                # Beyond the first retry the action is reported
                # as deferred so watchdogs can alert internally
                # instead of watching silent 10-minute churn.
                for case in group:
                    self.store.mark_attempt(case.case_id)
                    delay = send_retry_delay(case.attempts)
                    self.store.touch(case.case_id,
                                     now - self.followup_after + delay)
                    actions.append((case.case_id,
                                    "satisfaction_followup_send_failed"
                                    if delay <= SEND_RETRY_SECONDS
                                    else "satisfaction_followup_deferred"))
            else:
                # The one sent followup asks about everything delivered
                # to this customer, so touch all their delivered cases:
                # a near-due case must not send the identical text
                # minutes later (observed 2026-12-10: three delivered
                # cases for one customer due 10:38/10:47/10:51 CST).
                for case in list(self.store.cases.values()):
                    if (case.is_open and case.status == STATUS_DELIVERED
                            and case.customer == customer):
                        self.store.reset_attempts(case.case_id)
                        self.store.touch(case.case_id, now)
                actions.append((group[0].case_id, "satisfaction_followup"))
                for case in group[1:]:
                    actions.append((case.case_id,
                                    "satisfaction_followup_merged"))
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
