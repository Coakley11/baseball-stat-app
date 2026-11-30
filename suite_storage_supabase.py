"""
Supabase PostgREST backend for cross-deployment suite activity.
"""

from __future__ import annotations

import copy
import json
import threading
from activity_time import normalize_timestamp_iso, utc_now_iso
from datetime import datetime, timezone
from typing import Any

from suite_storage_config import SuiteCloudConfig, get_auth_api_key, get_cloud_config, reset_cloud_config_cache

MAX_EVENTS = 2000
ACTIVE_APP_KEYS = frozenset(
    {
        "music",
        "investment",
        "baseball",
        "nba",
        "applied_intelligence",
        "future_lens",
    }
)

_TABLE_USERS = "suite_users"
_TABLE_EVENTS = "suite_activity_events"
_TABLE_STATE = "suite_app_current_state"
_TABLE_RESUME = "suite_resume_items"
_TABLE_SAVED = "suite_saved_items"
_TABLE_SETTINGS = "suite_user_settings"
_SAVED_ITEM_CONFLICT_COLS = "user_id,app,item_type,item_key"
_FULL_SESSION_KEY = "full_session"
_READ_CACHE_KEY = "_suite_supabase_get_cache"
# Process-local metrics cache so routine full_session autosaves can skip a merge GET.
_METRICS_MERGE_CACHE: dict[str, dict[str, Any]] = {}
# Multi-writer tables must never be served from a session GET cache — another
# browser/account can advance the document while this session still holds a hit.
_NO_GET_CACHE_TABLES = frozenset(
    {
        "baseball_shared_draft_rooms",
    }
)
# Multi-writer tables read on every render: a session may reuse a read for a few seconds only, so
# another account's change (a new Shared League invite, a claimed team) shows on its next rerun
# instead of never in this session.
_SHORT_GET_CACHE_SECONDS: dict[str, float] = {
    "baseball_shared_leagues": 15.0,
}


def _monotonic() -> float:
    import time

    return time.monotonic()


def _read_cache_bucket() -> dict[tuple[str, str, tuple[tuple[str, str], ...]], tuple[int, Any]]:
    try:
        import streamlit as st  # noqa: WPS433

        raw = st.session_state.get(_READ_CACHE_KEY)
        if isinstance(raw, dict):
            return raw
        bucket: dict[tuple[str, str, tuple[tuple[str, str], ...]], tuple[int, Any]] = {}
        st.session_state[_READ_CACHE_KEY] = bucket
        return bucket
    except Exception:
        return {}


def _cache_key(method: str, path: str, params: dict[str, str] | None) -> tuple[str, str, tuple[tuple[str, str], ...]]:
    items = tuple(sorted((params or {}).items()))
    return (method.upper(), path, items)


def _invalidate_read_cache_for_table(table: str) -> None:
    bucket = _read_cache_bucket()
    if not bucket:
        return
    drop = [k for k in bucket if k[1] == table or k[1].startswith(f"{table}/")]
    for key in drop:
        bucket.pop(key, None)


def invalidate_shared_draft_room_read_cache() -> None:
    """Drop every cached GET for shared multiplayer room documents."""
    _invalidate_read_cache_for_table("baseball_shared_draft_rooms")


def remember_metrics_merge_cache(scoped_app_key: str, metrics: dict[str, Any] | None) -> None:
    if scoped_app_key and isinstance(metrics, dict):
        _METRICS_MERGE_CACHE[scoped_app_key] = dict(metrics)


def _row_to_state_dict(row: dict[str, Any], *, logical: str) -> dict[str, Any]:
    metrics = row.get("metrics")
    if not isinstance(metrics, dict):
        metrics = {}
    try:
        app_key = str(row.get("app") or "").strip()
        if app_key and metrics:
            remember_metrics_merge_cache(app_key, metrics)
    except Exception:
        pass
    page = str(row.get("page") or "")
    if not page.strip():
        full_session = metrics.get(_FULL_SESSION_KEY)
        if isinstance(full_session, dict):
            page = str(full_session.get("view_mode") or full_session.get("page") or "")
    return {
        "page": page,
        "summary": str(row.get("summary") or ""),
        "metrics": metrics,
        "updated_at": str(row.get("updated_at") or ""),
    }


def load_current_state_meta_for_app(app: str) -> dict[str, Any]:
    """Lightweight row metadata for one app (no metrics / full_session download)."""
    from suite_workspace import logical_storage_app_key

    storage_app = _scoped_storage_app(app)
    logical = logical_storage_app_key(storage_app)
    if logical not in ACTIVE_APP_KEYS:
        return {}
    params: dict[str, str] = {
        "select": "app,page,summary,updated_at",
        "app": f"eq.{storage_app}",
        "limit": "1",
    }
    uid = _cloud_user_id()
    if uid:
        params["user_id"] = f"eq.{uid}"
    with _egress("load_current_state_meta_for_app"):
        rows = _request("GET", _TABLE_STATE, params=params, prefer="return=representation")
    if not isinstance(rows, list) or not rows or not isinstance(rows[0], dict):
        return {}
    row = rows[0]
    return {
        "app": logical,
        "page": str(row.get("page") or ""),
        "summary": str(row.get("summary") or ""),
        "updated_at": str(row.get("updated_at") or ""),
    }


def load_current_state_for_app(app: str) -> dict[str, Any]:
    """Fetch one app's state row including metrics/full_session (not all apps)."""
    from suite_workspace import logical_storage_app_key

    storage_app = _scoped_storage_app(app)
    logical = logical_storage_app_key(storage_app)
    if logical not in ACTIVE_APP_KEYS:
        return {}
    params: dict[str, str] = {
        "select": "app,page,summary,metrics,updated_at",
        "app": f"eq.{storage_app}",
        "limit": "1",
    }
    uid = _cloud_user_id()
    if uid:
        params["user_id"] = f"eq.{uid}"
    with _egress("load_current_state_for_app"):
        rows = _request("GET", _TABLE_STATE, params=params, prefer="return=representation")
    if not isinstance(rows, list) or not rows or not isinstance(rows[0], dict):
        return {}
    return _row_to_state_dict(rows[0], logical=logical)


