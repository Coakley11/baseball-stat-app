# Baseball Explorer — consolidated tracker (2026-11-28)

Baseline: Dev `45d2d2d` (secured, 2026-11-23). Main `147ed95`. Nothing below is on Dev or Main: every item is on its
own branch, pushed for review, **not deployed**. "Unit-tested" ≠ "browser-verified".

Legend: ✅ done · 🧪 unit-tested only (browser QA pending) · 🔬 browser-verified · ⏳ in progress · ❓ owner decision · 🚧 open

## P1 — Live Draft Room: Start Draft returned to setup

| | |
|---|---|
| Branch | `fix/live-draft-start` |
| Root cause | Solo **Start Draft** changed only the in-session room. The canonical live draft stayed `not_started`, and the durable save it scheduled (`_solo_start_persist_pending`) was **never performed** (nothing read the flag). Any lost session (reload, websocket reconnect, a restart of the memory-limited hosted app) or a workspace/cloud sync brought back the pre-Start copy, or — since URL sign-in restore was disabled on 2026-11-23 — a signed-out session with nothing restored → **Setup**. Separately, a failed Start silently re-ran the setup page's create handler. |
| Fix | Start writes the started room as the canonical live draft (local edit, so syncs can't swap the old copy back); the next run performs the durable save through `commit_live_draft_room` (same as Shared Start), retries up to 3 times and **tells the user** if it can't save; a failed Start keeps the Ready room and shows why (no fallback to setup). |
| Status | 🧪 committed `45ffc8e`. 7 new tests (fail on Dev, pass with fix). Regression: 66 Live Draft test files run per file on fix vs Dev — no new failures (one timing-only test, `test_four_expires_never_stuck_at_zero`, fails on both under load) |
| Still to verify | Browser lifecycle desktop + phone: create → configure → Start → picks → navigate away/back → refresh/resume (sign in again after reload — expected since 2026-11-23) → invite + shared sync → complete + save |
| Related, not changed | `account_session_boundary` clears account-scoped state (incl. the live room) when a session holds the sign-in flag without complete tokens; I found no path that drops tokens in a stable session, so left untouched (security file). Reload now requires sign-in (URL restore disabled for security). |

## P2 — QA corrections

| Item | Status | Branch | Notes |
|---|---|---|---|
| **A. Available Players Only scope** | 🧪 | `fix/research-availability-scope` | Compare Players was filtered (couldn't pick a rostered Matt Olson). Now never filtered; Trends, Valuation, Sleepers still filtered; Draft Assistant always hides drafted; Historical Explorer / Career Totals never. Help text fixed. |
| **B. Authoritative fantasy context** | 🧪 partial | `fix/draft-assistant-league-slots` | Resolver precedence was already correct on Dev. Fixed: Draft Assistant slots came from leftover Live/Simulator setups (C/1B league inherited SS/OF) → now from the active league / live room / none for Simulator; overrides reset when the context (source + league + team) changes. 🚧 Simulator override gives research pages no roster/needs (`exclusions_only=True`). |
| **C. Draft Assistant priorities** | 🧪 | `fix/draft-assistant-league-slots` | Auto positions from the active league's roster requirements; all supported positions selectable; one **Restore automatic priorities** for positions + categories. Rate categories now weighted by PA/AB and IP (`04025d7`); a caption says when roster data is too thin (`b53b880`). The standalone Draft Room Simulator page has no recommender of its own: its picks come from Draft Assistant with the Simulator override (no mandatory slots, manual positions, automatic categories when there is data); 🚧 E4 (on `resume/ml-e4-on-secure-dev`) gates category overrides to Pro when enforced. |
| **D. Simulated Next Pick** | 🧪 | `fix/simulated-next-pick` | Roster from the authoritative context (not the stale board); current roster + positions, current / player / resulting team, change per category; league categories; AB/PA/IP-weighted rates; unmatched players and missing stats reported (never 0); projection source/horizon labelled. 26 tests. ❓ with no live draft, no override and no active league it now says "start or load a draft" instead of using the board. ❓ pitching categories show "insufficient data" (the pool is hitters only). |
| **E. Waiver Wire planned adds/drops** | 🧪 | `fix/waiver-planned-moves` `2715d09` | Lists of planned adds and drops per league + team (persisted with the workspace, wiped on account change); duplicates rejected (also across lists); individual remove; Player Actions Plan Add/Drop validates and adds before confirming, fills the Waiver Wire controls; planned players shown even when filtered out; revalidation flags stale items; Review → separate Confirm before any transaction. 22 tests; independently re-checked (3 adds + 2 drops, duplicates, removal, other league isolated, JSON round-trip). |

## P3 — AMI Draft Strategy Coach

| Slice | Status | Branch | Notes |
|---|---|---|---|
| A1 selected strategy context | ✅ on Dev | — | Verified by its suite (unchanged). |
| A2 research bridge | ✅ on Dev | — | Verified by its suite (unchanged). |
| **A3 confirmed saves** | 🧪 | `feature/ami-a3-confirmed-saves-v2` `586b5bd` | Notes, findings, observations, category priorities, approach, positional preferences, round targets; named or selected strategy; editable; Save/Dismiss; revision check; dirty copy never auto-saved; 20 tests. |
| **A4 confirmed ranking changes** | 🧪 | `feature/ami-a4-ranking-changes` `d88ea99` | Add/remove/move/pin/unpin, groups, top-N shortlist; before → after preview; one confirmed edit; Global Queue untouched; 14 tests. |
| **A5 strategy coach** | 🧪 | `feature/ami-a5-strategy-coach` `0fa3cae` | Objective catalogue (power, speed, balanced, young/value, scarcity, league categories), page recipes, candidates from the app's data, cross-page coaching context, create-strategy proposal; 10 tests. Design note `docs/AMI_A5_STRATEGY_COACH.md`. |
| Free vs Pro | ✅ design | (A3–A5) | One Ask AMI for all; research is Free; saving/editing strategies uses the shared Pro gate (`draft_strategy_store._require_access`). Enforcement still OFF. |

## Carried over (not started tonight)

- ML tuning fix + E4 on the secured baseline: `resume/ml-e4-on-secure-dev` `7183d6b` (untested).
- Other paused branches: Pro presentation, Pro strategy S2, monetization M1–M3, E5 plan, Stripe (billing session's scope).
- Security follow-ups: see `C:\tmp\bb-qa-evidence\security-20261123\HANDOFF_20261124.md` (local, private).
- Pre-existing test failures on Dev (not caused tonight): 13 in `tests/test_ami_player_pool.py`; 9 in fantasy-context/archive/library suites.

## Integration candidate

- **`qa/integration-20261128`** (pushed; not Dev): Dev `45d2d2d` + fix/live-draft-start + fix/research-availability-scope +
  fix/draft-assistant-league-slots + fix/simulated-next-pick + fix/waiver-planned-moves + feature/ami-a5-strategy-coach
  (contains A3 and A4). Merges were clean; security files identical to Dev (`URL_AUTH_RESTORE_ENABLED = False`).
- Focused integration run: 306 tests across 24 files incl. the security isolation suite and the core Live Draft
  start/Ready/lifecycle tests — no new failures (pre-existing Dev failures only). Full AMI set: no new failures.
- Not included: `resume/ml-e4-on-secure-dev` (ML fix + E4, awaiting approval).

## AMI user-experience walkthroughs (no browser)

Real AMI engine on the app's real historical data (1871–2025), strategies in an in-memory test store:
`C:\tmp\bb-qa-evidence\baseball-20261128\ami_walkthrough_final.md` (power / speed / balanced, refresh + sign-in,
subscription gate incl. a forged-proposal attempt) and `ami_draft_walkthrough_final.md` (AMI during a draft).
Fixes found by them are in A3–A5 (`f20b30d`, `d489307`, `0fa3cae`).

## Browser QA — not run tonight

Free RAM stayed at ~2.1–2.6 GB (rule: ≥ 3 GB sustained; plan needs ≥ 4.5 GB for one server + one browser), so no
browser run was started. Every row above is **unit-tested, not browser-verified**. The QA plan for the integration
candidate is in the report: Live Draft lifecycle (desktop + phone, signed in, QA project), Waiver Wire review/confirm,
Draft Assistant contexts, Simulated Next Pick, AMI panel (proposal boxes, coaching caption, cross-page, Free vs Pro).

## 2026-11-29 — Live Draft browser QA (owner: "still not loading")

- Hosted Dev = `68d5391` (secured baseline + two AMI-emblem commits); **the Live Draft fix was not on Dev**, so the
  owner was still running the original bug.
- Signed-in QA impossible: the QA Supabase project host no longer resolves (DNS: non-existent domain) — owner to
  restore it. Browser QA ran in local single-user mode (no sign-in, disk storage), one server + one Chromium,
  memory-gated (≥ 4.5 GB), lock held, Music paused.
- **Decisive reproduction:** Start Draft → server restarted before any pick (like a hosted restart). Dev `68d5391`
  reopens the **Ready** screen (disk had `not_started`). The first fix (45ffc8e) was **not enough**: the durable save
  ran but `force_autosave` refused it — a lingering **"post-restore cooldown"** (cleared only at the end of a full
  script run, which Live Draft reruns rarely reach) silently dropped every Live Draft save.
- **Fix:** `cab625a` — Live Draft commits (`live_draft_*`) pass that cooldown only (startup gate and "sync skipped"
  still block); `4a91606` — no false "couldn't be saved" warning without cloud storage.
- **Browser result on candidate `qa/integration-20261128` @ 1b12e47:** Start → restart → active draft reopens;
  pick → saved (disk pick_index 1) → second restart on phone → reopens active with the pick kept; full flow
  desktop + phone (setup, Ready, Start, picks, navigation, reload/resume) with no app/console/page errors.
  Dev reproduces the failure every time.
- Pre-existing (not caused): 3 `test_workflow_persist_guard` merge tests fail on clean Dev 68d5391 / 45d2d2d.
- Still unverified: signed-in + Supabase path (QA project down), Shared draft invite/sync (needs two signed-in
  accounts), completing and saving a full draft, existing saved drafts from the Saved Draft Library.
- Evidence: `C:\tmp\bb-qa-evidence\baseball-20261129\` (restart-test-5/6, local-mode-final: JSON + screenshots).
