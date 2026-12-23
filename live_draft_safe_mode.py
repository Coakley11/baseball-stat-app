"""Live draft lifecycle reconcile, safe mode, and rerun gating."""

from __future__ import annotations
from suite_guest_storage import probe_dir as _guest_probe_dir

from dataclasses import dataclass, field
from typing import Any

from live_draft_state import LIVE_DRAFT_ROOM_KEY, repair_stale_live_draft_progress

SAFE_MODE_DIAG_KEY = "_live_draft_safe_mode_diag"
RERUN_DIAG_KEY = "_live_draft_rerun_diag"
SAFE_MODE_ACTIVE_KEY = "_live_draft_safe_mode_active"
SAFE_MODE_ERROR_KEY = "_live_draft_draft_state_error"
SAFE_MODE_ERROR_REASON_KEY = "_live_draft_draft_state_error_reason"

# Rerun sources that must never fire when rerun_allowed is false (timer/autopick loops)
_BLOCKED_RERUN_SOURCES = frozenset(
    {
        "timer_fragment",
        "timer_fragment_zero",
        "page_autopick",
        "solo_expire",
        "poll_shared_draft",
        "shared_draft_room_panel",
        "expired_pick_pending",
        "live_draft_queue",
        "poll_fragment",
    }
)

# While Solo server-driven timer owns the clock, defer these full-app ScriptRuns
# so Streamlit does not remount/destroy the On-the-Clock fragment mid-transition.
_SOLO_CLOCK_DEFER_RERUN_SOURCES = frozenset(
    {
        "poll_fragment",
        "poll_shared_draft",
        "poll_apply",
        "poll_remote_revision",
        "timer_fragment",
        "timer_fragment_zero",
        "page_autopick",
        "solo_expire",
        "solo_expire_wake",
        "solo_cloud_poll",
        "solo_post_commit_next_timer",
        "expired_pick_pending",
        "deferred_pool",
        "projection_upgrade",
        "live_draft_queue",  # queue uses fragment-scoped rerun when possible
    }
)

# Local pick commits and zero→auto transitions must never wait on passive-poll throttle.
_LOCAL_IMMEDIATE_RERUN_SOURCES = frozenset(
    {
        "manual_pick",
        "manual_pick_early",
        "manual_panel_draft",
        "rec_card_draft",
        "local_pick_paint",
        "optimistic_pick",
        "timer_fragment_zero",
        "solo_expire",
        "solo_expire_wake",
        "solo_cloud_poll",
        "page_autopick",
        "expired_pick_pending",
        "pause_draft",
        "resume_draft",
        "reset_timer",
        "auto_pick",
        "auto_pick_complete",
    }
)

# Remote revision apply must always repaint — not subject to passive-receiver rerun budget
_POLL_APPLY_RERUN_SOURCES = frozenset({"poll_apply", "poll_remote_revision"})

# A button click reaches the script as a value for ONE run. A background refresh (a poll applying another tab's change) that
# restarts the page before the button is reached throws the click away: QA 2026-12-22 lost Pause clicks that way, the draft
# kept running, and the manager had to click again. While one of these is pending, background refreshes wait; the click's
# own run repaints everything they would have.
_BACKGROUND_POLL_RERUN_SOURCES = frozenset({"poll_apply", "poll_remote_revision", "poll_fragment", "poll_shared_draft"})
USER_ACTION_TRIGGER_KEYS = (
    "live_draft_pause",
    "live_draft_resume",
    "live_draft_auto_now",
    "live_draft_reset_timer",
    "live_draft_save_continue_btn",
    "live_draft_discard_btn",
    "live_draft_discard_confirm_btn",
    "live_draft_leave_this_room_btn",
    "live_draft_leave_confirm_btn",
)


def user_action_pending(session: Any) -> bool:
    """True while a Live Draft control the user just clicked has not yet been handled in this run."""
    try:
        return any(session.get(key) is True for key in USER_ACTION_TRIGGER_KEYS)
    except Exception:
        return False


