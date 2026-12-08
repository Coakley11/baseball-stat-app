# Baseball cloud browser testing (bb-browser-1)

Browser tests and regression suites for Baseball Explorer run on a Google Cloud VM instead of the laptop,
so they don't compete with Music Practice Coach sessions for RAM. Adapted from Music QA's toolkit
(`C:\tmp\mpc-cloud-testing`, owned by the Music QA session); Baseball has its **own VM, network, firewall rule,
job user and ports**, so the two apps never share a workspace, credentials or a port.

Owner approval (2026-12-07): one e2-standard-4 VM; QA-only Supabase credentials may be sent **per job**.

## Use

```bash
cd C:/tmp/bb-cloud-testing
export BB_AGENT=<your session name>          # shows in the cost ledger
python bb_cloud.py status                    # VM state, running jobs, memory
python bb_cloud.py submit --worktree C:/tmp/<worktree> --tree head \
    --harness C:/path/to/<probe-folder> \
    --command 'python -X utf8 ../harness/<probe-folder>/<probe>.py "$APP_URL" .' \
    --label my-check [--servers 3] [--qa-secrets] [--max-minutes 60]
python bb_cloud.py jobs | fetch <id> | cancel <id> | stop | cost
```

* `--tree head` tests the committed tree (recommended: the report's SHA is then exact); `--tree worktree` also
  uploads uncommitted changes (listed in `job.json`).
* Every job writes `out/commit.txt` (`commit under test: <sha> (<branch>)`) and `result.json`
  (`host: bb-browser-1`, Linux kernel, peak MB, CPU seconds) — proof of what ran and where.
* `$APP_URL` = the app server; `$APP_URLS` = all servers with `--servers N` (multi-account tests);
  `$BB_OUT` = evidence folder (downloaded to `jobs/<id>/out/probe/`); `$BB_COMMIT` = the SHA.
* Unit suites: `--command "python -m pytest -q tests/test_x.py" --no-server`.

## QA secrets (signed-in tests only)

`--qa-secrets` (default folder `C:\tmp\bb-sec-authz\.streamlit`) sends `secrets.toml` + `qa_accounts.toml`
in a separate upload. Refused unless `secrets.toml` names the QA project `przcoiazzgsadiyrgrou`, and refused if
anything mentions the production project. On the VM: chmod 600, visible only to that job (the inbox and cache are
`InaccessiblePaths` for jobs), installed as `code/.streamlit/secrets.toml` + `$BB_QA_ACCOUNTS`, **shredded when the
job ends** (trap + hourly sweep). Downloaded evidence is scanned for the key/password values and redacted, with a
warning. Never commit or print them.

## Safety and cost

* VM: e2-standard-4, 30 GB pd-balanced, us-east1-b, Ubuntu 24.04, Python 3.12 (as Streamlit Cloud),
  Streamlit 1.59.1, Playwright 1.60.0 Chromium. No service account, no API scopes, Shielded VM.
* Network `bb-net`: only SSH from Google's IAP range (rule `bb-allow-iap-ssh`, tag `bb-browser`); no public
  ports; app servers listen on 127.0.0.1.
* Each job: own folder, own port(s) 8800-8899, own systemd unit `bbjob-<id>` as user `bbjob`, MemoryMax,
  RuntimeMaxSec, private /tmp, read-only system, sees only its own folder. Max 2 jobs at once (queues more).
* **Idle shutdown** after 20 min with no job/SSH; hard stop after 10 h uptime. ~$0.14/h while running;
  disk ~$3/month even when stopped. Free-trial credit ($300, shared with Music, expires 2027-03-08); the
  project-wide $50/month budget alert (Music QA's) covers this VM too. `python bb_cloud.py cost` estimates.
* Remove everything: `python bb_admin.py delete-vm` (VM + disk). The network/firewall cost nothing.

## Linux vs Windows

* Scripts in `remote/` are uploaded with LF line endings whatever the local copy has (a CRLF `run_job.sh`
  failed with `bash\r: No such file` on 2026-12-07).
* Windows paths in probes (`C:/tmp/...`) don't exist on the VM: use `$BB_OUT`, `$BB_CODE`, `$BB_QA_ACCOUNTS`,
  and paths relative to the code folder (`../harness/<folder>/`).
* The app can't read git inside the uploaded snapshot (build stamp shows the deploy pin); use `$BB_COMMIT`.

## Setup (done once, 2026-12-07)

`python bb_admin.py network && python bb_admin.py create && python bb_admin.py provision`
(provision is idempotent; re-run after changing `remote/`). Never run a second budget: one exists.

## Measured capacity (2026-12-08, `bench_capacity.py`)

The same signed-out browser workload: 6 pages and 6 AMI questions.

| Copies at once | Time per job | CPU per job | Peak memory per job |
|---|---|---|---|
| 1 | 85 s | 103 CPU-s | 2.1 GB |
| 2 | 82–83 s | ~105 CPU-s | 1.6 GB |
| 3 | 90–95 s (+8–12%) | ~116 CPU-s | 1.5 GB |

Uploads stagger job starts by about 40 s, so the 3× round overlapped only partly.

A heavy signed-in AMI job running next to the 155-file regression took 14 minutes instead of 10 (+40%). Music QA's
measurement on the same machine type: 3 heavy jobs saturate the CPU.

**Keep `max_parallel = 2`** for heavy jobs: signed-in multi-step, multi-account or long regressions.