def load_current_states_summary() -> dict[str, dict[str, Any]]:
    """All workspace apps — page/summary/updated_at only (no metrics blobs)."""
    from suite_workspace import logical_storage_app_key, workspace_storage_app_keys

    allowed = workspace_storage_app_keys()
    params: dict[str, str] = {"select": "app,page,summary,updated_at"}
    uid = _cloud_user_id()
    if uid:
        params["user_id"] = f"eq.{uid}"
    if allowed:
        params["app"] = f"in.({','.join(sorted(allowed))})"
    with _egress("load_current_states_summary"):
        rows = _request("GET", _TABLE_STATE, params=params, prefer="return=representation")
    if not isinstance(rows, list):
        return {}
    out: dict[str, dict[str, Any]] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        storage_app = str(row.get("app") or "")
        if storage_app not in allowed:
            continue
        logical = logical_storage_app_key(storage_app)
        if logical not in ACTIVE_APP_KEYS:
            continue
        out[logical] = {
            "page": str(row.get("page") or ""),
            "summary": str(row.get("summary") or ""),
            "metrics": {},
            "updated_at": str(row.get("updated_at") or ""),
        }
    return out


def _merge_full_session_preserve_richer_draft(
    prior: dict[str, Any] | None,
    incoming: dict[str, Any] | None,
) -> dict[str, Any]:
    """Keep a verified board or saved-draft list when an incoming session would empty it."""
    base = dict(prior or {})
    new = dict(incoming or {})
    merged = dict(base)
    merged.update(new)
    try:
        from workspace_cloud_guard import filled_pick_count

        prior_picks = filled_pick_count(base)
        incoming_picks = filled_pick_count(new)
    except Exception:
        prior_picks = incoming_picks = 0
    try:
        from workspace_cloud_guard import BOARD_RESET_MARKER_KEY
    except Exception:
        BOARD_RESET_MARKER_KEY = "_draft_board_explicit_reset"
    reset_mark = new.get(BOARD_RESET_MARKER_KEY)
    # A reset the cloud guard approved for this write (a new stamp): the empty board is the user's.
    explicit_reset = isinstance(reset_mark, dict) and reset_mark != base.get(BOARD_RESET_MARKER_KEY)
    if incoming_picks == 0 and prior_picks > 0 and not explicit_reset:
        for key in ("draft_room_state", "draft_room_table"):
            if key in base:
                merged[key] = copy.deepcopy(base.get(key))
    tombstones = {str(item) for item in (new.get("_deleted_draft_archive_ids") or []) if str(item)}
    prior_archives = base.get("draft_archive_teams")
    incoming_archives = new.get("draft_archive_teams")
    if isinstance(prior_archives, list) and prior_archives and not incoming_archives and not tombstones:
        merged["draft_archive_teams"] = copy.deepcopy(prior_archives)
        if base.get("active_draft_archive_id") and not new.get("active_draft_archive_id"):
            merged["active_draft_archive_id"] = base.get("active_draft_archive_id")
    elif tombstones and isinstance(incoming_archives, list):
        merged["draft_archive_teams"] = [
            item for item in incoming_archives if str((item or {}).get("draft_id") or "") not in tombstones
        ]
        merged["_deleted_draft_archive_ids"] = sorted(tombstones)
    return merged


def _merge_state_metrics(
    scoped_app_key: str,
    incoming: dict[str, Any] | None,
    *,
    allow_network: bool = True,
) -> dict[str, Any]:
    """Shallow-merge metrics; preserve ``full_session`` when incoming omits it.

    Cold start always probes once. When the process cache is warm, skip further
    merge GETs (``allow_network`` retained for callers; warm cache wins).
    """
    _ = allow_network
    new_metrics = dict(incoming or {})
    prior: dict[str, Any] = dict(_METRICS_MERGE_CACHE.get(scoped_app_key) or {})
    if not prior:
        try:
            params: dict[str, str] = {
                "select": "metrics",
                "app": f"eq.{scoped_app_key}",
            }
            uid = _cloud_user_id()
            if uid:
                params["user_id"] = f"eq.{uid}"
            rows = _request("GET", _TABLE_STATE, params=params, prefer="return=representation")
            if isinstance(rows, list) and rows and isinstance(rows[0], dict):
                raw = rows[0].get("metrics")
                if isinstance(raw, dict):
                    prior = raw
                    _METRICS_MERGE_CACHE[scoped_app_key] = dict(prior)
        except Exception:
            prior = dict(_METRICS_MERGE_CACHE.get(scoped_app_key) or {})
    if not prior:
        return new_metrics
    merged = dict(prior)
    merged.update(new_metrics)
    if _FULL_SESSION_KEY not in new_metrics and _FULL_SESSION_KEY in prior:
        merged[_FULL_SESSION_KEY] = prior[_FULL_SESSION_KEY]
    elif isinstance(prior.get(_FULL_SESSION_KEY), dict) and isinstance(merged.get(_FULL_SESSION_KEY), dict):
        merged[_FULL_SESSION_KEY] = _merge_full_session_preserve_richer_draft(
            prior.get(_FULL_SESSION_KEY),
            merged.get(_FULL_SESSION_KEY),
        )
    snapshot_key = "draft_room_verified_snapshot"
    if snapshot_key not in new_metrics and snapshot_key in prior:
        merged[snapshot_key] = prior[snapshot_key]
    return merged


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


_revision_lock = threading.Lock()
_last_revision_us = 0


def _next_state_revision(previous: str | None = None) -> str:
    """UTC timestamp with microseconds, always different from the revision just read."""
    global _last_revision_us
    with _revision_lock:
        candidate = int(datetime.now(timezone.utc).timestamp() * 1_000_000)
        if candidate <= _last_revision_us:
            candidate = _last_revision_us + 1
        token = datetime.fromtimestamp(candidate / 1_000_000, tz=timezone.utc).isoformat(timespec="microseconds")
        if previous and token == str(previous).strip():
            candidate += 1
            token = datetime.fromtimestamp(candidate / 1_000_000, tz=timezone.utc).isoformat(timespec="microseconds")
        _last_revision_us = candidate
        return token


def next_state_revision(previous: str | None = None) -> str:
    """Public: the revision a conditional write will store (computed before the write is sent)."""
    return _next_state_revision(previous)


def _headers(cfg: SuiteCloudConfig, *, prefer: str = "return=minimal") -> dict[str, str]:
    return {
        "apikey": cfg.key,
        "Authorization": f"Bearer {cfg.key}",
        "Content-Type": "application/json",
        "Prefer": prefer,
    }


