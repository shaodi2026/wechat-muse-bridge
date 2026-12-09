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
