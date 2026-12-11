#!/bin/bash
# Idempotent installer for the wmb-supervisor systemd service.
# /etc is ephemeral across VM replacement; the cron watchdog runs
# this on its first round after a replacement to restore
# independent (non-cron) supervision.
set -u
SRC="/home/hatch/workspace/goals/muse-7/hidden_files/wmb-supervisor.service"
DST="/etc/systemd/system/wmb-supervisor.service"
if ! command -v systemctl >/dev/null 2>&1; then
  echo "no systemctl; skip supervisor install"
  exit 0
fi
if [ ! -f "$DST" ] || ! cmp -s "$SRC" "$DST"; then
  cp "$SRC" "$DST"
  systemctl daemon-reload
fi
systemctl enable wmb-supervisor.service >/dev/null 2>&1
if ! systemctl is-active --quiet wmb-supervisor.service; then
  systemctl start wmb-supervisor.service
  echo "wmb-supervisor started"
else
  echo "wmb-supervisor already active"
fi