@dataclass
class ReconcileResult:
    room: dict[str, Any]
    board_size: int
    total_expected_picks: int
    draft_status_before: str
    draft_status_after: str
    stale_draft_status_detected: bool
    stale_current_pick_index_detected: bool
    false_complete_detected: bool = False
    saved_draft_status: str = ""
    computed_draft_status: str = ""
    draft_status_source: str = ""
    completion_source: str = ""
    current_pick_index_before_reconcile: int = 0
    current_pick_index_after_reconcile: int = 0
    contradictions: list[str] = field(default_factory=list)
    safe_mode_active: bool = False
    draft_state_error: bool = False
    draft_state_error_reason: str = ""
    manual_recovery_available: bool = False
    timer_should_run: bool = False


def _board_size(room: dict[str, Any]) -> int:
    board = room.get("draft_board") or []
    return len(board) if isinstance(board, list) else 0


def total_expected_picks(room: dict[str, Any]) -> int:
    """Authoritative total = teams × picks_per_team when config is present.

    Never trust a truncated ``pick_order`` over config (that caused Solo to
    complete after Pick 1 when pick_order length was 1). When picks_per_team
    is missing, return 0 so the draft is never treated as complete from a
    short order alone (blocks premature Draft Library eligibility).
    """
    teams = [t for t in (room.get("teams") or []) if str(t).strip()]
    cfg = dict(room.get("config") or {})
    if not teams:
        teams = [t for t in (cfg.get("teams") or []) if str(t).strip()]
    n_teams = len(teams) or int(cfg.get("num_teams") or 0)
    rounds = int(cfg.get("picks_per_team") or cfg.get("rounds") or 0)
    config_total = n_teams * rounds if n_teams and rounds else 0
    pick_order = room.get("pick_order") or []
    order_len = len(pick_order) if isinstance(pick_order, list) else 0
    if config_total > 0:
        # Prefer config; only use pick_order when it is at least as long (full board).
        if order_len >= config_total:
            return order_len
        return config_total
    # No reliable configured total — do not invent completion from a short order.
    return 0


def compute_draft_status(room: dict[str, Any]) -> tuple[str, str]:
    """Derive draft status from board length — never trust saved complete alone."""
    saved = str(room.get("status") or "").strip()
    board = _board_size(room)
    total = total_expected_picks(room)
    if total <= 0:
        return saved, "saved_status_no_pick_order"
    if saved == "paused" and board < total:
        return "paused", "explicitly_paused"
    if board >= total:
        return "complete", "board_full"
    if board > 0:
        return "in_progress", "board_incomplete"
    if saved in ("", "not_started"):
        return "not_started", "board_empty"
    return "in_progress", "board_empty_reopened"


def is_draft_truly_complete(room: dict[str, Any]) -> bool:
    """Derived completion only: board picks >= expected total."""
    total = total_expected_picks(room)
    if total <= 0:
        return False
    return _board_size(room) >= total


def live_draft_is_in_progress(room: dict[str, Any]) -> bool:
    """True while picks remain — ignores stale saved status flags."""
    total = total_expected_picks(room)
    if total <= 0:
        return False
    return _board_size(room) < total


def record_safe_mode_diagnostics(session: dict[str, Any], **fields: Any) -> dict[str, Any]:
    diag = dict(session.get(SAFE_MODE_DIAG_KEY) or {})
    diag.update(fields)
    session[SAFE_MODE_DIAG_KEY] = diag
    return diag


def record_rerun_diagnostics(
    session: dict[str, Any],
    *,
    rerun_source: str,
    rerun_allowed: bool,
    rerun_blocked_reason: str | None = None,
) -> None:
    session[RERUN_DIAG_KEY] = {
        "rerun_source": rerun_source,
        "rerun_allowed": rerun_allowed,
        "rerun_blocked_reason": rerun_blocked_reason or None,
        "safe_mode_active": bool(session.get(SAFE_MODE_ACTIVE_KEY)),
    }


