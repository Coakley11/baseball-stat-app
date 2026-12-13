"""Two-step buttons for actions that permanently remove something (one convention app-wide).

The first tap only asks; the action runs on an explicit Confirm. Both steps are on_click
callbacks, which run exactly once per click, so a rerun can never repeat a confirmation. An
unanswered request lapses after two minutes so a stale prompt can never fire later.

The pending prompt is kept per browser session outside ``st.session_state``: in the full app a
flag set by the first tap's callback was gone again by the time the page rendered (browser run
2026-10-27, same session, no reload), so the prompt never appeared.
"""

from __future__ import annotations

import time
from typing import Any, Callable

# Colourful icons for destructive actions: the app-wide action mapping (action_icons).
from action_icons import CANCEL as _CANCEL_STEP, ICON_CANCEL, ICON_DELETE, ICON_LEAVE, ICON_RESET, WARNING as _WARNING

_LAPSE_SECONDS = 120.0
_MAX_SESSIONS = 500
# {browser session id: {key: (state "armed" | "fired", ts, target)}} — one browser session's
# prompts are invisible to every other session, and a prompt only fires for the target it asked about.
_PENDING: dict[str, dict[str, tuple[str, float, str]]] = {}
# Widget keys end in "_btn": page snapshots skip those (page_state._is_ephemeral_widget_key); a
# restored button value raises StreamlitValueAssignmentNotAllowedError.


def _session_id(st: Any) -> str:
    try:
        from streamlit.runtime.scriptrunner import get_script_run_ctx

        ctx = get_script_run_ctx()
        if ctx is not None and getattr(ctx, "session_id", ""):
            return str(ctx.session_id)
    except Exception:
        pass
    return f"obj:{id(st.session_state)}"


def _pending_for(st: Any) -> dict[str, tuple[str, float, str]]:
    sid = _session_id(st)
    pending = _PENDING.get(sid)
    if pending is None:
        if len(_PENDING) >= _MAX_SESSIONS:
            _PENDING.pop(next(iter(_PENDING)))
        pending = _PENDING[sid] = {}
    return pending


def _arm(pending: dict, key: str, target: str) -> None:
    pending[key] = ("armed", time.time(), target)


def _disarm(pending: dict, key: str) -> None:
    pending.pop(key, None)


def _fire(pending: dict, key: str, target: str) -> None:
    pending[key] = ("fired", time.time(), target)


def _fire_now(pending: dict, key: str, on_confirm: Callable[[], Any]) -> None:
    """Confirm with ``on_confirm``: the action runs in this click's callback, before any of the page runs again.

    Forgotten first, so the action runs at most once even if it fails or the run is interrupted."""
    pending.pop(key, None)
    on_confirm()


def confirm_destructive_action(
    st: Any,
    *,
    key: str,
    label: str,
    warning: str,
    confirm_label: str,
    icon: str = ICON_DELETE,
    help: str | None = None,
    use_container_width: bool = False,
    target: str = "",
    on_confirm: Callable[[], Any] | None = None,
) -> bool:
    """Render a destructive button; return True only on the run right after Confirm.

    ``target`` names what the action applies to (a draft id, room code, message id). A prompt
    answered for one target never fires for another: if the target changes while the prompt is
    open, the prompt is dropped. Callers still run their own permission checks when acting.

    ``on_confirm``: run the action inside the Confirm click's callback instead, and never return
    True. Use it when something drawn earlier on the page may act first on the next run: the
    Shared lobby's start countdown fired the draft at zero before a confirmed Cancel Shared Room
    was reached (browser QA 2026-12-12).
    """
    pending = _pending_for(st)
    target = str(target or "")
    state, at, armed_target = pending.get(key, ("", 0.0, ""))
    if state and (time.time() - at > _LAPSE_SECONDS or armed_target != target):
        pending.pop(key, None)
        state = ""
    if state == "fired":
        pending.pop(key, None)
        return True
    if state != "armed":
        st.button(label, key=f"{key}__ask_btn", icon=icon, help=help, use_container_width=use_container_width,
                  on_click=_arm, args=(pending, key, target))
        return False
    st.warning(warning, icon=_WARNING)
    yes_col, no_col = st.columns(2)
    yes_col.button(confirm_label, key=f"{key}__yes_btn", type="primary", icon=icon, use_container_width=True,
                   on_click=_fire if on_confirm is None else _fire_now,
                   args=(pending, key, target) if on_confirm is None else (pending, key, on_confirm))
    no_col.button("Cancel", key=f"{key}__no_btn", icon=_CANCEL_STEP, use_container_width=True,
                  on_click=_disarm, args=(pending, key))
    return False
