"""Synchronized pre-draft countdown for Shared Live Drafts (assignment Part 8).

The commissioner picks Immediately / 5 / 10 / 30 / 60 seconds. A delay stores one authoritative
``room["start_countdown"]`` in the shared room (a revision bump, so every manager's poll picks it
up), and every manager's lobby counts down to the same ``starts_at``. When it reaches zero the
commissioner's session runs the existing Start path (``start_prepared_shared_room`` via the lobby's
``on_start``) exactly once, so the pick-1 clock, pool and timer rules are unchanged.

* Authoritative: ``starts_at`` is server time (``time.time()`` in the app process); browsers only
  count down from the remaining seconds computed on the server, so browser clock skew can't matter.
* Cancelable: the commissioner clears it (another revision bump).
* Refresh-safe: it lives in the stored room; a refreshed lobby resumes the same countdown.
* Duplicate-Start-safe: scheduling while a countdown is live changes nothing; the start itself is the
  existing one, which only acts on a ``not_started`` room and is checked against the stored
  commissioner.
"""

from __future__ import annotations

import time
import uuid
from typing import Any

COUNTDOWN_KEY = "start_countdown"
OPTIONS: tuple[int, ...] = (0, 5, 10, 30, 60)
OPTION_LABELS = {0: "Immediately", 5: "In 5 seconds", 10: "In 10 seconds", 30: "In 30 seconds", 60: "In 60 seconds"}
# A countdown nobody started (commissioner gone) stops showing after this long past zero.
STALE_AFTER_SEC = 120.0
FIRED_KEY = "_shared_start_countdown_fired"
# The start at zero is one save; if someone else saved first (a guest leaving) it is tried again, a few times only.
RETRY_AFTER_SEC = 6.0
MAX_TRIES = 3


def countdown_state(room: dict[str, Any] | None, *, now: float | None = None) -> dict[str, Any] | None:
    """{starts_at, seconds, remaining, expired, id} for a not-started room with a countdown; else None."""
    if not isinstance(room, dict) or str(room.get("status") or "") != "not_started":
        return None
    raw = room.get(COUNTDOWN_KEY)
    if not isinstance(raw, dict):
        return None
    try:
        starts_at = float(raw.get("starts_at"))
    except (TypeError, ValueError):
        return None
    now = time.time() if now is None else float(now)
    remaining = starts_at - now
    if remaining < -STALE_AFTER_SEC:
        return None
    return {
        "id": str(raw.get("id") or ""),
        "starts_at": starts_at,
        "seconds": int(raw.get("seconds") or 0),
        "remaining": max(0.0, remaining),
        "expired": remaining <= 0,
        "scheduled_by": str(raw.get("scheduled_by") or ""),
    }


def _is_commissioner(session: dict[str, Any]) -> tuple[bool, str]:
    """Checked against the stored room (never a UI flag)."""
    try:
        from draft_room_shared_state import load_shared_room
        from live_draft_setup_mode import shared_room_code
        from shared_draft_permissions import session_may_use_commissioner_draft_controls
    except ImportError:
        return False, "Shared draft controls are unavailable."
    code = shared_room_code(session)
    if not code:
        return False, "Room code missing."
    document = load_shared_room(code)
    if not isinstance(document, dict):
        return False, "The shared room could not be loaded."
    if not session_may_use_commissioner_draft_controls(session, document=document):
        return False, "Only the commissioner can start this shared draft."
    return True, ""


def _commit(session: dict[str, Any], room: dict[str, Any]) -> tuple[bool, str]:
    try:
        from draft_room_context import commit_shared_room_state
    except ImportError:
        return False, "Shared draft storage is unavailable."
    ok, msg, _ = commit_shared_room_state(session, room, persist_reason="start_countdown")
    return bool(ok), str(msg or "")