def is_safe_mode_active(session: dict[str, Any]) -> bool:
    return bool(session.get(SAFE_MODE_ACTIVE_KEY))


def draft_state_error_reason(session: dict[str, Any]) -> str:
    return str(session.get(SAFE_MODE_ERROR_REASON_KEY) or session.get(SAFE_MODE_ERROR_KEY) or "").strip()


def _detect_contradictions(session: dict[str, Any], room: dict[str, Any]) -> list[str]:
    reasons: list[str] = []
    status = str(room.get("status") or "").strip()
    board = _board_size(room)
    total = total_expected_picks(room)
    idx = int(room.get("current_pick_index") or 0)

    if total > 0 and status == "complete" and board < total:
        reasons.append(f"draft_status=complete but board_size={board} < total_expected_picks={total}")
    if status == "complete" and room.get("timer_started_at") is not None:
        reasons.append("draft_status=complete but timer_started_at is set")
    if total > 0 and board < total and idx != board:
        reasons.append(f"current_pick_index={idx} != board_size={board} while draft incomplete")
    if total > 0 and idx > total:
        reasons.append(f"current_pick_index={idx} > total_expected_picks={total}")

    # Soft rerun/throttle bookkeeping (_live_draft_rerun_loop_prevented, backoff flags) must
    # never escalate into draft safe_mode. That previously froze the engine at 0s:
    # safe_mode → timer_should_run=False → page skipped handle_expired_pick_on_page →
    # pick never committed while the UI kept reporting "draft state recovery".

    return reasons


def reconcile_live_draft_room(session: dict[str, Any], room: dict[str, Any]) -> ReconcileResult:
    """Reconcile board/index/status before timer, autopick, or manual pick."""
    if not isinstance(room, dict):
        return ReconcileResult(
            room=room,
            board_size=0,
            total_expected_picks=0,
            draft_status_before="",
            draft_status_after="",
            stale_draft_status_detected=False,
            stale_current_pick_index_detected=False,
        )

    status_before = str(room.get("status") or "").strip()
    idx_before = int(room.get("current_pick_index") or 0)
    board_before = _board_size(room)
    total = total_expected_picks(room)
    computed_before, completion_source = compute_draft_status(room)
    false_complete = bool(total > 0 and status_before == "complete" and board_before < total)

    stale_status = bool(total > 0 and status_before == "complete" and board_before < total)
    stale_idx = bool(idx_before != board_before and board_before < total)

    repair_stale_live_draft_progress(room)
    board = _board_size(room)

    if total > 0 and board < total:
        status_now = str(room.get("status") or "").strip()
        if status_now == "paused":
            room["status"] = "paused"
        elif board > 0:
            room["status"] = "in_progress"
        else:
            room["status"] = (
                "not_started"
                if status_now in ("", "not_started")
                else ("paused" if status_now == "paused" else "in_progress")
            )
        idx_now = int(room.get("current_pick_index") or 0)
        if idx_now != board:
            room["current_pick_index"] = board
            stale_idx = True
        if int(room.get("current_pick_index") or 0) > total:
            room["current_pick_index"] = min(board, total)
        room["timer_handled_index"] = -1
    elif total > 0 and board >= total:
        room["status"] = "complete"
        room["current_pick_index"] = total
        room["timer_started_at"] = None
        room["timer_deadline"] = None

    status_after, completion_source_after = compute_draft_status(room)
    if total > 0:
        if status_before == "paused" and board < total:
            room["status"] = "paused"
            status_after = "paused"
        else:
            room["status"] = status_after

    status_after = str(room.get("status") or "").strip()
    idx_after = int(room.get("current_pick_index") or 0)
    session[LIVE_DRAFT_ROOM_KEY] = room

    contradictions = _detect_contradictions(session, room)
    safe_mode = bool(contradictions)
    error_reason = "; ".join(contradictions) if contradictions else ""

    session[SAFE_MODE_ACTIVE_KEY] = safe_mode
    session[SAFE_MODE_ERROR_KEY] = safe_mode
    session[SAFE_MODE_ERROR_REASON_KEY] = error_reason

    timer_should = bool(
        status_after == "in_progress"
        and status_after != "paused"
        and not safe_mode
        and total > 0
        and board < total
        and idx_after < total
    )
    # Do NOT disable the timer fragment during autopick backoff. Backoff previously
    # set timer_should_run=False, which detached the 1 Hz fragment so nothing
    # re-ran the page after a failed expire — clock sat at 0 forever.

    manual_recovery = bool(total > 0 and board < total)

    record_safe_mode_diagnostics(
        session,
        draft_state_error=safe_mode,
        draft_state_error_reason=error_reason or None,
        safe_mode_active=safe_mode,
        manual_recovery_available=manual_recovery,
        timer_fragment_active=False,
        timer_should_run=timer_should,
        stale_draft_status_detected=stale_status,
        stale_current_pick_index_detected=stale_idx,
        false_complete_detected=false_complete,
        saved_draft_status=status_before,
        computed_draft_status=status_after,
        draft_status_source="derived_from_board",
        completion_source=completion_source_after,
        board_size=board,
        total_expected_picks=total,
        current_pick_index=idx_after,
        current_pick_index_before_reconcile=idx_before,
        current_pick_index_after_reconcile=idx_after,
        draft_status_before=status_before,
        draft_status_after=status_after,
    )

    return ReconcileResult(
        room=room,
        board_size=board,
        total_expected_picks=total,
        draft_status_before=status_before,
        draft_status_after=status_after,
        stale_draft_status_detected=stale_status,
        stale_current_pick_index_detected=stale_idx,
        false_complete_detected=false_complete,
        saved_draft_status=status_before,
        computed_draft_status=status_after,
        draft_status_source="derived_from_board",
        completion_source=completion_source_after,
        current_pick_index_before_reconcile=idx_before,
        current_pick_index_after_reconcile=idx_after,
        contradictions=contradictions,
        safe_mode_active=safe_mode,
        draft_state_error=safe_mode,
        draft_state_error_reason=error_reason,
        manual_recovery_available=manual_recovery,
        timer_should_run=timer_should,
    )


