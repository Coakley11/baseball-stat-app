# AMI A3: confirmed saves to a Draft Strategy — implementation plan

**Status (2026-11-28):** implemented on `feature/ami-a3-confirmed-saves-v2` (from Dev 45d2d2d); unit-tested, NOT yet browser-verified. Originally: plan only, for owner review. Branch `feature/ami-a3-confirmed-saves`, based on the A2
release candidate `release/ami-a2` (`dbae5e7`). Separate from the A2 release; nothing is built or
deployed. Builds on `docs/AMI_STRATEGY_COACH_PLAN.md` (A3 section) and keeps all five of its rules.

## Goal

After a research answer, AMI can **propose** saving one of three things to the user's selected
Draft Strategy:

1. a **player note** ("Aaron Judge: elite power, 57 HR projected"),
2. a **research finding** in the strategy's research log, or
3. a **preference**: ranking approach, category priorities or the ranking note.

Nothing is written until the user presses **Save to <strategy>**. **Dismiss** writes nothing.

## What already exists and is reused (no new storage)

| Need | Existing function | Notes |
|---|---|---|
| Player note | `draft_strategy_v2.set_note(strategy, name, text, source="ami_confirmed", actor="ami_confirmed")` | `NOTE_SOURCES = ("user", "ami_confirmed")` already allows it; empty text removes a note, which A3 never proposes |
| Research finding | `draft_strategy_v2.append_research(session, sid, text, kind="finding", player=…, source="ami_confirmed")` | Separate item type; checks access (`store._require_access`), size and source |
| Preferences | `draft_strategy_v2.set_approach` + `set_preferences(…, {"category_priorities", "ranking_note"})` | Exactly the three fields of the editor's Preferences tab (`draft_strategy_pro_ui.py:274`) |
| Working copy + save | `draft_strategy_work.edit(…)` then `draft_strategy_work.save(…)` → `save_strategy_v2(…, base_revision)` | Revision check: a strategy changed elsewhere is refused, nothing overwritten |
| Audit trail | `edits[].actor = "ami_confirmed"` | Shown in the strategy's history |
| Access and isolation | `store._require_access` (signed in, Pro capability `draft_strategy_library`) | Same gate as the page; guests get "Sign in…" |

AMI's tool registry stays read-only: `ToolSpec(mutates=True)` still cannot be registered. Proposals
are plain data produced by read-only code. The **write happens in the panel's button handler**, which
calls the functions above, exactly like the editor's own buttons.

## Design

### 1. Proposal (read-only)

`ami_assistant/strategy_proposals.py` (new) builds at most one proposal per answer:

```
Proposal(kind="note" | "finding" | "preference",
         strategy_id, strategy_name, revision,          # the selected strategy at proposal time
         player_name, player_key,                        # note / finding
         text,                                           # exact text that would be saved
         replaces,                                       # the existing note it would overwrite, if any
         preference_changes)                             # {"approach": (old, new), ...}
```

- **Only grounded text.** A finding or note is composed from the numbers already in the answer the
  user just read (the same tool results), never new claims. Template, deterministic, ≤ 280 characters.
- **When it appears:** after a research answer about players in the selected strategy (A2's
  membership line), or when the user asks: "save that to my strategy", "note that Judge…", "make my
  strategy prioritise HR and SB".
- **Never:** for signed-out visitors, non-entitled users (when enforced), with no selected strategy,
  or for a player not in the strategy (notes only; a finding may name any player).
- **Stored in session** under one key (`_ami_strategy_proposal`) with the strategy id and the
  revision it was built from; replaced by the next answer, cleared by Dismiss, Save, sign-out, or a
  change of selected strategy.

### 2. Confirmation UI (in the single Ask AMI panel)

Below the answer, a bordered box:

> **Save to "Power"?** · Note for **Aaron Judge**
> *"Elite power: 57 HR projected, #1 in this strategy."*
> Replaces your current note: *"check health"*   ← only when one exists
> [Save to Power] [Dismiss]

- Preferences show each change as before → after.
- One proposal at a time; buttons keyed by proposal id so a stale click does nothing.

### 3. Saving (the only write)

On **Save**:

