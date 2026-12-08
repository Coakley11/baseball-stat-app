"""Capacity benchmark for bb-browser-1: the same browser workload (probes/bb_smoke/bench_probe.py) run 1, 2 and 3 at once.

Writes jobs/bench-summary-<stamp>.json. Signed out (no secrets). Temporarily allows 3 parallel jobs for the 3x round
only (config.json max_parallel is restored afterwards).
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
WT = sys.argv[1] if len(sys.argv) > 1 else "C:/tmp/bb-ami-conv"
CMD = 'python -X utf8 ../harness/bb_smoke/bench_probe.py "$APP_URL" .'
os.environ.setdefault("BB_AGENT", "baseball-ami-c2")


def submit(label: str) -> str:
    p = subprocess.run([sys.executable, str(HERE / "bb_cloud.py"), "submit", "--worktree", WT, "--tree", "head",
                        "--harness", str(HERE / "probes" / "bb_smoke"), "--command", CMD, "--label", label,
                        "--max-minutes", "30", "--no-wait"], capture_output=True, text=True, encoding="utf-8")
    jid = next((ln.split()[1].rstrip(":") for ln in p.stdout.splitlines() if ln.startswith("job ")), "")
    if not jid:
        sys.exit(p.stdout + p.stderr)
    return jid


def wait(jid: str) -> dict:
    import bb_cloud as M

    M.wait_and_fetch(jid, 30)
    out = HERE / "jobs" / jid / "out"
    res = json.loads((out / "result.json").read_text())
    bench = json.loads((out / "probe" / "bench.json").read_text()) if (out / "probe" / "bench.json").exists() else {}
    return {"job": jid, "total_s": bench.get("total_s"), "run_s": res.get("run_s"), "cpu_s": res.get("cpu_seconds"),
            "peak_mb": res.get("mem_peak_mb"), "answered": sum(1 for s in bench.get("steps", []) if s.get("answered")),
            "ask_s": [s.get("ask_s") for s in bench.get("steps", []) if "ask_s" in s]}


cfg_path = HERE / "config.json"
cfg = json.loads(cfg_path.read_text())
summary = {}
try:
    for n in (1, 2, 3):
        if n == 3:
            cfg["max_parallel"] = 3
            cfg_path.write_text(json.dumps(cfg, indent=2))
        jobs = [submit(f"bench-{n}x-{i + 1}") for i in range(n)]
        summary[f"{n}x"] = [wait(j) for j in jobs]
        print(n, "x:", json.dumps(summary[f"{n}x"]), flush=True)
finally:
    cfg["max_parallel"] = 2
    cfg_path.write_text(json.dumps(cfg, indent=2))
stamp = time.strftime("%Y%m%d-%H%M%S")
(HERE / "jobs" / f"bench-summary-{stamp}.json").write_text(json.dumps(summary, indent=1))
print("summary written", flush=True)