def _egress(source: str):
    try:
        from suite_egress_trace import egress_source

        return egress_source(source)
    except ImportError:
        from contextlib import nullcontext

        return nullcontext()


def _request(
    method: str,
    path: str,
    *,
    cfg: SuiteCloudConfig | None = None,
    params: dict[str, str] | None = None,
    json_body: Any = None,
    prefer: str = "return=minimal",
    use_cache: bool | None = None,
) -> Any:
    import requests  # lazy import — available in all suite apps

    config = cfg or get_cloud_config()
    if config is None:
        raise RuntimeError("Supabase is not configured")

    table = str(path or "").split("/", 1)[0]
    method_u = method.upper()
    cache_key = _cache_key(method_u, table, params)
    allow_cache = bool(use_cache) if use_cache is not None else table not in _NO_GET_CACHE_TABLES
    cache_ttl = _SHORT_GET_CACHE_SECONDS.get(table)
    if method_u == "GET" and allow_cache:
        bucket = _read_cache_bucket()
        hit = bucket.get(cache_key)
        if hit is not None and cache_ttl is not None and (
            len(hit) < 3 or _monotonic() - float(hit[2]) > cache_ttl
        ):
            bucket.pop(cache_key, None)  # too old for a table other accounts write
            hit = None
        if hit is not None:
            try:
                from suite_egress_trace import record_egress

                record_egress(
                    method=method_u,
                    path=table,
                    bytes_in=hit[0],
                    cached=True,
                )
            except ImportError:
                pass
            return hit[1]
    elif method_u == "GET" and not allow_cache:
        # Ensure a prior cached hit cannot linger across lobby polls.
        _invalidate_read_cache_for_table(table)

    if method_u != "GET":
        # Also before the write: a rerun can stop the run after the write lands and before the clean-up below;
        # the next read then served the pre-write copy and the following save rebased onto it (QA 2026-11-29).
        _invalidate_read_cache_for_table(table)
    url = f"{config.url}/rest/v1/{path}"
    response = requests.request(
        method,
        url,
        headers=_headers(config, prefer=prefer),
        params=params,
        json=json_body,
        timeout=15,
    )
    if response.status_code >= 400:
        detail = response.text[:500]
        raise RuntimeError(f"Supabase {method} {path} failed ({response.status_code}): {detail}")
    bytes_in = len(response.content or b"")
    bytes_out = 0
    if json_body is not None:
        try:
            bytes_out = len(json.dumps(json_body, default=str).encode("utf-8"))
        except Exception:
            bytes_out = 0
    try:
        from suite_egress_trace import record_egress

        record_egress(method=method_u, path=table, bytes_in=bytes_in, bytes_out=bytes_out, cached=False)
    except ImportError:
        pass
    if method_u != "GET":
        _invalidate_read_cache_for_table(table)
    if not response.content:
        return None
    try:
        parsed = response.json()
    except json.JSONDecodeError:
        parsed = None
    if method_u == "GET" and parsed is not None and allow_cache:
        _read_cache_bucket()[cache_key] = (
            (bytes_in, parsed) if cache_ttl is None else (bytes_in, parsed, _monotonic())
        )
    return parsed


def normalize_app_key(app: str) -> str:
    cleaned = str(app or "").strip()
    if cleaned == "math":
        return "applied_intelligence"
    return cleaned


def _scoped_storage_app(app: str) -> str:
    """Workspace-scoped cloud key (Daniel keeps legacy unscoped)."""
    app_key = normalize_app_key(app)
    if "__" in app_key:
        return app_key
    try:
        from suite_workspace import scoped_cloud_app_id

        return scoped_cloud_app_id(app_key)
    except Exception:
        return app_key


def _workspace_storage_app_keys() -> list[str]:
    try:
        from suite_workspace import workspace_storage_app_keys

        return sorted(workspace_storage_app_keys())
    except Exception:
        return [normalize_app_key(app) for app in sorted(ACTIVE_APP_KEYS)]


class AnonymousAccountAccessBlocked(RuntimeError):
    """An account-scoped read or write was attempted without a signed-in account."""


def _scoped_user_id() -> str:
    """Account id every account-scoped query is filtered by (the one chokepoint).

    With sign-in on, a signed-out guest has no account: the query is refused here instead of
    running unfiltered or matching the owner's legacy rows (``user_id IS NULL``).
    """
    from suite_user import get_account_user_id

    try:
        from suite_auth import is_anonymous_guest

        if is_anonymous_guest():
            raise AnonymousAccountAccessBlocked("Sign in to use saved data.")
    except ImportError:
        pass
    uid = get_account_user_id()
    if not uid:
        raise AnonymousAccountAccessBlocked("No signed-in account for this request.")
    return uid


def _cloud_user_id() -> str | None:
    """Cloud user id for user-scoped rows; None only on a no-sign-in (single-user) install.

    Callers treat None as "no user filter" (the single-user legacy rows). With sign-in on, an
    account whose cloud row could not be resolved must not get that, so it is refused.
    """
    uid = _scoped_user_id()
    if not uid or uid.startswith("local:"):
        try:
            from suite_auth import is_auth_enabled

            if is_auth_enabled():
                raise AnonymousAccountAccessBlocked("Account could not be resolved for this request.")
        except ImportError:
            pass
        return None
    return uid


def _session_is_legacy_owner_workspace() -> bool:
    try:
        from suite_workspace import DEFAULT_WORKSPACE_ID, get_active_workspace_id

        return get_active_workspace_id() == DEFAULT_WORKSPACE_ID
    except Exception:
        return False


def _apply_user_scope_params(params: dict[str, str]) -> None:
    """
    Match activity rows written with this account's cloud user_id, plus legacy null user_id rows.

    Null user_id rows are the single-tenant suite's writes from before auth-scoped ids: they
    belong to the owner's legacy workspace, so only that workspace reads them. Any other signed-in
    account sees only its own rows.
    """
    uid = _cloud_user_id()
    if uid and _session_is_legacy_owner_workspace():
        params["or"] = f"(user_id.eq.{uid},user_id.is.null)"
    elif uid:
        params["user_id"] = f"eq.{uid}"
    else:
        params["user_id"] = "is.null"  # single-user install (no sign-in): the legacy rows


