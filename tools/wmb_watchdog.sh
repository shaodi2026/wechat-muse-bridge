#!/bin/bash
# Restart the WeChat bridge daemon only when truly stuck.
# Grace rule (2026-12-10 07:02): a stale heartbeat first waits one grace
# cycle and re-checks; restart only if still stale. In-flight messages
# are protected by the daemon's graceful SIGTERM handling.
#
# Restart brake (LOP-051, 2026-12-10): the restart-rate check runs
# BEFORE any restart. If the log already holds >=2 "restarted" lines
# in the last hour, write one "ALERT braked" line and exit without
# restarting. The previous form restarted first and counted after, so
# the >2 alert fired only after the extra restart had already happened
# (recurrence 11:01:58 CST: restarted, then ALERT 4).
#
# Single-flight (L029): a non-blocking flock on the lock file makes
# overlapping watchdog rounds exit with a "skip" line instead of
# racing each other into double restarts.
#
# Test hooks (defaults unchanged): WMB_HB / WMB_LOG / WMB_LOCK override
# paths; WMB_ALIVE_CMD overrides the liveness probe; WMB_RESTART_CMD
# replaces the kill+launch sequence (injection tests never touch the
# real daemon); WMB_GRACE_SECONDS overrides the grace sleep.
HB="${WMB_HB:-$HOME/.wechat-muse-bridge/heartbeat.txt}"
LOG="${WMB_LOG:-$HOME/.wechat-muse-bridge/watchdog.log}"
DLOG="${WMB_DAEMON_LOG:-$HOME/.wechat-muse-bridge/daemon.log}"
LOCK="${WMB_LOCK:-$HOME/.wechat-muse-bridge/watchdog.lock}"
GRACE_SECONDS="${WMB_GRACE_SECONDS:-25}"
mkdir -p "$(dirname "$LOG")" "$(dirname "$LOCK")" 2>/dev/null

# Single-flight: hold the lock for the whole round. A round that
# cannot take it logs one skip line and exits; it never restarts.
# Fixed timezone (round312): VM replacement flipped local time
# CST->UTC, mixing naive timestamps in watchdog.log and breaking
# brake-window and round-interval math. All watchdog timestamps
# are UTC; the rounds log (written by the cron worker in CST) is
# parsed explicitly as Asia/Shanghai below.
export TZ=UTC

# Egress proxy env (LOP-121, 2026-12-11): this VM's outbound TLS
# goes through a runtime egress proxy whose address+token live in
# https_proxy/SSL_CERT_FILE. A daemon launched from the systemd
# supervisor chain inherited NO proxy env and every poll died
# with SSL WRONG_VERSION_NUMBER (303 failures, inbound dead
# while heartbeat stayed fresh). Keep a 0600 proxy.env snapshot:
# runs that carry proxy env refresh it; runs without it source
# it, so every daemon launch sees working egress settings.
PROXY_ENV="${WMB_PROXY_ENV:-$HOME/.wechat-muse-bridge/proxy.env}"
if [ -n "${https_proxy:-}" ]; then
  ( umask 077; {
      echo "https_proxy=$https_proxy"
      echo "http_proxy=${http_proxy:-$https_proxy}"
      echo "HTTPS_PROXY=${HTTPS_PROXY:-$https_proxy}"
      echo "HTTP_PROXY=${HTTP_PROXY:-$https_proxy}"
      echo "no_proxy=${no_proxy:-localhost,127.0.0.1}"
      echo "NO_PROXY=${NO_PROXY:-localhost,127.0.0.1}"
      [ -n "${SSL_CERT_FILE:-}" ] && echo "SSL_CERT_FILE=$SSL_CERT_FILE"
    } > "$PROXY_ENV" ) 2>/dev/null
elif [ -f "$PROXY_ENV" ]; then
  set -a; . "$PROXY_ENV" 2>/dev/null; set +a
fi

exec 9>"$LOCK"
if ! flock -n 9; then
  echo "$(date '+%F %T') skip: another watchdog round in flight (single-flight)" >> "$LOG"
  exit 0
fi

