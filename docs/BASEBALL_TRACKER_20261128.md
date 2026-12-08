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

## 2026-11-29 evening — Live Draft stabilization merged to Dev `49539eb` (owner-approved)

Owner's hosted test of Dev `6db0d2f` failed (layout switching mid-draft, refresh → setup, Draft Room Simulator
navigation). With the QA Supabase project restored, signed-in browser QA reproduced every symptom and traced the
causes (diagnostic hook outside the app code + temporary in-code logging in a never-committed copy).

| Root cause | Fix (branch `fix/live-draft-stale-shared-code`) |
|---|---|
| An ended Shared room's code stayed saved and was restored next to a Solo draft: tombstone checks, the sidebar return card and the stale-membership repair removed the Solo room; the page used the Shared layout; Solo saves dropped the pool. Popped keys survived the cloud merge. | `68b01b8` `95ba20c` `1240b5c` `c590562` |
| The player pool was saved three times (~10.6 MB per save): Supabase ReadTimeout / statement timeout, 0 of 9 cloud saves in one session | `815ef0a` (pool once, ~0.8 MB) |
| First page after a refresh/restore painted cards in the narrow board column | `b42fb96` |
| A rerun stopping a save after its write landed left the seen revision behind → every later save refused as "stale" | `abd5cfe` |
| Fast market pool (FantasyPros spellings, synthetic IDs) → projection pool swap made drafted players available again (Bobby Witt / Bobby Witt Jr.); exact-name fallback hid the second Max Muncy | `9bb53a8` |
| A stale read + rebase merge wrote an older snapshot (15 picks over 16) and pinned later saves to it | `8e68edb` |
| Completion save marked done even when it failed; page stayed on "Pick N of N" when the final pick landed in the clock fragment / late in a run | `8be6cc7` `0b15aef` `8838a2b` |
| No visibility of failed cloud saves | `8be6cc7` (Saved / Saving / Not saved + Retry) |

Stale-write rule scope: only `live_draft_state` of the same draft, only when one non-empty pick list is an exact prefix
of the other. Live Draft has no undo; Simulator undo / pick corrections act on the Simulator board (and fork a
live-derived board into a mock); resets empty the board and are never treated as older.

**Signed-in browser verification (QA project, final commit `8838a2b`)** — 🔬

| Step | Desktop | Phone |
|---|---|---|
| Start, every pick saved (Supabase ≤ 1 pick behind) | ✅ | ✅ |
| Full-width cards at every pick incl. after reloads | ✅ | ✅ |
| Draft Assistant / Draft Room Simulator mid-draft and back | ✅ | ✅ |
| Refresh + sign-in mid-draft and near the end: all picks kept | ✅ | ✅ |
| Restart with local disk wiped (Supabase only): all picks kept | ✅ | ✅ |
| Final pick: completed draft in Supabase within 0.3 s, Draft Complete shown | ✅ | ✅ |
| Refresh / restart after completion restore Draft Complete | ✅ | ✅ |
| Simulator and Saved Draft Library after completion | ✅ | ✅ |

Shared (host qa_danny desktop + guest qa_other phone): join by room code ✅, both screens in sync for 28 picks ✅,
guest and host refresh + sign-in back at the same pick ✅, both see Draft Complete and Supabase holds the completed
room ✅, host's next Solo draft is Solo with no stored Shared code and the guest's record is untouched ✅.

Tests: 210 related files — no new failures vs Dev (fix 2155 passed / 109 failed vs Dev 2097 / 112; 3
`test_workflow_persist_guard` tests now pass). Merge checks on `49539eb`: 83 stabilization tests pass; account /
workspace / anonymous / cross-user / fantasy-context isolation suites pass; 2 failures in
`test_baseball_auth_workspace_regression.py` are pre-existing on Dev `6db0d2f` (billing widget / account controls).

**Still to do / known minor issues**
- 🚧 Natural timer-expiration test on the final version: the final runs used Auto Pick Now for computer teams; 60 s
  clock expiry passed only on earlier commits of the branch. Run one full natural-clock draft on Dev `49539eb`.
