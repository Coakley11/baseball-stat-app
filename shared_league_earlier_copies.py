"""Earlier copies of a Shared League (D6 follow-up, owner 2026-12-25).

An account can hold more than one copy of the same Shared League (its Live Draft copy and the copy made when it
accepted an invite). The Saved Draft Library shows one card per league (``draft_archive_visibility``); the other copies
are kept unchanged. This module gives them back to the account without making them current again:

* a summary of the personal work an earlier copy holds and its draft board, read-only;
* an explicit recovery of that personal work into the league's current copy: waiver add targets, drop candidates,
  trade-away and acquire targets (added once, nothing removed) and unsaved lineup drafts of the account's own team for
  open weeks (not ended, not finalized, no saved lineup; a different draft already there is kept and reported).

Draft queues and watchlist favorites are account-wide (the Global Queue and watchlist live in the account's workspace,
never in a Library copy), so they are not part of a copy and need no recovery.

Never written: the earlier copy, the shared league record, official rosters, commissioner settings, team ownership,
saved or locked lineups, the season ledger and finalized results, other teams' data. Display and recovery follow the
account's current league authorization; an earlier copy never grants access or commissioner rights.
"""
from __future__ import annotations

import copy
from typing import Any

import pandas as pd

TARGET_LISTS = (
    ("add_targets", "waiver_targets", "waiver targets"),
    ("drop_candidates", "drop_candidates", "drop candidates"),
    ("trade_candidates", "trade_targets", "trade-away targets"),
    ("acquire_targets", "acquire_targets", "acquire targets"),
)
LINEUP_DRAFTS_KEY = "weekly_lineup_drafts"
_BOARD_COLUMNS = ("Pick", "Round", "Team", "Player")


def library_cards_with_earlier_copies(session: dict[str, Any]) -> list[tuple[dict[str, Any], list[dict[str, Any]]]]:
    from draft_archive_visibility import library_cards_with_earlier_copies as cards

    return cards(session)


