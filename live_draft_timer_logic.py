"""Pure live draft timer helpers — no Streamlit imports or side effects."""

from __future__ import annotations
from suite_guest_storage import probe_dir as _guest_probe_dir

import math
import time
from typing import Any

# Persisted on the room after a deadline expiration has successfully produced a pick.
LAST_PROCESSED_EXPIRATION_TOKEN_KEY = "last_processed_expiration_token"
# Stamped on first live-board paint so a Start-armed clock that expired during
# a slow first render is re-armed once, and genuine later expiries stay expired.
TIMER_LIVE_READY_AT_KEY = "timer_live_ready_at"


def first_pick_awaiting_live_ready(room: dict[str, Any]) -> bool:
    """True until the first live-board paint arms pick 0 of an empty board.

    Once a deadline/start has been stamped for pick 0, never treat the room as
    still awaiting — otherwise sparse ScriptRuns that rehydrate a room blob
    without ``timer_live_ready_at`` keep calling ``live_draft_reset_timer`` and
    the clock never reaches a durable zero for Solo expire.
    """
    if not isinstance(room, dict):
        return False
    if int(room.get("current_pick_index") or 0) != 0:
        return False
    if room.get(TIMER_LIVE_READY_AT_KEY):
        return False
    if room.get("timer_deadline") is not None or room.get("timer_started_at") is not None:
        return False
    board = room.get("draft_board")
    if isinstance(board, list) and board:
        return False
    return True


def first_pick_expired_before_actionable(room: dict[str, Any]) -> bool:
    """True when pick 1's clock ran out before the first manager could ever act on it.

    Owner policy (2026-11-06): the first-pick countdown starts only once the draft board and
    player pool are ready and the first manager can make a selection. A deadline that was
    stamped earlier (an older Start-armed room, or a clock armed by a non-board paint) and then
    expired during initial loading gets ONE initialization at the first live-board paint.
    The live-ready stamp (``timer_live_ready_at``) is persisted with the room, so once pick 1
    has been actionable this is never true again: reruns, refreshes, reconnects and restarts
    keep the stored deadline, and a genuine expiry follows the timeout / autopick policy.
    """
    if not isinstance(room, dict):
        return False
    if room.get("status") != "in_progress":
        return False
    if int(room.get("current_pick_index") or 0) != 0:
        return False
    if room.get(TIMER_LIVE_READY_AT_KEY):
        return False
    board = room.get("draft_board")
    if isinstance(board, list) and board:
        return False
    if room.get("timer_deadline") is None and room.get("timer_started_at") is None:
        return False  # never armed: first_pick_awaiting_live_ready covers it
    if room.get("timer_handled_index") == 0 or expiration_already_processed(room):
        return False
    return live_draft_seconds_remaining(room) <= 0


def ensure_full_pick_order(room: dict[str, Any]) -> list[dict[str, Any]]:
    """Repair truncated pick_order from config so timer/autopick cannot stall after Pick 1."""
    if not isinstance(room, dict):
        return []
    teams = [str(t).strip() for t in (room.get("teams") or []) if str(t).strip()]
    cfg = dict(room.get("config") or {})
    if not teams:
        teams = [str(t).strip() for t in (cfg.get("teams") or []) if str(t).strip()]
    rounds = int(cfg.get("picks_per_team") or cfg.get("rounds") or 0)
    expected = len(teams) * rounds if teams and rounds else 0
    existing = list(room.get("pick_order") or [])
    if expected <= 0:
        return [p for p in existing if isinstance(p, dict)]
    if len(existing) >= expected:
        room["pick_order"] = existing
        return existing
    order: list[dict[str, Any]] = []
    pick_n = 1
    for rnd in range(1, rounds + 1):
        seq = teams if rnd % 2 == 1 else list(reversed(teams))
        for team in seq:
            order.append({"Pick": pick_n, "Round": rnd, "Team": team})
            pick_n += 1
    room["pick_order"] = order
    return order


