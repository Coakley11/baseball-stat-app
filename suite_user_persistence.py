"""
Per-app persistent user state for Daniel AI Streamlit apps.

Local JSON under ``data/workspaces/{workspace_id}/{app_id}_user_state.json`` plus optional Supabase
``metrics.full_session`` for cross-device restore on direct app open.
"""

from __future__ import annotations

import action_icons as _icons

import copy
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

STATE_VERSION = 1
DATA_DIR = Path(__file__).resolve().parent / "data"

APP_IDS = frozenset(
    {"music", "investment", "baseball", "basketball", "nba", "future_lens"}
)

_LEGACY_COMBINED_FILE = DATA_DIR / "app_state.json"

_SESSION_RESTORED_PREFIX = "_suite_disk_state_restored::"
_SESSION_BANNER_KEY = "_suite_persist_banner"
_SESSION_SAVED_FLASH_KEY = "_suite_persist_saved_flash"
SESSION_USER_OWNED_PAGE_KEY = "_suite_user_owned_page"
AUTH_PAGE_PRESERVE_KEY = "_suite_auth_page_preserve"
_SESSION_INVALID_WARN_KEY = "_suite_persist_invalid_warn"
_SESSION_CLOUD_BANNER_KEY = "_suite_persist_cloud_banner"
_LOCAL_DIRTY_PREFIX = "_suite_persist_local_dirty::"
_APPLIED_CLOUD_TS_PREFIX = "_suite_applied_cloud_ts::"
_RESTORED_FP_PREFIX = "_suite_restored_state_fp::"
_AUTOSAVE_BLOCK_PREFIX = "_suite_autosave_blocked::"
_WORKSPACE_SYNCED_PREFIX = "_suite_workspace_synced::"
_CLOUD_WORKSPACE_RESTORED = "_cloud_workspace_restored"


def preserve_page_through_auth(session: dict[str, Any], *, app_id: str = "baseball") -> str:
    """Keep the current page stable while sign-in switches account/workspace scope."""
    active = str(session.get("active_page") or "").strip()
    sidebar = str(session.get("main_sidebar_page") or "").strip()
    page = sidebar or active
    if not page:
        return ""
    session[AUTH_PAGE_PRESERVE_KEY] = page
    session[SESSION_USER_OWNED_PAGE_KEY] = page
    session["active_page"] = page
    session["main_sidebar_page"] = page
    session["_suite_last_persisted_page"] = page
    session["_navigate_to_page"] = page
    session["_skip_page_restore_for"] = page
    session["requested_page"] = page
    session["active_page_source"] = "auth_preserve"
    session["_suite_workspace_force_sync"] = True
    session.pop(_workspace_synced_key(app_id), None)
    session.pop(f"{_SESSION_RESTORED_PREFIX}{app_id}", None)
    session.pop(_applied_cloud_ts_key(app_id), None)
    try:
        from suite_cloud_state import invalidate_cloud_full_session_cache

        invalidate_cloud_full_session_cache(app_id)
    except Exception:
        pass
    return page


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


WORKSPACE_ACCESS_REFUSED_KEY = "_suite_workspace_access_refused"


# Session bookkeeping that belongs to the account it was recorded for (merge base, revisions seen,
# fingerprints, preference and manifest revisions). Never carried over to another account.
_ACCOUNT_BOOKKEEPING_PREFIXES = (
    "_suite_workspace_base::",
    "_suite_workspace_held_base::",
    "_suite_workspace_held_local::",
    "_suite_workspace_conflicts::",
    "_suite_workspace_reapply::",
    "_suite_workspace_conflict_resolution::",
    _WORKSPACE_SYNCED_PREFIX,
    _SESSION_RESTORED_PREFIX,
    _AUTOSAVE_BLOCK_PREFIX,
    _LOCAL_DIRTY_PREFIX,
    _APPLIED_CLOUD_TS_PREFIX,
    _RESTORED_FP_PREFIX,
    "_suite_autosave_fp::",
    "_suite_restore_reconciled::",
    "_account_fantasy_prefs_",
    "_library_manifest_",
    "_ami_assistant_",  # Ask AMI's conversation is session-only: it must not outlive its account
    "_suite_full_session_",  # this session's cached copy of the account's cloud workspace
    "_workflow_persist_cache",
    "_suite_draft_archive_",  # Library backups and version history taken before a write
    "_suite_cloud_draft_archive_",
)
_ACCOUNT_BOOKKEEPING_KEYS = (
    "_suite_cloud_revision_seen",
    "_suite_cloud_confirmed_empty",
    "_suite_cloud_reconciled",
    "_suite_cloud_read_failed",
    _CLOUD_WORKSPACE_RESTORED,
    WORKSPACE_ACCESS_REFUSED_KEY,
)
_ACCOUNT_STATE_CLEARERS: dict[str, Callable[[Any], None]] = {}


def register_account_state_clearer(app_id: str, fn: Callable[[Any], None]) -> None:
    """``fn(session)`` drops an app's account workspace (its saved keys and widget values)."""
    _ACCOUNT_STATE_CLEARERS[app_id] = fn


def clear_account_session_state(session: Any) -> None:
    """The signed-in account changed: log out, or another account signed in on this browser.

    Everything the previous account's workspace put in this session goes, so the next account
    (or the signed-out guest) starts like a fresh browser and can neither see nor save it.
    Signing in from a signed-out guest runs this too: a guest's work never carries into an account.
    """
    for fn in list(_ACCOUNT_STATE_CLEARERS.values()):
        try:
            fn(session)
        except Exception:
            pass
    for key in list(session.keys()):
        sk = str(key)
        if sk.startswith(_ACCOUNT_BOOKKEEPING_PREFIXES) or sk in _ACCOUNT_BOOKKEEPING_KEYS:
            session.pop(key, None)
    session["_suite_workspace_force_sync"] = True


def _signed_in_script_session() -> Any | None:
    """The running script's session while a signed-in account uses it; None outside a run."""
    try:
        from streamlit.runtime.scriptrunner import get_script_run_ctx

        if get_script_run_ctx(suppress_warning=True) is None:
            return None
        import streamlit as st

        from suite_auth import is_auth_enabled, is_authenticated

        ss = st.session_state
        return ss if is_auth_enabled() and is_authenticated(ss) else None
    except Exception:
        return None


def _resolved_workspace(workspace_id: str | None) -> str:
    from suite_workspace import resolve_workspace_id

    return resolve_workspace_id(explicit=workspace_id) if workspace_id else resolve_workspace_id()


def workspace_disk_access_allowed(app_id: str, workspace_id: str | None, *, op: str) -> bool:
    """Server-local workspace files are shared by every session on this server.

    A signed-in account may only read, write or reset the workspaces it owns; anything else is
    refused here and recorded, whatever workspace id a caller passed or a session key held.
    """
    ss = _signed_in_script_session()
    if ss is None:
        return True
    try:
        from suite_workspace_registry import workspace_access_allowed

        ws = _resolved_workspace(workspace_id)
        if workspace_access_allowed(ws, session_state=ss):
            return True
    except Exception:
        ws = str(workspace_id or "")
    try:
        ss[WORKSPACE_ACCESS_REFUSED_KEY] = {"app_id": app_id, "workspace_id": ws, "op": op, "at": _utc_now_iso()}
    except Exception:
        pass
    return False


def state_file_path(app_id: str, workspace_id: str | None = None) -> Path:
    from suite_workspace import migrate_legacy_app_state_to_daniel, normalize_workspace_id, resolve_workspace_id, workspace_dir

    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in str(app_id or "app"))
    ws = resolve_workspace_id(explicit=workspace_id) if workspace_id else resolve_workspace_id()
    if ws == normalize_workspace_id("daniel"):
        migrate_legacy_app_state_to_daniel(app_id)
    path = workspace_dir(ws) / f"{safe}_user_state.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def legacy_state_file_path(app_id: str) -> Path:
    from suite_workspace import legacy_state_file_path as _legacy

    return _legacy(app_id)


