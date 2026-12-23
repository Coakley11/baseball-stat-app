"""Live Draft Room setup mode — solo vs shared multiplayer."""

from __future__ import annotations

from typing import Any

LIVE_DRAFT_SETUP_MODE_KEY = "live_draft_setup_mode"
# Durable preference for the *next* setup form (alias of the setup-mode key).
PREFERRED_NEXT_DRAFT_MODE_KEY = "preferred_next_draft_mode"
SETUP_MODE_SOLO = "solo"
SETUP_MODE_SHARED = "shared_multiplayer"
DRAFT_SETUP_MODE_CONFIG_KEY = "draft_setup_mode"
LAST_PERSISTED_SETUP_MODE_KEY = "_live_draft_setup_mode_last_persisted"
MODE_TRACE_KEY = "_live_draft_setup_mode_trace"
ACTIVE_MODE_RESOLVE_KEY = "_active_live_draft_mode_resolve"
# Programmatic mode change after st.radio — applied next run before the widget binds.
PENDING_LIVE_DRAFT_SETUP_MODE_KEY = "_pending_live_draft_setup_mode"
# True after Draft Mode radio is created in this Streamlit run.
WIDGET_MODE_LOCKED_KEY = "_live_draft_setup_mode_widget_locked"
# Legacy competing Streamlit radio key — never write/read this for mode again.
LEGACY_MODE_RADIO_LABEL_KEY = "_live_draft_mode_radio_label"

SETUP_MODE_OPTIONS = (SETUP_MODE_SOLO, SETUP_MODE_SHARED)
SETUP_MODE_LABELS = {
    SETUP_MODE_SOLO: "Solo Draft — you draft for your team; the other teams auto-pick (no room code)",
    SETUP_MODE_SHARED: "Shared Multiplayer Draft Room — room code, other users join",
}

_ACTIVE_ROOM_STATUSES = frozenset({"waiting", "not_started", "in_progress", "paused"})


def normalize_setup_mode(mode: str | None) -> str:
    raw = str(mode or "").strip().lower()
    if raw in (SETUP_MODE_SHARED, "multiplayer", "shared"):
        return SETUP_MODE_SHARED
    if "shared" in raw and "multiplayer" in raw:
        return SETUP_MODE_SHARED
    if raw.startswith("shared"):
        return SETUP_MODE_SHARED
    return SETUP_MODE_SOLO


def get_preferred_next_draft_mode(session: dict[str, Any]) -> str:
    """Saved/setup preference for creating the *next* draft.

    Distinct from ``active_room_mode`` — only controls the next setup form.
    Must not relabel an already-active Shared Multiplayer room.
    """
    for key in (PREFERRED_NEXT_DRAFT_MODE_KEY, LIVE_DRAFT_SETUP_MODE_KEY):
        session_mode = session.get(key)
        if str(session_mode or "").strip():
            return normalize_setup_mode(session_mode)
    try:
        from user_page_preferences import (
            PAGE_KEY_LIVE_DRAFT_SETUP,
            get_user_page_preferences,
        )

        uid = str(session.get("auth_user_id") or "").strip()
        wid = str(
            session.get("_suite_active_workspace_id")
            or session.get("_suite_owned_workspace_id")
            or session.get("workspace_id")
            or ""
        ).strip()
        prefs = get_user_page_preferences(uid, wid, PAGE_KEY_LIVE_DRAFT_SETUP, session=session)
        if isinstance(prefs, dict):
            for key in (PREFERRED_NEXT_DRAFT_MODE_KEY, LIVE_DRAFT_SETUP_MODE_KEY):
                if str(prefs.get(key) or "").strip():
                    return normalize_setup_mode(prefs.get(key))
    except Exception:
        pass
    return SETUP_MODE_SOLO


def get_live_draft_setup_mode(session: dict[str, Any], *, room: dict[str, Any] | None = None) -> str:
    """Setup-widget / preferred-next mode (not the active-room classifier).

    For Solo vs Shared labeling of an *active* room, use
    ``resolve_active_live_draft_mode`` / ``is_solo_draft_mode``.
    """
    del room  # preferred-next ignores leftover room stamps (avoids snap-back in the radio)
    return get_preferred_next_draft_mode(session)


def _document_room_status(document: dict[str, Any] | None) -> str:
    if not isinstance(document, dict):
        return ""
    status = str(document.get("status") or "").strip()
    if status:
        return status
    room_blob = document.get("room")
    if isinstance(room_blob, dict):
        return str(room_blob.get("status") or "").strip()
    return ""


def _document_room_code(document: dict[str, Any] | None) -> str:
    if not isinstance(document, dict):
        return ""
    code = str(document.get("room_code") or "").strip().upper()
    if code:
        return code
    room_blob = document.get("room")
    if isinstance(room_blob, dict):
        return str(room_blob.get("room_code") or (room_blob.get("config") or {}).get("room_code") or "").strip().upper()
    return ""


def _document_setup_mode(document: dict[str, Any] | None) -> str:
    if not isinstance(document, dict):
        return ""
    raw = str(document.get("mode") or document.get("draft_setup_mode") or "").strip()
    if raw:
        return normalize_setup_mode(raw)
    room_blob = document.get("room") if isinstance(document.get("room"), dict) else {}
    cfg = dict(room_blob.get("config") or {}) if room_blob else {}
    stored = str(cfg.get(DRAFT_SETUP_MODE_CONFIG_KEY) or "").strip()
    return normalize_setup_mode(stored) if stored else ""