def live_draft_current_slot(room: dict[str, Any]) -> dict[str, Any] | None:
    ensure_full_pick_order(room)
    picks = room.get("pick_order", [])
    idx = int(room.get("current_pick_index", 0))
    if idx >= len(picks):
        return None
    slot = picks[idx]
    return slot if isinstance(slot, dict) else None


def live_draft_id(room: dict[str, Any] | None) -> str:
    if not isinstance(room, dict):
        return ""
    for key in ("draft_room_id", "room_code", "id", "draft_id"):
        val = str(room.get(key) or "").strip()
        if val:
            return val
    meta = room.get("meta")
    if isinstance(meta, dict):
        for key in ("draft_room_id", "room_code", "draft_id"):
            val = str(meta.get(key) or "").strip()
            if val:
                return val
    return ""


def build_expiration_token(room: dict[str, Any], *, now: float | None = None) -> str:
    """Stable token for a single pick-clock deadline (draft + pick + team + deadline)."""
    _ = now  # reserved for tests / clock injection
    idx = int(room.get("current_pick_index") or 0)
    slot = live_draft_current_slot(room) or {}
    team = str(slot.get("Team") or room.get("on_clock_team") or "").strip()
    deadline = live_draft_timer_deadline(room)
    deadline_s = f"{float(deadline):.3f}" if deadline is not None else "none"
    return f"{live_draft_id(room)}|{idx}|{team}|{deadline_s}"


def expiration_already_processed(room: dict[str, Any], token: str | None = None) -> bool:
    tok = str(token or build_expiration_token(room) or "").strip()
    if not tok:
        return False
    return str(room.get(LAST_PROCESSED_EXPIRATION_TOKEN_KEY) or "").strip() == tok


def mark_expiration_processed(
    room: dict[str, Any],
    token: str | None = None,
    *,
    expired_pick_index: int | None = None,
) -> str:
    """Record that this deadline was processed so duplicate reruns cannot re-pick it.

    Pass the pre-advance ``token`` (and optionally ``expired_pick_index``) because
    ``live_draft_make_pick`` advances the pick and resets the deadline first.
    """
    tok = str(token or "").strip() or build_expiration_token(room)
    if tok:
        room[LAST_PROCESSED_EXPIRATION_TOKEN_KEY] = tok
    if expired_pick_index is not None:
        room["timer_handled_index"] = int(expired_pick_index)
    return tok


def live_draft_pause_timer(room: dict[str, Any]) -> int:
    """Freeze the clock, preserving remaining seconds for a later resume."""
    remaining = live_draft_seconds_remaining(room) if room.get("status") == "in_progress" else int(
        room.get("paused_remaining_seconds") or _timer_seconds(room)
    )
    remaining = max(0, int(remaining))
    # Pausing at 0s must not leave Resume with an immediately-expired clock —
    # that re-enters expire/autopick the moment the room is resumed.
    if remaining <= 0:
        remaining = int(_timer_seconds(room))
    room["paused_remaining_seconds"] = remaining
    room["status"] = "paused"
    live_draft_clear_timer(room)
    return remaining


def reconstruct_timer_deadline(room: dict[str, Any]) -> bool:
    """Rebuild timer_deadline from persisted started_at / paused remaining after reload.

    Returns True when the room timer fields were mutated.
    """
    if room.get("status") == "complete":
        live_draft_clear_timer(room)
        return False
    if room.get("status") == "paused":
        # Keep countdown frozen; display uses paused_remaining_seconds.
        if room.get("paused_remaining_seconds") is None and room.get("timer_deadline") is not None:
            room["paused_remaining_seconds"] = live_draft_seconds_remaining(
                {**room, "status": "in_progress"}
            )
            live_draft_clear_timer(room)
            return True
        return False
    if room.get("status") != "in_progress":
        return False
    if room.get("timer_deadline") is not None:
        return False
    started = room.get("timer_started_at")
    if started is not None:
        room["timer_deadline"] = float(started) + _timer_seconds(room)
        return True
    paused = room.get("paused_remaining_seconds")
    if paused is not None:
        live_draft_resume_timer(room, int(paused))
        return True
    # Start leaves the first pick unarmed so a slow first paint cannot expire
    # the clock before Add-to-Queue / pick controls exist. Arm on live paint.
    if first_pick_awaiting_live_ready(room):
        return False
    live_draft_reset_timer(room)
    return True


