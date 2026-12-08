#!/usr/bin/env bash
# Remove finished job folders older than RETENTION_HOURS (default 72) and stale port locks; keep disk below ~80 %.
RETENTION_HOURS=${RETENTION_HOURS:-72}
find /srv/bb/jobs -mindepth 1 -maxdepth 1 -type d -mmin +$((RETENTION_HOURS * 60)) \
  -exec sh -c 'grep -qx running "$1/status" 2>/dev/null || rm -rf "$1"' _ {} \;
find /srv/bb/inbox -type f -mmin +240 -delete
use=$(df --output=pcent /srv | tail -1 | tr -dc 0-9)
if [ "${use:-0}" -gt 80 ]; then
  ls -1dt /srv/bb/jobs/*/ 2>/dev/null | tail -n +6 | while read -r d; do
    grep -qx running "$d/status" 2>/dev/null || rm -rf "$d"
  done
fi
# Safety net for QA secrets: run_job.sh shreds them when a job ends; anything left (crash, power-off) goes here.
for d in /srv/bb/jobs/*/secrets; do
  [ -d "$d" ] || continue
  grep -qx running "$(dirname "$d")/status" 2>/dev/null && continue
  find "$d" -type f -exec shred -u -n 1 {} \; ; rmdir "$d" 2>/dev/null
done
find /srv/bb/jobs -path '*/code/.streamlit/secrets.toml' -mmin +5 -exec sh -c \
  'grep -qx running "$(dirname "$(dirname "$(dirname "$1")")")/status" 2>/dev/null || shred -u -n 1 "$1"' _ {} \;
find /srv/bb/inbox -name '*.qa.tgz' -mmin +30 -exec shred -u -n 1 {} \;