# Supervisor self-heal (LOP-113 round311): the independent
# supervisor service (30s loop, decoupled from cron coalescing)
# lives in /etc, which VM replacement wipes. The first watchdog
# round after a replacement reinstalls it. Skipped in test mode
# (WMB_RESTART_CMD set) and when the service is already active
# (the supervisor itself invokes this script every 30s).
if [ -z "${WMB_RESTART_CMD:-}" ] && command -v systemctl >/dev/null 2>&1; then
  if ! systemctl is-active --quiet wmb-supervisor.service 2>/dev/null; then
    bash "$(dirname "$0")/install_supervisor.sh" >> "$LOG" 2>&1
    echo "$(date '+%F %T') supervisor self-heal attempted" >> "$LOG"
  fi
fi

# Round-interval ALERT (LOP-113, 2026-12-11): round299->round300
# gap was 115 minutes (scheduling coalescing), hiding a 23-minute
# silent daemon+guard death. If the previous round line in the
# rounds log is >15 minutes old, say so loudly before anything else.
ROUNDS_LOG="${WMB_ROUNDS_LOG:-$HOME/.wechat-muse-bridge/watchdog-rounds.log}"
NOW_EPOCH="${WMB_NOW_EPOCH:-$(date +%s)}"
if [ -f "$ROUNDS_LOG" ]; then
  # Compare against the last COMPLETED round line, not the last
  # line overall: the cron worker writes this round's first-read
  # line before invoking this script, which would mask the gap
  # (round306: 1084s gap hidden). Completed lines carry
  # "round=<n> " with a space; first-read lines carry
  # "round=<n>_first_read".
  LAST_TS=$(grep -E 'round=[0-9]+ ' "$ROUNDS_LOG" | tail -n 1 | cut -c1-19)
  LAST_EPOCH=$(TZ=Asia/Shanghai date -d "$LAST_TS" +%s 2>/dev/null || echo 0)
  if [ "$LAST_EPOCH" -gt 0 ]; then
    GAP=$((NOW_EPOCH - LAST_EPOCH))
    if [ "$GAP" -gt 900 ]; then
      # Rate-limit (2026-12-12 daily patrol): the supervisor invokes
      # this script every ~30s, so an unthrottled alert repeated on
      # every invocation until the next cron round completed (287
      # identical lines). Same last_round alerts at most once per
      # 600s; a new completed round resets the throttle.
      ALERT_STATE="${WMB_ROUND_ALERT_STATE:-$HOME/.wechat-muse-bridge/round-alert.state}"
      PREV_ROUND=0; PREV_ALERT=0
      [ -f "$ALERT_STATE" ] && read -r PREV_ROUND PREV_ALERT < "$ALERT_STATE" 2>/dev/null
      if [ "$PREV_ROUND" != "$LAST_EPOCH" ] || [ $((NOW_EPOCH - PREV_ALERT)) -ge 600 ]; then
        echo "$(date '+%F %T') ALERT round-interval gap_s=$GAP last_round=$LAST_TS (>900s)" >> "$LOG"
        echo "$LAST_EPOCH $NOW_EPOCH" > "$ALERT_STATE" 2>/dev/null
      fi
    fi
  fi
fi