def resolve_active_live_draft_mode(
    session: dict[str, Any],
    *,
    authoritative_room: dict[str, Any] | None = None,
    document: dict[str, Any] | None = None,
    room: dict[str, Any] | None = None,
    runtime_state: dict[str, Any] | None = None,
    saved_preferences: str | None = None,
) -> dict[str, Any]:
    """Canonical Solo vs Shared for the *active* Live Draft context.

    Precedence:
    1. Authoritative shared-room document (active status / participants / claims)
    2. Active shared-room membership / room code
    3. Runtime room stamp when shared
    4. Saved setup preference only when no shared room is active
    """
    del runtime_state  # reserved; session + room cover current runtime
    live = room if isinstance(room, dict) else session.get("live_draft_room")
    doc = document if isinstance(document, dict) else None
    if doc is None and isinstance(authoritative_room, dict):
        doc = authoritative_room
    if doc is None:
        auth = session.get("_shared_lobby_authority_doc")
        if isinstance(auth, dict):
            doc = auth

    code = ""
    try:
        from draft_room_context import resolve_shared_room_code

        code = str(resolve_shared_room_code(session) or "").strip().upper()
    except ImportError:
        code = str(session.get("active_shared_draft_room_code") or "").strip().upper()
    if not code:
        code = _document_room_code(doc)
    if not code and isinstance(live, dict):
        code = str(
            live.get("room_code")
            or (live.get("config") or {}).get("room_code")
            or ""
        ).strip().upper()

    preferred = (
        normalize_setup_mode(saved_preferences)
        if saved_preferences is not None
        else get_preferred_next_draft_mode(session)
    )

    doc_status = _document_room_status(doc)
    doc_mode = _document_setup_mode(doc)
    participants = dict(doc.get("participants") or {}) if isinstance(doc, dict) else {}
    joined = dict(doc.get("joined_participants") or {}) if isinstance(doc, dict) else {}
    participant_count = len(participants) or len(joined)

    live_status = str(live.get("status") or "").strip() if isinstance(live, dict) else ""
    live_cfg = dict(live.get("config") or {}) if isinstance(live, dict) else {}
    live_mode = normalize_setup_mode(live_cfg.get(DRAFT_SETUP_MODE_CONFIG_KEY)) if live_cfg.get(DRAFT_SETUP_MODE_CONFIG_KEY) else ""

    mode = preferred
    source = "preferred_next_draft_mode"

    if isinstance(doc, dict) and (
        doc_status in _ACTIVE_ROOM_STATUSES
        or participant_count >= 1
        or bool(code)
        or doc_mode == SETUP_MODE_SHARED
    ):
        mode = SETUP_MODE_SHARED
        source = "authoritative_shared_room"
        if not code:
            code = _document_room_code(doc)
    elif code:
        mode = SETUP_MODE_SHARED
        source = "active_room_code"
    elif isinstance(live, dict) and live_status in _ACTIVE_ROOM_STATUSES:
        if live_mode == SETUP_MODE_SHARED or bool(
            live.get("room_code") or live_cfg.get("room_code")
        ):
            mode = SETUP_MODE_SHARED
            source = "runtime_room_stamp"
            if not code:
                code = str(live.get("room_code") or live_cfg.get("room_code") or "").strip().upper()
        elif live_mode == SETUP_MODE_SOLO:
            # Orphan not_started Solo rooms must not hide Shared create / sticky Shared prefs.
            if live_status == "not_started" and not code and preferred == SETUP_MODE_SHARED:
                mode = preferred
                source = "preferred_next_over_orphan_solo"
            else:
                mode = SETUP_MODE_SOLO
                source = "runtime_solo_stamp"
        else:
            mode = preferred
            source = "preferred_next_draft_mode"
    elif isinstance(live, dict) and live_status in ("complete", "completed"):
        # Natural Draft Complete must keep Solo vs Shared identity for banners.
        # ``complete`` is intentionally outside _ACTIVE_ROOM_STATUSES (not "in play"),
        # but dropping the room stamp here made refresh show Shared ended copy on Solo.
        if live_mode == SETUP_MODE_SOLO and not code:
            mode = SETUP_MODE_SOLO
            source = "runtime_solo_complete_stamp"
        elif live_mode == SETUP_MODE_SHARED or bool(code) or bool(
            live.get("room_code") or live_cfg.get("room_code")
        ):
            mode = SETUP_MODE_SHARED
            source = "runtime_shared_complete_stamp"
            if not code:
                code = str(live.get("room_code") or live_cfg.get("room_code") or "").strip().upper()
        else:
            mode = preferred
            source = "preferred_next_draft_mode"
    else:
        mode = preferred
        source = "preferred_next_draft_mode"

    # Repair dropped room identity when shared is active.
    if mode == SETUP_MODE_SHARED and code:
        try:
            from draft_room_shared_state import ACTIVE_SHARED_ROOM_CODE_KEY

            if not str(session.get(ACTIVE_SHARED_ROOM_CODE_KEY) or "").strip():
                session[ACTIVE_SHARED_ROOM_CODE_KEY] = code
        except ImportError:
            if not str(session.get("active_shared_draft_room_code") or "").strip():
                session["active_shared_draft_room_code"] = code

    result = {
        "mode": mode,
        "is_shared": mode == SETUP_MODE_SHARED,
        "is_solo": mode == SETUP_MODE_SOLO,
        "room_code": code,
        "source": source,
        "preferred_next_draft_mode": preferred,
        "document_status": doc_status,
        "live_status": live_status,
        "participant_count": participant_count,
    }
    session[ACTIVE_MODE_RESOLVE_KEY] = dict(result)
    return result


def is_solo_draft_mode(session: dict[str, Any], *, room: dict[str, Any] | None = None) -> bool:
    return bool(resolve_active_live_draft_mode(session, room=room).get("is_solo"))


def is_shared_multiplayer_intent(session: dict[str, Any], *, room: dict[str, Any] | None = None) -> bool:
    """True when the *active* Live Draft context is Shared Multiplayer.

    Named historically for setup intent; now follows active-room precedence so a
    leftover Solo preference cannot relabel an active shared room.
    """
    return bool(resolve_active_live_draft_mode(session, room=room).get("is_shared"))


