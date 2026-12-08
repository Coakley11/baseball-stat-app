#!/usr/bin/env python3
r"""bb_cloud - run Baseball Explorer browser tests and regression suites on the Baseball Google Cloud VM.

Derived from Music QA's mpc_cloud.py (C:\tmp\mpc-cloud-testing). Differences: VM bb-browser-1, /srv/bb,
user bbjob, ports 8800-8899, Python 3.12, --servers N (multi-account runs), and --qa-secrets: the QA-only
Supabase secrets + synthetic QA accounts go up in a separate channel per job, are refused if they mention
the production project, are shredded on the VM when the job ends, and downloaded evidence is scanned for
their values.

Shared by every Claude agent. Stdlib only; drives the installed gcloud CLI (SSH/SCP through IAP - the VM
has no open ports). See README.md next to this file.

    python bb_cloud.py status
    python bb_cloud.py submit --worktree C:/tmp/<wt> --harness <dir> [--harness <dir>] \
        --probe <harness-dir-name>/<probe>.py --seed <harness-dir-name>/<seed-dir> --width 390 --label my-check
    python bb_cloud.py jobs | fetch <id> | cancel <id> | stop | cost
"""
from __future__ import annotations

import argparse
import datetime as dt
import fnmatch
import io
import json
import os
import re
import secrets
import shlex
import shutil
import subprocess
import sys
import tarfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
CONFIG = json.loads((HERE / "config.json").read_text(encoding="utf-8"))
JOBS_DIR = HERE / "jobs"
LEDGER = HERE / "ledger" / "events.jsonl"

# Never uploaded, whatever the caller asks for.
SECRET_NAME_PATTERNS = [
    "secrets.toml", ".env", ".env.*", "*.env", "*credentials*.json", "*service*account*.json",
    "*.pem", "*.key", "*.p12", "*.pfx", "id_rsa*", "id_ed25519*", ".netrc", ".pgpass", "*.secret",
]
# Content that looks like a live credential: the upload is refused and the files are named.
SECRET_CONTENT = re.compile(
    rb"-----BEGIN (?:RSA |EC |OPENSSH |)PRIVATE KEY-----"
    rb"|sk-ant-[A-Za-z0-9_-]{20,}"
    rb"|sk-(?:proj-)?[A-Za-z0-9]{32,}"
    rb"|eyJhbGciOi[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{10,}"
    rb"|AIza[0-9A-Za-z_-]{35}"
)
# Not needed to run the app or a probe; large (recordings, screenshots, logs). --include-all keeps them.
CODE_EXCLUDE = ("scripts/evidence*", "evidence/*", "docs/*", "*.wav", "*.mp3", "*.mp4", "*.webm",
                ".audit/*", "data/workspaces/*", "data/draft_rooms/*", "*.log")
HARNESS_KEEP = ("*.py", "*.json", "*.txt", "*.toml", "*.js", "*.css", "*.html", "*.csv", "*.md")
HARNESS_SKIP_DIRS = ("out-*", "run-data-*", "__pycache__", "matched", ".pytest_cache", "node_modules")


QA_PROJECT_REF = "przcoiazzgsadiyrgrou"     # baseball-qa-staging
PROD_PROJECT_REF = "qhprdlwoxjpkiukxhftp"   # production: must never reach the VM
DEFAULT_QA_SECRETS = Path(r"C:\tmp\bb-sec-authz\.streamlit")


def qa_secret_files(folder: Path) -> dict[str, bytes]:
    """secrets.toml (+ qa_accounts.toml) from a QA folder, refused unless it is provably the QA project."""
    out = {}
    for name in ("secrets.toml", "qa_accounts.toml"):
        p = folder / name
        if p.exists():
            out[name] = p.read_bytes()
    sec = out.get("secrets.toml", b"")
    if not sec:
        sys.exit(f"--qa-secrets: no secrets.toml in {folder}")
    if PROD_PROJECT_REF.encode() in b"".join(out.values()):
        sys.exit("REFUSED: the secrets folder mentions the PRODUCTION Supabase project")
    if QA_PROJECT_REF.encode() not in sec:
        sys.exit("REFUSED: secrets.toml does not point at the QA Supabase project " + QA_PROJECT_REF)
    return out