hb_age() {
  local now last=0
  now=$(date +%s)
  [ -f "$HB" ] && last=$(cat "$HB" 2>/dev/null || echo 0)
  echo $((now-last))
}
alive() {
  if [ -n "${WMB_ALIVE_CMD:-}" ]; then
    eval "$WMB_ALIVE_CMD" > /dev/null 2>&1
  else
    # Anchored: the daemon's cmdline is exactly "python3 wmb_daemon.py".
    # An unanchored -f match also hits wrapper shells whose command
    # string merely mentions the daemon, faking "alive".
    pgrep -f "^python3 wmb_daemon.py$" > /dev/null
  fi
}
# Count daemon starts inside the last hour. Source of truth is
# daemon.log "daemon started" lines (LOP-051 second-proof fix,
# 2026-12-10 13:46): external controlled restarts never wrote a
# watchdog.log "restarted" line, so the old watchdog-log count
# underestimated real starts (4 actual vs 2 logged) and the brake
# evidence was not recomputable. daemon.log timestamps are HH:MM:SS;
# each is read as today, or yesterday when ahead of now (midnight
# wrap). The window is bounded on BOTH ends (now-3600, now] so a
# future-dated line can never count. Falls back to watchdog.log
# "restarted" lines only when daemon.log is absent.
recent_restarts() {
  local now
  now=$(date +%s)
  if [ -f "$DLOG" ]; then
    # daemon.log stamps are time-only and the log spans days, so walk
    # the start lines backward from the newest: each line takes the
    # newest line's day, stepping back a day whenever its time-of-day
    # is more than an hour ahead of the next-newer line's.
    awk -v now="$now" '
      /daemon started/ { n++; split(substr($0,1,8),a,":"); tod[n]=a[1]*3600+a[2]*60+a[3] }
      END {
        if (n==0) { print 0; exit }
        split(strftime("%Y %m %d", now), d, " ")
        base=mktime(d[1]" "d[2]" "d[3]" 0 0 0")
        epoch=base+tod[n]; if (epoch > now+60) epoch-=86400
        for (i=n; i>=1; i--) {
          if (i<n) { epoch-= (tod[i+1]-tod[i]); if (tod[i] > tod[i+1]+3600) epoch-=86400 }
          if (epoch > now-3600 && epoch <= now) count++
        }
        print count+0
      }' "$DLOG"
    return
  fi
  local cutoff nowts
  cutoff=$(date -d '1 hour ago' '+%F %T' 2>/dev/null || date -v-1H '+%F %T')
  nowts=$(date '+%F %T')
  [ -f "$LOG" ] || { echo 0; return; }
  # LOP-082: brake counts watchdog restarts AND externally started
  # daemons (external-starts.log), so manual starts cannot evade it.
  local ext=0
  # External-start ledger counts only in production (test overrides
  # set WMB_RESTART_CMD and expect the pure watchdog.log fallback).
  if [ -z "${WMB_RESTART_CMD:-}" ] && [ -f "$HOME/.wechat-muse-bridge/external-starts.log" ]; then
    ext=$(awk -v c="$cutoff" -v n="$nowts" '{ ts=substr($0,1,19); if (ts > c && ts <= n && /start-line:/) count++ } END { print count+0 }' "$HOME/.wechat-muse-bridge/external-starts.log")
  fi
  local wd
  wd=$(awk -v c="$cutoff" -v n="$nowts" '{ ts=substr($0,1,19); if (ts > c && ts <= n && /(^| )restarted( |$|\()/ && !/reply-guard/) count++ } END { print count+0 }' "$LOG")
  echo $(( wd + ext ))
}

# External-start accounting (LOP-082): every "daemon started" line
# gets an accounting line in external-starts.log (deduped by hash)
# so brake counts recompute from the ledger, whoever started it.
EXT_LOG="${WMB_EXT_LOG:-$HOME/.wechat-muse-bridge/external-starts.log}"
# DLOG keeps its env-aware value from the top of the script
# (WMB_DAEMON_LOG in tests); never reassign it here.
SEEN_FILE="${WMB_EXT_SEEN:-$HOME/.wechat-muse-bridge/external-starts.seen}"
touch "$SEEN_FILE"
grep "daemon started" "$DLOG" 2>/dev/null | while IFS= read -r line; do
  key=$(echo "$line" | md5sum | cut -d' ' -f1)
  if ! grep -q "$key" "$SEEN_FILE"; then
    echo "$key" >> "$SEEN_FILE"
    echo "$(date '+%F') ${line:0:8} start-line: $line" >> "$EXT_LOG"
  fi
done
# L045: reply-guard starts are ledgered the same way (guard- prefix),
# and a five-number health snapshot is written every round:
# hb_age, inbox, replied, cases_open, accounting_diff.
# BRIDGE_HOME hook (LOP-113 round306): tests point every accounting
# read/write at a temp dir so injection runs never pollute the
# production health-five / external-starts ledgers.
BRIDGE_HOME="${WMB_BRIDGE_HOME:-$HOME/.wechat-muse-bridge}"
GLOG="$BRIDGE_HOME/reply-guard.log"
grep "reply guard started" "$GLOG" 2>/dev/null | while IFS= read -r line; do
  key=$(echo "guard:$line" | md5sum | cut -d' ' -f1)
  if ! grep -q "$key" "$SEEN_FILE"; then
    echo "$key" >> "$SEEN_FILE"
    echo "$(date '+%F') ${line:0:8} guard-start-line: $line" >> "$EXT_LOG"
  fi
