"""
Portable client for Daniel AI suite persistence.

Cloud-first: when Supabase is configured (same secrets on every Streamlit app),
writes go to the shared store even on isolated Streamlit Cloud containers.
Falls back to sibling Command Center SQLite, then per-app JSON fallback.
"""

from __future__ import annotations

import json
import os
import sys
from activity_time import utc_now_iso
from datetime import datetime
from pathlib import Path
from typing import Any

COMMAND_CENTER_ROOT_ENV = "SUITE_COMMAND_CENTER_ROOT"
STORAGE_ISOLATED_ENV = "SUITE_STORAGE_ISOLATED"

LOCAL_FALLBACK_DIR = Path(__file__).resolve().parent / "data"


def storage_isolated() -> bool:
    """Tests (pytest) and QA (SUITE_STORAGE_ISOLATED=1) must never reach a real sibling Command Center store."""
    if str(os.environ.get(STORAGE_ISOLATED_ENV) or "").strip().lower() in ("1", "true", "yes"):
        return True
    return "pytest" in sys.modules


def command_center_root_candidates() -> tuple[Path, ...]:
    """Where suite_storage may come from. An explicit SUITE_COMMAND_CENTER_ROOT is the only root; an isolated
    run uses only this checkout (its own shim or private store, else the per-app JSON fallback); otherwise the
    checkout, then the sibling Command Center repo."""
    explicit = str(os.environ.get(COMMAND_CENTER_ROOT_ENV) or "").strip()
    if explicit:
        return (Path(explicit).expanduser().resolve(),)
    own = Path(__file__).resolve().parent
    if storage_isolated():
        return (own,)
    return (
        own,
        own.parent / "daniel-ai-command-center",
        Path.home() / "Documents" / "GitHub" / "daniel-ai-command-center",
    )

_LAST_RECORD_TRACE: dict[str, Any] = {}
_LAST_CLOUD_ERROR: str = ""


def last_record_trace() -> dict[str, Any]:
    """Most recent record_activity write attempt (for developer event tracing)."""
    return dict(_LAST_RECORD_TRACE)


def _load_storage_module():
    for root in command_center_root_candidates():
        storage_path = root / "suite_storage.py"
        if not storage_path.is_file():
            continue
        root_str = str(root)
        if root_str not in sys.path:
            sys.path.insert(0, root_str)
        import suite_storage  # noqa: WPS433

        loaded = Path(getattr(suite_storage, "__file__", "") or "").resolve()
        if storage_isolated() and loaded != storage_path.resolve():
            # An earlier import in this process came from somewhere else; never write through it.
            return None
        return suite_storage
    return None


def _record_via_cloud(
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
) -> bool:
    global _LAST_CLOUD_ERROR
    _LAST_CLOUD_ERROR = ""
    try:
        from suite_storage_config import cloud_storage_enabled
        from suite_storage_supabase import record_activity as cloud_record
    except ImportError as exc:
        _LAST_CLOUD_ERROR = f"import: {exc}"
        return False
    if not cloud_storage_enabled():
        _LAST_CLOUD_ERROR = "Supabase not configured ([suite_activity] secrets missing)"
        return False
    try:
        cloud_record(
            app,
            event,
            page=page,
            metrics=metrics or {},
            summary=summary,
            resume_key=resume_key,
            resume_title=resume_title,
            resume_subtitle=resume_subtitle,
            action_url=action_url,
        )
        return True
    except Exception as exc:
        _LAST_CLOUD_ERROR = str(exc)
        return False


def _guest_blocked() -> bool:
    """A signed-out or misconfigured guest never reads or writes the shared files in data/."""
    try:
        from suite_guest_storage import guest_session

        return guest_session()
    except Exception:
        return True


def _fallback_path(app: str, metrics: dict[str, Any] | None = None) -> Path:
    LOCAL_FALLBACK_DIR.mkdir(parents=True, exist_ok=True)
    try:
        from suite_workspace import normalize_workspace_id, scoped_cloud_app_id

        ws = ""
        if metrics and not _guest_blocked():
            ws = str(metrics.get("workspace_id") or "").strip()
        if ws:
            scoped = scoped_cloud_app_id(app, normalize_workspace_id(ws))
        else:
            scoped = scoped_cloud_app_id(app)
        safe = scoped.replace("/", "_").replace("\\", "_")
        return LOCAL_FALLBACK_DIR / f"{safe}_activity_fallback.json"
    except Exception:
        return LOCAL_FALLBACK_DIR / f"{app}_activity_fallback.json"


def _fallback_append(app: str, event: str, page: str, metrics: dict[str, Any], summary: str) -> None:
    path = _fallback_path(app, metrics)
    rows: list[dict[str, Any]] = []
    if path.is_file():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                rows = raw
        except (OSError, json.JSONDecodeError):
            rows = []
    rows.append(
        {
            "app": app,
            "event": event,
            "page": page,
            "timestamp": utc_now_iso(),
            "metrics": metrics,
            "summary": summary,
        }
    )
    path.write_text(json.dumps(rows[-200:], indent=2), encoding="utf-8")