def _read_json(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return raw if isinstance(raw, dict) else None


def _write_json(path: Path, payload: dict[str, Any]) -> bool:
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        tmp.replace(path)
        return True
    except OSError:
        return False


def _migrate_legacy_combined(app_id: str) -> dict[str, Any] | None:
    from suite_workspace import DEFAULT_WORKSPACE_ID

    if _resolved_workspace(None) != DEFAULT_WORKSPACE_ID:
        return None  # the pre-workspace single-user file is the owner's, never a new account's
    combined = _read_json(_LEGACY_COMBINED_FILE)
    if not combined:
        return None
    block = combined.get(app_id)
    if not isinstance(block, dict):
        return None
    out = {k: v for k, v in block.items() if k != "updated_at"}
    out["version"] = STATE_VERSION
    out["saved_at"] = block.get("updated_at") or _utc_now_iso()
    _write_json(state_file_path(app_id), out)
    return out


def _load_raw(
    app_id: str,
    workspace_id: str | None = None,
) -> tuple[dict[str, Any], str | None, str | None]:
    """Return ``(state_dict, warning, saved_at_iso)``."""
    if _anonymous_guest():
        # A signed-out guest keeps its state in the browser session only; it never reads a
        # saved workspace (including the owner's, which explicit "daniel" paths would reach).
        return {}, None, None
    if not workspace_disk_access_allowed(app_id, workspace_id, op="load"):
        return {}, None, None
    path = state_file_path(app_id, workspace_id)
    raw = _read_json(path)
    if raw is None and not workspace_id:
        raw = _migrate_legacy_combined(app_id)
    if raw is None:
        return {}, None, None

    version = raw.get("version", STATE_VERSION)
    if version != STATE_VERSION:
        return {}, f"Saved settings used an older format (v{version}); using defaults.", None

    state = raw.get("state")
    if not isinstance(state, dict):
        return {}, "Saved settings were invalid; using defaults.", None

    saved_at = str(raw.get("saved_at") or "") or None
    # ``state`` was just parsed from disk and nothing else holds it, so it is
    # returned as-is. A deep copy here cost seconds per call on a Live Draft
    # workspace (the blob carries the room's player pool) — on the Solo expiry path.
    return state, None, saved_at


def load_user_state(app_id: str) -> tuple[dict[str, Any], str | None]:
    state, warning, _ = _load_raw(app_id)
    return state, warning


def _anonymous_guest() -> bool:
    try:
        from suite_auth import is_anonymous_guest

        return bool(is_anonymous_guest())
    except ImportError:
        return False


def save_user_state(app_id: str, state: dict[str, Any], *, workspace_id: str | None = None) -> bool:
    if not isinstance(state, dict):
        return False
    if _anonymous_guest():
        return False  # persistent saves need a signed-in account
    if not workspace_disk_access_allowed(app_id, workspace_id, op="save"):
        return False
    payload = {
        "version": STATE_VERSION,
        "app": app_id,
        "saved_at": _utc_now_iso(),
        "state": state,
    }
    return _write_json(state_file_path(app_id, workspace_id), payload)


def reset_user_state(app_id: str, *, workspace_id: str | None = None) -> bool:
    if _anonymous_guest():
        return False  # a guest has no saved workspace, and must never reset someone else's
    if not workspace_disk_access_allowed(app_id, workspace_id, op="reset"):
        return False
    path = state_file_path(app_id, workspace_id)
    try:
        if path.is_file():
            path.unlink()
        return True
    except OSError:
        return False


def _local_dirty_key(app_id: str) -> str:
    return f"{_LOCAL_DIRTY_PREFIX}{app_id}"


def _applied_cloud_ts_key(app_id: str) -> str:
    return f"{_APPLIED_CLOUD_TS_PREFIX}{app_id}"


def _restored_fp_key(app_id: str) -> str:
    return f"{_RESTORED_FP_PREFIX}{app_id}"


def _autosave_block_key(app_id: str) -> str:
    return f"{_AUTOSAVE_BLOCK_PREFIX}{app_id}"


def _workspace_synced_key(app_id: str) -> str:
    return f"{_WORKSPACE_SYNCED_PREFIX}{app_id}"


def _fingerprint_state(state: dict[str, Any]) -> str:
    import hashlib
    import json

    blob = json.dumps(state, sort_keys=True, default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:20]


def _note_restored_board_from_cloud(session: Any, state: dict[str, Any]) -> None:
    """The Simulator board just applied came from the account copy: it is verified as saved."""
    try:
        from draft_room_state import mark_board_cloud_verified

        mark_board_cloud_verified(session, cloud_state=state)
    except Exception:
        pass


def _lock_fingerprint_after_restore(st: Any, app_id: str, state: dict[str, Any]) -> None:
    """Prevent post-restore autosave from treating widget drift as local_dirty."""
    fp = _fingerprint_state(state)
    st.session_state[f"_suite_autosave_fp::{app_id}"] = fp
    st.session_state[_restored_fp_key(app_id)] = fp
    st.session_state[_local_dirty_key(app_id)] = False


def clear_workspace_autosave_block(st: Any, app_id: str) -> None:
    """Call at end of script run to allow autosave on the next rerun."""
    st.session_state.pop(_autosave_block_key(app_id), None)
    st.session_state.pop("_cloud_workspace_restored_this_run", None)
    st.session_state.pop("_suite_user_nav_sync_skipped", None)


def _extract_page_players(state: dict[str, Any], page: str) -> Any:
    pf = state.get("page_filter_state")
    if not isinstance(pf, dict):
        return None
    block = pf.get(page)
    if not isinstance(block, dict):
        return None
    if page == "Comparison Tool":
        return block.get("compare_players")
    if page == "Trend Value":
        return block.get("trend_players_multi")
    return None


def _workspace_comparison_players(state: dict[str, Any]) -> list[str]:
    cs = state.get("comparison_state")
    if isinstance(cs, dict):
        players = cs.get("players")
        if isinstance(players, list):
            return [str(p) for p in players if p][:3]
    meta = state.get("baseball_workspace_state")
    if isinstance(meta, dict):
        cp = meta.get("comparison_players")
        if isinstance(cp, list) and cp:
            return [str(p) for p in cp if p][:3]
    pf_players = _extract_page_players(state, "Comparison Tool")
    if isinstance(pf_players, list):
        return [str(p) for p in pf_players if p][:3]
    return []


def _cloud_storage_disabled() -> bool:
    try:
        from suite_storage_config import cloud_storage_enabled

        return not cloud_storage_enabled()
    except ImportError:
        return False


def _cloud_read_retry_wait(failure: dict[str, Any], *, now: float | None = None) -> float:
    """Seconds to wait before re-reading the cloud after ``failure`` (5 s, doubling, max 60 s)."""
    import time as _time

    count = max(1, int(failure.get("count") or 1))
    backoff = min(60.0, 5.0 * (2 ** (count - 1)))
    elapsed = (now if now is not None else _time.time()) - float(failure.get("at") or 0)
    return max(0.0, backoff - elapsed)


def _mark_workspace_sync_skipped(st: Any, app_id: str, reason: str) -> None:
    """Block cloud autosave when startup workspace sync did not apply."""
    st.session_state["_suite_workspace_sync_skipped_no_apply"] = True
    st.session_state[_autosave_block_key(app_id)] = True
    st.session_state["_suite_autosave_block_reason"] = reason


def _mark_user_nav_sync_skipped(st: Any, reason: str) -> None:
    """User navigation intentionally skipped restore — must not block page_change cloud save."""
    st.session_state["_suite_persist_restore_skip_reason"] = reason
    st.session_state["_suite_user_nav_sync_skipped"] = True


def _comparison_user_explicitly_cleared(st: Any) -> bool:
    ss = st.session_state
    if not ss.get("comparison_state_dirty"):
        return False
    cs = ss.get("comparison_state")
    if isinstance(cs, dict) and isinstance(cs.get("players"), list):
        return len(cs.get("players") or []) == 0
    cp = ss.get("compare_players")
    return isinstance(cp, list) and len(cp) == 0


_FORCE_SAVE_CLOUD_REASONS = frozenset({
    "comparison_edit",
    "trend_edit",
    "career_edit",
    "draft_edit",
    "historical_edit",
    "valuation_edit",
    "projections_edit",
    "leaderboards_edit",
    "fantasy_edit",
    "page_change",
    "insight_persist",
    "insight_hydrate",
    "applied_math_send",
    "music_coach_send",
    "song_edit",
    "practice_edit",
    "team_change",
    "nba_settings_change",
})

# Saves a page issues on every render (Historical Explorer, Career Totals, League Standings).
# force_autosave skips them when the saved content is unchanged; a real edit changes it.
_RENDER_SNAPSHOT_SAVE_REASONS = frozenset({
    "historical_edit",
    "career_edit",
    "fantasy_in_season_snapshot",
})
# Leaving Live Draft Room saved twice in a row (the setup flush, then its page preferences) with
# the same content. The second is skipped only when the first reached the account.
_LEAVE_RESAVE_REASONS = frozenset({"live_draft_setup_page_leave"})


def _unchanged_resave(st: Any, app_id: str, reason: str, fp: str) -> bool:
    if st.session_state.get(f"_suite_autosave_fp::{app_id}") != fp:
        return False
    if reason in _RENDER_SNAPSHOT_SAVE_REASONS:
        return True
    if reason in _LEAVE_RESAVE_REASONS or reason.startswith("user_page_prefs:"):
        return bool(st.session_state.get("_suite_persist_last_save_cloud")) or _cloud_storage_disabled()
    return False


def _cloud_autosave_blocked_reason(
    st: Any,
    app_id: str,
    state: dict[str, Any],
    *,
    save_reason: str = "",
) -> str | None:
    if save_reason in _FORCE_SAVE_CLOUD_REASONS:
        if save_reason == "page_change":
            return None
        if st.session_state.get("_suite_workspace_sync_skipped_no_apply"):
            return None
    elif st.session_state.get("_suite_workspace_sync_skipped_no_apply"):
        return "workspace_sync_not_applied"
    try:
        from suite_egress_policy import cloud_autosave_allowed, mark_cloud_autosave

        allowed, throttle_reason = cloud_autosave_allowed(
            st, app_id, save_reason=save_reason or "autosave"
        )
        if not allowed:
            return throttle_reason or "autosave_throttled"
        # mark_cloud_autosave is called after a successful write — keep import for clarity.
        _ = mark_cloud_autosave
    except ImportError:
        pass
    if app_id != "baseball":
        return None
    local_players = _workspace_comparison_players(state)
    if local_players:
        return None
    try:
        from suite_cloud_state import load_cloud_full_session

        cloud_state, _ = load_cloud_full_session(app_id)
        if not isinstance(cloud_state, dict) or not cloud_state:
            return None
        cloud_players = _workspace_comparison_players(cloud_state)
        if not cloud_players:
            return None
        if _comparison_user_explicitly_cleared(st):
            return None
        return "blank_comparison_would_erase_cloud"
    except Exception:
        return None


def _preserve_cloud_widget_fields_on_page_change(
    app_id: str,
    state: dict[str, Any],
) -> dict[str, Any]:
    """Page-only save: keep cloud comparison/trend widgets when leaving those pages."""
    if app_id != "baseball":
        return state
    try:
        from suite_cloud_state import load_cloud_full_session
    except ImportError:
        return state
    cloud_state, _ = load_cloud_full_session(app_id)
    if not isinstance(cloud_state, dict) or not cloud_state:
        return state
    out = copy.deepcopy(state)
    if not _workspace_comparison_players(out) and _workspace_comparison_players(cloud_state):
        cs = cloud_state.get("comparison_state")
        if isinstance(cs, dict):
            out["comparison_state"] = copy.deepcopy(cs)
        cloud_pf = cloud_state.get("page_filter_state")
        if isinstance(cloud_pf, dict):
            cmp_block = cloud_pf.get("Comparison Tool")
            if isinstance(cmp_block, dict):
                pf = out.setdefault("page_filter_state", {})
                if not isinstance(pf, dict):
                    pf = {}
                    out["page_filter_state"] = pf
                pf["Comparison Tool"] = copy.deepcopy(cmp_block)
        meta = cloud_state.get("baseball_workspace_state")
        if isinstance(meta, dict) and meta.get("comparison_players"):
            ws = out.setdefault("baseball_workspace_state", {})
            if isinstance(ws, dict):
                ws["comparison_players"] = copy.deepcopy(meta["comparison_players"])
    cloud_trend = _extract_page_players(cloud_state, "Trend Value")
    local_trend = _extract_page_players(out, "Trend Value")
    if cloud_trend and not local_trend:
        ts = cloud_state.get("trend_state")
        if isinstance(ts, dict):
            out["trend_state"] = copy.deepcopy(ts)
        cloud_pf = cloud_state.get("page_filter_state")
        if isinstance(cloud_pf, dict):
            trend_block = cloud_pf.get("Trend Value")
            if isinstance(trend_block, dict):
                pf = out.setdefault("page_filter_state", {})
                if not isinstance(pf, dict):
                    pf = {}
                    out["page_filter_state"] = pf
                pf["Trend Value"] = copy.deepcopy(trend_block)
    return out


def claim_user_page_ownership(st: Any, app_id: str, page: str) -> None:
    """Record explicit sidebar page selection; blocks stale cloud page overwrite."""
    selected = str(page or "").strip()
    if not selected:
        return
    ss = st.session_state
    ss[SESSION_USER_OWNED_PAGE_KEY] = selected
    ss["_suite_page_user_nav"] = True
    ss["requested_page"] = selected
    ss["active_page_source"] = "user_sidebar"
    try:
        from applied_math_return_insight import reconcile_stale_page_navigation

        reconcile_stale_page_navigation(st, app_id)
    except Exception:
        pass


def _user_page_blocks_cloud_overwrite(st: Any, cloud_page: str) -> bool:
    owned = str(st.session_state.get(SESSION_USER_OWNED_PAGE_KEY) or "").strip()
    current = _session_workspace_page(st)
    cloud = str(cloud_page or "").strip()
    if not owned or not current:
        return False
    return bool(owned == current and cloud and cloud != owned)


def _release_user_page_ownership_after_save(st: Any, saved_page: str) -> None:
    owned = str(st.session_state.get(SESSION_USER_OWNED_PAGE_KEY) or "").strip()
    saved = str(saved_page or "").strip()
    if owned and saved and owned == saved:
        st.session_state.pop(SESSION_USER_OWNED_PAGE_KEY, None)
        st.session_state["_suite_last_persisted_page"] = saved
        st.session_state.pop("_suite_page_user_nav", None)


def record_page_navigation_startup_diagnostics(st: Any, app_id: str) -> None:
    """?dev=1 trace for page ownership at startup (before sidebar interaction)."""
    ss = st.session_state
    has_resume = None
    consumed = None
    try:
        from suite_cloud_state import ami_return_resume_consumed, has_resume_query_params

        has_resume = has_resume_query_params(st, app_id)
        consumed = ami_return_resume_consumed(st, app_id)
    except Exception:
        pass
    try:
        from applied_math_return_insight import ami_resume_consumed

        consumed = ami_resume_consumed(st, app_id) if consumed is None else consumed
    except Exception:
        pass
    ss["_page_nav_startup_recorded"] = True
    ss["sidebar_selected_page"] = ss.get("main_sidebar_page")
    ss["active_page_source"] = ss.get("active_page_source")
    ss["_suite_page_user_nav"] = bool(ss.get("_suite_page_user_nav"))
    ss["_suite_cloud_target_page"] = ss.get("_suite_cloud_target_page")
    ss["_navigate_to_page"] = ss.get("_navigate_to_page")
    ss["_skip_page_restore_for"] = ss.get("_skip_page_restore_for")
    ss["ami_resume_consumed"] = consumed
    ss["has_resume_query_params"] = has_resume
    ss["final_page"] = ss.get("active_page")
    ss["_suite_user_owned_page"] = ss.get(SESSION_USER_OWNED_PAGE_KEY)


def record_sidebar_nav_diagnostics(
    st: Any,
    *,
    phase: str,
    rerun_source: str = "",
    requested_page: str = "",
    active_page_before: str | None = None,
    active_page_after: str | None = None,
    page_overwrite_source: str = "",
    page_change_detected: bool | None = None,
    page_change_force_save: bool | None = None,
) -> None:
    """?dev=1 trace for manual sidebar navigation vs cloud restore."""
    ss = st.session_state
    cloud_page = ss.get("_suite_cloud_fetch_active_page") or ss.get("_suite_page_sync_cloud_page")
    if cloud_page is None:
        try:
            from suite_cloud_state import load_cloud_full_session

            cloud_state, _ = load_cloud_full_session(str(ss.get("_suite_persist_app_id") or "baseball"))
            if isinstance(cloud_state, dict):
                cloud_page = cloud_state.get("active_page")
        except Exception:
            cloud_page = None
    ss["_suite_sidebar_nav_phase"] = phase
    if rerun_source:
        ss["_suite_sidebar_nav_rerun_source"] = rerun_source
    if requested_page:
        ss["requested_page"] = requested_page
    ss["sidebar_selected_page"] = ss.get("main_sidebar_page")
    ss["active_page_before"] = active_page_before if active_page_before is not None else ss.get("_suite_nav_active_page_before")
    ss["active_page_after"] = active_page_after if active_page_after is not None else ss.get("active_page")
    ss["final_page_after_sidebar_click"] = ss.get("active_page")
    ss["_suite_sidebar_nav_main_sidebar_page"] = ss.get("main_sidebar_page")
    ss["_suite_sidebar_nav_active_page"] = ss.get("active_page")
    ss["_suite_sidebar_nav_user_nav"] = bool(ss.get("_suite_page_user_nav"))
    ss["_suite_sidebar_nav_cloud_target"] = ss.get("_suite_cloud_target_page")
    ss["_suite_sidebar_nav_last_persisted_page"] = ss.get("_suite_last_persisted_page")
    ss["_navigate_to_page"] = ss.get("_navigate_to_page")
    ss["_skip_page_restore_for"] = ss.get("_skip_page_restore_for")
    ss["active_page_source"] = ss.get("active_page_source")
    ss["_suite_user_owned_page"] = ss.get(SESSION_USER_OWNED_PAGE_KEY)
    ss["_suite_sidebar_nav_cloud_restored_this_run"] = bool(
        ss.get("_cloud_workspace_restored_this_run")
    )
    ss["_suite_page_user_nav_flag"] = bool(ss.get("_suite_page_user_nav"))
    ss["cloud_active_page"] = cloud_page
    ss["final_page"] = ss.get("active_page")
    if page_overwrite_source:
        ss["page_overwrite_source"] = page_overwrite_source
    if page_change_detected is not None:
        ss["page_change_detected"] = page_change_detected
    if page_change_force_save is not None:
        ss["page_change_force_save"] = page_change_force_save


def _session_comparison_players(st: Any) -> list[str]:
    ss = st.session_state
    cs = ss.get("comparison_state")
    if isinstance(cs, dict):
        players = cs.get("players")
        if isinstance(players, list):
            return [str(p) for p in players if p][:3]
    cp = ss.get("compare_players")
    if isinstance(cp, list):
        return [str(p) for p in cp if p][:3]
    return []


def _record_workspace_sync_trace(
    st: Any,
    app_id: str,
    *,
    cloud_state: dict[str, Any],
    cloud_ts: str | None,
    disk_state: dict[str, Any],
    disk_ts: str | None,
    winner: str,
    reason: str,
    applied: bool,
    applied_state: dict[str, Any] | None = None,
) -> None:
    meta = {}
    if isinstance(cloud_state, dict):
        meta = cloud_state.get("baseball_workspace_state") or {}
        if not isinstance(meta, dict):
            meta = {}
    st.session_state["_suite_workspace_cloud_loaded"] = bool(cloud_state)
    st.session_state["_suite_workspace_local_loaded"] = bool(disk_state)
    st.session_state["_suite_workspace_winner"] = winner
    st.session_state["_suite_workspace_winner_reason"] = reason
    st.session_state["_suite_workspace_apply_success"] = applied
    if applied and isinstance(applied_state, dict):
        page = str(applied_state.get("active_page") or "")
        st.session_state["_suite_workspace_applied_page"] = page
        st.session_state["_suite_workspace_applied_comparison_players"] = _extract_page_players(
            applied_state, "Comparison Tool"
        )
        st.session_state["_suite_workspace_applied_trend_players"] = _extract_page_players(
            applied_state, "Trend Value"
        )
    st.session_state["_suite_persist_debug_cloud_ts"] = cloud_ts
    st.session_state["_suite_persist_debug_disk_ts"] = disk_ts
    st.session_state["_suite_persist_debug_pick_source"] = winner
    st.session_state["_suite_persist_debug_pick_reason"] = reason


def _record_startup_restore_diagnostics(
    st: Any,
    app_id: str,
    *,
    cloud_state: dict[str, Any],
    cloud_ts: str | None,
    disk_state: dict[str, Any],
    disk_ts: str | None,
    picked_source: str,
    picked_reason: str,
    should_apply: bool,
    apply_reason: str,
    skip_reason: str | None = None,
    applied: bool = False,
) -> None:
    try:
        from suite_cloud_state import probe_cloud_restore_diagnostics
    except ImportError:
        probe_cloud_restore_diagnostics = None  # type: ignore[assignment]

    diag = probe_cloud_restore_diagnostics(st, app_id) if probe_cloud_restore_diagnostics else {}
    cloud_players = _workspace_comparison_players(cloud_state) if cloud_state else []
    st.session_state["_suite_cloud_fetch_attempted"] = True
    st.session_state["_suite_cloud_fetch_success"] = bool(cloud_state) or bool(
        diag.get("cloud_has_full_session")
    )
    st.session_state["_suite_cloud_fetch_user_id"] = (diag.get("suite_user_id") or "")[:32] or None
    st.session_state["_suite_cloud_fetch_updated_at"] = cloud_ts or diag.get("cloud_updated_at")
    st.session_state["_suite_cloud_fetch_active_page"] = (
        cloud_state.get("active_page")
        if isinstance(cloud_state, dict)
        else None
    )
    st.session_state["_suite_cloud_fetch_comparison_players"] = cloud_players or None
    st.session_state["_suite_restore_decision"] = "applied" if applied else "skipped"
    st.session_state["_suite_restore_skip_reason"] = skip_reason
    st.session_state["_suite_restore_should_apply"] = should_apply
    st.session_state["_suite_restore_apply_reason"] = apply_reason
    st.session_state["_suite_restore_pick_source"] = picked_source
    st.session_state["_suite_restore_pick_reason"] = picked_reason
    st.session_state["_suite_disk_restore_after_cloud"] = picked_source == "disk" and bool(cloud_state)
    st.session_state["_suite_post_restore_active_page"] = st.session_state.get("active_page")
    st.session_state["_suite_post_restore_comparison_players"] = _session_comparison_players(st) or None


def sync_workspace_protocol(
    st: Any,
    app_id: str,
    *,
    apply_state: Callable[[Any, dict[str, Any]], None],
    cloud_first: bool = True,
    build_local: Callable[[Any], dict[str, Any]] | None = None,
) -> bool:
    """
    Authoritative workspace sync before sidebar widgets.

    On first sync per browser session, apply the picked cloud/disk blob atomically,
    block autosave for this rerun, and lock the restore fingerprint so stale local
    state is not written back to cloud on startup.

    A later apply over a session that already holds the account's work (another device saved,
    or a refused save was rebased) merges instead: what this session changed since it last
    loaded or saved is kept (``workspace_merge``). Widget edits that arrived with this rerun are
    re-applied after any restore, so the edit that caused the rerun is never reverted.
    """
    import workspace_merge as wm

    reapply = bool(st.session_state.get(wm.REAPPLY_KEY_PREFIX + app_id))
    st.session_state["_suite_persist_app_id"] = app_id
    st.session_state["_suite_workspace_sync_attempted"] = True
    st.session_state.pop("_suite_persist_restore_skip_reason", None)
    record_page_navigation_startup_diagnostics(st, app_id)
    try:
        from applied_math_return_insight import reconcile_stale_page_navigation

        reconcile_stale_page_navigation(st, app_id)
    except Exception:
        pass

    try:
        from suite_cloud_state import (
            load_cloud_full_session,
            parse_persist_timestamp,
            pick_restore_session,
            reconcile_stale_resume_session_flags,
            should_skip_workspace_restore_for_resume,
        )
    except ImportError:
        st.session_state["_suite_persist_restore_skip_reason"] = "cloud module missing"
        _record_workspace_sync_trace(
            st, app_id, cloud_state={}, cloud_ts=None, disk_state={}, disk_ts=None,
            winner="none", reason="cloud module missing", applied=False,
        )
        return False

    stale_cleared = reconcile_stale_resume_session_flags(st, app_id)
    st.session_state["_suite_stale_resume_flags_cleared"] = stale_cleared or None
    skip_resume_restore = should_skip_workspace_restore_for_resume(st, app_id, reconcile_first=False)
    if skip_resume_restore:
        st.session_state["_suite_resume_insight_hydration_only"] = True
        reason = "resume query params — workspace sync skipped"
        st.session_state["_suite_persist_restore_skip_reason"] = reason
        _mark_workspace_sync_skipped(st, app_id, reason)
        _record_workspace_sync_trace(
            st,
            app_id,
            cloud_state={},
            cloud_ts=None,
            disk_state={},
            disk_ts=None,
            winner="none",
            reason=reason,
            applied=False,
        )
        _record_startup_restore_diagnostics(
            st,
            app_id,
            cloud_state={},
            cloud_ts=None,
            disk_state={},
            disk_ts=None,
            picked_source="none",
            picked_reason=reason,
            should_apply=False,
            apply_reason="",
            skip_reason=reason,
        )
        return False

    dirty_key = _local_dirty_key(app_id)
    st.session_state.pop("_suite_workspace_sync_skipped_no_apply", None)

    from suite_cloud_state import (
        CLOUD_READ_ERROR,
        CLOUD_READ_NOT_FOUND,
        CLOUD_READ_NOT_READY,
        CLOUD_READ_OK,
        CLOUD_RECONCILED_KEY,
        cloud_read_failure,
        load_cloud_full_session_status,
        mark_cloud_reconciled,
    )
    from workspace_cloud_guard import note_cloud_revision_seen

    failure = cloud_read_failure(st.session_state)
    if failure is not None and _cloud_read_retry_wait(failure) > 0:
        # Still inside the retry backoff after a failed read: keep the session as it is and keep
        # cloud saves paused (save_cloud_full_session refuses while the failure is unresolved).
        reason = "cloud read failed — waiting to retry; cloud saves paused"
        st.session_state["_suite_persist_restore_skip_reason"] = reason
        _mark_workspace_sync_skipped(st, app_id, reason)
        return False

    cloud_read = load_cloud_full_session_status(app_id)
    cloud_state, cloud_ts = cloud_read.state, cloud_read.updated_at
    disk_state, disk_warn, disk_ts = _load_raw(app_id)
    if disk_warn:
        st.session_state[_SESSION_INVALID_WARN_KEY] = disk_warn

    if cloud_read.status == CLOUD_READ_NOT_READY:
        reason = "auth not ready — saved data not loaded; cloud saves paused"
        st.session_state["_suite_persist_restore_skip_reason"] = reason
        st.session_state["_suite_cloud_auth_not_ready"] = True
        st.session_state.pop(CLOUD_RECONCILED_KEY, None)
        _mark_workspace_sync_skipped(st, app_id, reason)
        _record_startup_restore_diagnostics(
            st, app_id,
            cloud_state={}, cloud_ts=None,
            disk_state=disk_state, disk_ts=disk_ts,
            picked_source="none", picked_reason=reason,
            should_apply=False, apply_reason="", skip_reason=reason,
        )
        return False

    if cloud_read.status == CLOUD_READ_ERROR:
        # The store did not answer. This is not "no saved data": applying the disk copy could show
        # (and later save) stale state, so apply nothing and keep cloud saves paused until a retry
        # succeeds. The user is told (show_persistence_messages).
        reason = "cloud read failed — saved data not loaded; cloud saves paused"
        st.session_state["_suite_persist_restore_skip_reason"] = reason
        _mark_workspace_sync_skipped(st, app_id, reason)
        _record_startup_restore_diagnostics(
            st, app_id,
            cloud_state={}, cloud_ts=None,
            disk_state=disk_state, disk_ts=disk_ts,
            picked_source="none", picked_reason=reason,
            should_apply=False, apply_reason="", skip_reason=reason,
        )
        return False

    if (
        failure is not None
        and not st.session_state.get(CLOUD_RECONCILED_KEY)
        and wm.merge_base(st.session_state, app_id) is None
    ):
        # The store answered after a failure, but this session never loaded the saved data.
        # Whatever it holds now (edits made during the outage included) must not reach the cloud:
        # restore from the saved copy as a first sync. (A session that did load it has a base, so
        # its outage edits are real work: they are saved, or merged if the account moved on.)
        st.session_state.pop(dirty_key, None)
        st.session_state.pop(_workspace_synced_key(app_id), None)

    cloud_epoch = parse_persist_timestamp(cloud_ts)
    disk_epoch = parse_persist_timestamp(disk_ts)
    cloud_newer_than_disk = bool(cloud_ts and cloud_epoch > disk_epoch)

    if st.session_state.get(dirty_key) and not cloud_newer_than_disk and not reapply:
        reason = "local unsaved edits — workspace sync skipped"
        st.session_state["_suite_persist_restore_skip_reason"] = reason
        if st.session_state.get(CLOUD_RECONCILED_KEY):
            mark_cloud_reconciled(st.session_state)
        _mark_workspace_sync_skipped(st, app_id, reason)
        _record_startup_restore_diagnostics(
            st, app_id,
            cloud_state=cloud_state, cloud_ts=cloud_ts,
            disk_state=disk_state, disk_ts=disk_ts,
            picked_source="none", picked_reason=reason,
            should_apply=False, apply_reason="", skip_reason=reason,
        )
        return False

    if st.session_state.get("_suite_page_user_nav") and not reapply:
        synced_key = _workspace_synced_key(app_id)
        already_synced = bool(st.session_state.get(synced_key))
        # Deep-link / refresh often sets user-nav from ?active_page= before the
        # first workspace hydrate. Skipping that first sync left Solo Draft
        # Complete rooms on disk but never restored into session (setup UI).
        if already_synced:
            reason = "user page navigation — workspace sync skipped"
            if st.session_state.get(CLOUD_RECONCILED_KEY):
                mark_cloud_reconciled(st.session_state)
            _mark_user_nav_sync_skipped(st, reason)
            _record_startup_restore_diagnostics(
                st, app_id,
                cloud_state=cloud_state, cloud_ts=cloud_ts,
                disk_state=disk_state, disk_ts=disk_ts,
                picked_source="none", picked_reason=reason,
                should_apply=False, apply_reason="", skip_reason=reason,
            )
            return False
        st.session_state["_suite_persist_restore_skip_reason"] = (
            "user page navigation — first sync still applied"
        )

    if not cloud_state and not disk_state:
        reason = "no workspace blob"
        _record_workspace_sync_trace(
            st, app_id, cloud_state={}, cloud_ts=cloud_ts, disk_state={}, disk_ts=disk_ts,
            winner="none", reason="empty", applied=False,
        )
        st.session_state["_suite_persist_restore_skip_reason"] = reason
        if _cloud_storage_disabled():
            # Local install: disk is the only store and it is empty — a new workspace with
            # nothing to protect. Blocking autosave here meant its first league never saved.
            # (With cloud storage a failed read also looks empty, so keep the guard there.)
            st.session_state["_suite_workspace_sync_skipped_no_apply"] = True
        elif cloud_read.status == CLOUD_READ_NOT_FOUND:
            # The signed-in account's read answered: no saved session, and this device has no copy
            # of the account's own workspace either. A brand-new account has nothing to protect, so
            # its first edits and first picks autosave (they used to sit in the browser session only
            # until Save Draft Board Now). A write here is create-only: the save re-reads first, and
            # if the other device created the account's row meanwhile, the write is refused as
            # stale and merged against this empty base (both first boards go to the board prompt).
            mark_cloud_reconciled(st.session_state)
            note_cloud_revision_seen(st.session_state, cloud_ts, confirmed_empty=True)
            wm.record_base(st.session_state, app_id, {})
            st.session_state[_workspace_synced_key(app_id)] = True
            st.session_state["_suite_persist_restore_skip_reason"] = "new account — nothing saved yet"
        else:
            reason = "cloud read inconclusive — saved data not loaded; cloud saves paused"
            st.session_state["_suite_persist_restore_skip_reason"] = reason
            _mark_workspace_sync_skipped(st, app_id, reason)
        _record_startup_restore_diagnostics(
            st, app_id,
            cloud_state={}, cloud_ts=cloud_ts, disk_state={}, disk_ts=disk_ts,
            picked_source="none", picked_reason=reason,
            should_apply=False, apply_reason="", skip_reason=reason,
        )
        return False

    picked = pick_restore_session(
        cloud_state,
        cloud_ts,
        disk_state,
        disk_ts,
        local_dirty=False,
        cloud_first=cloud_first,
    )
    if reapply and cloud_state and cloud_read.status == CLOUD_READ_OK and picked.source != "cloud":
        from suite_cloud_state import RestorePickResult

        picked = RestorePickResult(cloud_state, "cloud", "reapply_account_state", cloud_ts, disk_ts)
    if not picked.state:
        _record_workspace_sync_trace(
            st, app_id, cloud_state=cloud_state, cloud_ts=cloud_ts,
            disk_state=disk_state, disk_ts=disk_ts, winner="none",
            reason=picked.reason, applied=False,
        )
        _mark_workspace_sync_skipped(st, app_id, picked.reason)
        _record_startup_restore_diagnostics(
            st, app_id,
            cloud_state=cloud_state, cloud_ts=cloud_ts,
            disk_state=disk_state, disk_ts=disk_ts,
            picked_source="none", picked_reason=picked.reason,
            should_apply=False, apply_reason="", skip_reason=picked.reason,
        )
        return False

    synced_key = _workspace_synced_key(app_id)
    applied_key = _applied_cloud_ts_key(app_id)
    applied_ts = st.session_state.get(applied_key)
    applied_epoch = parse_persist_timestamp(applied_ts)
    already_synced = bool(st.session_state.get(synced_key))
    first_sync = not already_synced
    cloud_newer_than_applied = bool(cloud_ts and cloud_epoch > applied_epoch)
    page = _workspace_page_from_blob(app_id, picked.state)
    current_page = _session_workspace_page(st)
    page_mismatch = bool(page and current_page and page != current_page)
    cloud_players = _workspace_comparison_players(picked.state) if picked.source == "cloud" else []
    local_players = _session_comparison_players(st)
    comparison_mismatch = bool(
        picked.source == "cloud"
        and cloud_players != local_players
    )
    st.session_state["_suite_workspace_cloud_comparison_players"] = cloud_players or None
    st.session_state["_suite_workspace_local_comparison_players"] = local_players or None
    st.session_state["_suite_workspace_comparison_mismatch"] = comparison_mismatch
    st.session_state["_suite_already_synced_before_restore"] = already_synced

    apply_reasons: list[str] = []
    if first_sync:
        apply_reasons.append("first_sync")
    if reapply:
        apply_reasons.append("reapply_account_state")
    if cloud_newer_than_applied:
        apply_reasons.append("cloud_newer_than_applied")
    if cloud_newer_than_disk:
        apply_reasons.append("cloud_newer_than_disk")
    page_mismatch_apply = bool(
        page_mismatch
        and (first_sync or cloud_newer_than_applied or cloud_newer_than_disk)
        and not _user_page_blocks_cloud_overwrite(st, page)
    )
    if page_mismatch:
        apply_reasons.append("page_mismatch")
    if page_mismatch_apply:
        apply_reasons.append("page_mismatch_apply")
    comparison_mismatch_apply = bool(
        comparison_mismatch
        and (first_sync or cloud_newer_than_applied or cloud_newer_than_disk)
    )
    if comparison_mismatch:
        apply_reasons.append("comparison_mismatch")
    if comparison_mismatch_apply:
        apply_reasons.append("comparison_mismatch_apply")

    should_apply = bool(
        picked.state
        and (
            first_sync
            or reapply
            or cloud_newer_than_applied
            or cloud_newer_than_disk
            or page_mismatch_apply
            or comparison_mismatch_apply
        )
    )
    apply_reason = ", ".join(apply_reasons) if apply_reasons else "none"
    st.session_state.pop(wm.REAPPLY_KEY_PREFIX + app_id, None)

    if cloud_newer_than_disk and picked.source == "cloud":
        st.session_state.pop(synced_key, None)

    if not should_apply:
        skip_reason = f"workspace already synced ({apply_reason or 'no trigger'})"
        st.session_state["_suite_persist_restore_skip_reason"] = skip_reason
        if st.session_state.get(CLOUD_RECONCILED_KEY):
            # Synced earlier and the store answered now: a transient read failure is over.
            mark_cloud_reconciled(st.session_state)
        _record_workspace_sync_trace(
            st, app_id, cloud_state=cloud_state, cloud_ts=cloud_ts,
            disk_state=disk_state, disk_ts=disk_ts, winner=picked.source,
            reason="already synced", applied=False,
        )
        _record_startup_restore_diagnostics(
            st, app_id,
            cloud_state=cloud_state, cloud_ts=cloud_ts,
            disk_state=disk_state, disk_ts=disk_ts,
            picked_source=picked.source, picked_reason=picked.reason,
            should_apply=False, apply_reason=apply_reason, skip_reason=skip_reason,
        )
        return False

    edits = wm.widget_edits_this_run()
    to_apply = picked.state
    local_contributed = False
    base = wm.merge_base(st.session_state, app_id)
    if picked.source == "cloud" and already_synced and base is not None and build_local is not None:
        try:
            local_now = build_local(st)
        except Exception:
            local_now = None
        if isinstance(local_now, dict):
            merged, conflicts = wm.three_way_merge(
                wm.merge_base(st.session_state, app_id, local_now), local_now, picked.state
            )
            conflicts = wm.prefer_newer_live_draft(merged, conflicts, local_now, picked.state)
            if wm.board_conflicted(conflicts):
                # Leave this session as it is: its board saves stay refused as stale, and
                # draft_board_reconcile asks which board to keep.
                st.session_state[synced_key] = True
                st.session_state["_suite_persist_restore_skip_reason"] = "board changed on both devices"
                _record_workspace_sync_trace(
                    st, app_id, cloud_state=cloud_state, cloud_ts=cloud_ts,
                    disk_state=disk_state, disk_ts=disk_ts, winner=picked.source,
                    reason="board conflict", applied=False,
                )
                return False
            if st.session_state.pop(wm.RESOLUTION_KEY_PREFIX + app_id, None) == "remote":
                for row in wm.open_conflicts(st.session_state, app_id):
                    path = tuple(row.get("path") or ())
                    if path:
                        wm.set_path(merged, path, wm.get_path(picked.state, path))
                st.session_state.pop(wm.CONFLICTS_KEY_PREFIX + app_id, None)
            else:
                if conflicts:
                    wm.note_conflicts(st.session_state, app_id, conflicts, local_now, picked.state)
                wm.keep_local_for_conflicts(st.session_state, app_id, merged, local_now)
            local_contributed = wm.remote_contributed(picked.state, merged)
            to_apply = merged
            st.session_state["_suite_workspace_merge_trace"] = {
                "local_kept": local_contributed,
                "conflicts": [wm.conflict_label(p) for p in conflicts],
            }
    # The page is this browser tab's, not account data. Only the first restore of a session returns
    # to the saved page; an apply later in the session (a merge after a save, another device's newer
    # save) keeps the page the user is on. Without this, creating or joining a Shared Draft room
    # (a save that merged with a newer cloud copy) sent the user to the copy's saved page, Home.
    # "First restore" is this browser session's first applied state, recorded once: the workspace
    # synced flag is not reliable for this (it is cleared whenever the cloud copy is newer than disk,
    # which on hosted is almost every sync).
    page_restored_key = f"_suite_session_page_restored::{app_id}"
    keep_page = None
    if st.session_state.get(page_restored_key):
        ss = st.session_state
        current = str(ss.get("active_page") or "").strip()
        if current:
            keep_page = (current, ss.get("main_sidebar_page"), "_navigate_to_page" in ss)
    try:
        apply_state(st, to_apply)
        if picked.source == "cloud":
            # What the account holds right now: a restored, unchanged draft shows "Saved", not "Saving…".
            try:
                from live_draft_save_status import record_cloud_saved

                record_cloud_saved(st.session_state, picked.state)
            except Exception:
                pass
        st.session_state[page_restored_key] = True
        if keep_page is not None:
            ss = st.session_state
            if str(ss.get("active_page") or "").strip() != keep_page[0]:
                ss["_suite_reapply_page_kept"] = {"kept": keep_page[0], "blob_page": ss.get("active_page")}
            ss["active_page"] = keep_page[0]
            if keep_page[1]:
                ss["main_sidebar_page"] = keep_page[1]
            if not keep_page[2]:
                ss.pop("_navigate_to_page", None)  # a navigation the apply added, not the user
    except Exception as exc:
        reason = f"apply_state failed: {exc}"
        st.session_state["_suite_persist_restore_skip_reason"] = reason
        _mark_workspace_sync_skipped(st, app_id, reason)
        _record_workspace_sync_trace(
            st, app_id, cloud_state=cloud_state, cloud_ts=cloud_ts,
            disk_state=disk_state, disk_ts=disk_ts, winner=picked.source,
            reason=str(exc), applied=False,
        )
        return False

    _lock_fingerprint_after_restore(st, app_id, picked.state)
    if cloud_read.status == CLOUD_READ_OK:
        note_cloud_revision_seen(st.session_state, cloud_ts)
    elif cloud_read.status == CLOUD_READ_NOT_FOUND:
        note_cloud_revision_seen(st.session_state, cloud_ts, confirmed_empty=True)
    mark_cloud_reconciled(st.session_state)  # applied after a read the store answered
    st.session_state[synced_key] = True
    st.session_state[f"{_SESSION_RESTORED_PREFIX}{app_id}"] = True
    st.session_state[dirty_key] = False
    st.session_state[_autosave_block_key(app_id)] = True
    st.session_state["_suite_autosave_block_reason"] = "post-restore cooldown"
    reapplied = wm.reapply_widget_edits(st.session_state, edits)
    if reapplied or local_contributed:
        # This session holds work the account does not have yet; it must save, not cool down.
        st.session_state[dirty_key] = True
        st.session_state.pop(_autosave_block_key(app_id), None)
        st.session_state[f"_suite_restore_reconciled::{app_id}"] = True  # the difference is real work
        st.session_state["_suite_workspace_edits_kept_through_restore"] = sorted(reapplied)
    if picked.source == "cloud":
        wm.record_base(st.session_state, app_id, picked.state)
        wm.release_merge_base(st.session_state, app_id)  # the merged state is what this session shows now
    st.session_state["_cloud_workspace_restored"] = picked.source == "cloud"
    st.session_state["_cloud_workspace_restored_this_run"] = picked.source == "cloud"
    st.session_state["_suite_persist_restore_applied"] = True
    st.session_state["_suite_persist_last_restore_at"] = _utc_now_iso()
    st.session_state["_suite_persist_last_restore_source"] = picked.source
    st.session_state["_suite_persist_last_restore_reason"] = picked.reason

    if picked.source == "cloud":
        st.session_state[applied_key] = cloud_ts or _utc_now_iso()
        save_user_state(app_id, picked.state)
        st.session_state[_SESSION_CLOUD_BANNER_KEY] = True
        _note_restored_board_from_cloud(st.session_state, picked.state)
    elif picked.source == "disk":
        st.session_state[applied_key] = disk_ts or _utc_now_iso()
        st.session_state[_SESSION_BANNER_KEY] = "Loaded your last session"

    _record_workspace_sync_trace(
        st, app_id, cloud_state=cloud_state, cloud_ts=cloud_ts,
        disk_state=disk_state, disk_ts=disk_ts, winner=picked.source,
        reason=picked.reason, applied=True, applied_state=picked.state,
    )
    _record_startup_restore_diagnostics(
        st, app_id,
        cloud_state=cloud_state, cloud_ts=cloud_ts,
        disk_state=disk_state, disk_ts=disk_ts,
        picked_source=picked.source, picked_reason=picked.reason,
        should_apply=True, apply_reason=apply_reason, skip_reason=None, applied=True,
    )
    st.session_state.pop("_suite_persist_restore_skip_reason", None)
    return True


def _record_restore_debug_meta(
    st: Any,
    app_id: str,
    *,
    cloud_ts: str | None,
    disk_ts: str | None,
    pick_source: str,
    pick_reason: str,
    local_dirty: bool,
) -> None:
    st.session_state["_suite_persist_debug_cloud_ts"] = cloud_ts
    st.session_state["_suite_persist_debug_disk_ts"] = disk_ts
    st.session_state["_suite_persist_debug_pick_source"] = pick_source
    st.session_state["_suite_persist_debug_pick_reason"] = pick_reason
    st.session_state[_local_dirty_key(app_id)] = local_dirty


def _set_restore_skip_reason(st: Any, reason: str) -> None:
    st.session_state["_suite_persist_restore_skip_reason"] = reason


def _restore_cloud_first(has_disk_state: bool) -> bool:
    try:
        from suite_workspace import workspace_restore_cloud_first

        return workspace_restore_cloud_first(has_disk_state=has_disk_state)
    except ImportError:
        return not has_disk_state


def restore_once(
    st: Any,
    app_id: str,
    *,
    apply_state: Callable[[Any, dict[str, Any]], None],
    cloud_resync_needed: Callable[[Any, dict[str, Any], str | None], tuple[bool, str]] | None = None,
) -> bool:
    """
    Restore on direct open; re-apply when cloud is newer than last apply.

    When ``cloud_resync_needed`` returns True, re-applies cloud state even if
    ``updated_at`` is not newer than ``last_applied`` (cross-device content drift).

    Skipped when Continue/deep-link query params are present, or when this
    device has unsaved local edits (``_suite_persist_local_dirty``).
    """
    st.session_state["_suite_persist_app_id"] = app_id
    st.session_state.pop("_suite_persist_restore_skip_reason", None)
    flag = f"{_SESSION_RESTORED_PREFIX}{app_id}"
    dirty_key = _local_dirty_key(app_id)
    applied_cloud_key = _applied_cloud_ts_key(app_id)
    local_dirty = bool(st.session_state.get(dirty_key))

    disk_state, disk_warn, disk_ts = _load_raw(app_id)
    if disk_warn:
        st.session_state[_SESSION_INVALID_WARN_KEY] = disk_warn

    skip_cloud = False
    try:
        from suite_cloud_state import has_resume_query_params

        skip_cloud = has_resume_query_params(st, app_id)
    except ImportError:
        pass

    if skip_cloud:
        st.session_state["_suite_resume_insight_hydration_only"] = True

    cloud_state: dict[str, Any] = {}
    cloud_ts: str | None = None
    pick_source = "none"
    pick_reason = "none"
    from_cloud = False
    state: dict[str, Any] = {}

    try:
        from suite_cloud_state import load_cloud_full_session, pick_restore_session, parse_persist_timestamp

        cloud_state, cloud_ts = load_cloud_full_session(app_id)
        already_restored = st.session_state.get(flag)
        applied_cloud_ts = st.session_state.get(applied_cloud_key)
        content_resync = False
        content_resync_detail = ""
        if cloud_resync_needed and cloud_state:
            content_resync, content_resync_detail = cloud_resync_needed(st, cloud_state, cloud_ts)
        st.session_state["_suite_persist_content_resync_needed"] = content_resync
        st.session_state["_suite_persist_content_resync_detail"] = content_resync_detail or None

        if already_restored:
            if local_dirty:
                _set_restore_skip_reason(st, "already restored this session; local unsaved edits")
                _record_restore_debug_meta(
                    st,
                    app_id,
                    cloud_ts=cloud_ts,
                    disk_ts=disk_ts,
                    pick_source="skipped",
                    pick_reason="local unsaved edits",
                    local_dirty=True,
                )
                return False
            cloud_newer = parse_persist_timestamp(cloud_ts) > parse_persist_timestamp(applied_cloud_ts)
            if not content_resync and cloud_state and not cloud_newer:
                _set_restore_skip_reason(st, "already restored this session; cloud not newer than last apply")
                _record_restore_debug_meta(
                    st,
                    app_id,
                    cloud_ts=cloud_ts,
                    disk_ts=disk_ts,
                    pick_source="skipped",
                    pick_reason="cloud not newer than last apply",
                    local_dirty=False,
                )
                return False

        if content_resync and cloud_state:
            state = copy.deepcopy(cloud_state)
            pick_source = "cloud"
            pick_reason = f"content resync ({content_resync_detail or 'drift'})"
            from_cloud = True
        else:
            picked = pick_restore_session(
                cloud_state,
                cloud_ts,
                disk_state,
                disk_ts,
                local_dirty=local_dirty,
                cloud_first=_restore_cloud_first(bool(disk_state)),
            )
            state = picked.state
            pick_source = picked.source
            pick_reason = picked.reason
            from_cloud = picked.source == "cloud"

        st.session_state["_suite_persist_debug_cloud_ts"] = cloud_ts
        st.session_state["_suite_persist_debug_disk_ts"] = disk_ts
        st.session_state["_suite_persist_debug_pick_source"] = pick_source
        st.session_state["_suite_persist_debug_pick_reason"] = pick_reason
    except ImportError:
        state = disk_state
        pick_source = "disk"
        pick_reason = "cloud module missing"
        _set_restore_skip_reason(st, "cloud module missing; disk-only pick")
    except Exception as exc:
        state = disk_state
        pick_source = "disk"
        pick_reason = "cloud load error"
        _set_restore_skip_reason(st, f"cloud load error: {exc}; disk-only pick")

    if not state:
        _set_restore_skip_reason(
            st,
            "no restore source loaded "
            f"(cloud_blob={'yes' if cloud_state else 'no'}, disk_blob={'yes' if disk_state else 'no'}, "
            f"pick_reason={pick_reason!r})",
        )
        return False

    try:
        apply_state(st, state)
    except Exception as exc:
        _set_restore_skip_reason(st, f"apply_state failed: {exc}")
        st.session_state[_SESSION_INVALID_WARN_KEY] = (
            "Some saved settings could not be restored; using defaults."
        )
        return False

    st.session_state[flag] = True

    try:
        import hashlib
        import json

        blob = json.dumps(state, sort_keys=True, default=str)
        st.session_state[_restored_fp_key(app_id)] = hashlib.sha256(blob.encode("utf-8")).hexdigest()[:20]
    except Exception:
        pass

    if from_cloud:
        st.session_state[applied_cloud_key] = cloud_ts or _utc_now_iso()
    elif pick_source == "disk":
        st.session_state[applied_cloud_key] = disk_ts or _utc_now_iso()
    st.session_state[dirty_key] = False

    if from_cloud:
        save_user_state(app_id, state)

    st.session_state["_suite_persist_last_restore_at"] = _utc_now_iso()
    st.session_state["_suite_persist_last_restore_source"] = pick_source
    st.session_state["_suite_persist_last_restore_reason"] = pick_reason
    st.session_state["_suite_persist_restore_applied"] = True

    if from_cloud:
        st.session_state[_SESSION_CLOUD_BANNER_KEY] = True
        _note_restored_board_from_cloud(st.session_state, state)
    else:
        st.session_state[_SESSION_BANNER_KEY] = "Loaded your last session"
    return True


def _workspace_page_from_blob(app_id: str, state: dict[str, Any]) -> str:
    """Extract navigable page id from a persisted workspace blob."""
    if not isinstance(state, dict):
        return ""
    app = str(app_id or "").strip()
    if app == "music":
        core = state.get("core") if isinstance(state.get("core"), dict) else {}
        session = state.get("session") if isinstance(state.get("session"), dict) else {}
        meta = state.get("music_workspace_state") if isinstance(state.get("music_workspace_state"), dict) else {}
        page = str(
            meta.get("studio_page")
            or core.get("studio_page")
            or session.get("studio_page")
            or meta.get("page")
            or ""
        ).strip()
        return page
    return str(state.get("active_page") or "").strip()


def _session_workspace_page(st: Any) -> str:
    ss = st.session_state
    app_id = str(ss.get("_suite_persist_app_id") or "").strip()
    if app_id == "music":
        studio = str(ss.get("studio_page") or "").strip()
        if studio:
            return studio
    coach_page = str(ss.get("_music_coach_workspace_page") or "").strip()
    if coach_page:
        return coach_page
    studio = str(ss.get("studio_page") or "").strip()
    if studio:
        return studio
    active = str(ss.get("active_page") or "").strip()
    sidebar = str(ss.get("main_sidebar_page") or "").strip()
    if sidebar and active and sidebar != active:
        return sidebar
    return active or sidebar


def _record_page_sync_decision(
    st: Any,
    app_id: str,
    *,
    cloud_state: dict[str, Any],
    cloud_ts: str | None,
    disk_state: dict[str, Any],
    disk_ts: str | None,
    picked_source: str,
    picked_reason: str,
    cloud_first: bool,
    local_dirty: bool,
) -> None:
    try:
        from suite_cloud_state import parse_persist_timestamp
    except ImportError:
        parse_persist_timestamp = _parse_ts_simple  # type: ignore[assignment]

    applied_ts = st.session_state.get(_applied_cloud_ts_key(app_id))
    cloud_epoch = parse_persist_timestamp(cloud_ts)
    disk_epoch = parse_persist_timestamp(disk_ts)
    applied_epoch = parse_persist_timestamp(applied_ts)
    local_epoch = max(disk_epoch, applied_epoch)

    st.session_state["_suite_page_sync_cloud_first"] = cloud_first
    st.session_state["_suite_page_sync_cloud_exists"] = bool(cloud_state)
    st.session_state["_suite_page_sync_local_exists"] = bool(disk_state)
    st.session_state["_suite_page_sync_local_dirty"] = local_dirty
    st.session_state["_suite_page_sync_cloud_newer_than_local"] = (
        cloud_epoch > local_epoch if cloud_ts else False
    )
    st.session_state["_suite_persist_debug_cloud_ts"] = cloud_ts
    st.session_state["_suite_persist_debug_disk_ts"] = disk_ts
    st.session_state["_suite_persist_debug_pick_source"] = picked_source
    st.session_state["_suite_persist_debug_pick_reason"] = picked_reason
    if isinstance(cloud_state, dict):
        st.session_state["_suite_page_sync_cloud_page"] = cloud_state.get("active_page")


def sync_cloud_workspace_before_sidebar(
    st: Any,
    app_id: str,
    *,
    apply_state: Callable[[Any, dict[str, Any]], None],
    cloud_first: bool = True,
) -> bool:
    """
    Apply cloud workspace before sidebar widgets render.

    Re-applies when the cloud page differs from the current session page, when
    cloud is newer than last apply, or on first open — not only when cloud ts
    beats applied ts (which restore_once may have already set this run).
    """
    st.session_state["_suite_persist_app_id"] = app_id
    st.session_state["_suite_page_sync_restore_attempted"] = True
    record_page_navigation_startup_diagnostics(st, app_id)
    try:
        from applied_math_return_insight import reconcile_stale_page_navigation

        reconcile_stale_page_navigation(st, app_id)
    except Exception:
        pass

    try:
        from suite_cloud_state import (
            has_resume_query_params,
            load_cloud_full_session,
            parse_persist_timestamp,
            pick_restore_session,
        )
    except ImportError:
        st.session_state["_suite_persist_restore_skip_reason"] = "cloud module missing"
        return False

    if has_resume_query_params(st, app_id):
        st.session_state["_suite_resume_insight_hydration_only"] = True

    dirty_key = _local_dirty_key(app_id)
    local_dirty = bool(st.session_state.get(dirty_key))
    if local_dirty:
        st.session_state["_suite_persist_restore_skip_reason"] = (
            "local unsaved edits — page sync skipped"
        )
        return False

    if st.session_state.get("_suite_page_user_nav"):
        st.session_state["_suite_persist_restore_skip_reason"] = (
            "user page navigation — page sync skipped"
        )
        return False

    cloud_state, cloud_ts = load_cloud_full_session(app_id)
    disk_state, _, disk_ts = _load_raw(app_id)
    if not isinstance(cloud_state, dict) or not cloud_state:
        _record_page_sync_decision(
            st,
            app_id,
            cloud_state={},
            cloud_ts=cloud_ts,
            disk_state=disk_state,
            disk_ts=disk_ts,
            picked_source="none",
            picked_reason="cloud full_session empty",
            cloud_first=cloud_first,
            local_dirty=local_dirty,
        )
        st.session_state["_suite_persist_restore_skip_reason"] = "cloud full_session empty"
        return False

    picked = pick_restore_session(
        cloud_state,
        cloud_ts,
        disk_state,
        disk_ts,
        local_dirty=False,
        cloud_first=cloud_first,
    )
    _record_page_sync_decision(
        st,
        app_id,
        cloud_state=cloud_state,
        cloud_ts=cloud_ts,
        disk_state=disk_state,
        disk_ts=disk_ts,
        picked_source=picked.source,
        picked_reason=picked.reason,
        cloud_first=cloud_first,
        local_dirty=local_dirty,
    )

    if not picked.state or picked.source != "cloud":
        st.session_state["_suite_persist_restore_skip_reason"] = (
            f"page sync skipped ({picked.reason})"
        )
        return False

    cloud_page = _workspace_page_from_blob(app_id, picked.state)
    current_page = _session_workspace_page(st)
    applied_key = _applied_cloud_ts_key(app_id)
    applied_ts = st.session_state.get(applied_key)
    cloud_epoch = parse_persist_timestamp(cloud_ts)
    applied_epoch = parse_persist_timestamp(applied_ts)
    user_page_nav = bool(st.session_state.get("_suite_page_user_nav"))
    ami_return_active = False
    try:
        from suite_cloud_state import ami_return_resume_consumed

        ami_return_active = bool(
            has_resume_query_params(st, app_id)
            or st.session_state.get("_ami_insight_return_preserve")
        ) and not ami_return_resume_consumed(st, app_id)
    except Exception:
        ami_return_active = bool(st.session_state.get("_ami_insight_return_preserve"))
    page_mismatch = bool(
        cloud_page and current_page and cloud_page != current_page and not user_page_nav
    )
    cloud_newer_than_applied = bool(cloud_ts and cloud_epoch > applied_epoch)
    page_mismatch_apply = bool(
        page_mismatch and cloud_newer_than_applied and not ami_return_active
        and not _user_page_blocks_cloud_overwrite(st, cloud_page)
    )

    if (
        not cloud_newer_than_applied
        and not page_mismatch_apply
        and applied_ts
        and current_page == cloud_page
    ):
        st.session_state["_suite_persist_restore_skip_reason"] = (
            "cloud page already applied this session"
        )
        return False

    if applied_ts and not cloud_newer_than_applied and not page_mismatch_apply:
        st.session_state["_suite_persist_restore_skip_reason"] = (
            "page sync skipped (cloud not newer than applied)"
        )
        return False

    if _user_page_blocks_cloud_overwrite(st, cloud_page):
        st.session_state["_suite_persist_restore_skip_reason"] = (
            "user page ownership — page sync skipped"
        )
        return False

    try:
        apply_state(st, picked.state)
    except Exception as exc:
        st.session_state["_suite_persist_restore_skip_reason"] = f"apply_state failed: {exc}"
        return False

    flag = f"{_SESSION_RESTORED_PREFIX}{app_id}"
    st.session_state[flag] = True
    st.session_state[applied_key] = cloud_ts or _utc_now_iso()
    st.session_state[dirty_key] = False
    st.session_state["_suite_persist_last_restore_at"] = _utc_now_iso()
    st.session_state["_suite_persist_last_restore_source"] = picked.source
    st.session_state["_suite_persist_last_restore_reason"] = picked.reason
    st.session_state["_suite_persist_restore_applied"] = True
    st.session_state.pop("_suite_cloud_target_page", None)
    st.session_state.pop("_suite_persist_restore_skip_reason", None)

    save_user_state(app_id, picked.state)
    st.session_state[_SESSION_CLOUD_BANNER_KEY] = True
    _note_restored_board_from_cloud(st.session_state, picked.state)
    return True


def sync_cloud_workspace_if_newer(
    st: Any,
    app_id: str,
    *,
    apply_state: Callable[[Any, dict[str, Any]], None],
) -> bool:
    """Backward-compatible alias — page-aware cloud sync before sidebar."""
    return sync_cloud_workspace_before_sidebar(
        st,
        app_id,
        apply_state=apply_state,
        cloud_first=True,
    )


def _record_autosave_trace(st: Any, app_id: str, *, reason: str, wrote_cloud: bool, state: dict[str, Any]) -> None:
    st.session_state["_suite_autosave_reason"] = reason or "autosave"
    st.session_state["_suite_autosave_wrote_cloud"] = wrote_cloud
    st.session_state["_suite_autosave_payload_page"] = state.get("active_page")
    st.session_state["_suite_autosave_payload_comparison_players"] = _extract_page_players(
        state, "Comparison Tool"
    )
    st.session_state["_suite_autosave_payload_trend_players"] = _extract_page_players(
        state, "Trend Value"
    )


def force_autosave(
    st: Any,
    app_id: str,
    *,
    build_state: Callable[[Any], dict[str, Any]],
    reason: str = "",
) -> bool:
    """Persist workspace immediately (e.g. after meaningful user action)."""
    if _anonymous_guest():
        st.session_state["_suite_autosave_cloud_blocked_reason"] = "signed_out_guest"
        return False
    try:
        import hashlib
        import json

        from suite_cloud_state import save_cloud_full_session, session_page_summary

        block_key = _autosave_block_key(app_id)
        bypass_block = reason in (
            "comparison_edit",
            "trend_edit",
            "career_edit",
            "draft_edit",
            "historical_edit",
            "valuation_edit",
            "projections_edit",
            "leaderboards_edit",
            "fantasy_edit",
            "page_change",
            "insight_persist",
            "insight_hydrate",
            "applied_math_send",
            "music_coach_send",
            "team_change",
            "nba_settings_change",
            "shared_draft_join",
            "shared_draft_room_create",
        )
        # A Live Draft commit (Start Draft, a pick, a manual save) is a real change the user just made. The
        # post-restore cooldown only stops an unchanged, just-restored workspace from being written back, and
        # it can outlive its run (it is cleared at the end of a full script run, which Live Draft reruns rarely
        # reach), so it silently dropped every Live Draft save: after a reload or restart the draft reopened
        # from before Start (owner QA 2026-11-29). Only that cooldown is bypassed; the startup read-only gate
        # and "workspace sync skipped" blocks still stop the save.
        if (not bypass_block and str(reason or "").startswith("live_draft_")
                and st.session_state.get("_suite_autosave_block_reason") == "post-restore cooldown"
                and not st.session_state.get("_suite_workspace_sync_skipped_no_apply")):
            bypass_block = True
            st.session_state["_suite_autosave_cooldown_bypassed"] = reason
        if st.session_state.get(block_key) and not bypass_block:
            if str(reason or "").startswith("live_draft_"):
                try:
                    from live_draft_save_status import record_cloud_failed

                    record_cloud_failed(st.session_state, f"blocked:{st.session_state.get('_suite_autosave_block_reason')}")
                except Exception:
                    pass
            st.session_state["_suite_autosave_blocked_after_restore"] = True
            st.session_state["_suite_autosave_block_reason"] = st.session_state.get(
                "_suite_autosave_block_reason", "post-restore cooldown"
            )
            return False

        if reason:
            st.session_state["_suite_pending_save_reason"] = reason
        state = build_state(st)
        if reason == "page_change":
            state = _preserve_cloud_widget_fields_on_page_change(app_id, state)
        blob = json.dumps(state, sort_keys=True, default=str)
        fp = hashlib.sha256(blob.encode("utf-8")).hexdigest()[:20]
        if _unchanged_resave(st, app_id, reason, fp):
            # A page re-saving its own render snapshot: nothing changed since the last save,
            # so skip the disk write and the cloud read + write (as autosave_if_changed does).
            st.session_state["_suite_force_save_skipped_unchanged"] = reason
            return True
        saved_disk = save_user_state(app_id, state)
        page, summary = session_page_summary(app_id, state)
        cloud_block = _cloud_autosave_blocked_reason(st, app_id, state, save_reason=reason)
        saved_cloud = False
        if cloud_block:
            try:
                from live_draft_save_status import record_cloud_failed

                record_cloud_failed(st.session_state, str(cloud_block))
            except Exception:
                pass
            st.session_state["_suite_autosave_cloud_blocked_reason"] = cloud_block
        else:
            st.session_state.pop("_suite_autosave_cloud_blocked_reason", None)
            saved_cloud = bool(
                save_cloud_full_session(
                    app_id,
                    state,
                    page=page,
                    summary=summary,
                    skip_metrics_merge_read=True,
                    save_reason=reason,
                )
            )
        cloud_on = False
        try:
            from suite_storage_config import cloud_storage_enabled

            cloud_on = bool(cloud_storage_enabled())
        except ImportError:
            cloud_on = False
        if cloud_on and not saved_cloud:
            st.session_state["_suite_persist_last_save_disk"] = saved_disk
            st.session_state["_suite_persist_last_save_cloud"] = False
            st.session_state["_suite_persist_last_save_reason"] = reason or "force_autosave"
            if not st.session_state.get("_suite_autosave_cloud_blocked_reason"):
                try:
                    from suite_cloud_state import cloud_write_error_message

                    st.session_state["_suite_autosave_cloud_blocked_reason"] = (
                        cloud_write_error_message(st.session_state) or "cloud_write_refused"
                    )
                except Exception:
                    st.session_state["_suite_autosave_cloud_blocked_reason"] = "cloud_write_refused"
            return False
        if saved_disk or saved_cloud:
            st.session_state[f"_suite_autosave_fp::{app_id}"] = fp
            st.session_state[_restored_fp_key(app_id)] = fp
            st.session_state[_local_dirty_key(app_id)] = False
            if reason == "page_change":
                _release_user_page_ownership_after_save(st, str(state.get("active_page") or ""))
            if saved_cloud:
                # Avoid an immediate full_session readback after a successful write.
                st.session_state[_applied_cloud_ts_key(app_id)] = _utc_now_iso()
                try:
                    from suite_egress_policy import mark_cloud_autosave

                    mark_cloud_autosave(st)
                except ImportError:
                    pass
            st.session_state["_suite_persist_last_save_at"] = _utc_now_iso()
            st.session_state["_suite_persist_last_save_disk"] = saved_disk
            st.session_state["_suite_persist_last_save_cloud"] = saved_cloud
            st.session_state["_suite_persist_last_save_reason"] = reason or "force_autosave"
            st.session_state["_suite_last_force_save_at"] = st.session_state["_suite_persist_last_save_at"]
            st.session_state["_suite_last_cloud_payload_comparison_players"] = _workspace_comparison_players(
                state
            ) or None
            _record_autosave_trace(
                st, app_id, reason=reason or "force_autosave", wrote_cloud=saved_cloud, state=state
            )
            st.session_state[_SESSION_SAVED_FLASH_KEY] = True
            return True
    except Exception:
        pass
    return False


def _parse_ts_simple(ts: str | None) -> float:
    try:
        from suite_cloud_state import parse_persist_timestamp

        return parse_persist_timestamp(ts)
    except ImportError:
        if not ts:
            return 0.0
        try:
            return datetime.fromisoformat(str(ts).strip().replace("Z", "+00:00")[:26]).timestamp()
        except ValueError:
            return 0.0


def autosave_if_changed(
    st: Any,
    app_id: str,
    *,
    build_state: Callable[[Any], dict[str, Any]],
) -> None:
    """Persist to disk and Supabase when the session snapshot changes."""
    if _anonymous_guest():
        return  # a signed-out guest's state lives in the browser session only
    try:
        import hashlib

        block_key = _autosave_block_key(app_id)
        if st.session_state.get(block_key):
            st.session_state["_suite_autosave_blocked_after_restore"] = True
            st.session_state["_suite_autosave_block_reason"] = st.session_state.get(
                "_suite_autosave_block_reason", "post-restore cooldown"
            )
            return

        state = build_state(st)
        blob = json.dumps(state, sort_keys=True, default=str)
        fp = hashlib.sha256(blob.encode("utf-8")).hexdigest()[:20]
        key = f"_suite_autosave_fp::{app_id}"
        restored_fp = st.session_state.get(_restored_fp_key(app_id))
        reconciled_key = f"_suite_restore_reconciled::{app_id}"
        if restored_fp and fp != restored_fp:
            if st.session_state.get(_CLOUD_WORKSPACE_RESTORED) and not st.session_state.get(reconciled_key):
                st.session_state[key] = fp
                st.session_state[_restored_fp_key(app_id)] = fp
                st.session_state[reconciled_key] = True
            else:
                st.session_state[_local_dirty_key(app_id)] = True
        if st.session_state.get(key) == fp:
            return
        saved_disk = save_user_state(app_id, state)
        saved_cloud = False
        cloud_err = ""
        try:
            from suite_cloud_state import save_cloud_full_session, session_page_summary

            page, summary = session_page_summary(app_id, state)
            cloud_block = _cloud_autosave_blocked_reason(st, app_id, state, save_reason="autosave")
            if cloud_block:
                st.session_state["_suite_autosave_cloud_blocked_reason"] = cloud_block
            else:
                saved_cloud = bool(
                    save_cloud_full_session(
                        app_id,
                        state,
                        page=page,
                        summary=summary,
                        skip_metrics_merge_read=True,
                        save_reason="autosave",
                    )
                )
                if saved_cloud:
                    # No immediate full_session readback after a successful write.
                    st.session_state[_applied_cloud_ts_key(app_id)] = _utc_now_iso()
                    try:
                        from suite_egress_policy import mark_cloud_autosave

                        mark_cloud_autosave(st)
                    except ImportError:
                        pass
        except Exception as exc:
            cloud_err = str(exc)
        cloud_on = False
        try:
            from suite_storage_config import cloud_storage_enabled

            cloud_on = bool(cloud_storage_enabled())
        except ImportError:
            cloud_on = False
        if cloud_on and not saved_cloud:
            st.session_state["_suite_persist_last_save_disk"] = saved_disk
            st.session_state["_suite_persist_last_save_cloud"] = False
            if not st.session_state.get("_suite_autosave_cloud_blocked_reason"):
                st.session_state["_suite_autosave_cloud_blocked_reason"] = cloud_err or "cloud_write_refused"
            return
        if saved_disk or saved_cloud:
            st.session_state[key] = fp
            st.session_state[_restored_fp_key(app_id)] = fp
            if saved_cloud:
                st.session_state[_local_dirty_key(app_id)] = False
                if _applied_cloud_ts_key(app_id) not in st.session_state or not st.session_state.get(
                    _applied_cloud_ts_key(app_id)
                ):
                    st.session_state[_applied_cloud_ts_key(app_id)] = _utc_now_iso()
            st.session_state["_suite_persist_last_save_at"] = _utc_now_iso()
            st.session_state["_suite_last_autosave_at"] = st.session_state["_suite_persist_last_save_at"]
            st.session_state["_suite_persist_last_save_disk"] = saved_disk
            st.session_state["_suite_persist_last_save_cloud"] = saved_cloud
            _record_autosave_trace(
                st, app_id, reason="autosave", wrote_cloud=saved_cloud, state=state
            )
            st.session_state["_suite_last_cloud_payload_comparison_players"] = _workspace_comparison_players(
                state
            ) or None
            if cloud_err:
                st.session_state["_suite_persist_last_cloud_error"] = cloud_err
            st.session_state[_SESSION_SAVED_FLASH_KEY] = True
    except Exception:
        pass


def show_persistence_messages(st: Any) -> None:
    warn = st.session_state.pop(_SESSION_INVALID_WARN_KEY, None)
    if warn:
        st.warning(str(warn))
    try:
        from suite_cloud_state import cloud_read_failure

        if cloud_read_failure(st.session_state) is not None:
            from ui_user_copy import CLOUD_READ_FAILED_WARNING

            st.warning(CLOUD_READ_FAILED_WARNING)
    except ImportError:
        pass
    # Informational session notices are toasts, not banners pinned above every page (U1).
    # Warnings and errors above stay as on-page alerts.
    if st.session_state.pop(_SESSION_CLOUD_BANNER_KEY, None):
        from ui_user_copy import SESSION_RESTORED_BANNER

        st.toast(SESSION_RESTORED_BANNER, icon="✅")
    else:
        banner = st.session_state.pop(_SESSION_BANNER_KEY, None)
        if banner:
            st.toast(str(banner), icon="✅")
    if st.session_state.pop(_SESSION_SAVED_FLASH_KEY, False):
        from ui_user_copy import SETTINGS_SAVED_TOAST

        st.toast(SETTINGS_SAVED_TOAST, icon="💾")


def reset_confirm_session_key(app_id: str) -> str:
    return f"_suite_reset_confirm::{app_id}"


def clear_reset_confirm_state(session_state: Any, app_id: str) -> None:
    session_state.pop(reset_confirm_session_key(app_id), None)


def request_reset_confirm_state(session_state: Any, app_id: str) -> None:
    session_state[reset_confirm_session_key(app_id)] = True


def _clear_suite_reset_cache_keys(
    session_state: Any,
    app_id: str,
    *,
    extra_prefixes: tuple[str, ...] = (),
) -> None:
    prefixes = (_SESSION_RESTORED_PREFIX, "_suite_autosave_fp::", *extra_prefixes)
    confirm_key = reset_confirm_session_key(app_id)
    for key in list(session_state.keys()):
        sk = str(key)
        if sk == confirm_key:
            session_state.pop(key, None)
            continue
        if any(sk.startswith(prefix) for prefix in prefixes):
            session_state.pop(key, None)


def execute_suite_reset(
    st: Any,
    app_id: str,
    on_reset: Callable[[Any], None],
    *,
    extra_prefixes: tuple[str, ...] = (),
) -> None:
    session_state = st.session_state
    clear_reset_confirm_state(session_state, app_id)
    reset_user_state(app_id)
    _clear_suite_reset_cache_keys(session_state, app_id, extra_prefixes=extra_prefixes)
    on_reset(st)
    session_state[_SESSION_BANNER_KEY] = "Reset to defaults"


def render_reset_controls(
    st: Any,
    app_id: str,
    *,
    on_reset: Callable[[Any], None],
    label: str = "Reset to default",
    help_text: str = "Clears your saved session for this app only.",
    extra_reset_clear_prefixes: tuple[str, ...] = (
        _LOCAL_DIRTY_PREFIX,
        _APPLIED_CLOUD_TS_PREFIX,
        _RESTORED_FP_PREFIX,
    ),
) -> None:
    try:
        from suite_sidebar_run import GUARD_SAVED_SESSION, claim_sidebar_render

        if not claim_sidebar_render(st.session_state, GUARD_SAVED_SESSION):
            return
    except ImportError:
        pass
    pending = bool(st.session_state.get(reset_confirm_session_key(app_id)))
    with st.sidebar.expander("Saved session", expanded=pending):
        from ui_user_copy import SAVED_SESSION_CAPTION

        st.caption(SAVED_SESSION_CAPTION)
        if pending:
            st.warning("This clears saved preferences for this app. Continue?")
            c1, c2 = st.columns(2)
            with c1:
                st.button(
                    "Yes, reset",
                    key=f"suite_reset_yes::{app_id}",
                    type="primary",
                    on_click=execute_suite_reset,
                    kwargs={
                        "st": st,
                        "app_id": app_id,
                        "on_reset": on_reset,
                        "extra_prefixes": extra_reset_clear_prefixes,
                    },
                    icon=_icons.RESET,
                )
            with c2:
                st.button(
                    "Cancel",
                    key=f"suite_reset_no::{app_id}",
                    on_click=clear_reset_confirm_state,
                    kwargs={"session_state": st.session_state, "app_id": app_id},
                )
        else:
            st.button(
                label,
                key=f"suite_reset_btn::{app_id}",
                help=help_text,
                on_click=request_reset_confirm_state,
                kwargs={"session_state": st.session_state, "app_id": app_id},
            )


def finalize_suite_reset(
    st: Any,
    app_id: str,
    fresh_state: dict[str, Any],
    *,
    page: str = "",
    summary: str = "Reset to defaults",
) -> None:
    """Persist fresh defaults to disk and cloud after ``reset_user_state`` removed the local file."""
    save_user_state(app_id, fresh_state)
    try:
        from suite_cloud_state import (
            clear_cloud_full_session,
            save_cloud_full_session,
            session_page_summary,
        )
        from workspace_cloud_guard import authorize_explicit_reset

        authorize_explicit_reset(st.session_state, reason="suite_reset")
        authorize_explicit_reset(st.session_state, reason="reset_user_state")
        clear_cloud_full_session(app_id, save_reason="suite_reset")
        auto_page, auto_summary = session_page_summary(app_id, fresh_state)
        save_cloud_full_session(
            app_id,
            fresh_state,
            page=page or auto_page,
            summary=summary or auto_summary or "Reset to defaults",
        )
    except Exception:
        pass
    st.session_state[f"{_SESSION_RESTORED_PREFIX}{app_id}"] = True
    st.session_state.pop(f"_suite_autosave_fp::{app_id}", None)
    st.session_state.pop(_local_dirty_key(app_id), None)
    st.session_state.pop(_applied_cloud_ts_key(app_id), None)
    st.session_state.pop(_restored_fp_key(app_id), None)