def secret_values(files: dict[str, bytes]) -> list[str]:
    """Values worth looking for in downloaded evidence: keys and passwords (not URLs, refs or flags)."""
    import tomllib
    vals = []
    for raw in files.values():
        def walk(d):
            for k, v in d.items():
                if isinstance(v, dict):
                    walk(v)
                elif isinstance(v, str) and len(v) >= 8 and not v.startswith("http") and \
                        QA_PROJECT_REF not in v and "@" not in v:
                    vals.append(v)
        walk(tomllib.loads(raw.decode("utf-8")))
    return sorted(set(vals), key=len, reverse=True)


def scrub_evidence(folder: Path, values: list[str]) -> list[str]:
    """Redact any secret value that reached the downloaded evidence; return the files that had one."""
    hits = []
    if not values:
        return hits
    for p in folder.rglob("*"):
        if not p.is_file() or p.stat().st_size > 50_000_000:
            continue
        data = p.read_bytes()
        new = data
        for v in values:
            new = new.replace(v.encode(), b"<REDACTED-QA-SECRET>")
        if new != data:
            p.write_bytes(new); hits.append(str(p.relative_to(folder)))
    return hits


# ----------------------------------------------------------------------------------------------- gcloud
def gcloud_bin() -> str:
    for c in (shutil.which("gcloud"), shutil.which("gcloud.cmd"),
              os.path.expandvars(r"%LOCALAPPDATA%\Google\Cloud SDK\google-cloud-sdk\bin\gcloud.cmd")):
        if c and Path(c).exists():
            return c
    sys.exit("gcloud not found - install the Google Cloud CLI")


def gc(*args: str, check: bool = True, capture: bool = True, timeout: int = 900) -> subprocess.CompletedProcess:
    env = dict(os.environ, CLOUDSDK_CORE_DISABLE_PROMPTS="1")
    cmd = [gcloud_bin(), *args, f"--project={CONFIG['project']}"]
    p = subprocess.run(cmd, capture_output=capture, text=True, encoding="utf-8", errors="replace",
                       env=env, timeout=timeout)
    if check and p.returncode != 0:
        raise RuntimeError(f"gcloud {' '.join(args[:3])} failed ({p.returncode}):\n{(p.stderr or '')[-1500:]}")
    return p


def zone_args() -> list[str]:
    return [f"--zone={CONFIG['zone']}"]


def ssh(command: str, *, check: bool = True, timeout: int = 900) -> subprocess.CompletedProcess:
    return gc("compute", "ssh", CONFIG["vm"], *zone_args(), "--tunnel-through-iap",
              "--strict-host-key-checking=no", f"--command={command}", check=check, timeout=timeout)


def scp_up(local: Path, remote: str) -> None:
    gc("compute", "scp", str(local), f"{CONFIG['vm']}:{remote}", *zone_args(), "--tunnel-through-iap",
       "--strict-host-key-checking=no", timeout=1800)


def scp_down(remote: str, local: Path) -> None:
    gc("compute", "scp", f"{CONFIG['vm']}:{remote}", str(local), *zone_args(), "--tunnel-through-iap",
       "--strict-host-key-checking=no", timeout=1800)


def ledger(event: str, **kw) -> None:
    LEDGER.parent.mkdir(parents=True, exist_ok=True)
    row = {"t": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "event": event, **kw}
    with LEDGER.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row) + "\n")


# ----------------------------------------------------------------------------------------------- VM state
def vm_info() -> dict | None:
    p = gc("compute", "instances", "describe", CONFIG["vm"], *zone_args(), "--format=json", check=False)
    if p.returncode != 0:
        return None
    return json.loads(p.stdout)