def resolve_live_draft_on_clock_slot(
    room: dict[str, Any] | None,
    *,
    manual_recovery_available: bool | None = None,
) -> dict[str, Any] | None:
    """Current pick slot — mirrors Live Draft Room banner recovery when index is stale."""
    if not isinstance(room, dict):
        return None
    ensure_full_pick_order(room)
    slot = live_draft_current_slot(room)
    if isinstance(slot, dict) and str(slot.get("Team") or "").strip():
        return slot
    picks = list(room.get("pick_order") or [])
    if not picks:
        return slot if isinstance(slot, dict) else None
    board = room.get("draft_board") or []
    board_count = len(board) if isinstance(board, list) else 0
    idx = int(room.get("current_pick_index") or 0)
    if board_count < len(picks) and idx < board_count:
        idx = board_count
        room["current_pick_index"] = idx
    if manual_recovery_available is False:
        return slot if isinstance(slot, dict) else None
    if 0 <= idx < len(picks) and isinstance(picks[idx], dict):
        return picks[idx]
    return slot if isinstance(slot, dict) else None


def _timer_seconds(room: dict[str, Any]) -> int:
    override = room.get("_solo_diag_timer_seconds")
    if override is not None:
        return int(override)
    return int(room.get("config", {}).get("timer_seconds", 60))


def live_draft_seconds_remaining(room: dict[str, Any]) -> int:
    """Whole seconds left on the clock (ceil) — matches client-side countdown."""
    if room.get("status") != "in_progress":
        return _timer_seconds(room)
    deadline = room.get("timer_deadline")
    if deadline is not None:
        return max(0, int(math.ceil(float(deadline) - time.time())))
    started = room.get("timer_started_at")
    if started is None:
        return _timer_seconds(room)
    remaining = float(_timer_seconds(room)) - max(0.0, time.time() - float(started))
    return max(0, int(math.ceil(remaining)))


def live_draft_reset_timer(room: dict[str, Any]) -> None:
    """Set canonical shared countdown deadline (unix epoch seconds)."""
    timer_seconds = _timer_seconds(room)
    now = time.time()
    room["timer_started_at"] = now
    room["timer_deadline"] = now + timer_seconds
    room["timer_handled_index"] = -1


def live_draft_resume_timer(room: dict[str, Any], remaining_seconds: int) -> None:
    """Resume from pause with a specific seconds-left value."""
    remaining = max(0, int(remaining_seconds))
    now = time.time()
    timer_seconds = _timer_seconds(room)
    room["status"] = "in_progress"
    room["timer_deadline"] = now + remaining
    room["timer_started_at"] = now - max(0, timer_seconds - remaining)
    room["timer_handled_index"] = -1
    room["paused_remaining_seconds"] = None


def live_draft_display_seconds(room: dict[str, Any]) -> int:
    """Seconds to show in the UI (respects paused state)."""
    if room.get("status") == "in_progress":
        return live_draft_seconds_remaining(room)
    cfg = dict(room.get("config") or {})
    return int(room.get("paused_remaining_seconds") or cfg.get("timer_seconds", 60))


def live_draft_timer_deadline(room: dict[str, Any]) -> float | None:
    if room.get("status") != "in_progress":
        return None
    deadline = room.get("timer_deadline")
    if deadline is not None:
        return float(deadline)
    started = room.get("timer_started_at")
    if started is None:
        return None
    return float(started) + _timer_seconds(room)


def live_draft_clear_timer(room: dict[str, Any]) -> None:
    room["timer_started_at"] = None
    room["timer_deadline"] = None


