#!/usr/bin/env bash
# Run ONE Baseball job inside its own transient systemd unit (started by bb_cloud.py via systemd-run, as user
# bbjob, with MemoryMax / RuntimeMaxSec). Adapted from Music QA's run_job.sh. Everything lives in the job folder:
#   /srv/bb/jobs/<id>/{job.json, code/, harness/, secrets/ (QA only, optional), out/}
# job.json: {"id", "kind": "probe"|"command", "probe": "harness/<dir>/<file>.py", "width": 1280, "args": [...],
#            "command": "...", "app": "streamlit_app.py", "server": true, "servers": 1}
#
# QA secrets (only when the job was submitted with --qa-secrets): secrets/secrets.toml is installed as
# code/.streamlit/secrets.toml and secrets/qa_accounts.toml is exposed as $BB_QA_ACCOUNTS. Both are deleted
# (shred) when the job ends, whatever happens. They are never copied into out/.
set -uo pipefail
JOB="$1"
cd "$JOB" || exit 2
SPEC="$JOB/job.json"
OUT="$JOB/out"; mkdir -p "$OUT"
VENV=/srv/bb/venvs/py312
export PLAYWRIGHT_BROWSERS_PATH=/srv/bb/venvs/ms-playwright
export PYTHONUNBUFFERED=1 PYTHONIOENCODING=utf-8 MPLBACKEND=Agg TZ=America/New_York
export HOME="$JOB/home"; mkdir -p "$HOME"
unset SUPABASE_URL SUPABASE_KEY SUPABASE_SERVICE_ROLE_KEY OPENAI_API_KEY ANTHROPIC_API_KEY
date -u +%FT%TZ > /srv/bb/state/last_activity 2>/dev/null || true