def ensure_running(wait_ssh: bool = True) -> None:
    info = vm_info()
    if info is None:
        sys.exit(f"VM {CONFIG['vm']} does not exist - run: python bb_cloud.py create")
    if info["status"] != "RUNNING":
        print(f"starting {CONFIG['vm']} (was {info['status']}) ...", flush=True)
        gc("compute", "instances", "start", CONFIG["vm"], *zone_args(), timeout=600)
        ledger("vm_start", by=os.environ.get("BB_AGENT", "unknown"))
    if wait_ssh:
        for _ in range(30):
            if ssh("true", check=False, timeout=120).returncode == 0:
                return
            time.sleep(10)
        sys.exit("VM did not accept SSH within 5 minutes")


# ----------------------------------------------------------------------------------------------- packaging
def _is_secret_name(rel: str) -> bool:
    name = rel.rsplit("/", 1)[-1]
    return any(fnmatch.fnmatch(name, p) for p in SECRET_NAME_PATTERNS)


_PLACEHOLDER_WORDS = (b"test", b"fake", b"dummy", b"example", b"placeholder")


# Verified synthetic fixtures (AMI's own secret-leak tests; checked 2026-12-07: token payload {"sub":"user-123"},
# signature "signature-value", alphabet-sequence keys). Only these exact repo paths are exempt from the scan.
KNOWN_TEST_FIXTURES = frozenset({"tests/test_ami_assistant_safety.py"})


def _scan(data: bytes, rel: str, hits: list[str]) -> None:
    if rel in KNOWN_TEST_FIXTURES:
        return
    """Refuse credential-looking content - except obvious test placeholders (the value itself says
    test/fake/dummy/example, or it is assigned to a FAKE_* name), which the repo's tests use."""
    if len(data) >= 5_000_000:
        return
    for m in SECRET_CONTENT.finditer(data):
        token = m.group(0).lower()
        lo = data.rfind(b"\n", 0, m.start()) + 1
        line_start = data[lo:m.start()]
        if any(w in token for w in _PLACEHOLDER_WORDS) or b"FAKE_" in line_start:
            continue
        hits.append(rel)
        return


def _excluded(rel: str, include_all: bool) -> bool:
    return (not include_all) and any(fnmatch.fnmatch(rel, pat) for pat in CODE_EXCLUDE)


def _git(wt: Path, *a: str) -> str:
    return subprocess.run(["git", "-C", str(wt), *a], capture_output=True, text=True, check=True,
                          encoding="utf-8").stdout


def build_base(wt: Path, head: str, include_all: bool, hits: list[str]) -> tuple[bytes, list[str]]:
    """The committed tree at HEAD as code/<path> (cached on the VM per commit + exclusion setting)."""
    raw = subprocess.run(["git", "-C", str(wt), "archive", "--format=tar", head],
                         capture_output=True, check=True).stdout
    buf, skipped = io.BytesIO(), []
    with tarfile.open(fileobj=io.BytesIO(raw)) as src, tarfile.open(fileobj=buf, mode="w:gz") as out:
        for m in src.getmembers():
            if not m.isfile() or _excluded(m.name, include_all):
                continue
            if _is_secret_name(m.name):
                skipped.append(m.name); continue
            data = src.extractfile(m).read()
            _scan(data, m.name, hits)
            info = tarfile.TarInfo("code/" + m.name); info.size = len(data); info.mode = m.mode
            out.addfile(info, io.BytesIO(data))
    return buf.getvalue(), skipped


def add_overlay(wt: Path, tar: tarfile.TarFile, include_all: bool, hits: list[str]) -> dict:
    """Uncommitted state on top of the base: modified/added/untracked-not-ignored files, and deletions."""
    changed = _git(wt, "ls-files", "-m", "-o", "--exclude-standard", "-z").split("\0")
    staged = _git(wt, "diff", "--cached", "--name-only", "-z").split("\0")
    deleted = [d for d in _git(wt, "ls-files", "-d", "-z").split("\0") if d]
    files, skipped = sorted({f for f in changed + staged if f}), []
    for rel in files:
        p = wt / rel
        if not p.is_file() or _excluded(rel, include_all):
            continue
        if _is_secret_name(rel):
            skipped.append(rel); continue
        data = p.read_bytes()
        _scan(data, rel, hits)
        info = tarfile.TarInfo("overlay/" + rel); info.size = len(data); info.mode = 0o644
        tar.addfile(info, io.BytesIO(data))
    data = "\n".join(deleted).encode()
    info = tarfile.TarInfo("deleted.txt"); info.size = len(data); tar.addfile(info, io.BytesIO(data))
    return {"overlay_files": files[:500], "deleted": deleted[:500], "skipped_secret_names": skipped}