def ensure_live_draft_timer_for_pick(
    room: dict[str, Any],
    *,
    live_board_ready: bool = False,
) -> bool:
    """Reset timer when a new pick is on the clock but timer state is missing or stale.

    Pick 0 of a just-started empty board waits for the interactive live board
    (recommendation cards / Add-to-Queue). Sidebar and timer-bar paints must
    not arm that first clock. A deadline that already expired before pick 1 was ever
    actionable is re-armed once (first_pick_expired_before_actionable). Later genuine
    expiries stay expired and follow the timeout / autopick policy.
    """
    if room.get("status") != "in_progress":
        return False
    idx = int(room.get("current_pick_index", 0))
    handled = room.get("timer_handled_index")
    deadline = room.get("timer_deadline")
    started = room.get("timer_started_at")
    if first_pick_awaiting_live_ready(room):
        if not live_board_ready:
            return False
        live_draft_reset_timer(room)
        room[TIMER_LIVE_READY_AT_KEY] = time.time()
        _note_timer_rearm(room, reason="first_pick_live_ready", live_board_ready=live_board_ready)
        return True
    if first_pick_expired_before_actionable(room):
        if not live_board_ready:
            return False
        live_draft_reset_timer(room)
        room[TIMER_LIVE_READY_AT_KEY] = time.time()
        _note_timer_rearm(room, reason="first_pick_expired_before_actionable", live_board_ready=True)
        return True
    if live_board_ready and int(room.get("current_pick_index") or 0) == 0 and not room.get(TIMER_LIVE_READY_AT_KEY):
        # Pick 1 is actionable now and its clock is still running: record that, so a later
        # expiry is a real one (never re-initialized).
        room[TIMER_LIVE_READY_AT_KEY] = time.time()
    if deadline is None and started is None:
        live_draft_reset_timer(room)
        _note_timer_rearm(room, reason="missing_deadline", live_board_ready=live_board_ready)
        return True
    if handled is not None and int(handled) >= 0 and int(handled) < idx:
        live_draft_reset_timer(room)
        _note_timer_rearm(room, reason="handled_behind_pick", live_board_ready=live_board_ready)
        return True
    if live_draft_seconds_remaining(room) <= 0 and handled != idx:
        return False
    return False


def _note_timer_rearm(room: dict[str, Any], *, reason: str, live_board_ready: bool) -> None:
    try:
        from pathlib import Path
        import json as _json

        out = (
            _guest_probe_dir()
            / "timer_rearm_events.jsonl"
        )
        out.parent.mkdir(parents=True, exist_ok=True)
        row = {
            "ts": time.time(),
            "reason": reason,
            "live_board_ready": bool(live_board_ready),
            "pick_index": int(room.get("current_pick_index") or 0),
            "deadline": room.get("timer_deadline"),
            "live_ready_at": room.get(TIMER_LIVE_READY_AT_KEY),
            "status": room.get("status"),
        }
        with out.open("a", encoding="utf-8") as fh:
            fh.write(_json.dumps(row) + "\n")
    except Exception:
        pass


def live_draft_timer_expired_for_pick(room: dict[str, Any]) -> bool:
    if room.get("status") != "in_progress":
        return False
    # Pick 1 must not expire until the live board has armed a real deadline, and a clock that
    # ran out before pick 1 was ever actionable is re-initialized once instead of autopicked.
    if first_pick_awaiting_live_ready(room) or first_pick_expired_before_actionable(room):
        return False
    if room.get("timer_deadline") is None and room.get("timer_started_at") is None:
        return False
    if expiration_already_processed(room):
        return False
    idx = int(room.get("current_pick_index", 0))
    if room.get("timer_handled_index") == idx:
        return False
    return live_draft_seconds_remaining(room) <= 0


def active_draft_must_not_show_zero(room: dict[str, Any]) -> bool:
    """True when an in-progress draft is displaying 0:00 and still needs expire handling."""
    if room.get("status") != "in_progress":
        return False
    if live_draft_seconds_remaining(room) > 0:
        return False
    return not expiration_already_processed(room)
