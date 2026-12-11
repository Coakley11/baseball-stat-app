"""Live Draft Room setup UI — draft mode selector and shared-room workflow."""

from __future__ import annotations

import action_icons as _icons

from typing import Any, Callable

from live_draft_setup_mode import (
    LIVE_DRAFT_SETUP_MODE_KEY,
    MODE_TRACE_KEY,
    SETUP_MODE_LABELS,
    SETUP_MODE_OPTIONS,
    SETUP_MODE_SHARED,
    SETUP_MODE_SOLO,
    can_start_live_draft,
    commit_live_draft_mode_from_widget,
    get_live_draft_setup_mode,
    is_shared_multiplayer_intent,
    is_solo_draft_mode,
    normalize_setup_mode,
    record_setup_mode_trace,
    seed_live_draft_setup_mode_before_widget,
    setup_is_read_only,
    shared_room_code,
    shared_room_ready_for_start,
)
from live_draft_team_ownership import (
    count_joined_teams,
    distinct_claimed_owner_count,
    format_team_claim_status,
    format_team_ownership_line,
    lookup_open_teams_for_code,
    team_claim_rows,
    waiting_participant_count,
)


def _mode_label(mode: str) -> str:
    if mode == SETUP_MODE_SHARED:
        return "Shared Multiplayer Draft Room"
    return "Solo Draft"


def render_live_draft_mode_selector(st: Any, session: dict[str, Any], *, disabled: bool = False) -> str:
    """Top-of-setup draft mode selector. Returns active mode.

    Canonical Streamlit key is ``live_draft_setup_mode`` (same as the preference key).
    Never assign that key after ``st.radio`` is created in the same run.
    """
    mode_at_entry = session.get(LIVE_DRAFT_SETUP_MODE_KEY)
    persisted_hint = ""
    try:
        from user_page_preferences import PAGE_KEY_LIVE_DRAFT_SETUP, get_user_page_preferences

        prefs = get_user_page_preferences(
            str(session.get("auth_user_id") or ""),
            str(session.get("_suite_active_workspace_id") or session.get("workspace_id") or ""),
            PAGE_KEY_LIVE_DRAFT_SETUP,
            session=session,
        ) or {}
        persisted_hint = str(prefs.get(LIVE_DRAFT_SETUP_MODE_KEY) or "")
    except ImportError:
        persisted_hint = ""

    seeded = seed_live_draft_setup_mode_before_widget(session)
    before_widget = session.get(LIVE_DRAFT_SETUP_MODE_KEY)
    record_setup_mode_trace(
        session,
        mode_at_page_entry=mode_at_entry,
        persisted_mode_loaded=persisted_hint or seeded,
        session_mode_before_widget=before_widget,
        overwrite_path="",
    )

    # Do not pass index when key is set — session state owns the selection.
    # Do not assign session[LIVE_DRAFT_SETUP_MODE_KEY] again after this call.
    selected = st.radio(
        "Draft Mode",
        list(SETUP_MODE_OPTIONS),
        format_func=lambda m: SETUP_MODE_LABELS.get(m, str(m)),
        key=LIVE_DRAFT_SETUP_MODE_KEY,
        disabled=disabled,
        help="Multiple team names alone does not make a draft multiplayer — choose Shared Multiplayer for a joinable room code.",
    )
    mode = normalize_setup_mode(selected)
    after_widget = session.get(LIVE_DRAFT_SETUP_MODE_KEY)
    committed = commit_live_draft_mode_from_widget(session, mode, st=st)
    record_setup_mode_trace(
        session,
        widget_result=selected,
        mode_after_widget=after_widget,
        value_saved_to_preferences=committed,
        session_mode_final=session.get(LIVE_DRAFT_SETUP_MODE_KEY),
    )

    try:
        from suite_workspace import can_show_developer_tools

        if can_show_developer_tools(st=st):
            trace = session.get(MODE_TRACE_KEY) or {}
            st.caption(
                "Draft Mode trace · "
                f"entry=`{trace.get('mode_at_page_entry')}` · "
                f"persisted=`{trace.get('persisted_mode_loaded')}` · "
                f"before_widget=`{trace.get('session_mode_before_widget')}` · "
                f"widget=`{trace.get('widget_result')}` · "
                f"after_widget=`{trace.get('mode_after_widget')}` · "
                f"saved=`{trace.get('value_saved_to_preferences')}` · "
                f"final=`{trace.get('session_mode_final')}`"
            )
    except ImportError:
        pass

    if mode == SETUP_MODE_SOLO:
        st.info(
            "**Solo draft:** you draft for your team. The other teams are simulated — when their clock "
            "runs out, Auto Pick drafts for them. No room code is created and no one else can join."
        )
    else:
        st.markdown(
            "**Shared multiplayer:** creates a 6-character room code so each manager can claim a team. "
            "Create the shared room before starting the draft."
        )
    return mode


def _shared_create_blocked(session: dict[str, Any]) -> tuple[bool, str]:
    """Return (disabled, help) when auth or an existing code blocks create."""
    try:
        from draft_room_membership import ensure_authenticated_for_shared_room, shared_room_requires_auth

        if shared_room_requires_auth():
            ok, msg = ensure_authenticated_for_shared_room(session, for_create=True)
            if not ok:
                return True, msg
    except ImportError:
        pass
    return False, ""


def should_render_shared_room_created_card(session: dict[str, Any]) -> bool:
    """Show the created-room card only for the current waiting lobby room."""
    code = str(shared_room_code(session) or "").strip().upper()
    if not code:
        return False
    try:
        from live_draft_termination import is_live_draft_permanently_retired

        if is_live_draft_permanently_retired(session, room_code=code):
            return False
    except ImportError:
        pass
    try:
        from live_draft_completion import is_live_draft_ended_tombstoned

        if is_live_draft_ended_tombstoned(session, room_code=code):
            return False
    except ImportError:
        pass
    room = session.get("live_draft_room")
    if not isinstance(room, dict):
        # Stale code without a room — clear and hide.
        try:
            from draft_room_shared_state import ACTIVE_SHARED_ROOM_CODE_KEY

            session.pop(ACTIVE_SHARED_ROOM_CODE_KEY, None)
        except ImportError:
            session.pop("active_shared_draft_room_code", None)
        return False
    status = str(room.get("status") or "").strip().lower()
    if status in ("ended", "closed", "deleted", "complete", "completed"):
        return False
    return status in ("waiting", "not_started", "in_progress", "paused")