def add_harness(src: Path, tar: tarfile.TarFile, hits: list[str], seed_rel: str | None) -> list[str]:
    added = []
    name = src.name
    for p in src.rglob("*"):
        if not p.is_file():
            continue
        rel = p.relative_to(src).as_posix()
        parts = rel.split("/")
        in_seed = bool(seed_rel) and (f"{name}/{rel}").startswith(seed_rel.rstrip("/") + "/")
        if not in_seed:
            if any(fnmatch.fnmatch(part, pat) for part in parts[:-1] for pat in HARNESS_SKIP_DIRS):
                continue
            if not any(fnmatch.fnmatch(p.name, pat) for pat in HARNESS_KEEP) or ".bak" in p.name:
                continue
        if _is_secret_name(rel):
            continue
        data = p.read_bytes()
        _scan(data, f"{name}/{rel}", hits)
        info = tarfile.TarInfo(f"harness/{name}/{rel}"); info.size = len(data); info.mode = 0o644
        tar.addfile(info, io.BytesIO(data))
        added.append(rel)
    return added


# ----------------------------------------------------------------------------------------------- commands
def cmd_status(_a) -> None:
    info = vm_info()
    if info is None:
        print(f"VM {CONFIG['vm']}: does not exist"); return
    print(f"VM {CONFIG['vm']} ({CONFIG['machine_type']}, {CONFIG['zone']}): {info['status']}")
    if info["status"] == "RUNNING":
        print(f"  running since {info.get('lastStartTimestamp')}")
        p = ssh("systemctl list-units --type=service --state=running --no-legend 'bbjob-*' | awk '{print $1}';"
                " echo ---; free -m | awk 'NR==2{print \"mem used/total MB: \" $3 \"/\" $2}';"
                " df -h /srv | tail -1 | awk '{print \"disk: \" $3 \" used of \" $2}';"
                " cat /srv/bb/state/last_activity", check=False, timeout=180)
        print("  " + (p.stdout or "").strip().replace("\n", "\n  "))


def cmd_jobs(_a) -> None:
    for d in sorted(JOBS_DIR.glob("*/"), key=lambda p: p.stat().st_mtime)[-30:]:
        r = d / "out" / "result.json"
        res = json.loads(r.read_text()) if r.exists() else {}
        spec = json.loads((d / "job.json").read_text()) if (d / "job.json").exists() else {}
        print(f"{d.name:48s} rc={res.get('rc', '?'):>3} {res.get('total_s', '?'):>5}s "
              f"peak={res.get('mem_peak_mb', '?')}MB  {spec.get('label', '')}")


