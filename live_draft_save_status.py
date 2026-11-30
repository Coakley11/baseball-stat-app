"""Cloud-save status for the Live Draft Room: saved / saving / not saved, with a Retry (owner request 2026-11-29).

Signed-in QA showed Live Draft picks silently staying on the device while every cloud save failed (timeouts, then
"stale" refusals). The user saw no sign of it until a refresh reopened the draft picks earlier.

The cloud save layer records, for every write that carries a Live Draft, either ``_live_draft_cloud_saved``
(draft id, pick count, time) or ``_live_draft_cloud_save_failed`` (reason, time). This module compares that with
the room on screen. Retry runs the normal Live Draft commit, so the write guards still apply: an older copy never
overwrites newer stored picks, and another device's newer save is never overwritten.
"""
from __future__ import annotations

import time
from typing import Any

SAVED_KEY = "_live_draft_cloud_saved"
FAILED_KEY = "_live_draft_cloud_save_failed"
RETRY_RESULT_KEY = "_live_draft_cloud_retry_result"

# Cloud "blocks" that are throttling, not failures: the next save carries the picks.
BENIGN_BLOCKS = frozenset({"autosave_throttled", "multiplayer_autosave_throttled", "low_egress_mode"})


def _board(blob: Any) -> list[Any]:
    board = blob.get("draft_board") if isinstance(blob, dict) else None
    return board if isinstance(board, list) else []


def record_cloud_saved(session: Any, state: Any) -> None:
    """Called after a confirmed cloud write: what the account now holds for the Live Draft."""
    try:
        lds = (state or {}).get("live_draft_state") if isinstance(state, dict) else None
        if not isinstance(lds, dict) or not lds.get("draft_room_id"):
            return
        session[SAVED_KEY] = {"draft_room_id": str(lds.get("draft_room_id")), "picks": len(_board(lds)),
                              "status": str(lds.get("status") or ""), "at": time.time()}
        session.pop(FAILED_KEY, None)
    except Exception:
        pass


def record_cloud_failed(session: Any, reason: str) -> None:
    try:
        if not reason or str(reason) in BENIGN_BLOCKS or session is None:
            return
        session[FAILED_KEY] = {"reason": str(reason)[:200], "at": time.time()}
    except Exception:
        pass


def friendly_reason(reason: str) -> str:
    r = str(reason or "").lower()
    if "stale" in r or "revision" in r:
        return "Another tab or device saved newer changes to your account."
    if "timeout" in r or "timed out" in r or "statement" in r or "(5" in r:
        return "Your account took too long to respond."
    if "read" in r and "fail" in r:
        return "Your account could not be reached."
    if "sign in" in r or "guest" in r or "auth" in r:
        return "You are not signed in."
    return "Your account could not be updated."


def _ago(ts: float) -> str:
    secs = max(0, int(time.time() - float(ts or 0)))
    if secs < 10:
        return "just now"
    if secs < 60:
        return f"{secs} s ago"
    return f"{secs // 60} min ago"


def save_status(session: Any, room: dict[str, Any] | None, *, cloud_enabled: bool, signed_in: bool) -> dict[str, Any]:
    """{"state": "saved" | "saving" | "failed" | "device" | "none", "message": str, "detail": str}"""
    if not isinstance(room, dict) or not room.get("draft_room_id"):
        return {"state": "none", "message": "", "detail": ""}
    if not cloud_enabled:
        return {"state": "device", "message": "Draft saved on this device.", "detail": ""}
    if not signed_in:
        return {"state": "device", "message": "Sign in to save this draft to your account.", "detail": ""}
    picks = len(_board(room))
    saved = session.get(SAVED_KEY) if hasattr(session, "get") else None
    failed = session.get(FAILED_KEY) if hasattr(session, "get") else None
    saved_ok = (isinstance(saved, dict) and saved.get("draft_room_id") == str(room.get("draft_room_id"))
                and int(saved.get("picks") or 0) >= picks)
    if saved_ok and not (isinstance(failed, dict) and float(failed.get("at") or 0) > float(saved.get("at") or 0)):
        label = "Completed draft saved to your account" if str(room.get("status")) == "complete" else "Saved to your account"
        return {"state": "saved", "message": f"{label} · {_ago(saved.get('at'))}", "detail": ""}
    if isinstance(failed, dict):
        return {"state": "failed",
                "message": "Not saved to your account yet — your latest picks are only on this device.",
                "detail": friendly_reason(failed.get("reason"))}
    return {"state": "saving", "message": "Saving your latest picks to your account…", "detail": ""}


def retry_cloud_save() -> None:
    """Retry button callback: the normal Live Draft commit (all write guards apply)."""
    try:
        import streamlit as st

        from live_draft_state import commit_live_draft_room

        room = st.session_state.get("live_draft_room")
        if not isinstance(room, dict):
            return
        trace = commit_live_draft_room(st, st.session_state, room, reason="manual_save")
        st.session_state[RETRY_RESULT_KEY] = {"ok": bool(trace.get("cloud")), "at": time.time()}
    except Exception as exc:  # never interrupt the draft
        try:
            import streamlit as st

            st.session_state[RETRY_RESULT_KEY] = {"ok": False, "error": type(exc).__name__, "at": time.time()}
        except Exception:
            pass


def render_save_status(st: Any, session: Any, room: dict[str, Any] | None) -> dict[str, Any]:
    """Always one keyed container (stable layout above the clock fragment); its contents follow the status."""
    try:
        from suite_storage_config import cloud_storage_enabled

        cloud_enabled = bool(cloud_storage_enabled())
    except Exception:
        cloud_enabled = False
    try:
        from suite_auth import is_auth_enabled, is_authenticated

        signed_in = (not is_auth_enabled()) or bool(is_authenticated(session))
    except Exception:
        signed_in = True
    status = save_status(session, room, cloud_enabled=cloud_enabled, signed_in=signed_in)
    with st.container(key="ldr-save-status"):
        state = status["state"]
        if state == "saved":
            st.caption(f"✅ {status['message']}")
        elif state == "saving":
            st.caption(f"⏳ {status['message']}")
        elif state == "device":
            st.caption(status["message"])
        elif state == "failed":
            st.warning(f"{status['message']} {status['detail']}")
            st.button("Retry save", key="ldr_cloud_save_retry", on_click=retry_cloud_save,
                      help="Saves your picks to your account again. It never overwrites newer picks saved from "
                           "another tab or device.")
    return status