done
D_STARTS=$(grep -c "daemon started" "$DLOG" 2>/dev/null || true); D_STARTS=${D_STARTS:-0}
D_LEDGER=$(grep -c " start-line:" "$EXT_LOG" 2>/dev/null || true); D_LEDGER=${D_LEDGER:-0}
G_STARTS=$(grep -c "reply guard started" "$GLOG" 2>/dev/null || true); G_STARTS=${G_STARTS:-0}
G_LEDGER=$(grep -c "guard-start-line:" "$EXT_LOG" 2>/dev/null || true); G_LEDGER=${G_LEDGER:-0}
ACCT_DIFF=$(( (D_STARTS - D_LEDGER) + (G_STARTS - G_LEDGER) ))
INBOX_N=$(ls "$BRIDGE_HOME/inbox" 2>/dev/null | wc -l)
REPLIED_N=$(ls "$BRIDGE_HOME/replied" 2>/dev/null | wc -l)
CASES_OPEN=$(python3 -c "import json;d=json.load(open('$BRIDGE_HOME/cases.json'));print(sum(1 for c in d.values() if c.get('status') in ('processing','rework','pending')))" 2>/dev/null || echo -1)
echo "$(date '+%F %T') hb_age=$(hb_age) inbox=$INBOX_N replied=$REPLIED_N cases_open=$CASES_OPEN acct_diff=$ACCT_DIFF (daemon $D_STARTS/$D_LEDGER guard $G_STARTS/$G_LEDGER)" >> "${WMB_HEALTH_FIVE:-$BRIDGE_HOME/health-five.log}"

# Reply-guard liveness runs BEFORE the healthy early-exit
# (round218 defect: guard block at file end was unreachable on
# healthy rounds, so a dead guard survived until manual recovery).
GUARD_HB="${WMB_GUARD_HB:-$HOME/.wechat-muse-bridge/reply-guard-heartbeat.txt}"
GUARD_AGE=9999
if [ -f "$GUARD_HB" ]; then
  GUARD_AGE=$(( $(date +%s) - $(cat "$GUARD_HB" 2>/dev/null || echo 0) ))
fi
# Skipped under test overrides (WMB_RESTART_CMD set): brake injection
# tests count "restarted" lines and must not see guard restarts.
if [ -z "${WMB_RESTART_CMD:-}" ] && [ "$GUARD_AGE" -gt 60 ] && ! pgrep -f "^python3 wmb_reply_guard.py$" >/dev/null 2>&1; then
  # Detached launch, same pattern as the daemon launch below
  # (2026-12-11 round251 fix): the old "(cd ... && setsid ... &)"
  # subshell stayed in do_wait as the guard's parent, held this
  # round's lock fd 9 and the exec pipes, and the guard inherited
  # fd 9 (watchdog.lock) -- the 13:23 daemon lock-leak class on
  # the guard path. Double-fork so both parents exit immediately,
  # the guard reparents to init (PPid 1) before this script
  # returns, and close fd 9 (9>&- plus os.close(9)) so the guard
  # can never hold the single-flight lock.
  python3 -c '
import os, sys
try:
    os.close(9)
except OSError:
    pass
if os.fork() > 0:
    sys.exit(0)
os.setsid()
if os.fork() > 0:
    sys.exit(0)
sys.stdout.flush(); sys.stderr.flush()
_f = open(os.path.expanduser("~/.wechat-muse-bridge/reply-guard-stdout.log"), "a")
os.dup2(_f.fileno(), 1); os.dup2(_f.fileno(), 2)
_dn = os.open("/dev/null", os.O_RDONLY); os.dup2(_dn, 0)
os.chdir(os.path.expanduser("~/workspace/goals/muse-7/hidden_files"))
os.execvp("python3", ["python3", "wmb_reply_guard.py"])
' 9>&-
  echo "$(date '+%F %T') reply-guard restarted (hb_age=${GUARD_AGE}s)" >> "$LOG"
fi

if alive && [ "$(hb_age)" -le 120 ]; then
  exit 0
fi
if alive; then
  sleep "$GRACE_SECONDS"
  if alive && [ "$(hb_age)" -le 120 ]; then
    echo "$(date '+%F %T') heartbeat recovered within grace, no restart" >> "$LOG"
    exit 0
  fi