def render_shared_multiplayer_setup(
    st: Any,
    session: dict[str, Any],
    *,
    team_names: list[str],
    room_status: str | None = None,
) -> None:
    """Shared-room create/join UI embedded in draft setup (not hidden in a side panel)."""
    if not is_shared_multiplayer_intent(session):
        return

    code = shared_room_code(session)
    show_created = should_render_shared_room_created_card(session)
    if code and not show_created:
        # Stale confirmation after delete/end — do not paint the card.
        code = ""
    auth_blocked, auth_help = _shared_create_blocked(session)
    with st.container(border=True):
        st.markdown("#### Shared Multiplayer Draft Room")
        if show_created and code:
            st.success("**Shared Draft Room created**")
            st.markdown(f"**Join code:** `{code}`")
            try:
                st.code(code, language=None)
            except TypeError:
                st.code(code)
            waiting = 0
            room = session.get("live_draft_room")
            if isinstance(room, dict):
                try:
                    from live_draft_presence import count_required_joined, format_participant_status_line

                    joined_n, total_n, prow = count_required_joined(session, room)
                    waiting = max(0, total_n - joined_n)
                    st.markdown(f"**Participants:** {joined_n} of {total_n} joined")
                    for row in prow:
                        st.markdown(f"- {format_participant_status_line(row)}")
                except ImportError:
                    waiting = waiting_participant_count(session, room)
                    for row in team_claim_rows(session, room):
                        st.markdown(f"- {format_team_claim_status(session, row)}")
            if waiting > 0:
                st.info(f"Waiting for **{waiting}** more participant{'s' if waiting != 1 else ''}")
            assigned = str(session.get("room_your_team") or "").strip()
            if assigned:
                st.caption(f"Commissioner team: **{assigned}**")
        else:
            st.warning(
                "Create the shared draft room before starting. Other managers need the room code to join."
            )
            if auth_blocked and auth_help:
                st.error(auth_help)

        host_team = str(session.get("live_draft_host_team_pick") or "").strip()
        valid_teams = [str(t).strip() for t in team_names if str(t).strip()]
        if valid_teams and not code:
            default_idx = valid_teams.index(host_team) if host_team in valid_teams else 0
            picked_team = st.selectbox(
                "I control",
                valid_teams,
                index=default_idx,
                key="live_draft_host_team_pick",
                help="Team you will draft for. Guests choose from the remaining teams when they join.",
            )
            session["room_your_team"] = picked_team

        create_disabled = bool(code) or str(room_status or "") == "in_progress" or auth_blocked
        try:
            from draft_ui import on_prepare_shared_draft_room
        except ImportError:
            on_prepare_shared_draft_room = None  # type: ignore[assignment,misc]
        st.button(
            "Create Shared Draft Room",
            type="primary",
            key="live_draft_prepare_shared_btn",
            disabled=create_disabled,
            help=auth_help or "Builds the draft room and generates a 6-character join code (draft has not started yet).",
            on_click=on_prepare_shared_draft_room,
            icon=_icons.START,
        )

        st.markdown("---")
        render_guest_join_with_team_claim(st, session)


def render_guest_join_with_team_claim(st: Any, session: dict[str, Any]) -> None:
    """Join flow: room code lookup, explicit team claim, then join."""
    st.markdown("**Join Shared Draft Room**")
    join_col1, join_col2 = st.columns([2, 1])
    with join_col1:
        code_input = st.text_input(
            "Enter code",
            key="live_draft_join_code_input",
            placeholder="ABC123",
            help="Enter the 6-character code from the host.",
        )
    code = str(code_input or session.get("live_draft_join_code_input") or "").strip().upper()
    open_teams: list[str] = []
    lookup_err = ""
    already_team = ""
    if len(code) >= 6:
        open_teams, lookup_err = lookup_open_teams_for_code(code, session=session)
        claim_diag = session.get("_draft_room_claim_diag")
        if isinstance(claim_diag, dict):
            already_team = str(claim_diag.get("already_joined_team") or "").strip()
        if not already_team and lookup_err and "already joined" in lookup_err.lower():
            # Parse "You already joined this room as Team B"
            marker = " as "
            idx = lookup_err.lower().rfind(marker)
            if idx >= 0:
                already_team = lookup_err[idx + len(marker) :].strip().rstrip(".")
    if already_team and len(code) >= 6:
        st.info(f"You are already joined as {already_team}")
    elif lookup_err and len(code) >= 6:
        st.caption(f"⚠ {lookup_err}")
    picked_team = ""
    if open_teams and not already_team:
        if len(open_teams) == 1:
            picked_team = open_teams[0]
            st.info(f"Only **{picked_team}** is open — you will join as that team.")
            session["live_draft_join_team_pick"] = picked_team
        else:
            default_idx = 0
            prev = str(session.get("live_draft_join_team_pick") or "").strip()
            if prev in open_teams:
                default_idx = open_teams.index(prev)
            picked_team = st.selectbox(
                "Which team are you?",
                open_teams,
                index=default_idx,
                key="live_draft_join_team_pick",
                help="Select one of the currently unclaimed teams.",
            )
    elif code and not already_team and not lookup_err:
        st.caption("Enter a valid 6-character code to see available teams.")
    with join_col2:
        st.markdown("<div style='height:28px'></div>", unsafe_allow_html=True)
        try:
            from draft_ui import on_join_shared_draft_from_setup
        except ImportError:
            on_join_shared_draft_from_setup = None  # type: ignore[assignment,misc]
        if already_team:
            st.button(
                "Re-enter Draft",
                key="live_draft_reenter_from_setup_btn",
                type="primary",
                on_click=on_join_shared_draft_from_setup,
                kwargs={
                    "requested_code": code,
                    "requested_team": already_team,
                    "selectbox_return_value": already_team,
                },
                icon=_icons.RESUME,
            )
        else:
            join_label = "Join Room"
            if len(open_teams) == 1 and picked_team:
                join_label = f"Join as {picked_team}"
            st.button(
                join_label,
                key="live_draft_join_from_setup_btn",
                type="primary",
                on_click=on_join_shared_draft_from_setup,
                kwargs={
                    "requested_code": code,
                    "requested_team": str(picked_team or "").strip(),
                    "selectbox_return_value": str(picked_team or "").strip(),
                },
                icon=_icons.JOIN_ROOM,
            )
    try:
        from draft_room_join_trace import (
            render_claim_availability_diagnostics,
            render_join_attempt_diagnostics,
            render_join_trace_panel,
            render_room_sync_diagnostics,
        )

        render_join_attempt_diagnostics(st, session)
        render_room_sync_diagnostics(st, session)
        render_claim_availability_diagnostics(st, session)
        render_join_trace_panel(st, session)
    except ImportError:
        pass


def _format_join_user_message(*, ok: bool, code: str, team: str, backend_msg: str) -> str:
    if ok:
        return str(backend_msg or f"Joined room {code} as {team}.")
    raw = str(backend_msg or "").strip()
    if not raw:
        return "Could not join room: unknown error."
    low = raw.lower()
    try:
        from draft_room_membership import ERR_TEAM_ALREADY_ASSIGNED
        from live_draft_team_ownership import ROOM_NOT_FOUND_MSG

        if raw == ROOM_NOT_FOUND_MSG or "not found for that code" in low or low == "room code not found":
            return "Room code not found"
        if raw == ERR_TEAM_ALREADY_ASSIGNED or "already claimed" in low or "already assigned" in low:
            return "Team is already claimed"
    except ImportError:
        pass
    if "no longer joinable" in low:
        return raw if raw.startswith("Room is no longer joinable") else f"Room is no longer joinable — {raw}"
    if "already joined" in low:
        return raw
    if "choose a team" in low:
        return "Choose a team before joining"
    if "no open" in low or "no teams are available" in low:
        return "No teams are available"
    if "could not be loaded" in low:
        return "Room data could not be loaded"
    if "unable to save participant" in low:
        return raw if raw.startswith("Unable to save") else f"Unable to save participant — {raw}"
    if "workspace" in low and "mismatch" in low:
        return "Workspace identity mismatch"
    if raw.startswith("Could not join room:"):
        return raw
    return f"Could not join room: {raw}"


