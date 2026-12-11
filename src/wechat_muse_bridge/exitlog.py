"""Exit-reason logging (LOP-113, 2026-12-11).

The daemon and reply guard died silently at ~13:31 CST after a poll
timeout / remote close: no stack trace, no exit line, so the watchdog
could only infer the death 23 minutes later from a stale heartbeat.
Every exit path must now leave one reason line:

- signal stop (SIGTERM/SIGINT/SIGHUP) -> reason=signal:<n>
- unhandled exception escaping main  -> reason=unhandled:<type>:<msg>
- normal return / SystemExit         -> reason=systemexit:<code>
- anything else (atexit fallback)    -> reason=unknown

A SIGKILL / VM kill cannot run atexit; the watchdog treats "restarted
a daemon whose log has no exit line" as the external-kill signal and
logs that inference itself.
"""
import atexit


def format_exit_line(reason: str) -> str:
    reason = (reason or "unknown").strip().replace("\n", " ")[:200]
    return f"daemon exit reason={reason}"


class ExitLogger:
    """One-shot exit-reason writer. The first write wins; later calls
    (e.g. atexit after an explicit write) are no-ops."""

    def __init__(self, log_fn):
        self._log = log_fn
        self.reason = "unknown"
        self._written = False

    def set_reason(self, reason: str) -> None:
        self.reason = reason

    def write(self) -> bool:
        if self._written:
            return False
        self._written = True
        try:
            self._log(format_exit_line(self.reason))
        except Exception:
            pass
        return True


def install_exit_logging(log_fn) -> ExitLogger:
    """Register the atexit hook and return the logger so callers can
    set the reason on each exit path before the process ends."""
    logger = ExitLogger(log_fn)
    atexit.register(logger.write)
    return logger


def unhandled_reason(exc: BaseException) -> str:
    return f"unhandled:{type(exc).__name__}:{str(exc)[:120]}"
