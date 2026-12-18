"""Where a signed-out or misconfigured guest session may touch local disk.

Files under ``data/`` outside a per-session workspace folder are shared by every visitor of
a server. A guest must not read or write the ones that carry user data. This module hands
such code a private temporary folder instead: a random, unguessable token kept only in the
visitor's own browser session (never taken from a URL or anything the visitor chooses).
The folder lives in the system temp directory and is not shared, not restored after a
server restart, and not tied to any account.
"""

from __future__ import annotations

import secrets
import tempfile
from pathlib import Path
from typing import Any

TOKEN_KEY = "_suite_guest_tmp_token"
_ROOT_NAME = "suite_guest_tmp"
_APP_DATA = Path(__file__).resolve().parent / "data"


def _session(session_state: Any = None) -> Any:
    if session_state is not None:
        return session_state
    try:
        import streamlit as st  # noqa: WPS433

        return st.session_state
    except Exception:
        return None


def guest_session(session_state: Any = None) -> bool:
    """True for a signed-out visitor, or any visitor of a deployment with misconfigured sign-in."""
    try:
        from suite_auth import is_anonymous_guest  # noqa: WPS433

        return bool(is_anonymous_guest(_session(session_state)))
    except Exception:
        return True  # unknown caller: never assume the owner


def misconfigured_deployment() -> bool:
    try:
        from suite_storage_config import cloud_identity_misconfigured  # noqa: WPS433

        return bool(cloud_identity_misconfigured())
    except Exception:
        return True


def guest_temp_dir(session_state: Any = None, *, sub: str = "") -> Path:
    """This session's private temporary folder (created on demand).

    Without a browser session (a background thread) the folder is brand new and random, so
    nothing is shared and nothing persists.
    """
    ss = _session(session_state)
    token = ""
    try:
        token = str(ss.get(TOKEN_KEY) or "") if ss is not None else ""
        if not token and ss is not None:
            token = secrets.token_hex(16)
            ss[TOKEN_KEY] = token
    except Exception:
        token = ""
    if not token:
        token = "nosession_" + secrets.token_hex(16)
    path = Path(tempfile.gettempdir()) / _ROOT_NAME / token
    if sub:
        path = path / sub
    path.mkdir(parents=True, exist_ok=True)
    return path


def shared_dir(name: str, session_state: Any = None) -> Path:
    """``data/<name>`` for normal runs; this guest's private folder for a guest session."""
    if guest_session(session_state):
        return guest_temp_dir(session_state, sub=name)
    return _APP_DATA / name


def probe_dir(session_state: Any = None) -> Path:
    """Diagnostic output folder (``data/tb_probe``); private for guests."""
    return shared_dir("tb_probe", session_state)


def rooms_dir(session_state: Any = None) -> Path:
    """Local shared-room folder (``data/draft_rooms``); private when sign-in is misconfigured."""
    if misconfigured_deployment():
        return guest_temp_dir(session_state, sub="draft_rooms")
    return _APP_DATA / "draft_rooms"


def pools_dir(session_state: Any = None) -> Path:
    if misconfigured_deployment():
        return guest_temp_dir(session_state, sub="draft_room_local_pools")
    return _APP_DATA / "draft_room_local_pools"