def _resolve_requested_team_for_join(
    session: dict[str, Any],
    code: str,
    requested_team: str,
) -> tuple[str, bool, bool, str]:
    """Resolve team for join; single open team is a safe fallback. Returns (team, fallback_used, lookup_attempted, lookup_error)."""
    team = str(requested_team or "").strip()
    if team:
        return team, False, False, ""
    if not code:
        return "", False, False, ""
    open_teams, lookup_err = lookup_open_teams_for_code(code, session=session)
    if len(open_teams) == 1:
        return open_teams[0], True, True, str(lookup_err or "")
    return "", False, True, str(lookup_err or "")


def _record_join_validation_failure(
    session: dict[str, Any],
    *,
    code: str,
    requested_team: str,
    msg: str,
    room_lookup_attempted: bool = False,
    room_lookup_ok: bool = False,
    room_lookup_error: str = "",
) -> None:
    try:
        from draft_room_diagnostics import merge_join_flow_diagnostics

        merge_join_flow_diagnostics(
            session,
            join_code=code,
            captured_requested_team=requested_team,
            room_lookup_attempted=room_lookup_attempted,
            room_lookup_ok=room_lookup_ok,
            room_lookup_error=room_lookup_error,
            claim_attempted=False,
            claim_ok=False,
            claim_error=msg,
        )
    except ImportError:
        pass


def _record_join_flow_outcome(
    session: dict[str, Any],
    *,
    code: str,
    requested_team: str,
    ok: bool,
    msg: str,
    doc: dict[str, Any] | None,
    team_fallback_used: bool = False,
    room_lookup_attempted: bool = True,
) -> None:
    try:
        from draft_room_diagnostics import merge_join_flow_diagnostics
    except ImportError:
        return
    load_diag = session.get("_draft_room_join_load_diag")
    room_lookup_ok = False
    room_lookup_error = ""
    if isinstance(load_diag, dict):
        room_lookup_ok = bool(load_diag.get("found"))
        room_lookup_error = str(load_diag.get("reason") or load_diag.get("query_error") or "")
    joined_room_id = ""
    participant_write_ok = False
    participant_readback_ok = False
    if isinstance(doc, dict):
        room_blob = doc.get("room") if isinstance(doc.get("room"), dict) else {}
        joined_room_id = str(room_blob.get("draft_room_id") or doc.get("draft_room_id") or "")
        participant_write_ok = bool(doc.get("participants"))
        try:
            from draft_room_shared_state import get_shared_room_store

            reloaded = get_shared_room_store().load(code)
            if isinstance(reloaded, dict):
                participant_readback_ok = bool(reloaded.get("participants"))
                if not joined_room_id:
                    rb = reloaded.get("room") if isinstance(reloaded.get("room"), dict) else {}
                    joined_room_id = str(rb.get("draft_room_id") or reloaded.get("draft_room_id") or "")
        except ImportError:
            participant_readback_ok = participant_write_ok
    merge_join_flow_diagnostics(
        session,
        join_code=code,
        captured_requested_team=requested_team,
        team_fallback_used=team_fallback_used,
        room_lookup_attempted=room_lookup_attempted,
        room_lookup_ok=room_lookup_ok,
        room_lookup_error=room_lookup_error,
        claim_attempted=True,
        claim_ok=ok,
        claim_error="" if ok else msg,
        joined_room_id=joined_room_id,
        joined_as_team=requested_team if ok else "",
        participant_write_ok=participant_write_ok,
        participant_readback_ok=participant_readback_ok,
    )


def render_join_attempt_feedback(st: Any, session: dict[str, Any]) -> None:
    """Show join success/error in pre-draft setup (never silent)."""
    flash = session.pop("_draft_join_flash", None)
    if flash:
        st.success(str(flash))
    err = session.pop("_draft_join_error", None)
    if err:
        st.error(str(err))


def render_guest_join_from_setup(st: Any, session: dict[str, Any]) -> bool:
    """Process join-from-setup button. Returns True if rerun needed."""
    if not session.pop("_join_shared_draft_from_setup", None):
        return False
    code = str(
        session.pop("_join_requested_code", "")
        or session.get("live_draft_join_code_input")
        or ""
    ).strip().upper()
    captured_team = str(session.pop("_join_requested_team", "") or "").strip()
    selectbox_return = str(session.pop("_join_selectbox_return_value", "") or "").strip()
    session_widget = str(
        session.pop("_join_session_team_widget_value", "")
        or session.get("live_draft_join_team_pick")
        or ""
    ).strip()
    requested_team = str(captured_team or selectbox_return or session_widget or "").strip()
    team_fallback_used = False
    fallback_lookup_attempted = False
    fallback_lookup_error = ""
    if not requested_team and code:
        requested_team, team_fallback_used, fallback_lookup_attempted, fallback_lookup_error = (
            _resolve_requested_team_for_join(session, code, requested_team)
        )
    try:
        from draft_room_diagnostics import merge_join_flow_diagnostics

        merge_join_flow_diagnostics(
            session,
            join_attempted=True,
            join_code=code,
            requested_team=captured_team,
            selectbox_return_value=selectbox_return,
            session_team_widget_value=session_widget,
            captured_requested_team=requested_team,
            team_fallback_used=team_fallback_used,
            join_button_callback_count=int(session.get("_join_button_callback_count") or 0),
        )
    except ImportError:
        pass
    if not code:
        msg = "Enter a 6-character draft room code."
        session["_draft_join_error"] = msg
        _record_join_validation_failure(session, code=code, requested_team=requested_team, msg=msg)
        return False
    if not requested_team:
        msg = "Choose a team before joining."
        session["_draft_join_error"] = msg
        _record_join_validation_failure(
            session,
            code=code,
            requested_team=requested_team,
            msg=msg,
            room_lookup_attempted=fallback_lookup_attempted,
            room_lookup_ok=False,
            room_lookup_error=fallback_lookup_error,
        )
        return False
    try:
        from draft_room_context import join_shared_draft_room

        ok, msg, doc = join_shared_draft_room(session, code, requested_team=requested_team)
    except ImportError:
        msg = "Join is unavailable."
        session["_draft_join_error"] = msg
        _record_join_flow_outcome(
            session,
            code=code,
            requested_team=requested_team,
            ok=False,
            msg=msg,
            doc=None,
            team_fallback_used=team_fallback_used,
            room_lookup_attempted=True,
        )
        return False
    display = _format_join_user_message(ok=ok, code=code, team=requested_team, backend_msg=msg)
    _record_join_flow_outcome(
        session,
        code=code,
        requested_team=requested_team,
        ok=ok,
        msg=display,
        doc=doc,
        team_fallback_used=team_fallback_used,
        room_lookup_attempted=True,
    )
    if ok:
        # join_shared_draft_room + establish_shared_room_route_after_join pin Shared
        # lobby route; finalize force-saves workspace membership for refresh restore.
        try:
            from draft_ui_multiplayer import _finalize_successful_join

            _finalize_successful_join(session, display)
        except ImportError:
            session["_draft_join_flash"] = display
            try:
                from draft_room_context import establish_shared_room_route_after_join

                establish_shared_room_route_after_join(session)
            except ImportError:
                pass
            try:
                from baseball_persistent_state import force_save_baseball_state

                force_save_baseball_state(
                    type("S", (), {"session_state": session})(),
                    reason="shared_draft_join",
                )
            except ImportError:
                pass
        return True
    session["_draft_join_error"] = display
    # Keep structured failure details for Developer Mode + non-silent UI.
    diag = session.get("_draft_room_join_load_diag") or {}
    session.setdefault(
        "_draft_room_join_attempt_diag",
        {
            "entered_code": code,
            "normalized_code": code,
            "lookup_backend": diag.get("backend"),
            "lookup_fallback_used": diag.get("lookup_fallback_used"),
            "found": diag.get("found"),
            "reason": diag.get("reason"),
            "selected_team": requested_team,
            "invitation_required": False,
            "claim_result": display,
        },
    )
    return False