def prepare_manual_pick_recovery(session: dict[str, Any]) -> ReconcileResult | None:
    """Bypass autopick/timer blockers and reconcile state for a manual pick attempt."""
    room = session.get(LIVE_DRAFT_ROOM_KEY)
    if not isinstance(room, dict):
        return None

    try:
        from live_draft_expired_pick import clear_autopick_state_for_pick_advance

        clear_autopick_state_for_pick_advance(session)
    except ImportError:
        pass

    session.pop(SAFE_MODE_ACTIVE_KEY, None)
    session.pop(SAFE_MODE_ERROR_KEY, None)
    session.pop(SAFE_MODE_ERROR_REASON_KEY, None)

    result = reconcile_live_draft_room(session, room)
    room = result.room
    total = result.total_expected_picks
    if total > 0 and result.board_size < total:
        room["status"] = "in_progress"
        if int(room.get("current_pick_index") or 0) < result.board_size:
            room["current_pick_index"] = result.board_size
        room["timer_handled_index"] = -1
        session[LIVE_DRAFT_ROOM_KEY] = room
        result = reconcile_live_draft_room(session, room)

    record_safe_mode_diagnostics(session, manual_recovery_available=result.manual_recovery_available)
    return result


def clear_safe_mode_after_successful_pick(session: dict[str, Any], room: dict[str, Any]) -> None:
    session.pop(SAFE_MODE_ACTIVE_KEY, None)
    session.pop(SAFE_MODE_ERROR_KEY, None)
    session.pop(SAFE_MODE_ERROR_REASON_KEY, None)
    try:
        from live_draft_expired_pick import clear_autopick_state_for_pick_advance

        clear_autopick_state_for_pick_advance(session, int(room.get("current_pick_index") or 0))
    except ImportError:
        pass
    reconcile_live_draft_room(session, room)