def _stamp_room_setup_mode(session: dict[str, Any], normalized: str) -> None:
    room = session.get("live_draft_room")
    if not isinstance(room, dict):
        return
    status = str(room.get("status") or "").strip()
    if status not in ("", "not_started", "in_progress", "paused"):
        return
    cfg = dict(room.get("config") or {})
    current = str(cfg.get(DRAFT_SETUP_MODE_CONFIG_KEY) or "").strip()
    if status in ("in_progress", "paused") and current and normalize_setup_mode(current) != normalized:
        # A running draft keeps the mode it was created with. A Draft Mode preference (restored from
        # the account, or the setup radio's key missing on a run that does not draw it) is for the
        # *next* draft: relabelling a running Solo draft as Shared dropped its Solo clock, so computer
        # picks stopped after a page change; the reverse would detach a Shared room.
        return
    cfg[DRAFT_SETUP_MODE_CONFIG_KEY] = normalized
    room["config"] = cfg


def is_setup_mode_widget_locked(session: dict[str, Any]) -> bool:
    """True after ``st.radio(key=live_draft_setup_mode)`` in the current run."""
    return bool(session.get(WIDGET_MODE_LOCKED_KEY))


def mark_setup_mode_widget_locked(session: dict[str, Any]) -> None:
    session[WIDGET_MODE_LOCKED_KEY] = True


def _mirror_mode_into_page_snapshot(session: dict[str, Any], normalized: str) -> None:
    """Keep Live Draft Room page snapshot aligned with sticky mode (prefs win on restore)."""
    try:
        pfs = session.get("page_filter_state")
        if not isinstance(pfs, dict):
            pfs = {}
            session["page_filter_state"] = pfs
        block = pfs.get("Live Draft Room")
        if not isinstance(block, dict):
            block = {}
            pfs["Live Draft Room"] = block
        block[LIVE_DRAFT_SETUP_MODE_KEY] = normalized
        block[PREFERRED_NEXT_DRAFT_MODE_KEY] = normalized
    except Exception:
        pass


def persist_live_draft_setup_mode_preference(
    session: dict[str, Any],
    mode: str,
    *,
    st: Any = None,
) -> str:
    """Persist Draft Mode to preferences without assigning the widget session key.

    Authoritative durable field: preferred_next_draft_mode (mirrored to live_draft_setup_mode).
    """
    normalized = normalize_setup_mode(mode)
    session[PREFERRED_NEXT_DRAFT_MODE_KEY] = normalized
    _stamp_room_setup_mode(session, normalized)
    _mirror_mode_into_page_snapshot(session, normalized)
    if session.get("_live_draft_setup_seeding"):
        session[LAST_PERSISTED_SETUP_MODE_KEY] = normalized
        return normalized
    try:
        from live_draft_setup_persist import mark_live_draft_setup_dirty
        from user_page_preferences import (
            PAGE_KEY_LIVE_DRAFT_SETUP,
            collect_live_draft_setup_settings,
            save_user_page_preferences,
        )

        last_raw = session.get(LAST_PERSISTED_SETUP_MODE_KEY)
        already = last_raw is not None and normalize_setup_mode(last_raw) == normalized
        # Always mirror page snapshot; skip the full prefs rewrite (a database write and a full state save on the
        # next debounce) when the mode is unchanged: the radio re-commits its value on every run of the setup page.
        if already:
            return normalized
        mark_live_draft_setup_dirty(session)
        uid = str(session.get("auth_user_id") or "").strip()
        wid = str(
            session.get("_suite_active_workspace_id")
            or session.get("_suite_owned_workspace_id")
            or session.get("workspace_id")
            or ""
        ).strip()
        settings = collect_live_draft_setup_settings(session)
        settings[LIVE_DRAFT_SETUP_MODE_KEY] = normalized
        settings[PREFERRED_NEXT_DRAFT_MODE_KEY] = normalized
        save_user_page_preferences(
            uid,
            wid,
            PAGE_KEY_LIVE_DRAFT_SETUP,
            settings,
            session=session,
            st=st,
            force_disk=True,
        )
        session[LAST_PERSISTED_SETUP_MODE_KEY] = normalized
    except ImportError:
        session[LAST_PERSISTED_SETUP_MODE_KEY] = normalized
    return normalized


def request_live_draft_setup_mode(
    session: dict[str, Any],
    mode: str,
    *,
    persist: bool = False,
    st: Any = None,
) -> str:
    """Programmatic mode change that is safe before or after the Draft Mode radio.

    If the radio already owns ``live_draft_setup_mode`` this run, queue a pending
    value applied at the start of the next rerun (before ``st.radio``).
    """
    normalized = normalize_setup_mode(mode)
    if is_setup_mode_widget_locked(session):
        session[PENDING_LIVE_DRAFT_SETUP_MODE_KEY] = normalized
    else:
        session[LIVE_DRAFT_SETUP_MODE_KEY] = normalized
        session[PREFERRED_NEXT_DRAFT_MODE_KEY] = normalized
    _stamp_room_setup_mode(session, normalized)
    if persist:
        persist_live_draft_setup_mode_preference(session, normalized, st=st)
    return normalized


def apply_pending_live_draft_setup_mode(session: dict[str, Any]) -> str | None:
    """Apply queued mode at the start of a run, before the radio is created."""
    session.pop(WIDGET_MODE_LOCKED_KEY, None)
    pending = session.pop(PENDING_LIVE_DRAFT_SETUP_MODE_KEY, None)
    if pending is None:
        return None
    normalized = normalize_setup_mode(pending)
    session[LIVE_DRAFT_SETUP_MODE_KEY] = normalized
    return normalized


def set_live_draft_setup_mode(
    session: dict[str, Any],
    mode: str,
    *,
    persist: bool = False,
    st: Any = None,
    write_session: bool = True,
) -> str:
    """Set Draft Mode.

    Classification:
      - pre-widget init: write_session=True (default) while unlocked
      - radio response: use ``commit_live_draft_mode_from_widget`` (never writes key)
      - post-widget programmatic: auto-defers via pending when locked
    """
    normalized = normalize_setup_mode(mode)
    if write_session:
        if is_setup_mode_widget_locked(session):
            return request_live_draft_setup_mode(session, normalized, persist=persist, st=st)
        session[LIVE_DRAFT_SETUP_MODE_KEY] = normalized
        session[PREFERRED_NEXT_DRAFT_MODE_KEY] = normalized
    _stamp_room_setup_mode(session, normalized)
    if persist:
        persist_live_draft_setup_mode_preference(session, normalized, st=st)
    return normalized