def find_user_rows(*, external_id: str = "", email: str = "") -> list[dict[str, str]]:
    """suite_users rows (id, external_id, email) matching an external id or an email.

    Used at sign-in to bind an account to its existing profile; not user-scoped (like
    ensure_user_row). Raises when the store cannot be read, so callers never guess.
    """
    params: dict[str, str] = {"select": "id,external_id,email", "limit": "20"}
    if external_id:
        params["external_id"] = f"eq.{str(external_id).strip()}"
    elif email:
        params["email"] = f"ilike.{str(email).strip()}"
    else:
        return []
    rows = _request("GET", _TABLE_USERS, params=params, prefer="return=representation")
    if not isinstance(rows, list):
        raise RuntimeError("suite_users lookup returned no list")
    out: list[dict[str, str]] = []
    for row in rows:
        if isinstance(row, dict):
            out.append({k: str(row.get(k) or "").strip() for k in ("id", "external_id", "email")})
    if email and not external_id:
        want = str(email).strip().lower()
        out = [r for r in out if r["email"].lower() == want]  # ilike is pattern-based; keep exact
    return out


def ensure_user_row(
    external_id: str,
    *,
    email: str = "",
    display_name: str = "",
) -> str:
    """Create or fetch suite_users row; returns Supabase UUID."""
    ext = str(external_id or "default").strip() or "default"
    existing = _request(
        "GET",
        _TABLE_USERS,
        params={
            "select": "id",
            "external_id": f"eq.{ext}",
            "limit": "1",
        },
        prefer="return=representation",
    )
    if isinstance(existing, list) and existing and isinstance(existing[0], dict):
        row_id = str(existing[0].get("id") or "").strip()
        if row_id:
            return row_id
    created = _request(
        "POST",
        _TABLE_USERS,
        json_body={
            "external_id": ext,
            "email": email or "",
            "display_name": display_name or ext.replace("_", " ").title(),
        },
        prefer="return=representation",
    )
    if isinstance(created, list) and created and isinstance(created[0], dict):
        row_id = str(created[0].get("id") or "").strip()
        if row_id:
            return row_id
    if isinstance(created, dict):
        row_id = str(created.get("id") or "").strip()
        if row_id:
            return row_id
    raise RuntimeError(f"Could not resolve suite_users row for external_id={ext!r}")


def ping() -> bool:
    cfg = get_cloud_config()
    if cfg is None:
        return False
    try:
        _request("GET", _TABLE_EVENTS, cfg=cfg, params={"select": "id", "limit": "1"})
        return True
    except Exception:
        return False


_supabase_client: Any | None = None


def get_supabase_client() -> Any:
    """
    Lazy Supabase Python client for Auth API (``client.auth``).

    Requires ``supabase`` package and ``supabase_url`` + auth API key in secrets.
    """
    global _supabase_client
    if _supabase_client is not None:
        return _supabase_client
    cfg = get_cloud_config()
    if cfg is None:
        raise RuntimeError(
            "Supabase is not configured — set supabase_url and supabase_key under [suite_activity]."
        )
    auth_key = get_auth_api_key()
    if not auth_key:
        raise RuntimeError(
            "Supabase Auth key missing — set supabase_anon_key under [suite_activity] "
            "(or SUITE_SUPABASE_ANON_KEY env)."
        )
    try:
        from supabase import create_client
    except ImportError as exc:
        raise RuntimeError(
            "Python package 'supabase' is not installed — add supabase>=2.0.0 to requirements.txt."
        ) from exc
    _supabase_client = create_client(cfg.url, auth_key)
    return _supabase_client


def reset_supabase_client_cache() -> None:
    global _supabase_client
    _supabase_client = None


def append_event(
    app: str,
    event: str,
    *,
    page: str = "",
    metrics: dict[str, Any] | None = None,
) -> str:
    app_key = _scoped_storage_app(app)
    if not app_key:
        return ""
    try:
        from suite_activity_namespace import stamp_activity_metrics

        stamped = stamp_activity_metrics(metrics)
    except ImportError:
        stamped = dict(metrics or {})
    body: dict[str, Any] = {
        "app": app_key,
        "event": event,
        "page": page or "",
        "timestamp": _now_iso(),
        "metrics": stamped,
    }
    uid = _cloud_user_id()
    if uid:
        body["user_id"] = uid
    rows = _request(
        "POST",
        _TABLE_EVENTS,
        json_body=body,
        prefer="return=representation",
    )
    if isinstance(rows, list) and rows and isinstance(rows[0], dict):
        return str(rows[0].get("id") or "")
    if isinstance(rows, dict):
        return str(rows.get("id") or "")
    return ""


def _logical_active_app(app: str) -> tuple[str, str] | None:
    """Return ``(storage_app, logical_app)`` or None when the key must not be written.

    ``baseball__coakley11`` is an active baseball row. The workspace suffix stays on the
    stored key so accounts do not share a row. Only the allow-list check uses the logical name.
    """
    storage_app = _scoped_storage_app(app)
    try:
        from suite_workspace import logical_storage_app_key

        logical = logical_storage_app_key(storage_app)
    except ImportError:
        logical = normalize_app_key(storage_app)
        if "__" in logical:
            logical = logical.split("__", 1)[0]
    if logical not in ACTIVE_APP_KEYS:
        return None
    return storage_app, logical


def _save_state_if_revision(
    app_key: str,
    *,
    page: str,
    summary: str,
    metrics: dict[str, Any] | None,
    expected_updated_at: str,
    skip_metrics_merge_read: bool,
    revision_token: str | None = None,
) -> bool:
    """Commit only if the stored revision still matches. The filter is the write, not a prior read."""
    allow_network = not (
        skip_metrics_merge_read
        and isinstance(metrics, dict)
        and _FULL_SESSION_KEY in metrics
    )
    merged_metrics = _merge_state_metrics(app_key, metrics, allow_network=allow_network)
    body: dict[str, Any] = {
        "page": page or "",
        "summary": summary or "",
        "metrics": merged_metrics,
        "updated_at": revision_token or _next_state_revision(expected_updated_at),
    }
    uid = _cloud_user_id()
    expected = str(expected_updated_at or "")
    if expected:
        params = {
            "app": f"eq.{app_key}",
            "updated_at": f"eq.{expected}",
        }
        if uid:
            params["user_id"] = f"eq.{uid}"
        rows = _request(
            "PATCH",
            _TABLE_STATE,
            params=params,
            json_body=body,
            prefer="return=representation",
        )
        matched = rows if isinstance(rows, list) else ([rows] if isinstance(rows, dict) else [])
        if not matched:
            return False
        remember_metrics_merge_cache(app_key, merged_metrics)
        return True
    insert_body = dict(body)
    insert_body["app"] = app_key
    if uid:
        insert_body["user_id"] = uid
    try:
        rows = _request(
            "POST",
            _TABLE_STATE,
            json_body=insert_body,
            prefer="return=representation",
        )
    except RuntimeError as exc:
        text = str(exc)
        if "409" in text or "23505" in text or "duplicate" in text.lower():
            return False
        raise
    matched = rows if isinstance(rows, list) else ([rows] if isinstance(rows, dict) else [])
    if not matched:
        return False
    remember_metrics_merge_cache(app_key, merged_metrics)
    return True


