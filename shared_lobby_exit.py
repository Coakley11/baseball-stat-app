"""Leaving a Shared Draft lobby before the draft starts.

Commissioner: "Cancel Shared Room" closes the room for everyone. Guest: "Leave Shared Room" gives up only that seat.

QA 2026-12-10 (room DUU1M5): a waiting lobby offered neither. The only Cancel button lived in a panel the lobby
redesign (960ac86) stopped drawing, the legacy panel's Leave is hidden once a room code exists, and End/Delete and
Leave Room appear only while drafting — so the account was returned to the lobby at every sign-in and could never
create another room.

Both actions are for a room with no picks. The shared room document decides that, not this browser's copy, and the
cancel is written against the revision that was checked: if the draft started meanwhile, nothing is changed. Saved
drafts, leagues, and the user's queue and watchlists are not touched.
"""

from __future__ import annotations

import copy
import uuid
from typing import Any

CANCELLED_BEFORE_START = "cancelled_before_start"
_STARTED = frozenset({"in_progress", "paused", "complete", "completed"})
_CLOSED = frozenset({"deleted", "ended", "closed"})
_ATTEMPTS = 4


def _status(document: dict[str, Any], *, blob: bool = False) -> str:
    source = document.get("room") if blob else document
    return str((source or {}).get("status") or "").strip().lower() if isinstance(source, dict) else ""


def room_has_started(document: dict[str, Any] | None) -> bool:
    """True once any drafting has happened; a started draft is never cancelled from the lobby."""
    if not isinstance(document, dict):
        return False
    if _status(document) in _STARTED or _status(document, blob=True) in _STARTED:
        return True
    room = document.get("room") if isinstance(document.get("room"), dict) else {}
    try:
        picks = int(room.get("current_pick_index") or 0)
    except (TypeError, ValueError):
        picks = 0
    return bool(room.get("draft_board")) or picks > 0


def _room_code(session: Any) -> str:
    return str(session.get("active_shared_draft_room_code") or "").strip().upper()


def _load(session: Any, code: str) -> dict[str, Any] | None:
    from draft_room_shared_state import invalidate_shared_room_document_cache, load_shared_room

    invalidate_shared_room_document_cache(session, code)
    document = load_shared_room(code)
    return document if isinstance(document, dict) else None


def _queue_copy(session: Any) -> dict[str, Any]:
    from draft_state import DRAFT_QUEUE_KEY, DRAFT_WATCHLIST_FAVORITES_KEY, DRAFT_WATCHLIST_FOCUS_KEY

    keys = (DRAFT_QUEUE_KEY, DRAFT_WATCHLIST_FOCUS_KEY, DRAFT_WATCHLIST_FAVORITES_KEY)
    return {k: copy.deepcopy(session.get(k)) for k in keys if session.get(k) is not None}


def _leave_locally(session: Any, st: Any, *, code: str, draft_id: str, retire: bool, kept: dict[str, Any],
                   message: str) -> None:
    """Drop this session's pointers to the room and save, so a refresh or sign-in opens setup, not the lobby."""
    import live_draft_termination as term

    if retire:  # only a closed room: a guest may come back with the code
        term.persist_durable_tombstones(session, draft_id=draft_id, room_id=draft_id, room_code=code)
        try:
            from live_draft_resumable_slot import clear_resumable_live_draft_slot, resumable_slot_matches_draft

            if resumable_slot_matches_draft(session, draft_id=draft_id, room_code=code):
                clear_resumable_live_draft_slot(session)
        except ImportError:
            pass
    try:
        from live_draft_setup_mode import SETUP_MODE_SHARED, request_live_draft_setup_mode

        request_live_draft_setup_mode(session, SETUP_MODE_SHARED, persist=True, st=st)
    except Exception:
        pass
    term._mark_membership_left(session, code)
    term._clear_runtime_pointers(session, clear_queues=False)
    for key in ("live_draft_room", "live_draft_state"):
        session.pop(key, None)
    for key, value in kept.items():
        session[key] = value
    term.bump_live_draft_page_epoch(session)
    session[term.SUPPRESS_FRAGMENTS_KEY] = int(session.get(term.PAGE_FRAGMENT_EPOCH_KEY) or 1)
    session[term.DELETING_STATUS_KEY] = "done"
    session["_live_draft_force_setup_after_delete"] = True
    session["_live_draft_locally_dirty"] = True
    session.pop("_live_draft_controls_locked", None)
    term._clear_query_room_params(st)
    session[term.ENDED_NOTICE_KEY] = {"message": message, "ended_room_code": code, "operation": "lobby_exit"}
    save_without_room(session, st)