def seed_live_draft_setup_mode_before_widget(session: dict[str, Any]) -> str:
    """Seed canonical mode once before radio creation. Never overwrites an existing value."""
    session.pop(LEGACY_MODE_RADIO_LABEL_KEY, None)
    apply_pending_live_draft_setup_mode(session)

    existing = session.get(LIVE_DRAFT_SETUP_MODE_KEY)
    if str(existing or "").strip():
        if existing not in SETUP_MODE_OPTIONS:
            # Migrate legacy display-label values into canonical tokens before bind.
            session[LIVE_DRAFT_SETUP_MODE_KEY] = normalize_setup_mode(existing)
        return normalize_setup_mode(session.get(LIVE_DRAFT_SETUP_MODE_KEY))

    # Prefer durable sticky mode (preferred_next first) — Solo only as true first-run default.
    preferred = get_preferred_next_draft_mode(session)
    session[LIVE_DRAFT_SETUP_MODE_KEY] = preferred
    session[PREFERRED_NEXT_DRAFT_MODE_KEY] = preferred
    return preferred


def commit_live_draft_mode_from_widget(
    session: dict[str, Any],
    selected: str,
    *,
    st: Any = None,
) -> str:
    """After radio render: stamp room + persist immediately. Do not reassign the widget key."""
    normalized = normalize_setup_mode(selected)
    mark_setup_mode_widget_locked(session)
    session[PREFERRED_NEXT_DRAFT_MODE_KEY] = normalized
    _stamp_room_setup_mode(session, normalized)
    # Force-disk on every deliberate radio selection so Shared survives refresh.
    persist_live_draft_setup_mode_preference(session, normalized, st=st)
    # Switching to Solo for the *next* draft must drop a stale Shared latch so
    # restore does not reattach an ended/leftover Shared room over Solo Start.
    # Do not clear while a Shared runtime is still bound on this session.
    if normalized == SETUP_MODE_SOLO:
        live = session.get("live_draft_room")
        shared_runtime = False
        if isinstance(live, dict):
            cfg = live.get("config") if isinstance(live.get("config"), dict) else {}
            status = str(live.get("status") or "").strip().lower()
            mode = str(cfg.get("draft_setup_mode") or "").strip().lower()
            code = str(live.get("room_code") or cfg.get("room_code") or "").strip()
            if status in {"in_progress", "paused", "not_started"} and (
                mode == SETUP_MODE_SHARED or "shared" in mode or bool(code)
            ):
                shared_runtime = True
        if not shared_runtime:
            try:
                from draft_room_shared_state import ACTIVE_SHARED_ROOM_CODE_KEY

                session.pop(ACTIVE_SHARED_ROOM_CODE_KEY, None)
            except ImportError:
                session.pop("active_shared_draft_room_code", None)
    return normalized


def record_setup_mode_trace(session: dict[str, Any], **fields: Any) -> dict[str, Any]:
    trace = dict(session.get(MODE_TRACE_KEY) or {})
    if not isinstance(trace, dict):
        trace = {}
    trace.update({k: v for k, v in fields.items() if v is not None})
    session[MODE_TRACE_KEY] = trace
    return trace


def shared_room_code(session: dict[str, Any]) -> str:
    resolved = resolve_active_live_draft_mode(session)
    code = str(resolved.get("room_code") or "").strip().upper()
    if code:
        return code
    try:
        from draft_room_context import resolve_shared_room_code

        return str(resolve_shared_room_code(session) or "").strip().upper()
    except ImportError:
        return str(session.get("active_shared_draft_room_code") or "").strip().upper()


def shared_room_ready_for_start(session: dict[str, Any]) -> bool:
    if not shared_room_code(session):
        return False
    room = session.get("live_draft_room")
    if isinstance(room, dict):
        return True
    # Session runtime can be cleared by unrelated persistence helpers; rehydrate
    # from the shared room document so Start Draft still works.
    try:
        from draft_room_shared_state import document_to_runtime_room, load_shared_room

        code = shared_room_code(session)
        doc = load_shared_room(code)
        runtime = document_to_runtime_room(doc) if isinstance(doc, dict) else None
        if isinstance(runtime, dict):
            session["live_draft_room"] = runtime
            return True
    except Exception:
        pass
    return False