def save_current_state(
    app: str,
    *,
    page: str = "",
    summary: str = "",
    metrics: dict[str, Any] | None = None,
    skip_metrics_merge_read: bool = False,
    expected_updated_at: str | None = None,
    revision_token: str | None = None,
) -> bool:
    target = _logical_active_app(app)
    if target is None:
        return False
    app_key, _logical_app = target
    if expected_updated_at is not None:
        return _save_state_if_revision(
            app_key,
            page=page,
            summary=summary,
            metrics=metrics,
            expected_updated_at=str(expected_updated_at or ""),
            skip_metrics_merge_read=skip_metrics_merge_read,
            revision_token=revision_token,
        )
    # Routine full_session autosaves: merge from process cache, not a GET every write.
    allow_network = not (
        skip_metrics_merge_read
        and isinstance(metrics, dict)
        and _FULL_SESSION_KEY in metrics
    )
    merged_metrics = _merge_state_metrics(app_key, metrics, allow_network=allow_network)
    body: dict[str, Any] = {
        "app": app_key,
        "page": page or "",
        "summary": summary or "",
        "metrics": merged_metrics,
        "updated_at": _now_iso(),
    }
    uid = _cloud_user_id()
    if uid:
        body["user_id"] = uid
    _request(
        "POST",
        _TABLE_STATE,
        json_body=body,
        prefer="resolution=merge-duplicates,return=minimal",
    )
    remember_metrics_merge_cache(app_key, merged_metrics)
    return True


def upsert_resume_item(
    app: str,
    item_key: str,
    *,
    title: str,
    subtitle: str = "",
    action_url: str = "",
) -> None:
    target = _logical_active_app(app)
    key = str(item_key or "").strip()
    title_clean = str(title or "").strip()
    if target is None or not key or not title_clean:
        return
    app_key, _logical_app = target
    body: dict[str, Any] = {
        "app": app_key,
        "item_key": key,
        "title": title_clean,
        "subtitle": subtitle or "",
        "action_url": action_url or "",
        "valid": True,
        "updated_at": _now_iso(),
    }
    uid = _cloud_user_id()
    if uid:
        body["user_id"] = uid
    _request(
        "POST",
        _TABLE_RESUME,
        json_body=body,
        prefer="resolution=merge-duplicates,return=minimal",
    )


def invalidate_resume_item(app: str, item_key: str) -> None:
    app_key = _scoped_storage_app(app)
    key = str(item_key or "").strip()
    if not app_key or not key:
        return
    params: dict[str, str] = {"app": f"eq.{app_key}", "item_key": f"eq.{key}"}
    uid = _cloud_user_id()
    if uid:
        params["user_id"] = f"eq.{uid}"
    _request(
        "PATCH",
        _TABLE_RESUME,
        params=params,
        json_body={"valid": False, "updated_at": _now_iso()},
    )


def invalidate_app_resume_items(app: str) -> None:
    app_key = _scoped_storage_app(app)
    if not app_key:
        return
    params: dict[str, str] = {"app": f"eq.{app_key}"}
    uid = _cloud_user_id()
    if uid:
        params["user_id"] = f"eq.{uid}"
    _request(
        "PATCH",
        _TABLE_RESUME,
        params=params,
        json_body={"valid": False, "updated_at": _now_iso()},
    )


def load_events(limit: int = MAX_EVENTS) -> list[dict[str, Any]]:
    from suite_workspace import logical_storage_app_key, workspace_storage_app_keys

    allowed = workspace_storage_app_keys()
    params: dict[str, str] = {
        "select": "app,event,page,timestamp,metrics",
        "order": "timestamp.desc",
        "limit": str(limit),
    }
    _apply_user_scope_params(params)
    if allowed:
        params["app"] = f"in.({','.join(sorted(allowed))})"
    with _egress("load_events"):
        rows = _request(
            "GET",
            _TABLE_EVENTS,
            params=params,
            prefer="return=representation",
        )
    if not isinstance(rows, list):
        return []
    out: list[dict[str, Any]] = []
    for row in reversed(rows):
        if not isinstance(row, dict):
            continue
        storage_app = str(row.get("app") or "")
        if storage_app not in allowed:
            continue
        metrics = row.get("metrics")
        if not isinstance(metrics, dict):
            metrics = {}
        raw_ts = str(row.get("timestamp") or "")
        out.append(
            {
                "app": logical_storage_app_key(storage_app),
                "event": str(row.get("event") or ""),
                "page": str(row.get("page") or ""),
                "timestamp": normalize_timestamp_iso(raw_ts) or raw_ts,
                "metrics": metrics,
            }
        )
    return out


def load_current_states(*, include_metrics: bool = False) -> dict[str, dict[str, Any]]:
    """
    Load current app states for active workspace.

    Default is summary-only (no metrics/full_session) to limit Supabase egress.
    Pass ``include_metrics=True`` only when shallow resume hints inside metrics are required.
    """
    if not include_metrics:
        return load_current_states_summary()
    from suite_workspace import logical_storage_app_key, workspace_storage_app_keys

    allowed = workspace_storage_app_keys()
    params: dict[str, str] = {"select": "app,page,summary,metrics,updated_at"}
    uid = _cloud_user_id()
    if uid:
        params["user_id"] = f"eq.{uid}"
    if allowed:
        params["app"] = f"in.({','.join(sorted(allowed))})"
    with _egress("load_current_states"):
        rows = _request(
            "GET",
            _TABLE_STATE,
            params=params,
            prefer="return=representation",
        )
    if not isinstance(rows, list):
        return {}
    out: dict[str, dict[str, Any]] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        storage_app = str(row.get("app") or "")
        if storage_app not in allowed:
            continue
        logical = logical_storage_app_key(storage_app)
        if logical not in ACTIVE_APP_KEYS:
            continue
        out[logical] = _row_to_state_dict(row, logical=logical)
    return out


