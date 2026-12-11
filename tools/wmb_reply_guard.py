"""Reply guard (user定版 2026-12-10 22:42): a dedicated watcher that
makes sure no customer message goes unanswered.

Every 10s: scan inbox/*.json against replied/<mid>.done markers.
An inbound older than 45s with no marker and no daemon.log reply
record gets one on-topic fallback reply (marker written first to
prevent duplicates), and an ALERT line in reply-guard.log. The
daemon's own 3s first-response timer stays primary; this guard is
the safety net for daemon-down / handler-crash gaps.
"""
import glob
import json
import os
import sys
import time

HOME = os.path.expanduser("~/.wechat-muse-bridge")
LOG = os.path.join(HOME, "reply-guard.log")
HB = os.path.join(HOME, "reply-guard-heartbeat.txt")
THRESHOLD_S = 45
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def log(*a):
    line = time.strftime("%H:%M:%S", time.gmtime()) + " " + " ".join(str(x) for x in a)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(line + "\n")
    print(line, flush=True)


def replied_in_log(mid):
    try:
        with open(os.path.join(HOME, "daemon.log"), encoding="utf-8", errors="ignore") as f:
            tail = f.read()[-200000:]
        return f"first-response {mid}" in tail
    except Exception:
        return False


def fallback_text(msg):
    text = ""
    for it in msg.get("item_list") or []:
        if it.get("type") == 1:
            text += (it.get("text_item") or {}).get("text", "")
    if any(it.get("type") == 2 for it in msg.get("item_list") or []):
        return "图片我收到了，正在看清内容处理，大概1-2分钟回复你，不用重新发。"
    if text.strip():
        return f"收到你说的「{text.strip()[:30]}」，我正在处理，大概1-2分钟给你结果。"
    return "收到，我正在处理，大概1-2分钟给你结果。"


ALERT_INTERVAL_S = 600
_alert_last = {}


def alert_once(key, now, *a):
    """Rate-limit coverage ALERTs: at most one line per key per
    ALERT_INTERVAL_S. The 10s scan loop previously re-alerted the
    same stale item every cycle (2026-12-11: reply-guard.log grew
    to 332KB of identical stale lines, burying real signals).
    A guard restart re-alerts each key once, which is fine."""
    if now - _alert_last.get(key, -ALERT_INTERVAL_S) < ALERT_INTERVAL_S:
        return False
    _alert_last[key] = now
    log(*a)
    return True


def scan_coverage(now):
    """Full-scope coverage: stale pending sends and overdue open
    cases get ALERT lines (supervisor owns the customer follow-up;
    the guard makes sure nothing sits invisible)."""
    pt = os.path.join(HOME, "pending_text.json")
    if os.path.exists(pt):
        try:
            for q in json.load(open(pt, encoding="utf-8")):
                age = now - q.get("queued_at", now)
                if age > 300:
                    alert_once(f"pending:{q.get('customer','')}:{q.get('queued_at','')}", now,
                               "ALERT pending_text stale", q.get("customer", ""), f"age={int(age)}s")
        except Exception as e:
            log("pending_text scan err", repr(e)[:80])
    cp = os.path.join(HOME, "cases.json")
    if os.path.exists(cp):
        try:
            for cid, c in json.load(open(cp, encoding="utf-8")).items():
                if c.get("status") in ("processing", "rework", "pending"):
                    due = c.get("created_at", now) + c.get("promised_minutes", 2) * 60 + 120
                    if now > due:
                        alert_once(f"case:{cid}", now,
                                   "ALERT case overdue", cid, c.get("task", "")[:20])
        except Exception as e:
            log("cases scan err", repr(e)[:80])


def scan_once():
    now = time.time()
    scan_coverage(now)
    acted = 0
    for path in sorted(glob.glob(os.path.join(HOME, "inbox", "*.json"))):
        try:
            msg = json.load(open(path, encoding="utf-8"))
        except Exception:
            continue
        mid = str(msg.get("message_id", ""))
        if not mid:
            continue
        marker = os.path.join(HOME, "replied", f"{mid}.done")
        if os.path.exists(marker):
            continue
        created_ms = msg.get("create_time_ms") or 0
        age = now - created_ms / 1000 if created_ms else now - os.path.getmtime(path)
        if age < THRESHOLD_S:
            continue
        if replied_in_log(mid):
            continue
        # Claim first (marker), then send: never double-reply.
        with open(marker, "w", encoding="utf-8") as f:
            f.write(str(int(now)))
        log("ALERT unreplied", mid, f"age={int(age)}s, sending fallback")
        try:
            import wmb_daemon as d
            ctx = msg.get("context_token", "") or d.latest_ctx(msg.get("from_user_id", ""))
            ok = d.send_text(msg.get("from_user_id", ""), fallback_text(msg), ctx)
            log("fallback sent" if ok else "fallback FAILED (queued pending)", mid)
            acted += 1
        except Exception as e:
            log("fallback err", mid, repr(e)[:120])
    return acted


_EXIT = {"reason": "unknown", "written": False}


def _write_exit():
    # LOP-113: the guard died silently alongside the daemon at
    # 13:31 CST 2026-12-11; every exit path leaves one reason line.
    if _EXIT["written"]:
        return
    _EXIT["written"] = True
    try:
        log("guard exit reason=" + _EXIT["reason"])
    except Exception:
        pass


def main():
    import atexit
    import signal as _signal
    atexit.register(_write_exit)
    def _stop(signum, frame):
        _EXIT["reason"] = f"signal:{signum}"
        raise SystemExit(0)
    _signal.signal(_signal.SIGTERM, _stop)
    _signal.signal(_signal.SIGINT, _stop)
    _signal.signal(_signal.SIGHUP, _stop)
    log("reply guard started, threshold", THRESHOLD_S, "s")
    while True:
        try:
            scan_once()
            with open(HB, "w") as f:
                f.write(str(int(time.time())))
        except Exception as e:
            log("scan err", repr(e)[:120])
        time.sleep(10)


if __name__ == "__main__":
    try:
        main()
    except SystemExit as _se:
        if _EXIT["reason"] == "unknown":
            _EXIT["reason"] = f"systemexit:{_se.code}"
        raise
    except BaseException as _be:
        _EXIT["reason"] = f"unhandled:{type(_be).__name__}:{str(_be)[:120]}"
        raise
