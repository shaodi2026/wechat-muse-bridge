"""Alert throttling: report auth expiry once, re-report hourly; report poll
outages only after 10 continuous minutes of failure, then one recovery note.

This prevents a flaky network from spamming the owner while still surfacing
real outages. Clock is injectable for deterministic tests.
"""

from __future__ import annotations

import time


class AlertThrottler:
    def __init__(self, auth_rereport_seconds: float = 3600,
                 outage_threshold_seconds: float = 600, clock=time.time):
        self.auth_rereport = auth_rereport_seconds
        self.outage_threshold = outage_threshold_seconds
        self._clock = clock
        self._auth_last_alert: float = float('-inf')
        self._poll_fail_since: float | None = None
        self._outage_alerted: bool = False

    def auth_expired(self) -> bool:
        """True when an auth-expired alert should be sent now."""
        now = self._clock()
        if now - self._auth_last_alert >= self.auth_rereport:
            self._auth_last_alert = now
            return True
        return False

    def poll_failed(self) -> bool:
        """True when a poll-outage alert should be sent now."""
        now = self._clock()
        if self._poll_fail_since is None:
            self._poll_fail_since = now
        if not self._outage_alerted and now - self._poll_fail_since >= self.outage_threshold:
            self._outage_alerted = True
            return True
        return False

    def poll_recovered(self) -> bool:
        """True when a recovery note should be sent (outage was alerted)."""
        was = self._outage_alerted
        self._poll_fail_since = None
        self._outage_alerted = False
        return was

    def auth_recovered(self) -> None:
        self._auth_last_alert = float('-inf')