def timer_should_run(session: dict[str, Any], room: dict[str, Any]) -> bool:
    try:
        from live_draft_start_progress import is_live_draft_start_in_flight

        if is_live_draft_start_in_flight(session):
            # Solo Start can leave the in-flight flag set while Pick 1 is already
            # armed — do not block the 1 Hz banner fragment in that case.
            try:
                from live_draft_timer_logic import live_draft_timer_deadline

                if (
                    str(room.get("status") or "") == "in_progress"
                    and live_draft_timer_deadline(room) is not None
                ):
                    return True
            except ImportError:
                pass
            return False
    except ImportError:
        pass
    diag = session.get(SAFE_MODE_DIAG_KEY) or {}
    if isinstance(diag, dict) and "timer_should_run" in diag:
        return bool(diag.get("timer_should_run"))
    result = reconcile_live_draft_room(session, room)
    return result.timer_should_run


def reset_poll_rerun_budget(session: dict[str, Any]) -> None:
    """Clear passive-receiver rerun lockout after a remote revision is applied."""
    session.pop("_live_draft_rerun_count", None)
    session.pop("_live_draft_rerun_loop_prevented", None)
    try:
        from live_draft_expired_pick import RERUN_LOOP_PREVENTED_KEY

        session.pop(RERUN_LOOP_PREVENTED_KEY, None)
    except ImportError:
        pass


def is_rerun_allowed(session: dict[str, Any], source: str, *, room: dict[str, Any] | None = None) -> tuple[bool, str]:
    """Central gate for all Live Draft Room st.rerun() calls."""
    if source in _BACKGROUND_POLL_RERUN_SOURCES and user_action_pending(session):
        return False, "user_action_pending"
    if source in _POLL_APPLY_RERUN_SOURCES and session.get("_live_draft_poll_apply_pending"):
        return True, ""
    try:
        from live_draft_start_progress import is_live_draft_start_in_flight

        if is_live_draft_start_in_flight(session) and source in (
            "poll_fragment",
            "poll_shared_draft",
            "poll_apply",
            "poll_remote_revision",
            "timer_fragment",
            "timer_fragment_zero",
            "page_autopick",
            "solo_expire",
        ):
            return False, "draft_start_in_flight"
    except ImportError:
        pass
    if is_safe_mode_active(session) and source in _BLOCKED_RERUN_SOURCES:
        return False, f"safe_mode_blocks_{source}"

    # Solo server timer owns pick/clock paint. Deferable full-app ScriptRuns remount
    # the fragment and were observed to drop intermediate pick DOM (browser 1→3).
    if bool(session.get("_solo_server_timer_active")) and source in _SOLO_CLOCK_DEFER_RERUN_SOURCES:
        live = room or session.get(LIVE_DRAFT_ROOM_KEY)
        status = str((live or {}).get("status") or "") if isinstance(live, dict) else ""
        if status == "in_progress" or not status:
            try:
                from pathlib import Path
                import json as _json
                import time as _time

                out = (
                    _guest_probe_dir()
                    / "solo_rerun_blocked.jsonl"
                )
                out.parent.mkdir(parents=True, exist_ok=True)
                with out.open("a", encoding="utf-8") as fh:
                    fh.write(
                        _json.dumps(
                            {
                                "ts": _time.time(),
                                "source": source,
                                "reason": "solo_server_timer_owns_clock",
                                "status": status,
                            },
                            ensure_ascii=True,
                        )
                        + "\n"
                    )
            except Exception:
                pass
            return False, "solo_server_timer_owns_clock"

    try:
        from live_draft_expired_pick import (
            RERUN_LOOP_PREVENTED_KEY,
            autopick_failure_backoff_active,
            timer_zero_rerun_already_latched,
        )

        live = room or session.get(LIVE_DRAFT_ROOM_KEY)
        if session.get(RERUN_LOOP_PREVENTED_KEY) and source in _BLOCKED_RERUN_SOURCES:
            return False, "rerun_loop_prevented"
        if isinstance(live, dict) and autopick_failure_backoff_active(session, live) and source in _BLOCKED_RERUN_SOURCES:
            return False, "autopick_failure_backoff_active"
        if source == "timer_fragment_zero" and isinstance(live, dict):
            if timer_zero_rerun_already_latched(session, live):
                return False, "timer_zero_rerun_already_latched"
    except ImportError:
        pass

    count = int(session.get("_live_draft_rerun_count") or 0)
    if count > 8 and source in _BLOCKED_RERUN_SOURCES:
        # Soft throttle only applies to passive poll/timer ticks.
        # Local manual picks and zero→auto transitions must never wait.
        if (
            source in _LOCAL_IMMEDIATE_RERUN_SOURCES
            or session.get("_live_draft_local_pick_paint_pending")
        ):
            return True, ""
        # Soft throttle only. Never latch permanent RERUN_LOOP_PREVENTED here — that flag
        # used to activate safe_mode and stop expired-pick commits while the clock sat at 0.
        return False, "excessive_reruns_blocked"

    return True, ""