def can_start_live_draft(session: dict[str, Any]) -> tuple[bool, str]:
    active = resolve_active_live_draft_mode(session)
    if active.get("is_shared"):
        if not shared_room_ready_for_start(session):
            return (
                False,
                "Create the shared draft room first — a 6-character room code is required before starting.",
            )
        room = session.get("live_draft_room")
        if not isinstance(room, dict):
            return False, "Draft room is not ready to start."
        if str(room.get("status") or "") not in ("not_started", "in_progress", "paused"):
            return False, "Draft room is not ready to start."
        try:
            from draft_room_shared_state import (
                ACTIVE_SHARED_ROOM_CODE_KEY,
                invalidate_shared_room_document_cache,
                load_shared_room_document,
            )
            from live_draft_presence import (
                count_required_joined,
                mark_participant_present,
                missing_participant_labels,
            )
            from live_draft_team_ownership import distinct_claimed_owner_count, list_room_teams

            code = str(
                active.get("room_code")
                or session.get(ACTIVE_SHARED_ROOM_CODE_KEY)
                or ""
            ).strip().upper()
            # Always reload latest shared room before evaluating the start gate.
            if code:
                invalidate_shared_room_document_cache(session, code)
                try:
                    from draft_room_context import refresh_shared_lobby_authority

                    document = refresh_shared_lobby_authority(session, force_poll=True)
                except ImportError:
                    mark_participant_present(session, force_save=True)
                    document = load_shared_room_document(session, code, force=True)
                else:
                    mark_participant_present(session, force_save=True)
                    if not isinstance(document, dict):
                        document = load_shared_room_document(session, code, force=True)
            else:
                document = None

            if isinstance(document, dict):
                try:
                    from shared_draft_permissions import session_may_use_commissioner_draft_controls

                    if not session_may_use_commissioner_draft_controls(session, document=document):
                        return False, "Only the commissioner can start this shared draft."
                except ImportError:
                    pass

            from live_draft_team_ownership import list_required_human_teams

            teams = list_required_human_teams(room, document=document if isinstance(document, dict) else None)
            if not teams:
                teams = list_room_teams(room)
            joined, total, rows = count_required_joined(session, room, document=document)
            if total < 1:
                return False, "No claimed managers yet — invite and claim teams before starting."
            if joined < total:
                missing = missing_participant_labels(rows)
                if missing:
                    return (
                        False,
                        f"Waiting for {', '.join(missing)} to join the Live Draft Room "
                        f"({joined} of {total} required participants joined).",
                    )
                waiting = max(0, total - joined)
                return (
                    False,
                    f"Waiting for {waiting} more participant(s) to join before starting "
                    f"({joined} of {total} joined).",
                )
            distinct = distinct_claimed_owner_count(session, room)
            if len(teams) >= 2 and distinct < 2:
                return (
                    False,
                    "Two distinct authenticated managers must claim teams before starting "
                    "(one user cannot control both teams in Phase 1).",
                )
            if total < 2 and len(teams) >= 2:
                return False, "At least two managers must claim teams before starting the draft."
        except ImportError:
            pass
        return True, ""
    return True, ""


def stamp_room_setup_mode(room: dict[str, Any], session: dict[str, Any], *, mode: str | None = None) -> None:
    """Stamp a new room's Solo/Shared mode.

    Creation paths pass ``mode`` explicitly: the room is Solo or Shared because of the path that built it,
    not because of the saved next-draft preference (a Simulator conversion under a Shared preference was
    created as a Shared room without a room code and stalled once a leftover code reached the session).
    """
    mode = normalize_setup_mode(mode) if mode else get_live_draft_setup_mode(session)
    cfg = dict(room.get("config") or {})
    cfg[DRAFT_SETUP_MODE_CONFIG_KEY] = mode
    room["config"] = cfg


def start_prepared_shared_room(session: dict[str, Any], st_obj: Any) -> dict[str, Any]:
    """Start an already-prepared not_started shared room without rebuilding the pool."""
    result: dict[str, Any] = {"handled": False, "ok": False, "error": ""}
    if not is_shared_multiplayer_intent(session):
        return result
    code = shared_room_code(session)
    room = session.get("live_draft_room")
    if not code or not isinstance(room, dict) or str(room.get("status") or "") != "not_started":
        return result
    result["handled"] = True
    try:
        from draft_room_shared_state import load_shared_room
        from shared_draft_permissions import session_may_use_commissioner_draft_controls

        document = load_shared_room(code)
        # The stored room decides, not this tab's copy: a room cancelled (or started) elsewhere - another tab, or a
        # Cancel Shared Room confirmed just before the countdown's zero - is never started from here. Checked before
        # anything local changes, so a refused start leaves this tab's room as it was.
        stored_status = str(document.get("status") or "").strip().lower() if isinstance(document, dict) else ""
        if isinstance(document, dict) and (
            stored_status in ("deleted", "ended", "closed") or document.get("deletion_generation")
        ):
            result["error"] = "This shared room was cancelled, so the draft was not started."
            return result
        if isinstance(document, dict) and stored_status in ("in_progress", "paused", "complete", "completed"):
            result["error"] = "The draft has already started."
            return result
        if isinstance(document, dict) and not session_may_use_commissioner_draft_controls(
            session, document=document
        ):
            result["error"] = "Only the commissioner can start this shared draft."
            return result
    except ImportError:
        pass
    room["status"] = "in_progress"
    try:
        from shared_draft_start_countdown import clear_countdown_on_start

        clear_countdown_on_start(room)  # same write as in_progress
    except ImportError:
        room.pop("start_countdown", None)
    # Do not arm the pick clock here. First live-board paint is the readiness
    # boundary — a 30s/60s Start-armed clock expires during a slow first render
    # and immediately autopicks before Add-to-Queue / pick controls exist.
    try:
        from live_draft_timer_logic import live_draft_clear_timer

        live_draft_clear_timer(room)
    except ImportError:
        room["timer_started_at"] = None
        room["timer_deadline"] = None
    room.pop("timer_live_ready_at", None)
    room["timer_handled_index"] = -1
    # Shared documents strip pool_records. Reattach the create-time stash or
    # rebuild locally so Start cannot open an empty live board.
    try:
        from shared_draft_local_pool import ensure_local_shared_player_pool

        ensure_local_shared_player_pool(session, room, force_rebuild=True)
    except ImportError:
        pool = room.get("pool")
        if pool is None or getattr(pool, "empty", True):
            fallback = session.get("draft_room_player_pool")
            if fallback is not None and not getattr(fallback, "empty", True):
                room["pool"] = fallback
    session["live_draft_room"] = room
    user_team = str((room.get("config") or {}).get("your_team") or (room.get("config") or {}).get("user_team") or "")
    if user_team:
        session["room_your_team"] = user_team
    try:
        from draft_room_state import ACTIVE_DRAFT_MODE_LIVE, set_canonical_draft_meta

        set_canonical_draft_meta(
            session,
            mode=ACTIVE_DRAFT_MODE_LIVE,
            source="start_prepared_shared_room",
            pick_count=len(room.get("draft_board") or []),
        )
    except ImportError:
        pass
    try:
        from live_draft_state import commit_live_draft_room

        commit_live_draft_room(st_obj, session, room, reason="start_draft")
    except ImportError:
        pass
    try:
        from draft_room_context import commit_shared_room_state, is_multiplayer_draft_active

        if is_multiplayer_draft_active(session):
            ok, msg, _ = commit_shared_room_state(session, room)
            if not ok and msg:
                result["error"] = msg
                result["ok"] = False
                return result
    except ImportError:
        pass
    result["ok"] = True
    session["_live_draft_start_feedback"] = (
        f"Shared multiplayer draft started — Room Code **{code}**. Invite players with this code."
    )
    return result