def admit_and_start(job_id: str, base_key: str, mem_gb: float, max_minutes: int, qa: bool = False) -> bool:
    """Start the job's systemd unit if fewer than max_parallel jobs run; False = queue (try again)."""
    n = int(CONFIG.get("max_parallel", 2))
    j = f"/srv/bb/jobs/{job_id}"
    script = (
        "set -e; exec 8>/srv/bb/state/admit.lock; flock 8; "
        "running=$(systemctl list-units --type=service --state=running --no-legend 'bbjob-*' | wc -l); "
        f"if [ $running -ge {n} ]; then echo QUEUED; exit 0; fi; "
        f"install -d -o bbjob -g bbjob {j}; "
        f"tar -xzf /srv/bb/cache/base-{base_key}.tgz -C {j}; "
        f"tar -xzf /srv/bb/inbox/{job_id}.tgz -C {j}; rm -f /srv/bb/inbox/{job_id}.tgz; "
        + (f"install -d -m 700 {j}/secrets; tar -xzf /srv/bb/inbox/{job_id}.qa.tgz -C {j}/secrets; "
           f"rm -f /srv/bb/inbox/{job_id}.qa.tgz; chmod 600 {j}/secrets/*; " if qa else "") +
        f"if [ -d {j}/overlay ]; then cp -a {j}/overlay/. {j}/code/; rm -rf {j}/overlay; fi; "
        f"if [ -s {j}/deleted.txt ]; then (cd {j}/code && xargs -d '\\n' rm -f -- < {j}/deleted.txt); fi; "
        f"chown -R bbjob:bbjob {j}; date -u +%FT%TZ > /srv/bb/state/last_activity; "
        f"systemd-run --unit=bbjob-{job_id} --uid=bbjob --gid=bbjob --collect "
        f"-p MemoryMax={int(mem_gb * 1024)}M -p RuntimeMaxSec={max_minutes * 60} "
        # Sandbox: the job sees only its OWN folder under /srv/bb/jobs, a private /tmp (browser profiles),
        # an empty home, and a read-only system; it can gain no privileges.
        f"-p PrivateTmp=yes -p ProtectHome=tmpfs -p ProtectSystem=strict -p NoNewPrivileges=yes "
        f"-p InaccessiblePaths=/srv/bb/inbox -p InaccessiblePaths=/srv/bb/cache "
        f"-p TemporaryFileSystem=/srv/bb/jobs -p BindPaths={j} "
        f"-p ReadWritePaths={j} -p ReadWritePaths=/srv/bb/ports -p ReadWritePaths=/srv/bb/state "
        f"/srv/bb/bin/run_job.sh {j} >/dev/null 2>&1; echo STARTED"
    )
    out = ssh(f"sudo bash -c {shlex.quote(script)}", timeout=600).stdout
    return "STARTED" in out