def request_poll_apply_rerun(st: Any, session: dict[str, Any], *, room: dict[str, Any] | None = None) -> bool:
    """Rerun after remote revision apply — bypasses passive-receiver rerun budget.

    Paints board/timer from the new revision first; defers recommendation rebuild.
    """
    session["_live_draft_poll_apply_pending"] = True
    try:
        from live_draft_rerun_scope import mark_live_draft_optimistic_pick_tick

        mark_live_draft_optimistic_pick_tick(session)
        session["_live_draft_recs_pending_after_pick"] = True
    except ImportError:
        pass
    allowed, reason = is_rerun_allowed(session, "poll_apply", room=room)
    record_rerun_diagnostics(session, rerun_source="poll_apply", rerun_allowed=allowed, rerun_blocked_reason=reason or None)
    try:
        from live_draft_mp_diagnostics import record_poll_sync_trace

        record_poll_sync_trace(
            session,
            rerun_requested_after_apply=allowed,
            rerun_blocked_reason=reason or None,
        )
    except ImportError:
        pass
    if not allowed:
        session.pop("_live_draft_poll_apply_pending", None)
        return False
    session["_live_draft_last_rerun_source"] = "poll_apply"
    session.pop("_live_draft_poll_apply_pending", None)
    try:
        from fantasy_workflow_trace import note_rerun

        note_rerun(
            session,
            function="request_poll_apply_rerun",
            reason="poll_apply",
            page="Live Draft Room",
            st=st,
        )
    except ImportError:
        pass
    st.rerun()
    return True