def setup_is_read_only(room: dict[str, Any]) -> bool:
    """After the first pick, draft setup cannot be edited."""
    board = room.get("draft_board") or []
    return bool(isinstance(board, list) and len(board) > 0)


def is_shared_lobby(session: dict[str, Any], room: dict[str, Any] | None = None) -> bool:
    live = room if isinstance(room, dict) else session.get("live_draft_room")
    if not isinstance(live, dict):
        return False
    if not is_shared_multiplayer_intent(session, room=live):
        return False
    if str(live.get("status") or "") != "not_started":
        return False
    # A joinable Shared lobby requires a 6-character code. A not_started room
    # blob without a code is an incomplete create — keep the host on setup.
    return bool(shared_room_code(session))


def is_solo_lobby(session: dict[str, Any], room: dict[str, Any] | None = None) -> bool:
    """Solo room prepared and waiting for Start Draft (timer not armed).

    Requires a structurally valid Ready contract (teams, pick_order, pool, etc.).
    Broken Pick-1-of-0 stubs must never appear as Ready.
    """
    live = room if isinstance(room, dict) else session.get("live_draft_room")
    if not isinstance(live, dict):
        return False
    if str(live.get("status") or "") != "not_started":
        return False
    if is_shared_multiplayer_intent(session, room=live):
        return False
    if shared_room_code(session):
        return False
    if not is_solo_draft_mode(session, room=live):
        # Still treat as solo lobby when no shared intent and board empty.
        if live.get("draft_board"):
            return False
    board = live.get("draft_board") or []
    if isinstance(board, list) and len(board) > 0:
        return False
    try:
        from live_draft_ready_contract import is_valid_solo_ready_room

        return bool(is_valid_solo_ready_room(live, session))
    except ImportError:
        teams = [t for t in (live.get("teams") or []) if str(t).strip()]
        pick_order = live.get("pick_order") or []
        return len(teams) >= 2 and isinstance(pick_order, list) and len(pick_order) >= 2