def _room_status_label(room: dict[str, Any]) -> str:
    status = str(room.get("status") or "").replace("_", " ").title()
    if status == "Not Started":
        return "Waiting to Start"
    return status or "—"


def _is_room_host(session: dict[str, Any]) -> bool:
    try:
        from draft_room_context import get_global_draft_context

        ctx = get_global_draft_context(session)
        return bool(ctx.get("is_room_host"))
    except ImportError:
        return False


def render_draft_information_panel(
    st: Any,
    session: dict[str, Any],
    room: dict[str, Any],
    *,
    on_clock_team: str = "",
    pick_label: str = "",
) -> None:
    """Compact room summary after shared room creation or during live draft."""
    code = shared_room_code(session)
    is_host = _is_room_host(session)
    # Commissioner team from room meta — ``config.your_team`` is the viewer's own team.
    host_team = str(
        (room.get("meta") or {}).get("commissioner_team")
        or (room.get("config") or {}).get("your_team")
        or session.get("room_your_team")
        or ""
    ).strip()
    joined, total = count_joined_teams(session, room)
    waiting = max(0, total - joined)
    status_txt = _room_status_label(room)
    mode = "Shared Multiplayer" if is_shared_multiplayer_intent(session, room=room) else "Solo Draft"

    with st.container(border=True):
        st.markdown("#### Draft Information")
        st.markdown(f"**Mode:** {mode}")
        if code:
            st.markdown("**Shared Draft Room created**")
            st.markdown(f"**Join code:** `{code}`")
            if waiting > 0:
                st.info(f"Waiting for **{waiting}** more participant{'s' if waiting != 1 else ''}")
        if is_host:
            st.markdown(f"**Commissioner:** {host_team or 'You'}")
        elif host_team:
            st.markdown(f"**Commissioner team:** {host_team}")
        st.markdown(f"**Teams joined:** {joined} of {total}")
        st.markdown(f"**Status:** {status_txt}")
        if pick_label:
            st.markdown(f"**{pick_label}**")
        if on_clock_team:
            st.markdown(f"**On the clock:** {on_clock_team}")

        st.markdown("**Team ownership**")
        for row in team_claim_rows(session, room):
            st.markdown(f"- {format_team_claim_status(session, row)}")
        try:
            from draft_room_join_trace import render_room_sync_diagnostics

            render_room_sync_diagnostics(st, session)
        except ImportError:
            pass

        action_col1, action_col2, action_col3 = st.columns(3)
        with action_col1:
            if code and st.button("Copy Join Code", key="live_draft_lobby_copy_code_btn", use_container_width=True, icon=_icons.COPY):
                session["_live_draft_join_code_copied"] = code
                st.success(f"Join code **{code}** — select the code above to copy.")
        with action_col2:
            if st.button("Refresh Lobby", key="live_draft_lobby_refresh_btn", use_container_width=True, icon=_icons.REFRESH):
                try:
                    from draft_room_context import sync_shared_draft_room
                    from draft_room_shared_state import invalidate_shared_room_document_cache

                    invalidate_shared_room_document_cache(session, code)
                    sync_shared_draft_room(session, force=True)
                except ImportError:
                    pass
                session["_live_draft_lobby_refresh"] = True
        with action_col3:
            from ui_confirm import ICON_CANCEL, confirm_destructive_action

            if is_host and confirm_destructive_action(
                st,
                key="live_draft_lobby_cancel_btn",
                label="Cancel Shared Room",
                icon=ICON_CANCEL,
                use_container_width=True,
                warning="You will leave this shared room and give up your team. Managers who joined stay in it.",
                confirm_label="Cancel room",
                target=str(shared_room_code(session) or ""),
            ):
                try:
                    from draft_room_context import leave_shared_draft_room

                    leave_shared_draft_room(session)
                    session.pop("live_draft_room", None)
                    session["_live_draft_lobby_left"] = True
                except ImportError:
                    pass
        if session.pop("_live_draft_join_code_copied", None):
            pass


def render_shared_draft_ready_card(
    st: Any,
    session: dict[str, Any],
    room: dict[str, Any],
    *,
    on_start: Callable[[], None] | None = None,
) -> None:
    """Prominent lobby card — host starts draft; guests wait."""
    if not is_shared_multiplayer_intent(session, room=room):
        return
    if str(room.get("status") or "") != "not_started":
        return

    code = shared_room_code(session)
    authority = None
    try:
        from draft_room_context import refresh_shared_lobby_authority

        authority = refresh_shared_lobby_authority(session, force_poll=True)
    except ImportError:
        authority = None
    try:
        from live_draft_presence import count_required_joined, format_participant_status_line

        joined, total, prow = count_required_joined(
            session, room, document=authority if isinstance(authority, dict) else None
        )
    except ImportError:
        joined, total = count_joined_teams(session, room)
        prow = []
    is_host = _is_room_host(session)
    start_disabled, start_help = start_button_disabled(session)

    with st.container(border=True):
        st.markdown("### Shared Draft Room Ready")
        if code:
            # Canonical room-code panel lives in render_live_draft_room_code_header.
            st.markdown(f"**Room Code:** `{code}`")
        else:
            st.error("Room code missing — recreate the shared room before inviting managers.")
        st.markdown(f"**Participants joined:** {joined} of {total}")
        if prow:
            for row in prow:
                st.markdown(f"- {format_participant_status_line(row)}")
        distinct = distinct_claimed_owner_count(
            session, room
        )

        if is_host and distinct < 2 and total >= 2:
            st.caption(
                f"**{distinct}** distinct owner(s) — need **2** before starting (Phase 1)."
            )

        countdown_room = room
        if isinstance(authority, dict) and isinstance(authority.get("room"), dict):
            countdown_room = authority["room"]  # the stored room: same countdown for every manager
        if _render_start_countdown(st, session, countdown_room, is_host=is_host, on_start=on_start):
            return
        if is_host:
            st.info(
                "Press **Start Live Draft** when all required participants have joined and claimed their teams."
            )
            delay = _start_delay_picker(st, session, disabled=start_disabled)
            st.button(
                "Start Live Draft",
                type="primary",
                key="live_draft_lobby_start_btn",
                disabled=start_disabled,
                help=start_help or None,
                on_click=on_start if not delay else _schedule_countdown_click,
                args=() if not delay else (session, delay),
                use_container_width=True,
                icon=_icons.START,
            )
            err = session.pop("_shared_start_countdown_error", "")
            if err:
                st.error(err)
        else:
            st.warning("Waiting for commissioner to start the draft.")
            if start_help:
                st.caption(start_help)


