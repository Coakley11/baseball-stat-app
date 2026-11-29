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


# resolve_shared_room_code() re-writes the active code from these, so all three must go together.
SHARED_CODE_KEY = "shared_room_code"
SHARED_META_KEY = "draft_room_shared_meta"


def _session_codes(session: dict[str, Any]) -> dict[str, str]:
    meta = session.get(SHARED_META_KEY)
    return {
        ACTIVE_CODE_KEY: str(session.get(ACTIVE_CODE_KEY) or "").strip().upper(),
        SHARED_CODE_KEY: str(session.get(SHARED_CODE_KEY) or "").strip().upper(),
        SHARED_META_KEY: str((meta or {}).get("room_code") or "").strip().upper() if isinstance(meta, dict) else "",
    }


def _clear_code_keys(session: dict[str, Any], codes: set[str]) -> list[str]:
    """Overwrite (never just remove) the keys holding these codes.

    The cloud save merges the outgoing workspace onto the stored one (``dict(stored).update(outgoing)``), so a key
    that is merely popped from the session is absent from the save and the stale value survives in the stored
    record — the next sign-in restored it (QA trace 2026-11-29). An empty value is saved and replaces it.
    """
    cleared = []
    for key, value in _session_codes(session).items():
        if value and value in codes:
            session[key] = {} if key == SHARED_META_KEY else ""
            cleared.append(key)
    return cleared


def drop_ended_shared_room_code(session: dict[str, Any], *, reason: str) -> str:
    """Remove session shared-room codes whose room has ended. Returns a dropped code ('' if none)."""
    try:
        present = {v for v in _session_codes(session).values() if v}
    except Exception:
        return ""
    ended = present & _ended_codes(session) if present else set()
    live = session.get("live_draft_room")
    if isinstance(live, dict):
        ended.discard(_share_code(live))  # the live room IS that ended room: the end/tombstone handling owns it
    if not ended:
        return ""
    cleared = _clear_code_keys(session, ended)
    code = sorted(ended)[0]
    session[DROPPED_TRACE_KEY] = {"code": code, "reason": reason, "keys": cleared}
    return code


def clear_shared_code_for_solo(session: dict[str, Any], room: dict[str, Any] | None, *, reason: str) -> str:
    """The user created / started a Solo draft: no Shared room is active any more."""
    if not room_is_solo(room):
        return ""
    present = {v for v in _session_codes(session).values() if v}
    if not present:
        return ""
    cleared = _clear_code_keys(session, present)
    code = sorted(present)[0]
    session[DROPPED_TRACE_KEY] = {"code": code, "reason": reason, "keys": cleared}
    return code


def live_solo_draft(session: dict[str, Any]) -> dict[str, Any] | None:
    """The live room when it is a Solo draft (set up, running, paused or complete)."""
    live = session.get("live_draft_room")
    if room_is_solo(live) and str(live.get("status") or "") in ("not_started", "in_progress", "paused", "complete"):
        return live
    return None


def live_room_is_other_than(session: dict[str, Any], code: str) -> bool:
    """True when the live room is a Solo room or a different Shared room than ``code``."""
    live = session.get("live_draft_room")
    if not isinstance(live, dict):
        return False
    if room_is_solo(live):
        return True
    share = _share_code(live)
    return bool(share and code and share != str(code).strip().upper())