def cmd_submit(a) -> None:
    wt = Path(a.worktree).resolve()
    if not (wt / ".git").exists():
        sys.exit(f"{wt} is not a git worktree")
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    label = re.sub(r"[^a-z0-9-]+", "-", (a.label or "job").lower())[:24].strip("-") or "job"
    job_id = f"{stamp}-{label}-{secrets.token_hex(2)}"
    local = JOBS_DIR / job_id
    local.mkdir(parents=True)

    hits: list[str] = []
    head = _git(wt, "rev-parse", "HEAD").strip()
    branch = _git(wt, "rev-parse", "--abbrev-ref", "HEAD").strip()
    base_key = f"{head}{'-all' if a.include_all else ''}"
    base_bytes, base_skipped = build_base(wt, head, a.include_all, hits)
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        overlay = add_overlay(wt, tar, a.include_all, hits) if a.tree == "worktree" else \
            {"overlay_files": [], "deleted": [], "skipped_secret_names": []}
        manifest = {"head": head, "branch": branch, "mode": a.tree, "base_key": base_key,
                    "skipped_secret_names": base_skipped + overlay["skipped_secret_names"],
                    "overlay_files": overlay["overlay_files"], "deleted": overlay["deleted"],
                    "excluded_globs": [] if a.include_all else list(CODE_EXCLUDE)}
        harness_files = {}
        for h in a.harness or []:
            hp = Path(h).resolve()
            harness_files[hp.name] = len(add_harness(hp, tar, hits, a.seed))
        spec = {
            "id": job_id, "label": a.label or "", "agent": os.environ.get("BB_AGENT", ""),
            "kind": "command" if a.command else "probe",
            "probe": f"harness/{a.probe}" if a.probe else "", "command": a.command or "",
            "seed": f"harness/{a.seed}" if a.seed else "", "width": a.width, "args": a.arg or [],
            "app": a.app, "server": not a.no_server, "servers": a.servers, "worktree": str(wt), "code": manifest,
            "qa_secrets": bool(a.qa_secrets),
            "harness": harness_files, "max_minutes": a.max_minutes, "mem_gb": a.mem_gb,
        }
        data = json.dumps(spec, indent=1).encode()
        info = tarfile.TarInfo("job.json"); info.size = len(data); tar.addfile(info, io.BytesIO(data))
    if hits and not a.allow_secret_scan_hits:
        sys.exit("REFUSED: content that looks like a credential in:\n  " + "\n  ".join(hits[:20]) +
                 "\nRemove it from the upload (or, if it is a known test fixture, re-run with "
                 "--allow-secret-scan-hits after checking each file).")
    (local / "job.json").write_text(json.dumps(spec, indent=1), encoding="utf-8")
    pkg = local / f"{job_id}.tgz"
    pkg.write_bytes(buf.getvalue())
    print(f"job {job_id}: base {head[:8]} ({len(base_bytes) / 1e6:.1f} MB, uploaded once per commit), "
          f"job package {pkg.stat().st_size / 1e6:.2f} MB, {len(manifest['overlay_files'])} uncommitted files",
          flush=True)

    qa_files = qa_secret_files(Path(a.qa_secrets)) if a.qa_secrets else {}
    (local / "secret_values.json").unlink(missing_ok=True)
    ensure_running()
    t0 = time.time()
    cached = ssh(f"test -f /srv/bb/cache/base-{base_key}.tgz && echo HAVE || echo NEED", timeout=180).stdout
    if "HAVE" not in cached:
        base_file = local / f"base-{base_key}.tgz"
        base_file.write_bytes(base_bytes)
        # Race-safe (Catalog Claude's report, 12-07): two submits from the same commit used to share one
        # inbox path, and the second one's mv failed. Each upload now has its own name, and the move into the
        # cache happens under a lock only if the cache does not have that base yet; otherwise it is dropped.
        inbox_name = f"/srv/bb/inbox/base-{base_key}.{job_id}.tgz"
        scp_up(base_file, inbox_name)
        move = (f"install -d -m 0755 /srv/bb/cache; exec 7>/srv/bb/state/cache.lock; flock 7; "
                f"if [ -f /srv/bb/cache/base-{base_key}.tgz ]; then rm -f {inbox_name}; "
                f"else mv {inbox_name} /srv/bb/cache/base-{base_key}.tgz.part && "
                f"mv /srv/bb/cache/base-{base_key}.tgz.part /srv/bb/cache/base-{base_key}.tgz; fi")
        ssh(f"sudo bash -c {shlex.quote(move)}", timeout=180)
        base_file.unlink(missing_ok=True)
        print(f"  base for {head[:8]} uploaded ({time.time() - t0:.0f} s)", flush=True)
    else:
        print(f"  base for {head[:8]} already on the VM", flush=True)
    scp_up(pkg, f"/srv/bb/inbox/{job_id}.tgz")
    if qa_files:
        qbuf = io.BytesIO()
        with tarfile.open(fileobj=qbuf, mode="w:gz") as qt:
            for name, data in qa_files.items():
                info = tarfile.TarInfo(name); info.size = len(data); info.mode = 0o600
                qt.addfile(info, io.BytesIO(data))
        qpath = local / f"{job_id}.qa.tgz"
        try:
            qpath.write_bytes(qbuf.getvalue())
            scp_up(qpath, f"/srv/bb/inbox/{job_id}.qa.tgz")
        finally:
            qpath.unlink(missing_ok=True)
        print("  QA-only secrets uploaded for this job (shredded on the VM when it ends)", flush=True)
    ledger("job_submit", job=job_id, agent=spec["agent"], label=spec["label"])
    while not admit_and_start(job_id, base_key, a.mem_gb, a.max_minutes, qa=bool(qa_files)):
        print("  VM busy (max parallel jobs running) - queued, retrying in 60 s", flush=True)
        time.sleep(60)
    print(f"  started on the VM after {time.time() - t0:.0f} s", flush=True)
    pkg.unlink(missing_ok=True)
    if a.no_wait:
        print(f"  not waiting - later: python bb_cloud.py fetch {job_id}"); return
    sys.exit(exit_code(wait_and_fetch(job_id, a.max_minutes, a.qa_secrets)))


def exit_code(rc) -> int:
    """The job's own rc as this command's exit code: 0 only for a job that ran and passed."""
    return rc if isinstance(rc, int) and 0 <= rc <= 255 else 1