def _context(session: dict[str, Any], entry: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(entry, dict):
        return None
    from fantasy_league_context import get_league_context_for_archive

    ctx = get_league_context_for_archive(session, entry)
    return ctx if isinstance(ctx, dict) else None


def _player_key(target: Any) -> str:
    if isinstance(target, dict):
        key = str(target.get("player_key") or "").strip()
        if key:
            return key
        target = target.get("player_name")
    try:
        from fantasy_league_context import normalize_player_key

        return str(normalize_player_key(str(target or "")))
    except ImportError:
        return str(target or "").strip().lower()


def _open_week_drafts(context: dict[str, Any], team: str) -> dict[str, dict[str, Any]]:
    drafts = ((context.get("workflow") or {}).get(LINEUP_DRAFTS_KEY) or {})
    if not isinstance(drafts, dict):
        return {}
    prefix = f"{team}|week_"
    return {k: v for k, v in drafts.items() if isinstance(v, dict) and str(k).startswith(prefix)}


def _week_of(key: str) -> int | None:
    try:
        return int(str(key).rsplit("|week_", 1)[1])
    except (IndexError, ValueError):
        return None


def _board_rows(entry: dict[str, Any]) -> list[Any]:
    """The Library entry's stored draft board (``draft_board``), else its picks."""
    for key in ("draft_board", "draft_board_rows", "picks"):
        rows = entry.get(key)
        if isinstance(rows, list) and rows:
            return rows
    return []


def earlier_copy_summary(session: dict[str, Any], entry: dict[str, Any]) -> dict[str, Any]:
    ctx = _context(session, entry) or {}
    workflow = ctx.get("workflow") if isinstance(ctx.get("workflow"), dict) else {}
    counts = {label: len([t for t in (workflow.get(key) or []) if t]) for key, label, _text in TARGET_LISTS}
    team = str(ctx.get("my_team_name") or entry.get("team_name") or "").strip()
    counts["lineup_drafts"] = len(_open_week_drafts(ctx, team)) if team else 0
    try:
        from fantasy_league_context import CONTEXT_TYPE_LIVE_DRAFT_RESULT
    except ImportError:
        CONTEXT_TYPE_LIVE_DRAFT_RESULT = "live_draft_result"
    origin = "Live Draft copy" if str(ctx.get("context_type") or "") == CONTEXT_TYPE_LIVE_DRAFT_RESULT else "League copy"
    return {
        "draft_id": str(entry.get("draft_id") or ""),
        "name": str(entry.get("draft_name") or ctx.get("league_name") or "Saved draft"),
        "origin": origin,
        "saved_at": str(entry.get("saved_at") or entry.get("updated_at") or entry.get("created_at") or "")[:10],
        "counts": counts,
        "board_picks": len(_board_rows(entry)),
    }


def earlier_copy_board(session: dict[str, Any], entry: dict[str, Any]) -> pd.DataFrame:
    """The stored draft board in pick order (a copy: changing it changes nothing stored)."""
    del session
    rows = [dict(r) for r in copy.deepcopy(_board_rows(entry)) if isinstance(r, dict)]
    df = pd.DataFrame(rows)
    cols = [c for c in _BOARD_COLUMNS if c in df.columns]
    return df[cols].copy() if cols else df


def _authorized_pair(session: dict[str, Any], current_draft_id: str, earlier_draft_id: str):
    """(current entry, earlier entry, "") when the account may use this earlier copy now, else (None, None, reason).

    Account ownership: both are this account's own visible Library entries. Current authorization: neither copy is
    hidden (refused or unverifiable). The earlier copy is one of the current card's earlier copies, never the card."""
    current_draft_id, earlier_draft_id = str(current_draft_id or "").strip(), str(earlier_draft_id or "").strip()
    if not current_draft_id or not earlier_draft_id or current_draft_id == earlier_draft_id:
        return None, None, "Choose an earlier copy of this league."
    for entry, earlier in library_cards_with_earlier_copies(session):
        if str(entry.get("draft_id") or "") != current_draft_id:
            continue
        match = next((e for e in earlier if str(e.get("draft_id") or "") == earlier_draft_id), None)
        if match is None:
            break
        from draft_archive_visibility import archive_hidden_from_display

        if archive_hidden_from_display(session, entry) or archive_hidden_from_display(session, match):
            break
        return entry, match, ""
    return None, None, "This earlier copy is not available to this account."


def _eligible_week(current: dict[str, Any], team: str, week: int) -> bool:
    from fantasy_weekly_lineup import LINEUP_STATUS_LOCKED, team_week_lineup_key

    saved = ((current.get("workflow") or {}).get("weekly_lineups") or {}).get(team_week_lineup_key(team, week))
    if isinstance(saved, dict) and saved:
        return False
    try:
        from fantasy_season_ledger import PERIOD_ACTIVE, PERIOD_UPCOMING, get_period, list_periods, period_status
    except ImportError:
        return not (isinstance(saved, dict) and saved.get("status") == LINEUP_STATUS_LOCKED)
    if not list_periods(current):
        return True  # a league without a season calendar: only the saved-lineup rule applies
    period = get_period(current, week)
    if not period:
        return False
    if (period.get("lineups") or {}).get(team):
        return False
    return period_status(period) in (PERIOD_UPCOMING, PERIOD_ACTIVE)


def recover_personal_work(session: dict[str, Any], *, current_draft_id: str, earlier_draft_id: str) -> dict[str, Any]:
    """Add an earlier copy's personal work to the league's current copy. Explicit, repeatable, additive."""
    result: dict[str, Any] = {"ok": False, "error": "", "added": {}, "conflicts": [], "skipped": []}
    current_entry, earlier_entry, reason = _authorized_pair(session, current_draft_id, earlier_draft_id)
    if reason:
        result["error"] = reason
        return result
    current = _context(session, current_entry)
    earlier = _context(session, earlier_entry)
    if not isinstance(current, dict) or not isinstance(earlier, dict):
        result["error"] = "This earlier copy could not be read."
        return result
    earlier = copy.deepcopy(earlier)  # read only
    out = copy.deepcopy(current)
    workflow = out.setdefault("workflow", {})
    src = earlier.get("workflow") if isinstance(earlier.get("workflow"), dict) else {}
    for key, label, _text in TARGET_LISTS:
        have = [t for t in (workflow.get(key) or []) if t]
        seen = {_player_key(t) for t in have}
        added = 0
        for target in src.get(key) or []:
            pk = _player_key(target)
            if not target or not pk or pk in seen:
                continue
            have.append(copy.deepcopy(target))
            seen.add(pk)
            added += 1
        workflow[key] = have
        result["added"][label] = added

    team = str(out.get("my_team_name") or "").strip()
    drafts = workflow.get(LINEUP_DRAFTS_KEY) if isinstance(workflow.get(LINEUP_DRAFTS_KEY), dict) else {}
    added_drafts = 0
    for key, draft in sorted(_open_week_drafts(earlier, team).items()):
        week = _week_of(key)
        if week is None:
            continue
        if not _eligible_week(out, team, week):
            result["skipped"].append(f"Week {week}: not an open week, or a lineup is already saved")
            continue
        mine = drafts.get(key)
        if isinstance(mine, dict) and mine:
            if dict(mine.get("assignments") or {}) != dict(draft.get("assignments") or {}):
                result["conflicts"].append(f"Week {week}: you already have a different unsaved lineup; it was kept")
            continue
        drafts[key] = copy.deepcopy(draft)
        added_drafts += 1
    if added_drafts:
        workflow[LINEUP_DRAFTS_KEY] = drafts
    result["added"]["lineup_drafts"] = added_drafts

    if sum(result["added"].values()):
        # Only the personal lists above changed; every other field is the current copy as stored.
        stored = copy.deepcopy(current)
        stored_wf = stored.setdefault("workflow", {})
        for key, _label, _text in TARGET_LISTS:
            stored_wf[key] = workflow[key]
        if added_drafts:
            stored_wf[LINEUP_DRAFTS_KEY] = workflow[LINEUP_DRAFTS_KEY]
        from fantasy_league_context import upsert_league_context

        upsert_league_context(session, stored)
    result["ok"] = True
    return result


def _describe(summary: dict[str, Any]) -> str:
    counts = summary.get("counts") or {}
    parts = [f"{counts.get(label, 0)} {text}" for _key, label, text in TARGET_LISTS if counts.get(label)]
    if counts.get("lineup_drafts"):
        parts.append(f"{counts['lineup_drafts']} unsaved lineup drafts")
    return " · ".join(parts) if parts else "No personal targets or lineup drafts"


def render_earlier_copies_section(st: Any, session: dict[str, Any], current_entry: dict[str, Any],
                                  earlier: list[dict[str, Any]]) -> None:
    """The collapsed "Earlier copies" section under a league card. History and recovery only: no Set Active, Rename
    or Delete for an earlier copy."""
    if not earlier:
        return
    current_id = str(current_entry.get("draft_id") or "")
    with st.expander(f"Earlier copies of this league ({len(earlier)})", expanded=False):
        st.caption("Historical draft material. These copies are kept as they were. They are not the current league "
                   "and cannot be set active; the league above uses the league's current settings.")
        for entry in earlier:
            summary = earlier_copy_summary(session, entry)
            eid = summary["draft_id"]
            when = f" · saved {summary['saved_at']}" if summary.get("saved_at") else ""
            st.markdown(f"**{summary['name']}** · {summary['origin']}{when}")
            st.caption(_describe(summary))
            if summary.get("board_picks") and st.toggle("View draft board", key=f"earlier_board_{current_id}_{eid}"):
                board = earlier_copy_board(session, entry)
                st.dataframe(board, hide_index=True, use_container_width=True)
                st.download_button("Download draft board (CSV)", board.to_csv(index=False).encode("utf-8"),
                                   file_name=f"{eid}_draft_board.csv", mime="text/csv",
                                   key=f"earlier_board_csv_{current_id}_{eid}")
            if st.button("Recover my personal work into this league", key=f"earlier_recover_{current_id}_{eid}",
                         help="Adds this copy's waiver, drop, trade and acquire targets and unsaved lineup drafts "
                              "for open weeks to the league above. Nothing is removed or overwritten."):
                res = recover_personal_work(session, current_draft_id=current_id, earlier_draft_id=eid)
                if not res["ok"]:
                    st.error(res["error"])
                    continue
                added = sum(res["added"].values())
                st.success(f"Recovered {added} item{'s' if added != 1 else ''} into this league." if added
                           else "Nothing new to recover: this league already has all of it.")
                for note in res["conflicts"]:
                    st.warning(note)
                if added:
                    try:
                        import streamlit as _st
                        from baseball_persistent_state import force_save_baseball_state

                        force_save_baseball_state(_st, reason="earlier_copy_recovered")
                    except Exception:
                        pass
