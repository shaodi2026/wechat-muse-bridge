"""Health check: login age, token probe, queue depth, recent errors.

Exit-code contract (for cron/monitoring):
- 0: healthy (logged in, probe ok, queue not stuck)
- 1: degraded (logged in but queue backlog or recent poll failures)
- 2: down (no session, auth expired, or probe failed)
"""

from __future__ import annotations

import time
from dataclasses import dataclass

from .ilink import AuthExpiredError, IlinkClient, IlinkError
from .queue import MessageQueue
from .security import SessionStore


@dataclass
class HealthReport:
    status: str            # ok | degraded | down
    exit_code: int
    logged_in: bool
    login_age_seconds: float
    probe_ok: bool
    queue_depth: int
    poll_failures: int
    last_error: str
    session_permissions_ok: bool

    def to_dict(self) -> dict:
        return {
            "status": self.status,
            "exit_code": self.exit_code,
            "logged_in": self.logged_in,
            "login_age_seconds": round(self.login_age_seconds, 1),
            "probe_ok": self.probe_ok,
            "queue_depth": self.queue_depth,
            "poll_failures": self.poll_failures,
            "last_error": self.last_error,
            "session_permissions_ok": self.session_permissions_ok,
        }


def check_health(client: IlinkClient, queue: MessageQueue,
                 store: SessionStore, probe: bool = True,
                 backlog_warn: int = 100) -> HealthReport:
    session = store.load()
    logged_in = bool(session and client.bot_token)
    login_age = 0.0
    if session and session.get("saved_at"):
        login_age = max(0.0, time.time() - float(session["saved_at"]))
    elif client.login_at:
        login_age = max(0.0, time.time() - client.login_at)

    probe_ok = False
    last_error = client.last_error
    if logged_in and probe:
        try:
            client.get_updates(timeout=5)
            probe_ok = True
        except AuthExpiredError as e:
            last_error = str(e)
            return HealthReport("down", 2, True, login_age, False,
                                queue.depth(), client.poll_failures,
                                last_error, store.permissions_ok())
        except IlinkError as e:
            last_error = str(e)
    elif logged_in:
        probe_ok = True

    depth = queue.depth()
    if not logged_in:
        status, code = "down", 2
    elif not probe_ok:
        status, code = "down", 2
    elif depth >= backlog_warn or client.poll_failures > 0:
        status, code = "degraded", 1
    else:
        status, code = "ok", 0
    return HealthReport(status, code, logged_in, login_age, probe_ok,
                        depth, client.poll_failures, last_error,
                        store.permissions_ok())