def _start_delay_picker(st: Any, session: dict[str, Any], *, disabled: bool) -> int:
    try:
        from shared_draft_start_countdown import OPTION_LABELS, OPTIONS
    except ImportError:
        return 0
    choice = st.selectbox("Start", OPTIONS, format_func=lambda v: OPTION_LABELS.get(v, str(v)),
                          key="live_draft_start_delay", disabled=disabled,
                          help="Every manager sees the same countdown; the draft starts when it reaches zero.")
    return int(choice or 0)


def _schedule_countdown_click(session: dict[str, Any], seconds: int) -> None:
    from shared_draft_start_countdown import schedule_start_countdown

    ok, msg = schedule_start_countdown(session, seconds)
    if not ok:
        session["_shared_start_countdown_error"] = msg


def _cancel_countdown_click(session: dict[str, Any]) -> None:
    from shared_draft_start_countdown import cancel_start_countdown

    ok, msg = cancel_start_countdown(session)
    if not ok:
        session["_shared_start_countdown_error"] = msg


def _render_start_countdown(st: Any, session: dict[str, Any], room: dict[str, Any], *, is_host: bool,
                            on_start: Callable[[], None] | None) -> bool:
    """The live countdown, if one is scheduled. True when it was drawn (no Start button then)."""
    try:
        from shared_draft_start_countdown import (
            cancel_start_countdown,
            countdown_html,
            countdown_state,
            should_fire_start,
            start_gave_up,
        )
    except ImportError:
        return False
    state = countdown_state(room)
    if state is None:
        return False
    if not state["expired"]:
        try:
            import streamlit.components.v1 as components

            components.html(countdown_html(state["remaining"]), height=78)
        except Exception:
            st.markdown(f"### Draft starts in {int(state['remaining']) + 1}s")
        if is_host:
            st.button("Cancel countdown", key="live_draft_cancel_countdown", on_click=_cancel_countdown_click,
                      args=(session,), use_container_width=True)
            err = session.pop("_shared_start_countdown_error", "")
            if err:
                st.error(err)
        else:
            st.caption("The commissioner started the countdown. The draft begins for everyone at zero.")
        _countdown_watch(st, session, room, is_host=is_host, on_start=on_start)
        return True
    if is_host and on_start is not None:
        blocked, why = start_button_disabled(session)
        if not blocked and start_gave_up(session, room):
            blocked, why = True, "the room kept changing. Press Start again."
        if blocked:  # e.g. a manager left during the countdown
            cancel_start_countdown(session)
            session["_shared_start_countdown_error"] = f"The draft did not start: {why or 'the room is not ready.'}"
            st.rerun()
        if should_fire_start(session, room, is_host=True):
            on_start()  # the existing Start path
            st.rerun()

        st.info("Starting the draft…")
        _retry_start_watch(st, session)
        return True
    st.info("Starting the draft — waiting for the commissioner's room…")
    return True


def _retry_start_watch(st: Any, session: dict[str, Any]) -> None:
    """Re-draw the lobby when the next try is due (a start that lost a race to another save)."""
    from shared_draft_start_countdown import FIRED_KEY, RETRY_AFTER_SEC

    due = float((session.get(FIRED_KEY) or {}).get("at") or 0) + RETRY_AFTER_SEC

    @st.fragment(run_every=1.0)
    def _tick() -> None:
        import time as _time

        if _time.time() >= due:
            st.rerun()

    _tick()


def _countdown_watch(st: Any, session: dict[str, Any], room: dict[str, Any], *, is_host: bool,
                     on_start: Callable[[], None] | None) -> None:
    """Re-draw the lobby when the countdown reaches zero (the browser display is cosmetic)."""
    try:
        from shared_draft_start_countdown import countdown_state
    except ImportError:
        return
    starts_at = float((countdown_state(room) or {}).get("starts_at") or 0)

    # One check when the countdown reaches zero, not one every second: a click on Cancel, Leave or chat that arrived while
    # a timed fragment run was in flight could be lost (browser QA 2026-12-10/11: Cancel room during a 60 s countdown
    # did not take, and the room started later). The visible countdown runs in the browser and needs no rerun.
    @st.fragment(run_every=countdown_check_interval(starts_at))
    def _tick() -> None:
        import time as _time

        if starts_at and _time.time() >= starts_at:
            st.rerun()  # full run: the card above now takes the expired branch

    _tick()


def countdown_check_interval(starts_at: float, now: float | None = None) -> float:
    """Seconds until the lobby should check again: at zero (plus a moment), never more often than every 0.5 s, and
    once a second after zero until the expired branch has taken over."""
    import time as _time

    remaining = float(starts_at or 0) - (_time.time() if now is None else float(now))
    if not starts_at or remaining <= 0:
        return 1.0
    return max(0.5, remaining + 0.2)