def schedule_start_countdown(session: dict[str, Any], seconds: int, *, now: float | None = None
                             ) -> tuple[bool, str]:
    """Store the countdown for every manager. Seconds must be one of OPTIONS and > 0."""
    seconds = int(seconds)
    if seconds not in OPTIONS or seconds <= 0:
        return False, "Choose 5, 10, 30 or 60 seconds (or start immediately)."
    room = session.get("live_draft_room")
    if not isinstance(room, dict) or str(room.get("status") or "") != "not_started":
        return False, "This draft has already started."
    live = countdown_state(room, now=now)
    if live is not None and not live["expired"]:
        return True, "already_scheduled"  # a second Start press changes nothing
    ok, err = _is_commissioner(session)
    if not ok:
        return False, err
    try:
        from draft_room_participant_state import resolve_participant_id

        by = str(resolve_participant_id(session) or "")
    except ImportError:
        by = ""
    now = time.time() if now is None else float(now)
    room[COUNTDOWN_KEY] = {"id": uuid.uuid4().hex[:12], "starts_at": now + seconds, "seconds": seconds,
                           "scheduled_at": now, "scheduled_by": by}
    ok, msg = _commit(session, room)
    if not ok:
        room.pop(COUNTDOWN_KEY, None)
        return False, msg or "The countdown couldn't be saved. Try again."
    return True, ""


def cancel_start_countdown(session: dict[str, Any]) -> tuple[bool, str]:
    room = session.get("live_draft_room")
    if not isinstance(room, dict) or not isinstance(room.get(COUNTDOWN_KEY), dict):
        return True, ""
    if str(room.get("status") or "") != "not_started":
        return False, "The draft has already started."
    ok, err = _is_commissioner(session)
    if not ok:
        return False, err
    saved = room.pop(COUNTDOWN_KEY)
    ok, msg = _commit(session, room)
    if not ok:
        room[COUNTDOWN_KEY] = saved
        return False, msg or "Couldn't cancel the countdown. Try again."
    return True, ""


def should_fire_start(session: dict[str, Any], room: dict[str, Any] | None, *, is_host: bool,
                      now: float | None = None) -> bool:
    """True in the commissioner's session when the countdown has reached zero: once, and again every
    RETRY_AFTER_SEC (MAX_TRIES in all) while the stored room still has not started. The start itself only acts on a
    ``not_started`` room, so trying again can never start a draft twice."""
    state = countdown_state(room, now=now)
    if not is_host or state is None or not state["expired"]:
        return False
    now = time.time() if now is None else float(now)
    fired = session.get(FIRED_KEY)
    fired = fired if isinstance(fired, dict) and fired.get("id") == state["id"] else {"id": state["id"], "tries": 0, "at": 0.0}
    if fired["tries"] >= MAX_TRIES or (fired["tries"] and now - fired["at"] < RETRY_AFTER_SEC):
        return False
    session[FIRED_KEY] = {"id": state["id"], "tries": fired["tries"] + 1, "at": now}
    return True


def start_gave_up(session: dict[str, Any], room: dict[str, Any] | None, *, now: float | None = None) -> bool:
    """Every try was used and the room still has not started."""
    state, fired = countdown_state(room, now=now), session.get(FIRED_KEY)
    now = time.time() if now is None else float(now)
    return bool(state and state["expired"] and isinstance(fired, dict) and fired.get("id") == state["id"]
                and fired["tries"] >= MAX_TRIES and now - fired["at"] >= RETRY_AFTER_SEC)


def clear_countdown_on_start(room: dict[str, Any]) -> None:
    """The real start removes the countdown in the same write that sets in_progress."""
    if isinstance(room, dict):
        room.pop(COUNTDOWN_KEY, None)


def countdown_html(remaining_sec: float, *, label: str = "Draft starts in") -> str:
    """A self-contained ticking display. It counts down from the server's remaining seconds, so the
    viewer's own clock never matters; the server decides when the draft actually starts."""
    ms = int(max(0.0, remaining_sec) * 1000)
    return f"""
<div style="font-family:system-ui,sans-serif;text-align:center;padding:6px 0">
  <div style="font-size:13px;color:#555">{label}</div>
  <div id="cd" style="font-size:34px;font-weight:800;letter-spacing:1px">--</div>
</div>
<script>
(function() {{
  var end = Date.now() + {ms};
  function tick() {{
    var left = Math.max(0, Math.ceil((end - Date.now()) / 1000));
    document.getElementById("cd").textContent = left > 0 ? left + "s" : "Starting…";
    if (left > 0) setTimeout(tick, 200);
  }}
  tick();
}})();
</script>
"""
