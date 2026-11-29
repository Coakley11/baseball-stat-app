"""Keep an ended Shared room's code from leaking into a Solo Live Draft (owner QA 2026-11-29).

The workspace saves ``active_shared_draft_room_code``. After a Shared draft ended (its code is in the
termination tombstones) that code stayed saved, and every restore / workspace sync put it back into the session
next to a brand-new Solo draft. Code that reads "the active room code" from the session then treated the Solo
draft as that ended Shared room:

* ``_room_blocked_from_auto_restore`` judged the Solo room "ended_tombstone" and removed it (Start Draft, a
  sync or a refresh + sign-in showed Setup),
* the stale-membership repair cleared the live draft for a room the user had already left,
* ``is_solo_live_draft`` returned False, so the Solo page rendered the Shared layout (narrow rec column).

A code is only dropped when its room is tombstoned (it can never be an active room again) and it is not the live
room's own share code, so joining or playing a live Shared room is unaffected.
"""
from __future__ import annotations

from typing import Any

ACTIVE_CODE_KEY = "active_shared_draft_room_code"
DROPPED_TRACE_KEY = "_live_draft_dropped_ended_shared_code"


def _share_code(room: dict[str, Any] | None) -> str:
    if not isinstance(room, dict):
        return ""
    try:
        from draft_room_participant_state import live_draft_room_share_code

        code = str(live_draft_room_share_code(room) or "")
    except ImportError:
        cfg = room.get("config") if isinstance(room.get("config"), dict) else {}
        code = str(room.get("room_code") or cfg.get("room_code") or "")
    return code.strip().upper()


def room_is_solo(room: dict[str, Any] | None) -> bool:
    """True only for a room explicitly stamped Solo that carries no share code."""
    if not isinstance(room, dict):
        return False
    cfg = room.get("config") if isinstance(room.get("config"), dict) else {}
    mode = str(cfg.get("draft_setup_mode") or "").strip().lower()
    return mode == "solo" and not _share_code(room)


def _ended_codes(session: dict[str, Any]) -> set[str]:
    codes: set[str] = set()
    try:
        from live_draft_termination import load_durable_tombstones

        codes.update(str(c).strip().upper() for c in (load_durable_tombstones(session).get("room_codes") or []))
    except Exception:
        pass
    try:
        from live_draft_completion import ENDED_ROOM_CODES_KEY

        raw = session.get(ENDED_ROOM_CODES_KEY)
        if isinstance(raw, list):
            codes.update(str(c).strip().upper() for c in raw)
    except Exception:
        pass
    codes.discard("")
    return codes


def drop_ended_shared_room_code(session: dict[str, Any], *, reason: str) -> str:
    """Remove a session shared-room code whose room has ended. Returns the dropped code ('' if none)."""
    try:
        code = str(session.get(ACTIVE_CODE_KEY) or "").strip().upper()
    except Exception:
        return ""
    if not code or code not in _ended_codes(session):
        return ""
    live = session.get("live_draft_room")
    if isinstance(live, dict) and _share_code(live) == code:
        return ""  # the live room IS that ended room: the existing end/tombstone handling owns it
    session.pop(ACTIVE_CODE_KEY, None)
    session[DROPPED_TRACE_KEY] = {"code": code, "reason": reason}
    return code


def clear_shared_code_for_solo(session: dict[str, Any], room: dict[str, Any] | None, *, reason: str) -> str:
    """The user created / started a Solo draft: no Shared room is active any more."""
    if not room_is_solo(room):
        return ""
    code = str(session.get(ACTIVE_CODE_KEY) or "").strip().upper()
    if not code:
        return ""
    session.pop(ACTIVE_CODE_KEY, None)
    session[DROPPED_TRACE_KEY] = {"code": code, "reason": reason}
    return code


def live_room_is_other_than(session: dict[str, Any], code: str) -> bool:
    """True when the live room is a Solo room or a different Shared room than ``code``."""
    live = session.get("live_draft_room")
    if not isinstance(live, dict):
        return False
    if room_is_solo(live):
        return True
    share = _share_code(live)
    return bool(share and code and share != str(code).strip().upper())