def start_prepared_solo_room(session: dict[str, Any], st_obj: Any) -> dict[str, Any]:
    """Start a prepared Solo Ready room — in_progress with timer cleared until board ready."""
    result: dict[str, Any] = {"handled": False, "ok": False, "error": ""}
    room = session.get("live_draft_room")
    if not is_solo_lobby(session, room if isinstance(room, dict) else None):
        result["error"] = "not_solo_ready_lobby"
        return result
    if not isinstance(room, dict):
        return result
    try:
        from live_draft_ready_contract import solo_ready_contract

        contract = solo_ready_contract(room, session)
        if not contract.get("can_start"):
            # Accept a just-prepared Pick-1 snapshot even if contract fingerprint races.
            try:
                from live_draft_ready_prewarm import pick1_snapshot_is_ready

                if pick1_snapshot_is_ready(session, room) or session.get("_solo_pick1_product_ready"):
                    contract = dict(contract)
                    contract["can_start"] = True
                    contract["pick1_snapshot_ready"] = True
                    contract["ok"] = True
                    reasons = [
                        r
                        for r in (contract.get("reasons") or [])
                        if r != "pick1_snapshot_pending"
                    ]
                    contract["reasons"] = reasons
            except Exception:
                pass
        if not contract.get("can_start"):
            result["handled"] = True
            result["error"] = "ready_contract:" + ",".join(contract.get("reasons") or ["incomplete"])
            session["_solo_start_draft_blocked"] = dict(contract)
            return result
    except ImportError:
        pass
    result["handled"] = True
    # Start must never cold-rebuild projections — Ready already required a warm pool
    # (or at least a usable attached pool). Schedule quiet upgrade only if needed.
    try:
        from live_draft_fast_solo_start import _pool_has_projection_player_grades

        if not _pool_has_projection_player_grades(room.get("pool")):
            session["_solo_needs_projection_player_grades"] = True
            session["_solo_deferred_pool_next_run"] = True
    except ImportError:
        pass
    pick1_ready = False
    try:
        from live_draft_ready_prewarm import (
            PICK1_READY_FLAG,
            PICK1_SNAPSHOT_KEY,
            pick1_snapshot_is_ready,
        )

        pick1_ready = bool(pick1_snapshot_is_ready(session, room))
        if not pick1_ready and bool(session.get(PICK1_READY_FLAG)):
            snap = session.get(PICK1_SNAPSHOT_KEY)
            if isinstance(snap, dict) and snap.get("ok"):
                pick1_ready = True
        if not pick1_ready:
            snap = session.get(PICK1_SNAPSHOT_KEY)
            rec = session.get("_live_draft_rec_cache")
            if (
                isinstance(snap, dict)
                and snap.get("ok")
                and isinstance(rec, dict)
                and rec.get("top_rec") is not None
                and not getattr(rec.get("top_rec"), "empty", True)
            ):
                pick1_ready = True
    except ImportError:
        pick1_ready = False
    # Deterministic Pick 1 handoff — never inherit a stale board / deadline / index.
    try:
        from live_draft_ready_contract import enforce_prestart_invariants

        enforce_prestart_invariants(room, session)
    except ImportError:
        pass
    room["status"] = "in_progress"
    room["current_pick_index"] = 0
    room["draft_board"] = []
    room["drafted_player_ids"] = []
    teams = [str(t).strip() for t in (room.get("teams") or []) if str(t).strip()]
    room["rosters"] = {t: [] for t in teams}
    # Same as Shared: do not arm the pick clock here. First live-board paint is
    # the readiness boundary so Start→Pick 1 always shows a full timer.
    try:
        from live_draft_timer_logic import live_draft_clear_timer

        live_draft_clear_timer(room)
    except ImportError:
        room["timer_started_at"] = None
        room["timer_deadline"] = None
    room.pop("timer_live_ready_at", None)
    room["timer_handled_index"] = -1
    room.pop("last_processed_expiration_token", None)
    session["live_draft_room"] = room
    # Starting a Solo draft leaves any Shared room: a leftover (often ended) Shared code would otherwise be saved
    # with this draft and, on the next sync or sign-in, make it look like that ended room (owner QA 2026-11-29).
    try:
        from live_draft_stale_shared_code import clear_shared_code_for_solo

        clear_shared_code_for_solo(session, room, reason="solo_start")
    except Exception:
        pass
    # The started room is also the canonical live draft, marked as a local edit: a later workspace or
    # cloud sync must not swap the stored pre-Start ("not_started") copy back in, which showed the
    # owner the setup page after pressing Start Draft (2026-11-28). In-session only (fast); the durable
    # save follows on the next run (flush_solo_start_persist).
    try:
        from live_draft_state import write_canonical_live_draft_state

        write_canonical_live_draft_state(session, room, reason="solo_start", local_edit=True)
    except ImportError:
        pass
    user_team = str(
        (room.get("config") or {}).get("your_team")
        or (room.get("config") or {}).get("user_team")
        or ""
    )
    if user_team:
        session["room_your_team"] = user_team
    first_on_clock = ""
    try:
        pick_order = room.get("pick_order") or []
        if isinstance(pick_order, list) and pick_order and isinstance(pick_order[0], dict):
            first_on_clock = str(pick_order[0].get("Team") or "").strip()
    except Exception:
        first_on_clock = ""
    try:
        from draft_room_state import ACTIVE_DRAFT_MODE_LIVE, set_canonical_draft_meta

        set_canonical_draft_meta(
            session,
            mode=ACTIVE_DRAFT_MODE_LIVE,
            source="start_prepared_solo_room",
            pick_count=0,
        )
    except ImportError:
        pass
    # Start click must stay sub-second. Keep the room in session only; durable
    # persist is scheduled for a quiet follow-up ScriptRun.
    session["_solo_start_persist_pending"] = True
    session["_solo_start_persist_mode"] = "session_only"
    # Rebind Pick-1 caches to post-Start room fingerprints (no rescoring).
    if pick1_ready:
        try:
            from live_draft_ready_prewarm import rebind_pick1_snapshot_cache_keys

            session["_solo_pick1_rebind"] = rebind_pick1_snapshot_cache_keys(session, room)
        except Exception as exc:
            session["_solo_pick1_rebind"] = {"ok": False, "error": str(exc)[:120]}
        # Lightweight Start: keep prewarmed caches; do NOT force a full scoring rebuild.
        session["_solo_start_uses_pick1_snapshot"] = True
        session.pop("_solo_allow_one_rec_rebuild", None)
        session.pop("_live_draft_recs_pending_after_pick", None)
        # Do not mark LIGHT_RERUN — that path can skip Solo product chrome.
        try:
            from live_draft_rerun_scope import EXPENSIVE_WORK_KEY

            session.pop(EXPENSIVE_WORK_KEY, None)
        except ImportError:
            session.pop("_live_draft_expensive_work", None)
        try:
            from live_draft_fast_solo_start import clear_defer_heavy_first_paint

            clear_defer_heavy_first_paint(session)
        except Exception:
            session.pop("_live_draft_defer_heavy_first_paint", None)
    else:
        try:
            from live_draft_rerun_scope import force_live_draft_expensive_recompute

            force_live_draft_expensive_recompute(session)
        except ImportError:
            pass
    result["ok"] = True
    result["pick1_snapshot_used"] = bool(pick1_ready)
    if first_on_clock:
        session["_live_draft_start_feedback"] = (
            f"Draft started — **{first_on_clock}** is on the clock."
        )
    else:
        session["_live_draft_start_feedback"] = "Draft started — Pick 1 is on the clock."
    session["_solo_start_draft_transition"] = {
        "from": "not_started",
        "to": "in_progress",
        "timer_seconds": int((room.get("config") or {}).get("timer_seconds") or 0),
        "first_team": first_on_clock,
        "current_pick_index": 0,
        "board_len": 0,
        "deadline": None,
        "pick1_snapshot_used": bool(pick1_ready),
        "ts": __import__("time").time(),
    }
    return result


def should_show_full_draft_setup(session: dict[str, Any], room: dict[str, Any] | None = None) -> bool:
    """Full setup panel only before any live draft room exists.

    Also keep setup when Shared mode has a not_started room blob but no join
    code yet (incomplete create) so Create Shared Draft Room stays reachable.
    """
    live = room if isinstance(room, dict) else session.get("live_draft_room")
    if not isinstance(live, dict):
        return True
    if (
        is_shared_multiplayer_intent(session, room=live)
        and str(live.get("status") or "") == "not_started"
        and not shared_room_code(session)
    ):
        return True
    return False


def should_hide_legacy_shared_panel(session: dict[str, Any], room: dict[str, Any] | None = None) -> bool:
    """Compact lobby/live UI replaces the legacy top shared panel when a room code exists."""
    live = room if isinstance(room, dict) else session.get("live_draft_room")
    if not isinstance(live, dict):
        return False
    if is_shared_multiplayer_intent(session, room=live) and shared_room_code(session):
        return True
    return False


