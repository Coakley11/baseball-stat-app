#!/usr/bin/env bash
# Power the VM off when nothing has happened for IDLE_MINUTES (default 20): no running bbjob-* unit,
# no SSH session, and no recorded activity. Also a hard ceiling: MAX_UPTIME_HOURS (default 10) since boot.
IDLE_MINUTES=${IDLE_MINUTES:-20}
MAX_UPTIME_HOURS=${MAX_UPTIME_HOURS:-10}
STATE=/srv/bb/state
up_s=$(awk '{print int($1)}' /proc/uptime)
if [ "$up_s" -gt $((MAX_UPTIME_HOURS * 3600)) ]; then
  logger -t bb-idle "uptime ${up_s}s over ${MAX_UPTIME_HOURS}h ceiling - powering off"; systemctl poweroff; exit 0
fi
if systemctl list-units --type=service --state=running --no-legend 'bbjob-*' | grep -q bbjob-; then
  date -u +%FT%TZ > "$STATE/last_activity"; exit 0
fi
if [ -n "$(who)" ]; then date -u +%FT%TZ > "$STATE/last_activity"; exit 0; fi
last=$(date -d "$(cat "$STATE/last_activity" 2>/dev/null || echo '1970-01-01')" +%s 2>/dev/null || echo 0)
now=$(date +%s)
# A fresh boot counts as activity (the first 15 minutes are never idle).
[ "$up_s" -lt 900 ] && exit 0
if [ $((now - last)) -gt $((IDLE_MINUTES * 60)) ]; then
  logger -t bb-idle "idle $(( (now - last) / 60 )) min - powering off"; systemctl poweroff
fi