def render_solo_draft_ready_card(
    st: Any,
    session: dict[str, Any],
    room: dict[str, Any],
    *,
    on_start: Callable[[], None] | None = None,
) -> None:
    """Solo Ready lobby — draft interface loaded, Pick 1 clock not armed until Start Draft."""
    try:
        from live_draft_setup_mode import is_solo_lobby, start_prepared_solo_room
    except ImportError:
        return
    if not is_solo_lobby(session, room=room):
        return

    # Hard pre-Start invariants: no deadline, empty board, Pick 1 pending.
    try:
        from live_draft_ready_contract import enforce_prestart_invariants

        enforce_prestart_invariants(room, session)
        session["live_draft_room"] = room
    except ImportError:
        pass

    try:
        from live_draft_ready_contract import (
            PHASE_PREPARING,
            PHASE_READY,
            set_prestart_phase,
            solo_ready_contract,
        )

        contract = solo_ready_contract(room, session)
        # Build Pick-1 product snapshot *before* painting Start so the button can
        # enable on this ScriptRun (or the immediate rerun after prep finishes).
        if not contract.get("can_start"):
            set_prestart_phase(session, PHASE_PREPARING)
            session["_solo_needs_projection_player_grades"] = True
            session["_solo_deferred_pool_next_run"] = True
            snap: dict[str, Any] = {"ok": False, "reason": "not_run"}
            try:
                from live_draft_ready_prewarm import ensure_ready_pick1_product_snapshot

                snap = ensure_ready_pick1_product_snapshot(
                    session, session.get("live_draft_room") or room
                )
                session["_solo_ready_pool_warm"] = {
                    "ok": bool(snap.get("ok")),
                    "reason": str(snap.get("reason") or "")[:80],
                    "pick1_snapshot": {
                        "ok": bool(snap.get("ok")),
                        "timings_ms": dict(snap.get("timings_ms") or {}),
                    },
                }
                room = session.get("live_draft_room") or room
            except Exception as exc:
                session["_solo_ready_pool_warm"] = {
                    "ok": False,
                    "reason": f"snap_exc:{type(exc).__name__}:{exc}"[:120],
                }
                try:
                    from live_draft_ready_contract import ensure_ready_pool_warm

                    warm = ensure_ready_pool_warm(session, room)
                    session["_solo_ready_pool_warm"] = warm
                except Exception:
                    pass
            try:
                from pathlib import Path
                import json as _json
                import time as _time

                proof = {
                    "pick1_snapshot": snap if isinstance(snap, dict) else {},
                    "warm": dict(session.get("_solo_ready_pool_warm") or {}),
                    "ts": _time.time(),
                    "site": "ready_card_before_start_btn",
                }
                out = (
                    Path(__file__).resolve().parent
                    / "data"
                    / "tb_probe"
                    / "ready_pool_warm_proof.json"
                )
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_text(_json.dumps(proof, indent=2, default=str), encoding="utf-8")
            except Exception:
                pass
            # Re-evaluate after prep so Start can unlock on this paint.
            live_now = session.get("live_draft_room") or room
            contract = solo_ready_contract(live_now, session)
            if not contract.get("can_start") and isinstance(snap, dict) and snap.get("ok"):
                # Fingerprint race after pool attach — trust the just-built snapshot.
                try:
                    from live_draft_ready_prewarm import (
                        PICK1_READY_FLAG,
                        PICK1_SNAPSHOT_KEY,
                        pick1_snapshot_is_ready,
                    )

                    meta = session.get(PICK1_SNAPSHOT_KEY)
                    if isinstance(meta, dict):
                        meta = dict(meta)
                        meta["room_id"] = str((live_now or {}).get("draft_room_id") or meta.get("room_id") or "")
                        meta["ok"] = True
                        session[PICK1_SNAPSHOT_KEY] = meta
                    session[PICK1_READY_FLAG] = True
                    contract = dict(contract)
                    contract["can_start"] = True
                    contract["pick1_snapshot_ready"] = True
                    contract["ok"] = True
                    contract["phase"] = PHASE_READY
                    reasons = [r for r in (contract.get("reasons") or []) if r != "pick1_snapshot_pending"]
                    contract["reasons"] = reasons
                except Exception:
                    pass
            if contract.get("can_start"):
                session.pop("_solo_needs_projection_player_grades", None)
                session.pop("_solo_pick1_prep_fail_runs", None)
                set_prestart_phase(session, PHASE_READY)
            else:
                set_prestart_phase(session, PHASE_PREPARING)
            room = live_now if isinstance(live_now, dict) else room
        else:
            set_prestart_phase(session, PHASE_READY)
        session["_solo_ready_contract"] = contract
        try:
            from pathlib import Path
            import json as _json
            import time as _time

            _probe = {
                "can_start": bool(contract.get("can_start")),
                "pick1_snapshot_ready": bool(contract.get("pick1_snapshot_ready")),
                "pool_has_projections": bool(contract.get("pool_has_projections")),
                "reasons": list(contract.get("reasons") or []),
                "phase": str(contract.get("phase") or ""),
                "room_id": str((room or {}).get("draft_room_id") or ""),
                "pick_index": int((room or {}).get("current_pick_index") or 0),
                "board_len": len((room or {}).get("draft_board") or []),
                "ts": _time.time(),
            }
            try:
                from live_draft_ready_prewarm import PICK1_SNAPSHOT_KEY, pick1_snapshot_is_ready

                _snap = session.get(PICK1_SNAPSHOT_KEY)
                _probe["snap_ok"] = bool(isinstance(_snap, dict) and _snap.get("ok"))
                _probe["snap_room_id"] = str((_snap or {}).get("room_id") or "") if isinstance(_snap, dict) else ""
                _probe["is_ready_direct"] = bool(pick1_snapshot_is_ready(session, room))
            except Exception as _exc:
                _probe["snap_probe_err"] = f"{type(_exc).__name__}:{_exc}"[:80]
            (
                Path(__file__).resolve().parent
                / "data"
                / "tb_probe"
                / "solo_ready_contract_probe.json"
            ).write_text(_json.dumps(_probe, indent=2), encoding="utf-8")
        except Exception:
            pass
    except ImportError:
        contract = {
            "can_start": True,
            "pool_has_projections": True,
            "pick1_snapshot_ready": True,
            "timer_seconds": 60,
            "phase": "ready",
        }

    teams = [str(t) for t in (room.get("teams") or []) if str(t).strip()]
    pick_order = room.get("pick_order") or []
    total = len(pick_order)
    start_disabled, start_help = start_button_disabled(session)
    timer_sec = int(
        (room.get("config") or {}).get("timer_seconds")
        or contract.get("timer_seconds")
        or 60
    )
    projections_ready = bool(contract.get("pool_has_projections"))
    product_ready = bool(contract.get("can_start"))
    phase = str(contract.get("phase") or ("ready" if product_ready else "preparing"))
    if not product_ready:
        start_disabled = True
        if not projections_ready:
            start_help = "Getting your player rankings ready… Start Draft unlocks in a moment."
        else:
            start_help = "Preparing Pick 1 recommendations and draft tools… Start unlocks shortly."

    first_team = ""
    try:
        slot0 = pick_order[0] if isinstance(pick_order, list) and pick_order else None
        if isinstance(slot0, dict):
            first_team = str(slot0.get("Team") or "").strip()
    except Exception:
        first_team = ""

    # Warm the Solo live-clock component's registration while the timer is still
    # off. Streamlit serves a declared component's frontend only on its first use
    # per server process, which left the first on-clock paint with a keyed
    # container and no iframe child (~4.2s on a fresh process) and no reachable
    # fallback. The mount is inert (renders nothing, height 0, never ticks, never
    # emits an expire token), so it adds no clock and no deadline authority.
    try:
        from solo_live_clock_component import prewarm_solo_live_clock

        prewarm_solo_live_clock(
            st, str(room.get("draft_room_id") or room.get("draft_id") or "solo")
        )
    except ImportError:
        pass

    with st.container(border=True):
        if product_ready:
            st.markdown("### Your draft is ready")
            st.markdown(
                f"**{len(teams) or '—'} teams · {total or '—'} picks · "
                f"{timer_sec}-second clock**"
            )
            st.success(
                "Your draft board, recommendations, and player tools are ready. "
                f"The clock will start at **{timer_sec} seconds** when you press **Start Draft**."
            )
        else:
            st.markdown("### Preparing your draft")
            st.info(
                "Your draft room is set up. Preparing recommendations, team needs, "
                "and draft tools… Start Draft unlocks when everything is ready "
                "(the clock stays off)."
            )
            st.caption(
                f"{len(teams) or '—'} teams · {total or '—'} picks · {timer_sec}-second clock"
            )
        if start_help and not product_ready:
            st.caption(str(start_help))
        if first_team and product_ready:
            st.caption(f"First up after Start: **{first_team}** on the clock.")

        def _on_solo_start_draft() -> None:
            """on_click fires before ScriptRun body — survives Ready-chrome races."""
            # Guard: Streamlit may keep the callback registered while disabled flips.
            try:
                from live_draft_ready_prewarm import pick1_snapshot_is_ready
                from live_draft_ready_contract import solo_ready_contract as _src

                _live = session.get("live_draft_room") or room
                _ok = bool(_src(_live, session).get("can_start"))
                if not _ok and pick1_snapshot_is_ready(session, _live):
                    _ok = True
                if not _ok and session.get("_solo_pick1_product_ready"):
                    _ok = True
                if not _ok:
                    session["_solo_start_draft_blocked_click"] = True
                    return
            except Exception:
                pass
            session["_solo_start_draft_click_ts"] = __import__("time").time()
            session["_solo_start_draft_button_return"] = True
            _status_before = str(
                (session.get("live_draft_room") or room or {}).get("status") or ""
            )
            session["_solo_start_draft_widget"] = {
                "key": "live_draft_solo_lobby_start_btn",
                "clicked": True,
                "disabled": bool(start_disabled),
                "projections_ready": projections_ready,
                "timer_seconds": timer_sec,
                "room_status_before": _status_before,
                "scheduled_picks": total,
                "teams": len(teams),
                "via": "on_click",
            }
            try:
                prep = start_prepared_solo_room(session, st)
            except Exception as exc:
                prep = {"handled": False, "ok": False, "error": str(exc)}
            session["_solo_start_draft_result"] = {
                "ok": bool(prep.get("ok")),
                "handled": bool(prep.get("handled")),
                "error": str(prep.get("error") or "")[:160],
                "status_after": str(
                    (session.get("live_draft_room") or {}).get("status") or ""
                ),
            }
            try:
                from pathlib import Path
                import json as _json
                import time as _time

                proof = {
                    "st_button_start_draft": True,
                    "widget_key": "live_draft_solo_lobby_start_btn",
                    "via": "on_click",
                    "disabled_at_click": bool(start_disabled),
                    "projections_ready": projections_ready,
                    "timer_seconds": timer_sec,
                    "status_before": _status_before,
                    "status_after": str(
                        (session.get("live_draft_room") or {}).get("status") or ""
                    ),
                    "transition": dict(session.get("_solo_start_draft_transition") or {}),
                    "result": dict(session.get("_solo_start_draft_result") or {}),
                    "ts": _time.time(),
                }
                out = (
                    Path(__file__).resolve().parent
                    / "data"
                    / "tb_probe"
                    / "start_draft_click_proof.json"
                )
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_text(_json.dumps(proof, indent=2), encoding="utf-8")
                session["_solo_start_draft_proof_path"] = str(out)
            except Exception:
                pass
            if not prep.get("ok"):
                # Never fall back to the setup page's create handler (that re-ran setup and looked like
                # "Start Draft sent me back to setup"). Keep the Ready room and say why it didn't start.
                session["_solo_start_draft_error"] = start_failure_message(prep)
            session["_solo_start_draft_needs_rerun"] = True

        _start_err = session.pop("_solo_start_draft_error", None)
        if session.pop("_solo_start_draft_blocked_click", None) and not _start_err:
            _start_err = "The draft room is still being prepared. Start Draft will work as soon as it's ready."
        if _start_err:
            st.error(str(_start_err))
        # No help= tooltip: Streamlit clones a hidden primary button into the
        # tooltip hover target, and Playwright often clicks the invisible twin.
        # Prefer on_click (same as Shared Start Live Draft) so the click is
        # consumed even when ACTIVE_DRAFT chrome was racing the return value.
        st.button(
            "Start Draft",
            type="primary",
            key="live_draft_solo_lobby_start_btn",
            disabled=start_disabled,
            on_click=_on_solo_start_draft,
            use_container_width=True,
            icon=_icons.START,
        )
        session["_solo_start_draft_widget"] = dict(
            session.get("_solo_start_draft_widget")
            or {
                "key": "live_draft_solo_lobby_start_btn",
                "clicked": bool(session.get("_solo_start_draft_button_return")),
                "disabled": bool(start_disabled),
                "projections_ready": projections_ready,
                "timer_seconds": timer_sec,
                "room_status_before": str(room.get("status") or ""),
                "scheduled_picks": total,
                "teams": len(teams),
            }
        )
        if session.pop("_solo_start_draft_needs_rerun", None):
            try:
                st.rerun()
            except Exception:
                pass
            return

        # Still Preparing after pre-button prep — ask Streamlit for another quiet run.
        if not product_ready:
            fails = int(session.get("_solo_pick1_prep_fail_runs") or 0) + 1
            session["_solo_pick1_prep_fail_runs"] = fails
            if fails <= 8:
                try:
                    st.rerun()
                except Exception:
                    session["_live_draft_defer_full_rerun"] = True
            return