def request_live_draft_rerun(st: Any, session: dict[str, Any], source: str, *, room: dict[str, Any] | None = None) -> bool:
    """Call instead of st.rerun() on Live Draft Room paths."""
    allowed, reason = is_rerun_allowed(session, source, room=room)
    record_rerun_diagnostics(session, rerun_source=source, rerun_allowed=allowed, rerun_blocked_reason=reason or None)
    if not allowed:
        try:
            from fantasy_workflow_trace import log_wf

            log_wf(
                session,
                function="request_live_draft_rerun",
                reason=f"rerun_blocked:{reason}",
                page="Live Draft Room",
                key="rerun",
                previous=True,
                new=False,
                st=st,
            )
        except ImportError:
            pass
        try:
            from live_draft_stage1_pause_preemption_diag import emit_live_draft_rerun_blocked

            emit_live_draft_rerun_blocked(
                st, session, source=source, room=room, rerun_blocked_reason=reason or ""
            )
        except ImportError:
            pass
        return False
    if source == "timer_fragment_zero":
        try:
            from live_draft_expired_pick import claim_timer_zero_rerun

            live = room or session.get(LIVE_DRAFT_ROOM_KEY)
            if isinstance(live, dict) and not claim_timer_zero_rerun(session, live):
                record_rerun_diagnostics(
                    session,
                    rerun_source=source,
                    rerun_allowed=False,
                    rerun_blocked_reason="timer_zero_rerun_claim_failed",
                )
                try:
                    from live_draft_stage1_pause_preemption_diag import emit_live_draft_rerun_blocked

                    emit_live_draft_rerun_blocked(
                        st,
                        session,
                        source=source,
                        room=room,
                        rerun_blocked_reason="timer_zero_rerun_claim_failed",
                    )
                except ImportError:
                    pass
                return False
        except ImportError:
            pass
    session["_live_draft_last_rerun_source"] = source
    session["_live_draft_rerun_count"] = int(session.get("_live_draft_rerun_count") or 0) + 1
    try:
        from live_draft_rerun_scope import (
            force_live_draft_expensive_recompute,
            mark_live_draft_queue_tick,
            mark_live_draft_timer_tick,
        )

        if source in ("timer_fragment", "timer_fragment_zero"):
            # Timer / zero-cross ticks stay light; page_autopick forces rebuild after pick.
            mark_live_draft_timer_tick(session)
        elif source == "live_draft_queue":
            # Queue add/remove/reorder must not rebuild recommendations or analytics.
            mark_live_draft_queue_tick(session)
        elif source in ("manual_pick", "manual_pick_complete", "pick_commit"):
            # Optimistic pick already painted locally — keep patched recs.
            try:
                from live_draft_rerun_scope import mark_live_draft_optimistic_pick_tick

                mark_live_draft_optimistic_pick_tick(session)
            except ImportError:
                mark_live_draft_timer_tick(session)
        elif source == "poll_fragment":
            # Apply shared board first; defer research rebuild.
            try:
                from live_draft_rerun_scope import mark_live_draft_optimistic_pick_tick

                mark_live_draft_optimistic_pick_tick(session)
            except ImportError:
                mark_live_draft_timer_tick(session)
            session["_live_draft_recs_pending_after_pick"] = True
        elif source in ("pause_draft", "resume_draft", "reset_timer"):
            try:
                from live_draft_rerun_scope import mark_live_draft_optimistic_pick_tick

                mark_live_draft_optimistic_pick_tick(session)
            except ImportError:
                mark_live_draft_timer_tick(session)
        elif source == "solo_cloud_poll":
            mark_live_draft_timer_tick(session)
        elif source in ("auto_pick", "page_autopick", "auto_pick_complete", "solo_expire", "solo_expire_wake"):
            # Commit first, paint board/timer; analytics refresh on a later pass.
            try:
                from live_draft_rerun_scope import mark_live_draft_optimistic_pick_tick

                mark_live_draft_optimistic_pick_tick(session)
            except ImportError:
                mark_live_draft_timer_tick(session)
            # Schedule expensive recompute for the *next* navigation/poll, not this paint.
            session["_live_draft_recs_pending_after_pick"] = True
        elif source == "poll_apply":
            # Lightweight shared-state apply — avoid full research rebuild unless pick advanced.
            try:
                from live_draft_rerun_scope import mark_live_draft_optimistic_pick_tick

                mark_live_draft_optimistic_pick_tick(session)
            except ImportError:
                mark_live_draft_timer_tick(session)
    except ImportError:
        pass
    try:
        from fantasy_workflow_trace import note_rerun

        note_rerun(
            session,
            function="request_live_draft_rerun",
            reason=str(source),
            page="Live Draft Room",
            st=st,
        )
    except ImportError:
        pass
    try:
        from live_draft_stage1_pause_preemption_diag import emit_st_rerun_about_to_call

        emit_st_rerun_about_to_call(
            st,
            session,
            source=source,
            room=room,
            rerun_allowed=True,
            rerun_blocked_reason="",
        )
    except ImportError:
        pass
    st.rerun()
    return True