wipe_secrets() {
  for f in "$JOB/code/.streamlit/secrets.toml" "$JOB"/secrets/*; do
    [ -f "$f" ] && shred -u -n 1 "$f" 2>/dev/null; rm -f "$f" 2>/dev/null
  done
  rmdir "$JOB/secrets" 2>/dev/null || true
}
trap wipe_secrets EXIT

j() { jq -r "$1 // empty" "$SPEC"; }
KIND=$(j .kind); [ -z "$KIND" ] && KIND=probe
APP=$(j .app); [ -z "$APP" ] && APP=streamlit_app.py
WIDTH=$(j .width); [ -z "$WIDTH" ] && WIDTH=1280
SERVER=$(j .server); [ -z "$SERVER" ] && SERVER=true
NSERV=$(j .servers); [ -z "$NSERV" ] && NSERV=1
T0=$(date +%s)
echo "running" > "$JOB/status"

# Submitted with --qa-secrets but nothing arrived (seen 2026-12-08, ami-draft-2): stop now with a clear error rather
# than run a signed-in test without its credentials.
if [ "$(j .qa_secrets)" = "true" ] && [ ! -f "$JOB/secrets/secrets.toml" ]; then
  echo "QA secrets were requested but not delivered to this job" > "$OUT/error.txt"
  echo "failed" > "$JOB/status"
  jq -n --arg id "$(j .id)" '{id:$id, rc:4, error:"qa secrets requested but not delivered"}' > "$OUT/result.json"
  tar -C "$JOB" -czf "$JOB/result.tgz" out
  exit 4
fi
if [ -d "$JOB/secrets" ]; then
  mkdir -p "$JOB/code/.streamlit"
  [ -f "$JOB/secrets/secrets.toml" ] && install -m 600 "$JOB/secrets/secrets.toml" "$JOB/code/.streamlit/secrets.toml"
  [ -f "$JOB/secrets/qa_accounts.toml" ] && export BB_QA_ACCOUNTS="$JOB/secrets/qa_accounts.toml"
  echo "qa secrets: installed for this job only" > "$OUT/secrets.txt"
else
  echo "qa secrets: none (signed-out / local storage only)" > "$OUT/secrets.txt"
fi

PP=""
for d in "$JOB"/harness/*/; do [ -d "$d" ] && PP="${PP:+$PP:}${d%/}"; done
export PYTHONPATH="${PP}${PYTHONPATH:+:$PYTHONPATH}"

# Free ports (flock), held for the life of this job. NSERV servers share the same code folder (as the
# laptop's multi-account runs did); APP_URL is the first, APP_URLS all of them (space-separated).
exec 9>/dev/null
PORTS=()
fd=20
for p in $(seq 8800 8899); do
  [ ${#PORTS[@]} -ge "$NSERV" ] && break
  eval "exec $fd>/srv/bb/ports/$p.lock"
  if flock -n $fd; then PORTS+=("$p"); fd=$((fd + 1)); fi
done
[ ${#PORTS[@]} -lt "$NSERV" ] && { echo "no free port" > "$OUT/error.txt"; echo "failed" > "$JOB/status"; exit 3; }
URLS=""; for p in "${PORTS[@]}"; do URLS="${URLS:+$URLS }http://127.0.0.1:$p/"; done
URL="http://127.0.0.1:${PORTS[0]}/"

SRV_PIDS=()
if [ "$SERVER" = "true" ]; then
  i=0
  for p in "${PORTS[@]}"; do
    (cd "$JOB/code" && exec setsid "$VENV/bin/python" -m streamlit run "$APP" --server.port "$p" \
        --server.address 127.0.0.1 --server.headless true --server.fileWatcherType none \
        --browser.gatherUsageStats false) > "$OUT/server$( [ $i -gt 0 ] && echo $i ).log" 2>&1 &
    SRV_PIDS+=($!); i=$((i + 1))
  done
  for p in "${PORTS[@]}"; do
    up=0
    for _ in $(seq 1 120); do curl -s -o /dev/null "http://127.0.0.1:$p/_stcore/health" && { up=1; break; }; sleep 2; done
    [ $up = 1 ] || echo "server on $p never answered" >> "$OUT/error.txt"
  done
fi
T1=$(date +%s)

RC=0
export BB_COMMIT="$(j .code.head)" BB_BRANCH="$(j .code.branch)"
echo "commit under test: $BB_COMMIT ($BB_BRANCH)" > "$OUT/commit.txt"
export APP_URL="$URL" APP_URLS="$URLS" BB_OUT="$OUT/probe" BB_CODE="$JOB/code" BB_CLOUD=1
mkdir -p "$OUT/probe"
if [ "$KIND" = "probe" ]; then
  PROBE="$JOB/$(j .probe)"
  mapfile -t EXTRA < <(jq -r '.args // [] | .[]' "$SPEC")
  (cd "$JOB/code" && "$VENV/bin/python" -X utf8 -u "$PROBE" "$URL" "$JOB/code" --width "$WIDTH" "${EXTRA[@]}") \
      > "$OUT/probe.log" 2>&1 || RC=$?
else
  CMD=$(j .command)
  (cd "$JOB/code" && PATH="$VENV/bin:$PATH" bash -lc "$CMD") > "$OUT/command.log" 2>&1 || RC=$?
fi
T2=$(date +%s)

for pid in "${SRV_PIDS[@]}"; do kill -TERM -- "-$pid" 2>/dev/null; done; sleep 2
for pid in "${SRV_PIDS[@]}"; do kill -KILL -- "-$pid" 2>/dev/null; done
pkill -KILL -u bbjob -f "$JOB/" 2>/dev/null || true
wipe_secrets

CG=$(awk -F: '$1=="0"{print $3}' /proc/self/cgroup)
MEMPEAK=$(cat "/sys/fs/cgroup$CG/memory.peak" 2>/dev/null || echo 0)
CPU_US=$(awk '/^usage_usec/{print $2}' "/sys/fs/cgroup$CG/cpu.stat" 2>/dev/null || echo 0)
jq -n --arg id "$(j .id)" --argjson rc "$RC" --arg ports "${PORTS[*]}" \
      --argjson startup_s "$((T1 - T0))" --argjson run_s "$((T2 - T1))" --argjson total_s "$((T2 - T0))" \
      --argjson mem_peak_bytes "${MEMPEAK:-0}" --argjson cpu_usec "${CPU_US:-0}" \
      --arg finished "$(date -u +%FT%TZ)" --arg host "$(hostname)" --arg kernel "$(uname -sr)" \
      '{id:$id, rc:$rc, ports:$ports, startup_s:$startup_s, run_s:$run_s, total_s:$total_s,
        mem_peak_mb:($mem_peak_bytes/1048576|floor), cpu_seconds:($cpu_usec/1000000|floor), finished:$finished,
        host:$host, kernel:$kernel}' \
      > "$OUT/result.json"
tar -C "$JOB" -czf "$JOB/result.tgz" out
echo "done" > "$JOB/status"
date -u +%FT%TZ > /srv/bb/state/last_activity 2>/dev/null || true
exit $RC