_START_REASON_TEXT = {
    "not_solo_ready_lobby": "This draft room isn't ready to start (it may have been changed in another tab). "
                            "Reload the page to see its current state.",
    "pick1_snapshot_pending": "Pick 1 recommendations are still loading.",
    "pool_missing": "The player pool hasn't loaded yet.",
    "no_teams": "The draft has no teams yet.",
    "no_pick_order": "The draft order isn't set yet.",
}


def start_failure_message(prep: dict[str, Any] | None) -> str:
    """Plain words for a Start Draft that did not start (never silent, never back to setup)."""
    err = str((prep or {}).get("error") or "").strip()
    if err.startswith("ready_contract:"):
        reasons = [r for r in err.split(":", 1)[1].split(",") if r]
        text = " ".join(_START_REASON_TEXT.get(r, "") for r in reasons).strip()
        return ("The draft didn't start yet. " + (text or "The room is still being prepared.")
                + " Your setup is kept; press Start Draft again in a moment.")
    if err in _START_REASON_TEXT:
        return _START_REASON_TEXT[err]
    return ("The draft didn't start" + (f" ({err[:120]})" if err else "") +
            ". Your setup is kept; press Start Draft again. If it keeps failing, use Save & Continue Later.")


def render_edit_setup_expander(
    st: Any,
    session: dict[str, Any],
    room: dict[str, Any],
    render_setup_fn: Callable[..., None],
    **setup_kwargs: Any,
) -> None:
    """Host-only collapsed setup editor before first pick."""
    if not _is_room_host(session):
        return
    if setup_is_read_only(room):
        st.caption("Draft setup is read-only after the first pick.")
        return
    with st.expander("Edit Draft Setup (host only)", expanded=False, icon=_icons.SETTINGS):
        render_setup_fn(st, session, **setup_kwargs)