def save_without_room(session: Any, st: Any = None) -> None:
    """Save the account with "no room" written out, so the next sign-in does not bring the old room back."""
    session["_shared_lobby_exit_save"] = True  # only for this save (baseball_persistent_state)
    try:
        from baseball_persistent_state import force_save_baseball_state

        force_save_baseball_state(st if st is not None else type("S", (), {"session_state": session})(),
                                  reason="shared_lobby_exit")
    except Exception:
        pass
    finally:
        session.pop("_shared_lobby_exit_save", None)


def release_unusable_room(session: Any, *, st: Any = None) -> bool:
    """On the setup page: drop a remembered Shared room this account can no longer use — closed, or not started and
    without a seat for it. Such a leftover showed "Shared Draft Room created" and disabled Create. A room that cannot
    be read, has started, or still has this account's seat is left alone. True when one was dropped."""
    from draft_room_participant_state import ACTIVE_PARTICIPANT_ID_KEY, resolve_participant_id
    from shared_draft_permissions import is_canonical_commissioner

    code = _room_code(session)
    if not code or session.get("_shared_lobby_checked") == code:
        return False
    try:
        document = _load(session, code)
    except Exception:
        document = None
    if document is None:
        return False
    session["_shared_lobby_checked"] = code  # one read per room and session
    closed = _status(document) in _CLOSED
    if not closed:
        mine = {str(session.get(k) or "").strip().lower() for k in (ACTIVE_PARTICIPANT_ID_KEY, "_suite_auth_user_id")}
        mine |= {str(resolve_participant_id(session) or "").strip().lower()}
        mine.discard("")
        seats = {str(p).strip().lower() for p in (document.get("participants") or {})}
        if room_has_started(document) or is_canonical_commissioner(session, document) or not mine or mine & seats:
            return False
    _leave_locally(session, st, code=code, draft_id=str(document.get("draft_room_id") or "").strip(), retire=closed,
                   kept=_queue_copy(session),
                   message=f"Shared room {code} is closed. You can create or join another one." if closed else
                           f"You no longer have a seat in shared room {code}. You can rejoin with its code, or create "
                           "another room.")
    return True


def cancel_waiting_shared_room(session: Any, *, st: Any = None) -> dict[str, Any]:
    """Commissioner only: close a never-started Shared room for everyone. ``{"ok", "message"}``."""
    from draft_room_shared_state import bump_revision, get_shared_room_store
    from live_draft_termination import _utc_now_iso
    from shared_draft_permissions import is_canonical_commissioner

    code = _room_code(session)
    if not code:
        return {"ok": False, "message": "You are not in a shared draft room."}
    kept = _queue_copy(session)
    store = get_shared_room_store()
    for _ in range(_ATTEMPTS):
        try:
            document = _load(session, code)
        except Exception:
            document = None
        if document is None:
            return {"ok": False, "message": "The shared room could not be read, so nothing was changed. Try again."}
        draft_id = str(document.get("draft_room_id") or "").strip()
        if _status(document) not in _CLOSED:
            if not is_canonical_commissioner(session, document):
                return {"ok": False, "message": "Only the commissioner can cancel this room. You can leave it instead."}
            if room_has_started(document):
                return {"ok": False, "message": "The draft has already started, so the room was not cancelled."}
            revision = int(document.get("revision") or 0)
            marker = f"cancel-{uuid.uuid4().hex[:12]}"
            updated = bump_revision(copy.deepcopy(document))
            updated.update({"status": "deleted", "termination": CANCELLED_BEFORE_START, "terminated_at": _utc_now_iso(),
                            "deletion_generation": marker, "participants": {}, "joined_participants": {},
                            "team_claims": {}, "resume_rejoined": {}})
            if isinstance(updated.get("room"), dict):
                updated["room"]["status"] = "deleted"
            try:
                store.save_if_revision(updated, expected_revision=revision)
                # Read back: an empty reply is also what a write that matched no row returns.
                stored = _load(session, code)
            except Exception:
                stored = None
            if not stored or stored.get("deletion_generation") != marker:
                continue  # someone else saved first: check the room again
        _leave_locally(session, st, code=code, draft_id=draft_id, retire=True, kept=kept,
                       message=f"Shared room {code} was cancelled. No draft had started; your saved drafts, leagues "
                               "and queue are unchanged.")
        return {"ok": True, "message": "", "room_code": code}
    return {"ok": False, "message": "The room could not be cancelled just now. Nothing was changed; try again."}