fi

# Brake: decide BEFORE restarting. >=2 restarts in the last hour
# means this round must not add another one. Long-death override
# (2026-12-11): the brake exists to stop restart loops, not to
# lock out recovery — after VM-replacement recovery plus one
# maintenance restart, a genuine death was suppressed for up to
# an hour. A daemon confirmed dead with heartbeat >600s old
# restarts despite the brake, bounding worst-case downtime to
# ~10.5 min (600s threshold + supervisor interval); a daemon
# dead that long with no successful start between is not a
# restart loop. (Threshold was 900s in the first cut; the
# 2026-12-11 kill injection recovered at 954s, over the 15-min
# bound, so it was tightened.)
COUNT=$(recent_restarts)
if [ "$COUNT" -ge 2 ]; then
  if ! alive && [ "$(hb_age)" -gt 600 ]; then
    echo "$(date '+%F %T') ALERT brake-override long-death: $COUNT restarts in last hour but daemon dead hb_age=$(hb_age)s (>600s), restarting" >> "$LOG"
  else
    echo "$(date '+%F %T') ALERT braked: $COUNT restarts in last hour (>=2), restart suppressed" >> "$LOG"
    exit 0
  fi
fi

if [ -n "${WMB_RESTART_CMD:-}" ]; then
  eval "$WMB_RESTART_CMD"
else
  # Died-without-exit-line (LOP-113): a daemon that is not alive and
  # whose log shows no "daemon exit reason=" after its last start
  # was killed externally (SIGKILL/VM), since every in-process exit
  # path now writes a reason line. Record the inference.
  if ! alive && [ -f "$DLOG" ]; then
    LAST_START=$(grep -n "daemon started" "$DLOG" | tail -n 1 | cut -d: -f1)
    LAST_EXIT=$(grep -n "daemon exit reason=" "$DLOG" | tail -n 1 | cut -d: -f1)
    if [ -n "$LAST_START" ] && { [ -z "$LAST_EXIT" ] || [ "$LAST_EXIT" -lt "$LAST_START" ]; }; then
      echo "$(date '+%F %T') ALERT daemon died without exit line (external kill suspected)" >> "$LOG"
    fi
  fi
  pkill -TERM -f "^python3 wmb_daemon.py$" 2>/dev/null
  for i in 1 2 3 4 5 6 7 8 9 10; do
    alive || break
    sleep 1
  done
  alive && pkill -9 -f "^python3 wmb_daemon.py$" 2>/dev/null
  # Detached launch (2026-12-10 09:13 watchdog fix): double-fork
  # daemonize so both parents exit immediately and the daemon is
  # reparented to init (PPid 1) with its own session; no launching
  # shell or exec session remains its ancestor. Stdout/stderr append
  # to daemon_stdout.log so silent exits leave a trace.
  # Lock-fd leak fix (2026-12-10 13:23 CST incident): the daemon
  # launched at 13:21 inherited this round's single-flight lock fd 9
  # (bash exec-redirection fds are not close-on-exec), so it held
  # watchdog.lock forever and every later round exited with "skip".
  # Close fd 9 for the launch child (9>&-) and again inside the
  # launcher before exec, so the daemon can never hold the lock.
  python3 -c '
import os, sys
try:
    os.close(9)
except OSError:
    pass
if os.fork() > 0:
    sys.exit(0)
os.setsid()
if os.fork() > 0:
    sys.exit(0)
sys.stdout.flush(); sys.stderr.flush()
_f = open(os.path.expanduser("~/.wechat-muse-bridge/daemon_stdout.log"), "a")
os.dup2(_f.fileno(), 1); os.dup2(_f.fileno(), 2)
_dn = os.open("/dev/null", os.O_RDONLY); os.dup2(_dn, 0)
os.chdir(os.path.expanduser("~/workspace/goals/muse-7/hidden_files"))
os.execvp("python3", ["python3", "wmb_daemon.py"])
' 9>&-
fi
echo "$(date '+%F %T') restarted" >> "$LOG"
COUNT=$(recent_restarts)
if [ "$COUNT" -gt 2 ]; then
  echo "$(date '+%F %T') ALERT restarts in last hour: $COUNT (>2)" >> "$LOG"
fi