def finalize_shared_room_create(
    session: dict[str, Any],
    room: dict[str, Any],
    *,
    host_team: str,
    store: Any = None,
) -> tuple[str, str]:
    """Create shared room for a not_started live room. Returns (code, error)."""
    # Drop private simulator runtime so Pick N / simulator source cannot override
    # this new Live Draft. Saved Draft Library archives are untouched.
    try:
        from live_draft_navigation import clear_private_baseball_simulator_runtime

        clear_private_baseball_simulator_runtime(session, reason="shared_room_create")
    except ImportError:
        pass
    stamp_room_setup_mode(room, session, mode=SETUP_MODE_SHARED)
    session["live_draft_room"] = room
    session["room_your_team"] = host_team
    try:
        from draft_room_create_verify import merge_create_flow_diagnostics

        merge_create_flow_diagnostics(
            session,
            room_create_attempted=True,
            shared_draft_room_id=str(room.get("draft_room_id") or "").strip(),
            room_status=str(room.get("status") or "not_started"),
        )
    except ImportError:
        pass
    try:
        from draft_room_context import create_and_host_shared_room

        code, _doc = create_and_host_shared_room(session, room, host_team=host_team, store=store)
    except ImportError as exc:
        return "", str(exc)
    if not code:
        err = str(session.pop("_draft_room_last_error", "") or "").strip()
        err = err or "Could not create shared room. This draft cannot be joined by others."
        try:
            from draft_room_create_verify import merge_create_flow_diagnostics

            merge_create_flow_diagnostics(session, room_create_ok=False, room_create_error=err)
        except ImportError:
            pass
        return "", err
    try:
        from draft_room_create_verify import merge_create_flow_diagnostics
        from live_draft_team_ownership import claimed_team_count, distinct_claimed_owner_count, load_shared_participants

        merge_create_flow_diagnostics(
            session,
            room_create_ok=True,
            room_create_error="",
            join_code=code,
            join_code_present=True,
            cloud_write_ok=True,
            cloud_readback_ok=True,
            shared_draft_room_id=str(room.get("draft_room_id") or "").strip(),
            room_status=str(room.get("status") or "not_started"),
            participant_count=len(load_shared_participants(session)),
            claimed_team_count=claimed_team_count(session, room),
            distinct_owner_count=distinct_claimed_owner_count(session, room),
        )
    except ImportError:
        pass
    try:
        # Last successfully created draft mode becomes the next setup default.
        persist_live_draft_setup_mode_preference(session, SETUP_MODE_SHARED, st=None)
        session[LIVE_DRAFT_SETUP_MODE_KEY] = SETUP_MODE_SHARED
        session[PREFERRED_NEXT_DRAFT_MODE_KEY] = SETUP_MODE_SHARED
    except Exception:
        pass
    try:
        from baseball_persistent_state import force_save_baseball_state

        force_save_baseball_state(
            type("S", (), {"session_state": session})(),
            reason="shared_draft_room_create",
        )
    except (ImportError, Exception):
        pass
    return code, ""


SOLO_START_PERSIST_KEY = "_solo_start_persist_pending"
SOLO_START_PERSIST_WARNING_KEY = "_solo_start_persist_warning"
_SOLO_START_PERSIST_ATTEMPTS_KEY = "_solo_start_persist_attempts"
SOLO_START_PERSIST_MAX_ATTEMPTS = 3


def flush_solo_start_persist(st_obj: Any, session: dict[str, Any], *, commit_fn: Any = None) -> dict[str, Any]:
    """Durably save a just-started Solo room (the click itself stays session-only and fast).

    ``start_prepared_solo_room`` sets ``_solo_start_persist_pending``; until 2026-11-28 nothing read it,
    so the stored copy stayed "not_started" and any lost session (reload, reconnect, a restart of
    the hosted app) came back on Setup. Same commit as Shared Start (``commit_live_draft_room``). A failed
    save is retried on the next runs and reported to the user, never silently dropped.
    """
    out: dict[str, Any] = {"ran": False, "ok": False, "error": ""}
    if not session.get(SOLO_START_PERSIST_KEY):
        return out
    room = session.get("live_draft_room")
    if not isinstance(room, dict) or str(room.get("status") or "") != "in_progress":
        session.pop(SOLO_START_PERSIST_KEY, None)
        session.pop(_SOLO_START_PERSIST_ATTEMPTS_KEY, None)
        return out
    out["ran"] = True
    if commit_fn is None:
        from live_draft_state import commit_live_draft_room as commit_fn  # noqa: N806
    try:
        trace = commit_fn(st_obj, session, room, reason="solo_start") or {}
    except Exception as exc:  # reported below, never raised into the page
        trace = {"error": f"{type(exc).__name__}: {exc}"}
    ok = bool(trace.get("last_live_draft_save_success")) or (
        bool(trace.get("saved")) and not trace.get("error"))
    if not ok and bool(trace.get("saved")) and not _cloud_storage_configured():
        # Single-user install without cloud storage: the disk save is the durable save. "cloud_write_failed"
        # there is not a failure (browser QA 2026-11-29 showed a false warning in local mode).
        ok = True
    out.update(ok=ok, error="" if ok else str(trace.get("error") or "")[:160])
    if ok:
        session.pop(SOLO_START_PERSIST_KEY, None)
        session.pop(_SOLO_START_PERSIST_ATTEMPTS_KEY, None)
        session.pop(SOLO_START_PERSIST_WARNING_KEY, None)
        return out
    attempts = int(session.get(_SOLO_START_PERSIST_ATTEMPTS_KEY) or 0) + 1
    session[_SOLO_START_PERSIST_ATTEMPTS_KEY] = attempts
    if attempts >= SOLO_START_PERSIST_MAX_ATTEMPTS:
        session.pop(SOLO_START_PERSIST_KEY, None)  # stop retrying every run; the next pick saves again
    session[SOLO_START_PERSIST_WARNING_KEY] = (
        "Your draft has started, but it couldn't be saved to your account yet"
        + (f" ({out['error']})" if out["error"] else "")
        + ". Keep this tab open — it saves again with your next pick. If you reload before then, "
          "the draft may reopen from before Start."
    )
    return out


def _cloud_storage_configured() -> bool:
    """Whether this install saves to cloud storage (False = local single-user mode; then disk is durable)."""
    try:
        from suite_storage_config import cloud_storage_enabled

        return bool(cloud_storage_enabled())
    except Exception:
        return True  # unknown → keep the strict check