def leave_waiting_shared_room(session: Any, *, st: Any = None) -> dict[str, Any]:
    """Guest: give up this seat in a never-started room; the room stays open for the others."""
    from draft_room_context import leave_shared_draft_room
    from draft_room_participant_state import ACTIVE_PARTICIPANT_ID_KEY, resolve_participant_id
    from shared_draft_permissions import is_canonical_commissioner

    code = _room_code(session)
    if not code:
        return {"ok": False, "message": "You are not in a shared draft room."}
    try:
        document = _load(session, code)
    except Exception:
        document = None
    if document is None:
        return {"ok": False, "message": "The shared room could not be read, so nothing was changed. Try again."}
    if is_canonical_commissioner(session, document):
        return {"ok": False, "message": "You are the commissioner: cancel the room instead of leaving it."}
    if room_has_started(document):
        return {"ok": False, "message": "The draft has already started. Use Leave Room on the draft screen."}
    kept = _queue_copy(session)
    draft_id = str(document.get("draft_room_id") or "").strip()
    pid = str(session.get(ACTIVE_PARTICIPANT_ID_KEY) or resolve_participant_id(session) or "").strip()
    leave_shared_draft_room(session)
    message = f"You left shared room {code}. Your queue and saved drafts are unchanged."
    try:
        stored = _load(session, code) or {}
        if pid and pid.lower() in {str(p).strip().lower() for p in (stored.get("participants") or {})}:
            message += " The room may still list you: ask the commissioner to check the lobby."
    except Exception:
        pass
    _leave_locally(session, st, code=code, draft_id=draft_id, retire=False, kept=kept, message=message)
    return {"ok": True, "message": "", "room_code": code}


EXIT_ERROR_KEY = "_shared_lobby_exit_error"


def _exit_on_confirm(session: Any, st: Any, action: Any, code: str) -> None:
    """Confirm's on_click: cancel or leave now, before the page runs again.

    It used to run in the next page run, and lost to the start countdown there: the lobby card, drawn above the exit
    buttons, started the draft at zero and the confirmed cancel was never reached (browser QA 2026-12-12: Cancel room
    confirmed 0.7 s before zero; the draft started and auto-picked to the end). A refusal (the draft started first) is
    shown on the next page."""
    if _room_code(session) != code:  # the prompt was for another room
        return
    result = action(session, st=st)
    if not result.get("ok"):
        session[EXIT_ERROR_KEY] = {"room_code": code,
                                   "message": str(result.get("message") or "That did not work. Nothing was changed.")}


def take_exit_error(session: Any) -> str:
    """The refusal of the last Cancel/Leave, once."""
    error = session.pop(EXIT_ERROR_KEY, None)
    return str(error.get("message") or "") if isinstance(error, dict) else ""


def render_waiting_lobby_exit(st: Any, session: Any) -> None:
    """Cancel (commissioner) or Leave (guest) for the waiting lobby; asks for confirmation first."""
    from live_draft_setup_ui import _is_room_host
    from ui_confirm import ICON_CANCEL, ICON_LEAVE, confirm_destructive_action

    code = _room_code(session)
    if not code:
        return
    error = take_exit_error(session)
    if error:
        st.error(error)
    if _is_room_host(session):
        confirm_destructive_action(
            st, key="shared_lobby_cancel", label="Cancel Shared Room", icon=ICON_CANCEL, confirm_label="Cancel room",
            warning=f"Cancel room {code} for everyone? No draft has started. Managers who joined return to setup. "
                    "Saved drafts and leagues are not affected.", target=code,
            on_confirm=lambda: _exit_on_confirm(session, st, cancel_waiting_shared_room, code))
    else:
        confirm_destructive_action(
            st, key="shared_lobby_leave", label="Leave Shared Room", icon=ICON_LEAVE, confirm_label="Leave room",
            warning=f"Leave room {code} and give up your team? The room stays open for the other managers, and you "
                    "can rejoin with the code.", target=code,
            on_confirm=lambda: _exit_on_confirm(session, st, leave_waiting_shared_room, code))
