#!/usr/bin/env python3
"""Independent bridge supervisor (LOP-113 round311, 2026-12-11).

The cron watchdog rounds were coalesced by the scheduler during a
VM replacement, so a silent daemon+guard death at 15:38 CST was
only discovered 28 minutes later. This supervisor is a long-running
loop (systemd service, Restart=always) that runs wmb_watchdog.sh
every 30 seconds, decoupling detection from cron round scheduling.
All restart/brake/accounting logic stays in wmb_watchdog.sh.

Env hooks for tests:
  WMB_SUP_INTERVAL   seconds between checks (default 30)
  WMB_SUP_ONCE       "1" -> run one check and exit
  WMB_WATCHDOG_CMD   watchdog command (default bash wmb_watchdog.sh)
  WMB_SUP_LOG        supervisor log path
"""
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
LOG = os.environ.get(
    "WMB_SUP_LOG", "/home/hatch/.wechat-muse-bridge/supervisor.log")
INTERVAL = float(os.environ.get("WMB_SUP_INTERVAL", "30"))
WATCHDOG_CMD = os.environ.get(
    "WMB_WATCHDOG_CMD", f"bash {os.path.join(HERE, 'wmb_watchdog.sh')}")


def log(*a):
    line = time.strftime("%F %T") + " " + " ".join(str(x) for x in a)
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass
    print(line, flush=True)


def run_once():
    t0 = time.time()
    try:
        r = subprocess.run(WATCHDOG_CMD, shell=True, capture_output=True,
                           text=True, timeout=120)
        log("check done rc=", r.returncode, "elapsed_s=", round(time.time() - t0, 1))
        return r.returncode
    except Exception as e:
        log("check err", repr(e)[:160])
        return 1


def main():
    log("supervisor started interval_s=", INTERVAL)
    if os.environ.get("WMB_SUP_ONCE") == "1":
        return run_once()
    while True:
        run_once()
        time.sleep(INTERVAL)


if __name__ == "__main__":
    sys.exit(main())