1. Re-check access (`store._require_access`) and that the selected strategy is still the proposal's
   strategy. Otherwise: "Your selected strategy changed; nothing was saved."
2. **Note / preference:**
   - If the working copy has **no unsaved edits**: `work.edit(…)` with the v2 function and
     `actor="ami_confirmed"`, then `work.save(…)`. `save_strategy_v2` checks `base_revision`;
     if the strategy changed in another tab or device it refuses, and AMI says so — nothing is
     overwritten.
   - If the working copy **has unsaved edits**: AMI must not save the user's other edits on their
     behalf. The change is applied to the working copy only and AMI says: "Added to your unsaved
     changes in Power. Press **Save strategy** to keep them." (Alternative for review: refuse until
     the user saves or discards — simpler, stricter.)
3. **Finding:** `append_research(…, source="ami_confirmed")` (its own row; does not touch the working copy).
4. Confirmation line: "Saved to Power: note for Aaron Judge." Clear the proposal.

On **Dismiss**: clear the proposal; no storage call.

### 4. What A3 never does

- Touch the Global Queue, another strategy, the trash, or a live draft's copy of a strategy.
- Change the queue order, add or remove players (that is A4).
- Save without a click, or save more than the one shown change.
- Write anything for a guest or another account.

## Tests

- **Unit (proposal builder):** grounded text only; length cap; no proposal for guest / not entitled
  (enforced gate patched) / no selected strategy / player not in strategy; `replaces` shows the
  existing note.
- **Write spy:** building and showing a proposal makes **zero** store calls; Dismiss makes zero;
  Save makes exactly the expected call(s) with `source/actor = "ami_confirmed"`.
- **Revision conflict:** strategy saved elsewhere between proposal and Save → refused, stored row
  unchanged, plain message.
- **Unsaved edits:** a dirty working copy is not saved by AMI; the change lands in the working copy
  only (or is refused, per the review decision).
- **Isolation:** two accounts; A's proposal and Save never read or write B's strategies; B never
  sees A's proposal (session-scoped).
- **Registry:** still no `mutates=True` tool; the write path is only in the panel handler.
- **Browser QA (QA project, disposable records):** save a note, a finding and a preference; dismiss
  one; conflict from a second tab; dirty working copy; guest and account B; desktop and phone; then
  exact-id cleanup with `qa_a2_rows.py`-style ownership verification.

## Size and order

About 1 new module (proposal builder), a small panel addition (`ami_assistant/ui.py`), router
phrases for explicit "save/note that…" requests, tests and a design note. A4 (queue changes) and
A5 (plan builder) stay separate slices.

## Decisions for the owner

1. Dirty working copy: **apply to the working copy and ask the user to press Save strategy**
   (recommended), or refuse until they save/discard?
2. Should AMI offer a proposal automatically after research answers, or only when the user asks to
   save? Recommended: a quiet "Save a note to Power?" link after answers about strategy players, the
   full box only when clicked.
3. Pro: A3 sits under **AMI strategy coaching** (Pro). Nothing is enforced until approved.

## Implemented (2026-11-28)

- `ami_assistant/strategy_proposals.py`: request parsing, read-only proposal building, `apply_proposal` (the only write).
- Kinds (owner's list): player note, research finding, strategic observation, category priorities, ranking approach,
  positional preference, preferred draft-round target. Notes, category priorities and the approach use the strategy's
  own fields (working copy + save with the revision check); the others are labelled research-log entries
  (`kind` = finding / observation / position_preference / round_target), so they show under Research findings.
- The strategy is the one named in the request ("…to my Power-Hitting strategy"), else the selected one; an unknown or
  ambiguous name asks instead of guessing; the user can move a pending proposal to another strategy before saving.
- Panel: a **Save to strategy…** offer under research answers (only when the strategy store's access check passes),
  and the confirmation box (editable text, before → after for preferences, Save / Dismiss, keyed by proposal id).
- Decisions taken from the owner's 2026-11-28 brief: an offer under relevant answers; nothing saved without the click;
  a dirty working copy gets the change added to the user's unsaved edits (never saved on their behalf).
- Tests: `tests/test_ami_a3_confirmed_saves.py` (20). A1/A2/safety suites unchanged; the AMI package still imports no
  auth/storage modules and the tool registry stays read-only.