def render_active_draft_mode_banner(st: Any, session: dict[str, Any], *, room: dict[str, Any]) -> None:
    """Compact mode banner during active or prepared draft."""
    if is_solo_draft_mode(session, room=room):
        teams = [str(t) for t in (room.get("teams") or []) if str(t).strip()]
        team_note = f" ({len(teams)} teams)" if len(teams) > 1 else ""
        st.caption(f"**Mode: Solo Draft** · You draft for your team; the others auto-pick{team_note} · No room code")
        return
    if is_shared_multiplayer_intent(session, room=room):
        code = shared_room_code(session)
        if code:
            st.caption(f"**Mode: Shared Multiplayer** · Room Code **{code}**")
        else:
            st.warning(
                "Shared multiplayer was selected but no room code is active. "
                "Could not create shared room — this draft cannot be joined by others."
            )


def start_button_disabled(session: dict[str, Any]) -> tuple[bool, str]:
    try:
        from suite_auth import auth_session_complete, is_auth_enabled

        if is_auth_enabled() and not auth_session_complete(session):
            if session.get("_suite_auth_last_restore_attempted") and not session.get("_suite_auth_last_restore_ok"):
                return True, "Sign in to start a live draft."
            load_reason = str(session.get("_suite_browser_auth_load_reason") or "").strip()
            if load_reason == "token_record_missing":
                return True, "Sign in to start a live draft (no saved credentials for this browser link)."
            if load_reason in ("token_record_incomplete", "suite_sid_missing", "url_restore_disabled"):
                return True, "Sign in to start a live draft."
            return True, "Restoring your sign-in before you can start…"
    except ImportError:
        pass
    # Resumable slot present: allow Start so Replace confirmation can arm a fresh create
    # even when Shared mode has no active room code after Save & Continue Later.
    try:
        from live_draft_resumable_slot import get_resumable_live_draft_slot

        if get_resumable_live_draft_slot(session):
            return False, ""
    except ImportError:
        pass
    ok, reason = can_start_live_draft(session)
    return not ok, reason


def render_lobby_status_panel(
    st: Any,
    session: dict[str, Any],
    room: dict[str, Any],
) -> None:
    """Cleaner lobby join status with checkmarks and ready state."""
    if not is_shared_multiplayer_intent(session, room=room):
        return
    if str(room.get("status") or "") != "not_started":
        return
    authority = None
    try:
        from draft_room_context import refresh_shared_lobby_authority

        authority = refresh_shared_lobby_authority(session, force_poll=True)
    except ImportError:
        authority = None
    rows = team_claim_rows(
        session, room, document=authority if isinstance(authority, dict) else None
    )
    joined_lines: list[str] = []
    waiting_lines: list[str] = []
    for row in rows:
        team = str(row.get("team") or "").strip()
        if row.get("claimed"):
            line = format_team_claim_status(session, row)
            joined_lines.append(f"✓ {line}")
        else:
            waiting_lines.append(team)
    with st.container(border=True):
        st.markdown("#### Lobby Status")
        code = shared_room_code(session)
        if code:
            st.markdown(f"**Room Code:** `{code}`")
        for line in joined_lines:
            st.markdown(line)
        st.markdown("**Waiting:**")
        if waiting_lines:
            for team in waiting_lines:
                st.markdown(f"- {team}")
        else:
            st.markdown("None")
        joined, total = count_joined_teams(session, room)
        if joined >= total and total > 0:
            st.success("Ready to Start")
        diag = session.get("_shared_lobby_sync_diag")
        show_diag = isinstance(diag, dict)
        if show_diag:
            try:
                from draft_room_join_trace import join_trace_visible

                show_diag = join_trace_visible(session)
            except ImportError:
                show_diag = bool(session.get("developer_mode"))
        if show_diag and isinstance(diag, dict):
            with st.expander("Lobby sync diagnostics (Developer Mode)", expanded=True):
                for key in (
                    "entered_room_code",
                    "canonical_room_id",
                    "shared_document_storage_key",
                    "room_revision",
                    "configured_teams",
                    "required_human_teams",
                    "raw_participants",
                    "joined_participants",
                    "raw_team_claims",
                    "canonicalized_claims",
                    "current_account_participant_id",
                    "claimed_team",
                    "last_shared_document_update",
                    "participants_joined",
                    "participants_required",
                ):
                    st.text(f"{key}: {diag.get(key)}")


def render_draft_status_summary_card(
    st: Any,
    session: dict[str, Any],
    room: dict[str, Any],
    *,
    on_clock_team: str = "",
    pick_label: str = "",
    round_no: str = "",
) -> None:
    """Compact commissioner / room summary — room code, managers, draft status."""
    code = shared_room_code(session)
    is_host = _is_room_host(session)
    # ``config.your_team`` is the *viewer's* team on a guest session, which labelled
    # the guest as commissioner. The room meta records the commissioner's team.
    host_team = str(
        (room.get("meta") or {}).get("commissioner_team")
        or (room.get("config") or {}).get("your_team")
        or session.get("room_your_team")
        or ""
    ).strip()
    joined, total = count_joined_teams(session, room)
    status_txt = _room_status_label(room)
    commissioner_label = "You" if is_host else "Host"
    try:
        from live_draft_ux import format_participant_identity

        commissioner_line = format_participant_identity(
            commissioner_label,
            role="Commissioner",
            team=host_team,
        )
    except ImportError:
        commissioner_line = f"**Commissioner:** {commissioner_label}"

    show_pick_clock = str(room.get("status") or "").strip() in {"in_progress", "paused", "complete"}
    if not show_pick_clock:
        on_clock_team = ""
        pick_label = ""
        round_no = ""

    with st.container(border=True):
        st.markdown("#### Draft Status Summary")
        if code:
            # Canonical room-code panel is rendered once by the waiting/active header.
            st.markdown(f"**Room Code:** `{code}`")
        else:
            st.warning("Room code missing for this shared draft.")
        st.markdown(f"**{commissioner_line}**")
        if pick_label:
            st.markdown(f"**Current Pick:** {pick_label}")
        if round_no:
            st.markdown(f"**Current Round:** {round_no}")
        st.markdown(f"**Draft Status:** {status_txt}")
        st.markdown(f"**Connected Managers:** {joined} of {total}")
        if on_clock_team and str(on_clock_team) not in {"", "—"}:
            st.markdown(f"**On the Clock:** {on_clock_team}")
        st.markdown("**Claimed Teams**")
        for row in team_claim_rows(session, room):
            st.markdown(f"- {format_team_claim_status(session, row)}")