def wait_and_fetch(job_id: str, max_minutes: int, qa_dir: str | None = None):
    deadline = time.time() + max_minutes * 60 + 600
    while time.time() < deadline:
        p = ssh(f"cat /srv/bb/jobs/{job_id}/status 2>/dev/null; "
                f"systemctl is-active bbjob-{job_id} 2>/dev/null || true", check=False, timeout=180)
        st = (p.stdout or "").split()
        if st and st[0] in ("done", "failed") or (st and "active" not in st[1:] and "activating" not in st[1:]):
            break
        time.sleep(30)
    return fetch(job_id, qa_dir)


def fetch(job_id: str, qa_dir: str | None = None):
    local = JOBS_DIR / job_id
    local.mkdir(parents=True, exist_ok=True)
    # A finished job has result.tgz (written by the job itself). A running or time-limited job doesn't: pack what it
    # has into partial.tgz instead, never result.tgz — a root-owned result.tgz made mid-run stopped the job writing
    # its own final archive (2026-12-07, ami-conv-4).
    p = ssh(f"if [ -f /srv/bb/jobs/{job_id}/result.tgz ]; then echo FINAL; else sudo tar -C /srv/bb/jobs/{job_id} "
            f"-czf /srv/bb/jobs/{job_id}/partial.tgz out; echo PARTIAL; fi", check=False, timeout=300)
    name = "result.tgz" if "FINAL" in (p.stdout or "") else "partial.tgz"
    if name == "partial.tgz":
        print("  (job not finished: downloading its results so far)")
    tgz = local / "result.tgz"
    scp_down(f"/srv/bb/jobs/{job_id}/{name}", tgz)
    with tarfile.open(tgz) as t:
        t.extractall(local, filter="data")
    tgz.unlink(missing_ok=True)
    qa_dir = qa_dir or (str(DEFAULT_QA_SECRETS) if DEFAULT_QA_SECRETS.exists() else None)
    if qa_dir:
        leaked = scrub_evidence(local / "out", secret_values(qa_secret_files(Path(qa_dir))))
        if leaked:
            print("  WARNING: a QA secret value appeared in, and was redacted from: " + ", ".join(leaked))
            ledger("secret_redacted", job=job_id, files=leaked)
    res_p = local / "out" / "result.json"
    res = json.loads(res_p.read_text()) if res_p.exists() else {"rc": "no result (time limit?)"}
    ledger("job_done", job=job_id, **{k: res.get(k) for k in ("rc", "total_s", "mem_peak_mb", "cpu_seconds")})
    print(f"job {job_id} finished: {json.dumps(res)}")
    print(f"  results: {local / 'out'}")
    tail = local / "out" / "probe.log"
    if tail.exists():
        lines = tail.read_text(encoding="utf-8", errors="replace").splitlines()
        print("  " + "\n  ".join([ln for ln in lines if ln.startswith(("PASS", "FAIL"))][-6:] + lines[-2:]))
    return res.get("rc")


def cmd_fetch(a) -> None:
    ensure_running()
    sys.exit(exit_code(fetch(a.job)))


def cmd_cancel(a) -> None:
    ssh(f"sudo systemctl stop bbjob-{a.job} || true", check=False)
    print(f"cancelled {a.job} (fetch its partial output with: python bb_cloud.py fetch {a.job})")


def cmd_stop(_a) -> None:
    p = ssh("systemctl list-units --type=service --state=running --no-legend 'bbjob-*' | wc -l", check=False)
    if (p.stdout or "0").strip() not in ("0", "") and not _a.force:
        sys.exit("jobs are still running on the VM - wait, or use --force")
    gc("compute", "instances", "stop", CONFIG["vm"], *zone_args(), timeout=600)
    ledger("vm_stop", by=os.environ.get("BB_AGENT", "unknown"))
    print("stopped")


