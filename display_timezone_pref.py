"""The viewer's display time zone preference (Account & Workspace → Time zone).

Display only: every stored time stays UTC, and Shared draft clocks, waiver processing and other deadlines run
on server time / the league's scheduling zone. Changing this never changes *when* anything happens.

Resolution (activity_time.display_timezone): saved preference > browser zone (st.context.timezone) > America/New_York.

Persistence: signed-in accounts keep the choice in their own user settings row (``baseball_display_prefs``,
scoped by user id like every suite settings row), loaded once per signed-in user. Signed out it lasts for the
session. Signing out or switching accounts never carries one account's choice into another's session.
"""

from __future__ import annotations

from typing import Any

from activity_time import (
    BROWSER_TIMEZONE_KEY,
    DEFAULT_TIMEZONE_NAME,
    USER_TIMEZONE_KEY,
    _zone,
    utc_now_iso,
    zone_label,
)

SETTINGS_APP = "baseball_display_prefs"
LOADED_FOR_KEY = "_user_timezone_loaded_for"
STATUS_KEY = "_user_timezone_save_status"
WIDGET_KEY = "account_display_timezone"
AUTOMATIC = ""

# Common North American zones first, then UTC. Any valid IANA zone already saved stays selectable.
TIMEZONE_CHOICES: tuple[tuple[str, str], ...] = (
    (AUTOMATIC, "Automatic (from this browser)"),
    ("America/New_York", "Eastern — New York"),
    ("America/Chicago", "Central — Chicago"),
    ("America/Denver", "Mountain — Denver"),
    ("America/Phoenix", "Mountain, no daylight saving — Phoenix"),
    ("America/Los_Angeles", "Pacific — Los Angeles"),
    ("America/Anchorage", "Alaska — Anchorage"),
    ("Pacific/Honolulu", "Hawaii — Honolulu"),
    ("America/Halifax", "Atlantic — Halifax"),
    ("America/Toronto", "Eastern — Toronto"),
    ("America/Vancouver", "Pacific — Vancouver"),
    ("UTC", "UTC"),
)

# Tests swap these to avoid real storage.
_TEST_STORE: dict[str, dict[str, Any]] | None = None


def install_test_store(store: dict[str, dict[str, Any]] | None) -> None:
    global _TEST_STORE
    _TEST_STORE = store


def valid_zone_name(name: Any) -> str:
    text = str(name or "").strip()
    return text if text and _zone(text) is not None else ""


def _user_id(session: Any) -> str:
    try:
        return str(session.get("_suite_auth_user_id") or "").strip()
    except Exception:
        return ""


def _load(uid: str) -> dict[str, Any]:
    if _TEST_STORE is not None:
        return dict(_TEST_STORE.get(uid) or {})
    from suite_account import load_settings

    return load_settings(SETTINGS_APP) or {}


def _save(uid: str, data: dict[str, Any]) -> None:
    if _TEST_STORE is not None:
        _TEST_STORE[uid] = dict(data)
        return
    from suite_account import save_settings

    save_settings(SETTINGS_APP, data)


def _account_ready(uid: str) -> bool:
    """The storage layer resolves the signed-in account (cloud QA tz-2: at the top of the run straight after
    sign-in it could not yet, and an empty read was taken as "no preference saved")."""
    if _TEST_STORE is not None:
        return bool(uid)
    try:
        from suite_user import get_account_user_id

        acct = str(get_account_user_id() or "")
        return bool(acct) and not acct.startswith("local:")
    except Exception:
        return False


def _diag(event: str, **extra: Any) -> None:
    try:
        import json
        import logging

        logging.getLogger("display_timezone").warning("TZPREF %s", json.dumps({"event": event, **extra}, default=str))
    except Exception:
        pass


def ensure_user_timezone_loaded(session: Any) -> None:
    """Once per signed-in user: apply their saved zone. On sign-out / account switch: drop the previous account's.
    Called at the top of every run and again once the workspace (and the account) is ready."""
    uid = _user_id(session)
    loaded_for = str(session.get(LOADED_FOR_KEY) or "")
    if uid == loaded_for:
        return
    if loaded_for:
        # A different account (or signed out): the previous account's choice must not leak into this session.
        session.pop(USER_TIMEZONE_KEY, None)
        session[LOADED_FOR_KEY] = ""
    if not uid:
        return
    if not _account_ready(uid):
        _diag("account_not_ready", uid=uid[:8])
        return  # try again later in this run / next run
    try:
        saved = valid_zone_name(_load(uid).get(USER_TIMEZONE_KEY))
    except Exception as exc:
        # Storage unavailable: fall back to the browser zone; retry on a later run.
        _diag("load_failed", uid=uid[:8], error=type(exc).__name__)
        return
    session[LOADED_FOR_KEY] = uid
    if saved:
        session[USER_TIMEZONE_KEY] = saved
    else:
        session.pop(USER_TIMEZONE_KEY, None)
    _diag("loaded", uid=uid[:8], zone=saved or "automatic")


def save_user_timezone(session: Any, name: Any) -> str:
    """Set (or clear, with AUTOMATIC) the display zone. Returns 'saved', 'session' (signed out) or 'error'."""
    zone = valid_zone_name(name)
    if zone:
        session[USER_TIMEZONE_KEY] = zone
    else:
        session.pop(USER_TIMEZONE_KEY, None)
    uid = _user_id(session)
    if not uid:
        return "session"
    try:
        _save(uid, {USER_TIMEZONE_KEY: zone, "updated_at": utc_now_iso()})
        session[LOADED_FOR_KEY] = uid
        return "saved"
    except Exception:
        return "error"


def _on_change(session: Any) -> None:
    session[STATUS_KEY] = save_user_timezone(session, session.get(WIDGET_KEY))


def render_timezone_preference(st: Any, session: Any) -> None:
    """Time zone selector for Account & Workspace."""
    current = valid_zone_name(session.get(USER_TIMEZONE_KEY))
    options = [value for value, _ in TIMEZONE_CHOICES]
    labels = dict(TIMEZONE_CHOICES)
    if current and current not in options:
        options.append(current)
        labels[current] = current
    if (session.get(WIDGET_KEY) or "") != current:
        # Keep the widget in step with the saved value (e.g. after sign-in loads it).
        session[WIDGET_KEY] = current
    st.selectbox(
        "Time zone",
        options,
        format_func=lambda v: labels.get(v, v),
        key=WIDGET_KEY,
        on_change=_on_change,
        args=(session,),
        help="How dates and times are shown to you. It never changes when a draft pick, waiver run or deadline happens.",
    )
    browser = valid_zone_name(session.get(BROWSER_TIMEZONE_KEY))
    shown = zone_label(session)
    detected = f" Your browser reports {browser}." if browser else f" Your browser didn't report a zone, so the default is {DEFAULT_TIMEZONE_NAME}."
    st.caption(f"Times are shown in **{shown}**.{detected if not current else ''}")
    status = session.pop(STATUS_KEY, "")
    if status == "session":
        st.caption("Kept for this session. Sign in to remember it on every device.")
    elif status == "error":
        st.caption("Couldn't save the time zone to your account; it applies for this session.")