def load_active_resume_items(limit: int = 8, *, app: str | None = None) -> list[dict[str, Any]]:
    from suite_workspace import logical_storage_app_key

    app_keys = [_scoped_storage_app(app)] if app else _workspace_storage_app_keys()
    if not app_keys:
        return []
    params: dict[str, str] = {"select": "app,item_key,title,subtitle,action_url,updated_at"}
    _apply_user_scope_params(params)
    with _egress("load_active_resume_items"):
        rows = _request(
            "GET",
            _TABLE_RESUME,
            params={
                **params,
                "valid": "eq.true",
                "order": "updated_at.desc",
                "limit": str(limit),
                "app": f"in.({','.join(app_keys)})",
            },
            prefer="return=representation",
        )
    if not isinstance(rows, list):
        return []
    return [
        {
            "app": logical_storage_app_key(str(row.get("app") or "")),
            "item_key": str(row.get("item_key") or ""),
            "title": str(row.get("title") or ""),
            "subtitle": str(row.get("subtitle") or ""),
            "action_url": str(row.get("action_url") or ""),
            "updated_at": str(row.get("updated_at") or "")[:19],
        }
        for row in rows
        if isinstance(row, dict)
    ]


def _is_duplicate_key_error(exc: BaseException) -> bool:
    """A unique-constraint conflict (PostgreSQL 23505), so an update of the existing row is right.

    Not every HTTP 409 is that: a foreign-key violation (23503) is also a 409, and treating it as a
    duplicate PATCHed zero rows while reporting the write as committed (seen with token saves keyed
    by an id missing from suite_users)."""
    msg = str(exc).lower()
    if "23503" in msg or "foreign key" in msg:
        return False
    return "23505" in msg or "duplicate key" in msg or "unique constraint" in msg