def save_local_app_state(app: str, state: dict[str, Any]) -> None:
    """Per-app JSON snapshot for reload persistence within a single deployment."""
    if _guest_blocked():
        return
    LOCAL_FALLBACK_DIR.mkdir(parents=True, exist_ok=True)
    path = LOCAL_FALLBACK_DIR / "app_state.json"
    payload: dict[str, Any] = {}
    if path.is_file():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                payload = raw
        except (OSError, json.JSONDecodeError):
            payload = {}
    payload[app] = {
        **state,
        "updated_at": datetime.now().isoformat(timespec="seconds"),
    }
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def load_local_app_state(app: str) -> dict[str, Any]:
    if _guest_blocked():
        return {}
    path = LOCAL_FALLBACK_DIR / "app_state.json"
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(raw, dict):
        return {}
    block = raw.get(app)
    return block if isinstance(block, dict) else {}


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
    local_state: dict[str, Any] | None = None,
) -> None:
    global _LAST_RECORD_TRACE
    metrics = metrics or {}
    try:
        from suite_workspace import get_active_workspace_id

        metrics.setdefault("workspace_id", get_active_workspace_id())
    except ImportError:
        pass
    trace: dict[str, Any] = {
        "app": app,
        "event": event,
        "event_type": event,
        "resume_key": resume_key,
        "timestamp": utc_now_iso(),
        "recorded": False,
        "supabase_write_ok": False,
        "write_path": "none",
        "error": "",
    }
    if not str(action_url or "").strip():
        try:
            from suite_deep_links import build_resume_action_url

            action_url = build_resume_action_url(
                app,
                resume_key=resume_key,
                page=page,
                metrics=metrics,
            )
        except Exception:
            pass
    if _record_via_cloud(
        app,
        event,
        page=page,
        metrics=metrics,
        summary=summary,
        resume_key=resume_key,
        resume_title=resume_title,
        resume_subtitle=resume_subtitle,
        action_url=action_url,
    ):
        trace.update(
            {
                "recorded": True,
                "supabase_write_ok": True,
                "write_path": "supabase",
                "error": "",
            }
        )
        _LAST_RECORD_TRACE = trace
        if local_state is not None:
            save_local_app_state(app, local_state)
            try:
                from suite_account import sync_local_state_to_cloud

                sync_local_state_to_cloud(app, local_state)
            except Exception:
                pass
        saved_type = str(metrics.get("saved_item_type") or "").strip()
        saved_key = str(metrics.get("saved_item_key") or "").strip()
        saved_title = str(metrics.get("saved_item_title") or summary or "").strip()
        if saved_type and saved_key and saved_title:
            try:
                from suite_account import remember_saved_item

                remember_saved_item(
                    app,
                    saved_type,
                    saved_key,
                    title=saved_title,
                    payload=metrics.get("saved_item_payload")
                    if isinstance(metrics.get("saved_item_payload"), dict)
                    else metrics,
                )
            except Exception:
                pass
        return

    storage = _load_storage_module()
    if storage is not None:
        try:
            storage.record_activity(
                app,
                event,
                page=page,
                metrics=metrics,
                summary=summary,
                resume_key=resume_key,
                resume_title=resume_title,
                resume_subtitle=resume_subtitle,
                action_url=action_url,
            )
            trace.update(
                {
                    "recorded": True,
                    "supabase_write_ok": False,
                    "write_path": "sqlite",
                    "error": _LAST_CLOUD_ERROR,
                }
            )
        except OSError as exc:
            _fallback_append(app, event, page, metrics, summary)
            trace.update(
                {
                    "recorded": True,
                    "supabase_write_ok": False,
                    "write_path": "fallback_json",
                    "error": f"sqlite failed: {exc}; {_LAST_CLOUD_ERROR}".strip("; "),
                }
            )
    else:
        _fallback_append(app, event, page, metrics, summary)
        trace.update(
            {
                "recorded": True,
                "supabase_write_ok": False,
                "write_path": "fallback_json",
                "error": _LAST_CLOUD_ERROR or "no storage module",
            }
        )

    if app == "music":
        _fallback_append(app, event, page, metrics, summary)

    _LAST_RECORD_TRACE = trace

    if local_state is not None:
        save_local_app_state(app, local_state)


def log_event(app: str, event: str, *, page: str = "", metrics: dict[str, Any] | None = None) -> None:
    record_activity(app, event, page=page, metrics=metrics)


def invalidate_resume_item(app: str, item_key: str) -> None:
    try:
        from suite_storage_config import cloud_storage_enabled
        from suite_storage_supabase import invalidate_resume_item as cloud_invalidate

        if cloud_storage_enabled():
            cloud_invalidate(app, item_key)
            return
    except ImportError:
        pass
    except Exception:
        pass

    storage = _load_storage_module()
    if storage is not None:
        try:
            storage.invalidate_resume_item(app, item_key)
        except OSError:
            pass