- Minor: AMI context TypeError logged on Draft Assistant (`your_next_pick` None; caught, page works).
- Minor: the large clock banner can lag one pick behind the header right after a computer pick.
- Minor: `draft_pick_deferred:*` saves are not covered by the post-restore cooldown bypass (the next pick save
  carries the pick).
- Minor: other Shared clean-ups still pop shared-code keys; the save now writes empty values, which covers the stored
  record.
- Owner: recovery of the 2026-11-29 hosted draft (read-only production query
  `C:\tmp\bb-qa-evidence\baseball-20261129\owner_draft_recovery_check_READONLY.sql`).

Kept separate (not on Dev): AMI A3–A5, Waiver Wire planned moves, fantasy context / Draft Assistant slots, research
filter, Simulated Next Pick (`qa/integration-20261128`), ML fix + E4 (`resume/ml-e4-on-secure-dev`), monetization.

Evidence: `C:\tmp\bb-qa-evidence\baseball-20261129\` — signed-in-*, start-trace-*, code-trace-*, completion-diag-1,
final-desktop-3, final-phone-2, shared-final (JSON results, screenshots, server logs); test scripts in `qa-scripts/`,
diagnostic hook in `diag-hook/`.

## 2026-12-01 — AMI merged to Dev `b6c47ed` (owner-approved, AMI-only); multiplayer held

**Dev: `49539eb` → `b6c47ed`** (merge of `qa/ami-only-20261201` @ `7d00293`). Main is unchanged at `147ed95`.

Scope: the owner approved `qa/ami-20261130` @ `444dfeb` "AMI only". The pre-merge check found that this candidate also
carried four non-AMI fixes inherited from the integration baseline `f62e5fc`. On the owner's choice, an AMI-only build
was made on Dev instead:
- AMI A3–A5 (merge of `0fa3cae`);
- A6, cherry-picked: `f9562a6`, `7887ba4`, `485f98b`, `1aae983`.

Its tree is byte-identical to the tested probe. Non-AMI changes on Dev:
- 2 lines in `streamlit_app.py`: the Draft Assistant `int(None)` snapshot crash, i.e. the "AMI context TypeError"
  listed above, now fixed;
- the Notes & research tab in `draft_strategy_pro_ui.py`.

No Live Draft, auth, account-isolation, security or billing files are touched. `URL_AUTH_RESTORE_ENABLED = False`.

Checks before the merge:

| Check | AMI-only | Dev `49539eb` |
|---|---|---|
| AMI tests (`tests/test_ami*.py`) | 377 passed / 13 failed | 303 / 13 (same 13) |
| 91 Draft Strategy, Live Draft stabilization/timer/setup, auth, isolation, security, billing, entitlement and account test files | 873 / 18 | 873 / 18 (same 18) |

What this commit includes was browser-verified on `444dfeb`: 21/21 signed-in checks on 2026-12-01. The AMI code is the
same; `b6c47ed` itself still needs the owner's hosted check.

**Not on Dev**
- The four non-AMI fixes (Research filter, Draft Assistant league slots, Simulated Next Pick, Waiver planned moves) on
  `qa/integration-20261130` @ `f62e5fc`. They need their own decision.
- Multiplayer `qa/multiplayer-only-20261130` @ `d3afe2b` (pushed): Discussion Room 18/21 browser-verified.

**Next-session priorities (owner, in order)**
1. Restore the active league right after refresh + sign-in (the room shows "Choose a Shared League first").
2. Complete trade acceptance and verify that both official rosters update.
3. Find why creating a 3-seat Shared Live Draft Room gives no room code.
4. Signed-in verification of Live Draft Chat, private messages, commissioner announcements and the synchronized
   countdown.
5. Private-message isolation from another authorized participant.
6. A genuine cross-league authorization test, using an account that belongs to a different league.
7. 🚧 The natural 60-second timer-expiration draft (still outstanding).
8. The original completed draft unchanged after official trades.
9. Keep the requirements on official league settings and waiver scheduling (no waiver-day setting exists; house rule
   only).

Details: `C:\tmp\bb-qa-evidence\baseball-20261130\NEXT_SESSION_PRIORITIES_20261201.md` and `CHECKPOINT_20261130.md`.

## 2026-12-07/08 — AMI conversational intelligence + Google Cloud testing (nothing merged)

Dev is still `b6c47ed`; Main is still `147ed95`. All branches are pushed and none is merged.

| Workstream | Branch | Commit | Status |
|---|---|---|---|
| AMI conversation, context, strategy awareness, panel, voice | `feature/ami-conversational-context` | `beb3c8f` | unit + cloud-browser tested (32/32 at `f40b767`); 61-question evaluation: 46 useful, 2 clarifications, 8 thin, 5 data-unavailable, 0 wrong |
| Draft-room strategy selection (Part 9) | `feature/draft-strategy-selection-simplify` | `e539a87` | unit-tested; cloud regression and browser check pending |
| Cloud testing toolkit | `infra/bb-cloud-testing` | `aa45605` | VM `bb-browser-1` live (owner-approved; QA secrets per job) |
| Multiplayer P1: leagues after reload + sign-in | room `574968e` → candidate `9b63066` | — | fixed in code; browser re-test pending |

**Verification levels**
- **Cloud browser-tested:** Scenarios A, B, D and H and part of G; mocked microphone only.
- **Not yet tested:**
  - real speech on devices;
  - Scenario E (Live Draft coaching);
  - personal verification on hosted Dev.

**Remaining:**
- AMI:
  - control contracts for the Sleepers, Draft Assistant, Lineup, Waiver and Trade pages;
  - concrete Historical Explorer and Leaderboards settings advice;
  - research focus that survives a full reload;
  - the language-model proposal awaits the owner's decision.
- Multiplayer: priorities 2–12, to run as multi-server cloud jobs.
- Integration: reconcile `qa/integration-20261130` `f62e5fc` with Dev.

Details: `C:\tmp\bb-qa-evidence\baseball-20261207\CHECKPOINT_20261207.md`.

## 2026-12-08 — AMI final acceptance (nothing merged)

**AMI** — `feature/ami-conversational-context` at `4c1eb40`
- Signed-in Live Draft browser test (Scenario E) found that AMI read the Draft Room Simulator's board in the Live
  Draft Room. This was pre-existing from A6 and is now fixed: AMI reads the live room itself.
- Combined cloud run `ef1c49d` (AMI + Part 9): **41/41**, desktop and phone, fresh draft.
- No automatic picks, proven from the stored QA draft: only the computer team picked while AMI was asked questions.
- Ranked queue and Global Queue unchanged.
- AMI suite: 497 passed; the same 13 failures as Dev.

**Part 9** — `feature/draft-strategy-selection-simplify` at `e539a87`
- Browser-verified in the Live Draft Room and the Draft Room Simulator, desktop and phone.
- 155-file regression: identical failure set to Dev.

**Cloud**
- Capacity benchmark recorded; keep 2 heavy jobs at once.
- Toolkit `f9d0760`.
- About $0.82 of credit used in total; the VM is stopped.

**Multiplayer:** unchanged; plan in `NEXT_MULTIPLAYER_SESSION_PLAN.md`.

Details: `C:\tmp\bb-qa-evidence\baseball-20261207\CHECKPOINT_20261208.md`.

## 2026-12-08 — MERGED TO DEV `1e0a064` (owner-approved): AMI + Draft Strategy selection

| Merge commit | Candidate | Commit |
|---|---|---|
| `0eb9c96` | `feature/ami-conversational-context` | `4c1eb40` |
| `1e0a064` | `feature/draft-strategy-selection-simplify` | `e539a87` |

**Before the merge**
- Dev was still `b6c47ed`, so there were no concurrent changes.
- The two candidates touch no common files.
- The merged tree is **identical to the browser-tested `qa/ami-strat-20261208` `ef1c49d`** (cloud 41/41), so no
  further browser run was needed.

**Checks**
- 91 protection files (security / auth / isolation / billing / entitlement / Live Draft): 876 passed, 18 failed.
  These are the same 18 failures Dev has; the +3 passes are Part 9's new tests.
- AMI suite: 478 passed, 13 failed, the same as Dev.
- `URL_AUTH_RESTORE_ENABLED = False`.

Main is unchanged at `147ed95`.

**Next**
- The owner's hosted phone test.
- Multiplayer stabilization on its own branch.
- Reconcile the four non-AMI fixes (`f62e5fc`) with the new Dev.