def upsert_saved_item(
    app: str,
    item_type: str,
    item_key: str,
    *,
    title: str,
    payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Idempotent write for ``suite_saved_items``.

    Uses PostgREST upsert on ``(user_id, app, item_type, item_key)``; falls back to
  PATCH when a duplicate-key 409 still occurs (older PostgREST / missing on_conflict).
    """
    app_key = _scoped_storage_app(app)
    key = str(item_key or "").strip()
    title_clean = str(title or "").strip()
    itype = str(item_type or "item").strip() or "item"
    if not app_key or not key or not title_clean:
        return {"write_mode": "skipped", "duplicate_handled": False}
    uid = _scoped_user_id()
    row_body = {
        "user_id": uid,
        "app": app_key,
        "item_type": itype,
        "item_key": key,
        "title": title_clean,
        "payload": payload or {},
        "valid": True,
        "updated_at": _now_iso(),
    }
    patch_body = {
        "title": title_clean,
        "payload": payload or {},
        "valid": True,
        "updated_at": _now_iso(),
    }
    patch_params = {
        "user_id": f"eq.{uid}",
        "app": f"eq.{app_key}",
        "item_type": f"eq.{itype}",
        "item_key": f"eq.{key}",
    }
    try:
        _request(
            "POST",
            _TABLE_SAVED,
            params={"on_conflict": _SAVED_ITEM_CONFLICT_COLS},
            json_body=row_body,
            prefer="resolution=merge-duplicates,return=minimal",
        )
        return {"write_mode": "upsert", "duplicate_handled": False}
    except RuntimeError as exc:
        if not _is_duplicate_key_error(exc):
            raise
        _request(
            "PATCH",
            _TABLE_SAVED,
            params=patch_params,
            json_body=patch_body,
            prefer="return=minimal",
        )
        return {"write_mode": "update", "duplicate_handled": True}


_AUTH_BROWSER_APP = "_auth_browser"
_AUTH_SESSION_ITEM_TYPE = "browser_session"


def _browser_auth_bridge_enabled() -> bool:
    """URL sign-in restore is disabled (security hotfix 2026-11-23): no bridge token is read or
    written, so a copied ``suite_sid`` URL can never yield an account's tokens."""
    try:
        from suite_auth_browser import url_auth_restore_enabled

        return bool(url_auth_restore_enabled())
    except ImportError:
        return False


def save_browser_auth_session(
    session_id: str,
    *,
    user_id: str,
    tokens: dict[str, Any],
) -> dict[str, Any]:
    """Persist refreshable auth tokens server-side; URL holds opaque session id only."""
    sid = str(session_id or "").strip()
    uid = str(user_id or "").strip()
    access = str((tokens or {}).get("access_token") or "").strip()
    refresh = str((tokens or {}).get("refresh_token") or "").strip()
    meta: dict[str, Any] = {
        "write_attempted": bool(sid and uid and access and refresh),
        "write_committed": False,
        "write_mode": "",
        "duplicate_handled": False,
        "conflict_key": _SAVED_ITEM_CONFLICT_COLS,
        "app": _AUTH_BROWSER_APP,
        "item_type": _AUTH_SESSION_ITEM_TYPE,
        "item_key_prefix": sid[:8] if sid else "",
        "owner_id_prefix": uid[:8] if uid else "",
    }
    if not sid or not uid or not access or not refresh:
        return meta
    write = save_browser_auth_session_versioned(
        sid,
        user_id=uid,
        tokens=tokens,
        expected_generation=None,
    )
    meta["write_committed"] = bool(write.get("write_committed"))
    meta["write_mode"] = str(write.get("write_mode") or "")
    meta["duplicate_handled"] = write.get("write_mode") == "update"
    meta["token_generation"] = int(write.get("token_generation") or 0)
    return meta


def load_browser_auth_session_record(session_id: str) -> dict[str, Any] | None:
    """Load bridge row metadata + tokens (uncached)."""
    sid = str(session_id or "").strip()
    if not sid or not _browser_auth_bridge_enabled():
        return None
    with _egress("load_browser_auth_session"):
        rows = _request(
            "GET",
            _TABLE_SAVED,
            params={
                "select": "id,payload,updated_at,user_id",
                "app": f"eq.{_AUTH_BROWSER_APP}",
                "item_type": f"eq.{_AUTH_SESSION_ITEM_TYPE}",
                "item_key": f"eq.{sid}",
                "valid": "eq.true",
                "limit": "2",
            },
            prefer="return=representation",
            use_cache=False,
        )
    if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
        return None
    row = rows[0]
    payload = row.get("payload")
    if not isinstance(payload, dict):
        return None
    access = str(payload.get("access_token") or "").strip()
    refresh = str(payload.get("refresh_token") or "").strip()
    if not access or not refresh:
        return None
    from suite_auth_bridge_token_meta import bridge_payload_meta

    meta = bridge_payload_meta(payload)
    return {
        "row_id": str(row.get("id") or ""),
        "user_id": str(row.get("user_id") or ""),
        "updated_at": str(row.get("updated_at") or ""),
        "payload": payload,
        **meta,
        "access_token": access,
        "refresh_token": refresh,
        "expires_at": int(payload.get("expires_at") or 0),
    }


def save_browser_auth_session_versioned(
    session_id: str,
    *,
    user_id: str,
    tokens: dict[str, Any],
    expected_generation: int | None = None,
) -> dict[str, Any]:
    """Persist tokens with monotonic generation; reject stale overwrites."""
    from suite_auth_bridge_token_meta import enrich_bridge_payload, token_fingerprint

    sid = str(session_id or "").strip()
    uid = str(user_id or "").strip()
    access = str((tokens or {}).get("access_token") or "").strip()
    refresh = str((tokens or {}).get("refresh_token") or "").strip()
    meta: dict[str, Any] = {
        "write_attempted": bool(sid and uid and access and refresh),
        "write_committed": False,
        "write_mode": "",
        "stale_generation_rejected": False,
        "prior_generation": 0,
        "token_generation": 0,
        "refresh_fp": token_fingerprint(refresh),
        "row_id_prefix": "",
    }
    if not sid or not uid or not access or not refresh:
        return meta
    if not _browser_auth_bridge_enabled():
        meta["write_attempted"] = False
        meta["write_mode"] = "url_restore_disabled"
        return meta
    current_gen = 0
    try:
        rec = load_browser_auth_session_record(sid)
        if rec:
            current_gen = int(rec.get("token_generation") or 0)
            meta["row_id_prefix"] = str(rec.get("row_id") or "")[:8]
    except Exception:
        current_gen = 0
    meta["prior_generation"] = current_gen
    exp = int(expected_generation) if expected_generation is not None else current_gen
    if current_gen > exp:
        meta["stale_generation_rejected"] = True
        meta["token_generation"] = current_gen
        return meta
    new_gen = max(current_gen, exp) + 1
    phase = str((tokens or {}).get("handoff_phase") or "").strip()[:32]
    payload = enrich_bridge_payload(tokens, token_generation=new_gen, handoff_phase=phase)
    meta["token_generation"] = new_gen
    meta["refresh_fp"] = payload.get("refresh_fp") or meta["refresh_fp"]
    meta["handoff_phase"] = phase
    row_body = {
        "user_id": uid,
        "app": _AUTH_BROWSER_APP,
        "item_type": _AUTH_SESSION_ITEM_TYPE,
        "item_key": sid,
        "title": "Browser auth session",
        "payload": payload,
        "valid": True,
        "updated_at": _now_iso(),
    }
    patch_body = {
        "title": "Browser auth session",
        "payload": payload,
        "valid": True,
        "updated_at": _now_iso(),
    }
    patch_params = {
        "user_id": f"eq.{uid}",
        "app": f"eq.{_AUTH_BROWSER_APP}",
        "item_type": f"eq.{_AUTH_SESSION_ITEM_TYPE}",
        "item_key": f"eq.{sid}",
    }
    try:
        _request(
            "POST",
            _TABLE_SAVED,
            params={"on_conflict": _SAVED_ITEM_CONFLICT_COLS},
            json_body=row_body,
            prefer="resolution=merge-duplicates,return=minimal",
        )
        meta["write_committed"] = True
        meta["write_mode"] = "upsert"
    except RuntimeError as exc:
        if not _is_duplicate_key_error(exc):
            raise
        _request(
            "PATCH",
            _TABLE_SAVED,
            params=patch_params,
            json_body=patch_body,
            prefer="return=minimal",
        )
        meta["write_committed"] = True
        meta["write_mode"] = "update"
    return meta


def load_browser_auth_session(session_id: str) -> dict[str, Any] | None:
    """Load token bundle by opaque browser session id (capability URL)."""
    sid = str(session_id or "").strip()
    if not sid or not _browser_auth_bridge_enabled():
        return None
    with _egress("load_browser_auth_session"):
        rows = _request(
            "GET",
            _TABLE_SAVED,
            params={
                "select": "payload,updated_at,user_id",
                "app": f"eq.{_AUTH_BROWSER_APP}",
                "item_type": f"eq.{_AUTH_SESSION_ITEM_TYPE}",
                "item_key": f"eq.{sid}",
                "valid": "eq.true",
                "limit": "2",
            },
            prefer="return=representation",
            use_cache=False,
        )
    if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
        return None
    payload = rows[0].get("payload")
    if not isinstance(payload, dict):
        return None
    access = str(payload.get("access_token") or "").strip()
    refresh = str(payload.get("refresh_token") or "").strip()
    if not access or not refresh:
        return None
    return {
        "access_token": access,
        "refresh_token": refresh,
        "expires_at": int(payload.get("expires_at") or 0),
    }


def invalidate_browser_auth_session(session_id: str) -> dict[str, Any]:
    sid = str(session_id or "").strip()
    out: dict[str, Any] = {"invalidated": False, "suite_sid_prefix": sid[:8] if sid else ""}
    if not sid:
        return out
    prior_id = ""
    try:
        from suite_auth_browser_bridge_diag import probe_browser_auth_storage

        probe = probe_browser_auth_storage(sid, use_cache=False)
        prior_id = str(probe.get("row_id") or "")
    except Exception:
        pass
    _request(
        "PATCH",
        _TABLE_SAVED,
        params={
            "app": f"eq.{_AUTH_BROWSER_APP}",
            "item_type": f"eq.{_AUTH_SESSION_ITEM_TYPE}",
            "item_key": f"eq.{sid}",
        },
        # Revoke and erase: the stored tokens are removed, not only hidden behind ``valid``.
        json_body={"valid": False, "payload": {"revoked": True}, "updated_at": _now_iso()},
        prefer="return=minimal",
    )
    out["invalidated"] = True
    out["prior_row_id"] = prior_id[:64]
    return out


def delete_saved_item(app: str, item_type: str, item_key: str, *, only_hidden: bool = False) -> int:
    """Remove one saved item from the database for good (a real DELETE, unlike
    :func:`invalidate_saved_item`, which only hides it).

    Same account scope and filters as ``invalidate_saved_item``: the signed-in account's
    ``user_id`` (``_scoped_user_id`` refuses guests), the scoped app, the item type and the key, so
    it can only ever match that account's one row (unique on all four). ``only_hidden=True`` adds
    ``valid = false``: it removes a row only if it is already hidden, so a live row can never be
    removed by it. Returns how many rows were removed (0 or 1).
    """
    try:
        from strategy_deletion_guard import assert_strategy_deletion_allowed
    except ImportError:  # pragma: no cover - module ships with this file
        assert_strategy_deletion_allowed = None
    if assert_strategy_deletion_allowed is not None:
        assert_strategy_deletion_allowed(item_type)
    app_key = _scoped_storage_app(app)
    key = str(item_key or "").strip()
    itype = str(item_type or "item").strip() or "item"
    if not app_key or not key:
        return 0
    params = {
        "user_id": f"eq.{_scoped_user_id()}",
        "app": f"eq.{app_key}",
        "item_type": f"eq.{itype}",
        "item_key": f"eq.{key}",
    }
    if only_hidden:
        params["valid"] = "eq.false"
    rows = _request("DELETE", _TABLE_SAVED, params=params, prefer="return=representation")
    return len(rows) if isinstance(rows, list) else 0


def invalidate_saved_item(app: str, item_type: str, item_key: str) -> None:
    try:
        from strategy_deletion_guard import assert_strategy_deletion_allowed
    except ImportError:  # pragma: no cover - module ships with this file
        assert_strategy_deletion_allowed = None
    if assert_strategy_deletion_allowed is not None:
        assert_strategy_deletion_allowed(item_type)  # Draft Strategies cannot be removed (Slice 0)
    app_key = _scoped_storage_app(app)
    key = str(item_key or "").strip()
    itype = str(item_type or "item").strip() or "item"
    if not app_key or not key:
        return
    _request(
        "PATCH",
        _TABLE_SAVED,
        params={
            "user_id": f"eq.{_scoped_user_id()}",
            "app": f"eq.{app_key}",
            "item_type": f"eq.{itype}",
            "item_key": f"eq.{key}",
        },
        json_body={"valid": False, "updated_at": _now_iso()},
    )


def load_saved_items(
    *,
    app: str | None = None,
    item_type: str | None = None,
    limit: int = 100,
    item_key: str | None = None,
    use_cache: bool | None = None,
) -> list[dict[str, Any]]:
    """Valid saved items for the scoped user, newest first.

    ``item_key`` narrows to one item; ``use_cache=False`` bypasses the per-session read cache
    (a fresh read before a conditional write, e.g. draft_strategy_v2.save_strategy_v2).
    """
    from suite_workspace import logical_storage_app_key

    allowed = set(_workspace_storage_app_keys())
    params: dict[str, str] = {
        "select": "app,item_type,item_key,title,payload,updated_at",
        "user_id": f"eq.{_scoped_user_id()}",
        "valid": "eq.true",
        "order": "updated_at.desc",
        "limit": str(limit),
    }
    if app:
        params["app"] = f"eq.{_scoped_storage_app(app)}"
    elif allowed:
        params["app"] = f"in.({','.join(sorted(allowed))})"
    if item_type:
        params["item_type"] = f"eq.{item_type}"
    if item_key:
        params["item_key"] = f"eq.{item_key}"
    rows = _request("GET", _TABLE_SAVED, params=params, prefer="return=representation", use_cache=use_cache)
    if not isinstance(rows, list):
        return []
    out: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        storage_app = str(row.get("app") or "")
        if not app and storage_app not in allowed:
            continue
        payload = row.get("payload")
        if not isinstance(payload, dict):
            payload = {}
        out.append(
            {
                "app": logical_storage_app_key(storage_app),
                "item_type": str(row.get("item_type") or ""),
                "item_key": str(row.get("item_key") or ""),
                "title": str(row.get("title") or ""),
                "payload": payload,
        "updated_at": str(row.get("updated_at") or ""),
    }
        )
    return out


def save_user_settings(app: str, settings: dict[str, Any]) -> None:
    app_key = str(app or "_global").strip() or "_global"
    _request(
        "POST",
        _TABLE_SETTINGS,
        json_body={
            "user_id": _scoped_user_id(),
            "app": app_key,
            "settings": settings or {},
            "updated_at": _now_iso(),
        },
        prefer="resolution=merge-duplicates,return=minimal",
    )


def load_user_settings(app: str = "_global") -> dict[str, Any]:
    app_key = str(app or "_global").strip() or "_global"
    rows = _request(
        "GET",
        _TABLE_SETTINGS,
        params={
            "select": "settings,updated_at",
            "user_id": f"eq.{_scoped_user_id()}",
            "app": f"eq.{app_key}",
            "limit": "1",
        },
        prefer="return=representation",
    )
    if isinstance(rows, list) and rows and isinstance(rows[0], dict):
        settings = rows[0].get("settings")
        if isinstance(settings, dict):
            return settings
    return {}


def record_activity(
    app: str,
    event: str,
    *,
    page: str = "",
    metrics: dict[str, Any] | None = None,
    summary: str = "",
    resume_key: str = "",
    resume_title: str = "",
    resume_subtitle: str = "",
    action_url: str = "",
) -> str:
    # Applied-math insight events must not replace metrics.full_session (Test D portfolio).
    if str(event or "").strip() == "applied_math_insight":
        event_id = append_event(app, event, page=page, metrics=metrics)
        if resume_key and resume_title:
            upsert_resume_item(
                app,
                resume_key,
                title=resume_title,
                subtitle=resume_subtitle,
                action_url=action_url,
            )
        return event_id
    # Activity logs must not upsert suite_app_current_state. That path used a
    # second-resolution timestamp and left full_session untouched, which moved
    # updated_at without saving the board.
    if resume_key and resume_title:
        upsert_resume_item(
            app,
            resume_key,
            title=resume_title,
            subtitle=resume_subtitle,
            action_url=action_url,
        )
    return append_event(app, event, page=page, metrics=metrics)
