# AMI A6: live-draft coaching, positional depth, conditions and follow-ups

Branch `feature/ami-a6-coach`, based on `qa/integration-20261130` (`f62e5fc`: stabilized Dev `49539eb` plus AMI A3–A5 and the 2026-11-28 fixes).

## The problem: what AMI answered before (real data, A5)

| Question | A5 answer | Problem |
|---|---|---|
| Which available players provide the most stolen bases? | Historical 2020–2025 leaderboard | **Listed drafted players** as targets. |
| Which available player best fits my strategy? | Strategy summary | Didn't answer the question. |
| Should I draft a catcher now or wait? | List of catchers | No now-or-wait reasoning. |
| Am I falling behind in home runs? | Generic clarify | Not understood. |
| How would drafting X affect my team? | Generic "draft next" | Ignored X. |
| Alternatives if X is selected? | X's career profile | Wrong intent. |
| Positions to prioritize early / to wait on / later-round targets | Generic clarify | Not understood. |
| Power hitters without sacrificing OPS | Same as plain power | Condition ignored. |
| (all) | No follow-up suggestions | — |

The full before-and-after transcripts are in `C:\tmp\bb-qa-evidence\baseball-20261130\` (`ami_part2_before.md`, `ami_part2_after.md`).

## Design

New read-only tools are in `ami_assistant/tools/draft_board.py`, and their router and composer are in `ami_assistant/draft_coach.py`. The engine runs them after save proposals and before the A5 coach.

**Availability first.** Candidates come from the draft page's own available pool:
- in the Simulator, `_ami_undrafted_pool_lookup`;
- in the Live Draft Room, the room's `pool`.

Everything on the active board is removed, and so are the snapshot's drafted lists and my roster. Names are matched with `live_draft_player_identity.normalized_player_key`, so "Bobby Witt Jr." and "Bobby Witt" are the same player. If the page shares fewer than 10 usable players, AMI widens to every MLB hitter not yet drafted in this draft, and the answer says so.

**One draft context.** On the Live Draft Room page AMI reads only that room (Solo or Shared, whichever is open). On the Simulator page it reads only `draft_room_table`. The two are never merged; tests cover both directions.

**Honest numbers.** Values are each player's per-season average over the last three loaded MLB seasons. Every answer says "historical MLB stats, not projections". Projection-based impact is left to the page's Simulated Next Pick panel, which is named in the answer. Pitching categories are declined, because AMI's data covers hitting only.

**Team comparisons.** Teams are ranked per drafted hitter for counting stats and by AB-weighted rates. Mid-draft teams have made different numbers of picks, so raw totals would mislead. Players with no MLB hitting (for example pitchers) are listed and left out of the averages.

**Now or wait.** AMI assumes the picks before your next turn follow the page's order. When the page shares too small a pool, it uses historical value order (z-scores for HR, R, RBI, SB and OPS) instead, and labels it. The drop-off is measured in Player Grade when both rows have it, otherwise in AMI's value score.

**General vs tailored.** Every answer ends with one of two labels:
- "Tailored to this draft (page, pick N)";
- "General advice: no draft is open …".

A5 coach answers carry the same label.

**Conditions.** "Without sacrificing OPS", "not at the cost of my average", "keep a high OBP" and "OPS of at least .820" become floors. Defaults are OPS .800, OBP .340, BA .260 and SLG .470. Coach candidates are filtered to the floor, and the answer lists who was left out.

**Follow-ups.** Each answer offers up to 3 contextual questions, which the panel shows as buttons on both the sidebar and the phone bar. Each only asks AMI. The walkthrough asks every suggested follow-up and checks that it gets a real answer.

**Safety.**
- AMI never drafts, queues or saves. A test asks every new question in both contexts and checks that no session key except the conversation changes.
- Pick-effect, now-or-wait, alternatives and strategy-fit carry the existing Pro capability `draft_recommendations`.
- Category leaders and category standing stay Free, like team needs.
- Nothing is enforced today.

## Tests

- `tests/test_ami_a6_draft_coach.py` (21 tests).
- The `tests/test_ami_assistant_safety.py` inventory now lists the four new Pro-tagged tools.
- AMI subset: 13 failures, the same 13 as on baseline `f62e5fc`. No new failures.