def cmd_cost(_a) -> None:
    """Estimate from Compute Engine's own start/stop audit (last 30 days) at the list rates in config.json."""
    rate = CONFIG["rate_vm_per_hour"] + CONFIG["rate_ip_per_hour"]
    p = gc("logging", "read", 'resource.type="gce_instance" AND protoPayload.methodName:"compute.instances"',
           "--freshness=30d", "--format=json", "--limit=1000", check=False, timeout=300)
    info = vm_info() or {}
    hours = None
    try:
        events = sorted(json.loads(p.stdout or "[]"), key=lambda e: e.get("timestamp", ""))
        on, total = None, 0.0
        for e in events:
            method = ((e.get("protoPayload") or {}).get("methodName") or "")
            ts = dt.datetime.fromisoformat(e["timestamp"].replace("Z", "+00:00"))
            if method.endswith((".insert", ".start", ".resume")):
                on = on or ts
            elif on and method.endswith((".stop", ".guestTerminate", ".suspend", ".delete")):
                total += (ts - on).total_seconds(); on = None
        if on and info.get("status") == "RUNNING":
            total += (dt.datetime.now(dt.timezone.utc) - on).total_seconds()
        hours = total / 3600
    except Exception:
        pass
    disk = CONFIG["disk_gb"] * CONFIG["rate_disk_per_gb_month"]
    print(f"VM status now: {info.get('status', 'missing')}")
    if hours is not None:
        print(f"running time, last 30 days: {hours:.1f} h  ->  ~${hours * rate:.2f} (VM ${CONFIG['rate_vm_per_hour']}/h + IP ${CONFIG['rate_ip_per_hour']}/h)")
    print(f"disk: ~${disk:.2f}/month while the VM exists (also when stopped)")
    print("Exact charges and remaining free-trial credit: Cloud Console > Billing (budget alerts are e-mailed).")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status").set_defaults(fn=cmd_status)
    sub.add_parser("jobs").set_defaults(fn=cmd_jobs)
    sub.add_parser("cost").set_defaults(fn=cmd_cost)
    s = sub.add_parser("stop"); s.add_argument("--force", action="store_true"); s.set_defaults(fn=cmd_stop)
    s = sub.add_parser("fetch"); s.add_argument("job"); s.set_defaults(fn=cmd_fetch)
    s = sub.add_parser("cancel"); s.add_argument("job"); s.set_defaults(fn=cmd_cancel)
    s = sub.add_parser("submit")
    s.add_argument("--worktree", required=True, help="git worktree to test")
    s.add_argument("--tree", choices=["worktree", "head"], default="worktree",
                   help="worktree = files on disk incl. uncommitted changes (default); head = committed tree only")
    s.add_argument("--harness", action="append", help="probe/harness folder to upload (repeatable)")
    s.add_argument("--probe", help="<harness folder name>/<probe>.py")
    s.add_argument("--seed", help="(unused for Baseball; kept for parity)")
    s.add_argument("--command", help="instead of a probe: a shell command run in the code folder ($APP_URL set)")
    s.add_argument("--width", type=int, default=1280)
    s.add_argument("--arg", action="append", help="extra probe argument (repeatable)")
    s.add_argument("--app", default="streamlit_app.py")
    s.add_argument("--no-server", action="store_true")
    s.add_argument("--servers", type=int, default=1, help="number of app servers (multi-account tests)")
    s.add_argument("--qa-secrets", nargs="?", const=str(DEFAULT_QA_SECRETS), default=None,
                   help="send the QA-only Supabase secrets + QA accounts for this job (default folder: %(const)s)")
    s.add_argument("--label", default="")
    s.add_argument("--max-minutes", type=int, default=int(CONFIG.get("default_max_minutes", 60)))
    s.add_argument("--mem-gb", type=float, default=float(CONFIG.get("default_mem_gb", 5)))
    s.add_argument("--no-wait", action="store_true")
    s.add_argument("--allow-secret-scan-hits", action="store_true")
    s.add_argument("--include-all", action="store_true",
                   help="also upload evidence/docs folders and audio/video files (excluded by default)")
    s.set_defaults(fn=cmd_submit)
    a = ap.parse_args()
    try:
        a.fn(a)
    except (RuntimeError, subprocess.TimeoutExpired, OSError) as exc:
        # Before or while starting a job: never report success. Exit 2 = infrastructure / submit error
        # (no result exists); a job that ran exits with its own rc.
        print(f"BB_CLOUD ERROR (exit 2): {exc}", file=sys.stderr, flush=True)
        sys.exit(2)


if __name__ == "__main__":
    main()
