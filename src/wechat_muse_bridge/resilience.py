"""Resilience: no silent failures on customer messages (LOP-047).

Evidence (2026-12-10 06:52): a watermark-module import error made the
image path die silently; the customer got no reply. Rules:
- every customer-facing handler runs inside run_with_fallback: on any
  exception the customer immediately gets a progress reply with an ETA,
  the case stays open, and the failure is recorded for retry;
- key modules are import-checked at startup so a broken import is caught
  before the first customer message, not during it.
"""
from __future__ import annotations

import importlib

KEY_MODULES = (
    "wechat_muse_bridge.aes",
    "wechat_muse_bridge.cases",
    "wechat_muse_bridge.image_intent",
    "wechat_muse_bridge.image_translate",
    "wechat_muse_bridge.privacy_guard",
    "wechat_muse_bridge.llm_fallback",
    "wechat_muse_bridge.plugins.watermark",
    "wechat_muse_bridge.solver",
    "wechat_muse_bridge.supervisor",
)


def startup_selfcheck(modules=KEY_MODULES) -> dict:
    """Import every key module; return {module: error-or-None}."""
    results = {}
    for name in modules:
        try:
            importlib.import_module(name)
            results[name] = None
        except Exception as e:  # noqa: BLE001 - selfcheck reports, never raises
            results[name] = f"{type(e).__name__}: {e}"
    return results


def run_with_fallback(handler, send_fallback, record, retries: int = 1):
    """Run handler; on exception retry, then send the customer a fallback.

    handler: zero-arg callable doing the real work.
    send_fallback: zero-arg callable sending the customer-facing progress
        reply (what we are doing + ETA). Must itself never raise silently:
        its own failure is recorded too.
    record: callable(event_dict) persisting the failure/retry trail.
    Returns ("ok", result) | ("fallback", None).
    """
    last_err = None
    for attempt in range(retries + 1):
        try:
            result = handler()
            if attempt:
                record({"event": "retry_succeeded", "attempt": attempt})
            return "ok", result
        except Exception as e:  # noqa: BLE001
            last_err = e
            record({"event": "handler_error", "attempt": attempt,
                    "error": f"{type(e).__name__}: {e}"})
    try:
        send_fallback()
        record({"event": "fallback_sent", "error": f"{type(last_err).__name__}: {last_err}"})
    except Exception as e:  # noqa: BLE001
        record({"event": "fallback_failed", "error": f"{type(e).__name__}: {e}"})
    return "fallback", None


def find_unreplied(inbox_dir, replied_dir):
    """Return inbox message files whose message_id has no replied marker.

    Startup catch-up (2026-12-10 06:57 evidence): after a daemon restart,
    messages that arrived during the restart window must be processed
    within a minute, not wait for the watchdog. Inbox files are named
    "<seq>-<message_id>.json"; replied markers "<message_id>.done".
    """
    import os
    done = set()
    if os.path.isdir(replied_dir):
        done = {f[:-5] for f in os.listdir(replied_dir) if f.endswith(".done")}
    pending = []
    if os.path.isdir(inbox_dir):
        for f in sorted(os.listdir(inbox_dir)):
            if not f.endswith(".json") or "-" not in f:
                continue
            mid = f.split("-", 1)[1][:-5]
            if mid not in done:
                pending.append(os.path.join(inbox_dir, f))
    return pending


def hard_call(fn, budget_seconds: float):
    """Run fn() under a hard wall-clock deadline (L035).

    urllib's timeout is a per-read idle timeout: a slow-drip response
    (a few bytes every few seconds) resets it forever, so total time
    is unbounded (seq53 vision hung >5min). A thread join is a real
    wall: after budget_seconds the caller gets TimeoutError and the
    daemon thread is abandoned. Retries and fallback chains must
    share one budget computed from an absolute deadline, never refill.
    """
    import threading
    box: dict = {}
    def _run():
        try:
            box["v"] = fn()
        except BaseException as e:  # noqa: BLE001 - re-raised in caller
            box["e"] = e
    t = threading.Thread(target=_run, daemon=True)
    t.start(); t.join(budget_seconds)
    if t.is_alive():
        raise TimeoutError(f"hard deadline {budget_seconds}s exceeded")
    if "e" in box:
        raise box["e"]
    return box.get("v")


def claim_supplement(supplemented_dir, message_id: str, reason: str,
                     text: str = "") -> bool:
    """Claim the single allowed supplement for one inbound message.

    LOP-069 audit (2026-12-10): the seq56 correction supplement was
    sent ad hoc, with no claim record. A supplement is a second
    customer-visible message for the same inbound, so it is governed:
    it requires the original reply marker to exist (checked by the
    caller), it is claimed on disk before sending, and at most one
    supplement per inbound is ever claimed. Returns True exactly
    once per message_id."""
    import json as _json
    import os as _os
    import time as _time
    _os.makedirs(supplemented_dir, exist_ok=True)
    path = _os.path.join(supplemented_dir, f"{message_id}.json")
    if _os.path.exists(path):
        return False
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        _json.dump({"message_id": str(message_id), "reason": reason,
                    "claimed_at": int(_time.time()), "text": text},
                   f, ensure_ascii=False)
    _os.replace(tmp, path)
    return True


def remaining(deadline_ts: float, margin: float = 0.5) -> float:
    """Seconds left before an absolute deadline, minus a safety margin."""
    import time as _time
    return deadline_ts - _time.time() - margin


def call_with_retry(fn, retries: int = 2, backoff_s: float = 1.0, sleep=None,
                    budget_seconds: float | None = None):
    """Retry transient 5xx/network failures; re-raise the last error.

    Image sends hit HTTP 500 (2026-12-10 22:53 evidence) and died silently;
    sends must retry, then fall back, never vanish.
    """
    import time as _time
    sleep = sleep or _time.sleep
    deadline = (_time.time() + budget_seconds) if budget_seconds else None
    last = None
    for attempt in range(retries + 1):
        try:
            if deadline is not None:
                left = remaining(deadline)
                if left <= 0:
                    raise TimeoutError("retry budget exhausted")
                return hard_call(fn, left)
            return fn()
        except Exception as e:  # noqa: BLE001
            last = e
            msg = str(e)
            transient = any(s in msg.lower() for s in ("500", "502", "503", "504", "timed out", "timeout", "connection", "remote end closed", "remotedisconnected", "broken pipe"))
            if not transient or attempt == retries:
                raise
            sleep(backoff_s * (attempt + 1))
    raise last  # pragma: no cover
