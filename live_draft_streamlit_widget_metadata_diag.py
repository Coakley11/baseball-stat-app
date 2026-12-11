"""Streamlit internal widget metadata + callback dispatch diagnostics (observability only)."""

from __future__ import annotations

from diagnostic_redaction import key_of_widget, widget_value_repr

import inspect
import time
from typing import Any

INTERNAL_METADATA_REGISTERED = "production_stage1_internal_widget_metadata_registered"
METADATA_AT_REGISTRATION = "production_stage1_widget_metadata_at_registration"
METADATA_AT_DISPATCH = "production_stage1_widget_metadata_at_dispatch"
BACKEND_WIDGET_STATE = "production_stage1_backend_widget_state_after_backmsg"
CALLBACK_DISPATCH_EVALUATED = "production_stage1_callback_dispatch_evaluated"

SURFACE_CASE_A_CONTROL = "case_a_control"
SURFACE_PRODUCTION = "production"

METADATA_HISTORY_KEY = "_solo_stage1_widget_metadata_history"
WATCH_USER_KEYS_KEY = "_solo_stage1_metadata_watch_user_keys"
CALLBACKS_PATCHED_KEY = "_solo_stage1_call_callbacks_patched"
REGISTER_WIDGET_PATCHED_KEY = "_solo_stage1_register_widget_patched"
REG_DIAG_CTX_KEY = "_solo_stage1_registration_diag_context"
_REG_CTX_BY_STREAMLIT_SESSION: dict[str, dict[str, Any]] = {}


def _streamlit_session_id() -> str:
    try:
        from streamlit.runtime.scriptrunner import get_script_run_ctx

        ctx = get_script_run_ctx()
        if ctx and getattr(ctx, "session_id", None):
            return str(ctx.session_id)
    except Exception:
        pass
    return ""


def resolve_diagnostic_surface(
    *,
    explicit: str | None,
    component_callable_identity: str = "",
    widget_key: str = "",
) -> str:
    if explicit and str(explicit).strip():
        return str(explicit).strip()
    ident = str(component_callable_identity or "")
    wk = str(widget_key or "")
    if wk.startswith("minimal_wake_repro_"):
        return SURFACE_CASE_A_CONTROL
    for needle in (
        "minimal_component_wake_repro",
        "minimal_component_wake_repro_core",
        "render_one_cycle",
        "case_a_control",
    ):
        if needle in ident:
            return SURFACE_CASE_A_CONTROL
    return SURFACE_PRODUCTION


def set_registration_diag_context(session: dict[str, Any], **fields: Any) -> None:
    ctx_row = dict(session.get(REG_DIAG_CTX_KEY) or {})
    ctx_row.update({k: v for k, v in fields.items() if v is not None})
    session[REG_DIAG_CTX_KEY] = ctx_row
    sid = _streamlit_session_id()
    if sid:
        merged = dict(_REG_CTX_BY_STREAMLIT_SESSION.get(sid) or {})
        merged.update(ctx_row)
        _REG_CTX_BY_STREAMLIT_SESSION[sid] = merged


def registration_diag_context(session: dict[str, Any] | None = None) -> dict[str, Any]:
    if session:
        row = session.get(REG_DIAG_CTX_KEY)
        if isinstance(row, dict) and row:
            return dict(row)
    sid = _streamlit_session_id()
    if sid and sid in _REG_CTX_BY_STREAMLIT_SESSION:
        return dict(_REG_CTX_BY_STREAMLIT_SESSION[sid])
    return {}


def snapshot_from_widget_metadata_object(
    metadata: Any,
    *,
    user_key: str = "",
) -> dict[str, Any]:
    widget_id = str(getattr(metadata, "id", "") or "")
    out: dict[str, Any] = {
        "authoritative_widget_id": widget_id[:200],
        "user_key": user_key[:160],
        "metadata_object_type": _metadata_type_name(metadata),
        "metadata_missing": False,
        "metadata_callback_present": False,
        "metadata_callback_identity": "",
        "metadata_callbacks_present": False,
        "metadata_callbacks_keys": [],
        "callback_args_repr": "",
        "callback_kwargs_repr": "",
        "value_type": str(getattr(metadata, "value_type", "") or ""),
        "deserializer_identity": _fn_identity(getattr(metadata, "deserializer", None)),
        "serializer_identity": _fn_identity(getattr(metadata, "serializer", None)),
        "fragment_id": str(getattr(metadata, "fragment_id", "") or "")[:80],
        "callback_registered_in_metadata": False,
    }
    cb = getattr(metadata, "callback", None)
    out["metadata_callback_present"] = cb is not None
    out["metadata_callback_identity"] = _fn_identity(cb)
    cbs = getattr(metadata, "callbacks", None)
    if isinstance(cbs, dict) and cbs:
        out["metadata_callbacks_present"] = True
        out["metadata_callbacks_keys"] = sorted(str(k) for k in cbs.keys())[:40]
    args = getattr(metadata, "callback_args", None)
    kwargs = getattr(metadata, "callback_kwargs", None)
    try:
        # Types only: callbacks are often handed the session itself, whose text holds every key and value (sign-in
        # values included) and took the whole session's repr on every widget registration.
        out["callback_args_repr"] = repr([type(a).__name__ for a in (args or ())])[:300]
        out["callback_kwargs_repr"] = repr({k: type(v).__name__ for k, v in (kwargs or {}).items()})[:300]
    except Exception:
        pass
    out["callback_registered_in_metadata"] = metadata_stores_callback(out)
    if not user_key:
        try:
            from streamlit.runtime.state.common import user_key_from_element_id

            out["user_key"] = str(user_key_from_element_id(widget_id) or "")[:160]
        except Exception:
            pass
    return out


def _ledger_session_from_ctx() -> Any | None:
    try:
        from streamlit.runtime.scriptrunner import get_script_run_ctx

        ctx = get_script_run_ctx()
        if ctx and getattr(ctx, "session_state", None) is not None:
            return ctx.session_state
    except Exception:
        pass
    return None


def emit_metadata_at_registration(
    metadata: Any,
    *,
    user_key: str | None,
    session: dict[str, Any] | None = None,
    st: Any | None = None,
) -> dict[str, Any]:
    """Emit authoritative metadata from Streamlit register_widget (observability only)."""
    if not isinstance(user_key, str) or user_key.startswith("WidgetMetadata("):
        user_key = ""  # never the text of a metadata object (it carries the callback arguments, often the session)
    user_key = user_key[:160]
    ss = session if isinstance(session, dict) else {}
    if not ss:
        ss = _ledger_session_from_ctx()  # type: ignore[assignment]
    if not _diag_enabled(st, ss if isinstance(ss, dict) else {}):
        return {}
    reg_ctx = registration_diag_context(ss if isinstance(ss, dict) else None)
    surface = resolve_diagnostic_surface(
        explicit=str(reg_ctx.get("diagnostic_surface") or ""),
        component_callable_identity=str(reg_ctx.get("component_callable_identity") or ""),
        widget_key=str(user_key or reg_ctx.get("widget_key") or ""),
    )
    snap = snapshot_from_widget_metadata_object(metadata, user_key=str(user_key or ""))
    snap["diagnostic_surface"] = surface
    snap["declaration_invocation_id"] = str(reg_ctx.get("declaration_invocation_id") or "")[:80]
    snap["registration_script_run_sequence"] = int(reg_ctx.get("script_run_seq") or 0)
    snap["registration_timestamp"] = time.time()
    snap["application_on_change_argument_present"] = bool(reg_ctx.get("application_on_change_present"))
    snap["application_on_change_identity"] = str(reg_ctx.get("application_on_change_identity") or "")[:200]
    snap["component_callable_identity"] = str(reg_ctx.get("component_callable_identity") or "")[:120]
    snap["active_page"] = str(reg_ctx.get("active_page") or "")[:80]
    snap["capture_boundary"] = "streamlit_register_widget"
    wkey = str(user_key or snap.get("user_key") or reg_ctx.get("widget_key") or "")[:160]
    if wkey:
        register_watch_user_key(ss if isinstance(ss, dict) else {}, wkey)
    return _emit(
        ss if isinstance(ss, dict) else {},
        METADATA_AT_REGISTRATION,
        st=st,
        room=reg_ctx.get("room") if isinstance(reg_ctx.get("room"), dict) else None,
        widget_key=wkey,
        extra=snap,
    )


def _sibling_register_run_identity(session: dict[str, Any], metadata: Any, user_key: str) -> dict[str, Any]:
    """Observational identity for pause-sibling REGISTER_* rows (does not alter RegisterWidgetResult)."""
    inv = str(session.get("_stage1_pause_sibling_active_declaration_invocation_id") or "")[:64]
    try:
        script_run_seq = int(session.get("_solo_stage1_script_run_seq") or 0)
    except (TypeError, ValueError):
        script_run_seq = 0
    diagnostic_run_id = str(
        session.get("_solo_stage1_run_id")
        or session.get("diagnostic_run_id")
        or session.get("application_diagnostic_run_id")
        or ""
    )[:64]
    streamlit_session_id = ""
    current_fragment_id_ctx = ""
    fragment_ids_this_run: list[str] = []
    try:
        from streamlit.runtime.scriptrunner import get_script_run_ctx

        ctx = get_script_run_ctx()
        if ctx is not None:
            streamlit_session_id = str(getattr(ctx, "session_id", "") or "")[:64]
            current_fragment_id_ctx = str(getattr(ctx, "current_fragment_id", "") or "")[:80]
            fragment_ids_this_run = [str(x) for x in list(getattr(ctx, "fragment_ids_this_run", None) or [])][:32]
    except Exception:
        pass
    meta_fid = str(getattr(metadata, "fragment_id", "") or "")[:80]
    return {
        "declaration_invocation_id": inv,
        "script_run_seq": script_run_seq,
        "full_app_run_seq": script_run_seq,
        "diagnostic_run_id": diagnostic_run_id,
        "user_key": str(user_key or "")[:160],
        "metadata_id": str(getattr(metadata, "id", "") or "")[:200],
        "metadata_fragment_id": meta_fid,
        "fragment_id": meta_fid or current_fragment_id_ctx,
        "current_fragment_id_ctx": current_fragment_id_ctx,
        "fragment_ids_this_run": fragment_ids_this_run,
        "streamlit_session_id_observed": streamlit_session_id,
    }


def install_streamlit_register_widget_probe(st: Any | None, session: dict[str, Any]) -> None:
    if session.get(REGISTER_WIDGET_PATCHED_KEY):
        return
    if not _diag_enabled(st, session):
        return
    try:
        from streamlit.runtime.state.session_state import SessionState
    except ImportError:
        return
    if getattr(SessionState.register_widget, "_solo_reg_diag_wrapped", False):
        session[REGISTER_WIDGET_PATCHED_KEY] = True
        return
    original = SessionState.register_widget

    def wrapped_register_widget(self: Any, metadata: Any, user_key: str | None = None) -> Any:
        uk = str(user_key or "")
        try:
            from live_draft_stage1_s3_server_diag import append_s3_event, is_pause_sibling_user_key

            if is_pause_sibling_user_key(uk):
                identity = _sibling_register_run_identity(session, metadata, uk)
                append_s3_event(
                    session,
                    "REGISTER_ENTRY",
                    value_type=str(getattr(metadata, "value_type", "") or ""),
                    **identity,
                )
        except ImportError:
            pass
        try:
            emit_metadata_at_registration(metadata, user_key=user_key, session=session, st=st)
        except Exception:
            pass
        result = original(self, metadata, user_key)
        try:
            from live_draft_stage1_register_widget_result import extract_register_widget_result_fields
            from live_draft_stage1_s3_server_diag import append_s3_event, is_pause_sibling_user_key

            if is_pause_sibling_user_key(uk):
                rw_fields = extract_register_widget_result_fields(result)
                identity = _sibling_register_run_identity(session, metadata, uk)
                append_s3_event(
                    session,
                    "REGISTER_RESULT",
                    **identity,
                    **rw_fields,
                )
                v = rw_fields.get("register_widget_result_value")
                # Legacy scalar retained for compatibility; not same-run authoritative.
                if isinstance(v, bool):
                    session["_stage1_pause_sibling_register_result_value"] = v
                    session["_stage1_pause_sibling_register_result_value_legacy"] = v
                inv = str(identity.get("declaration_invocation_id") or "")
                if inv:
                    by_inv = dict(session.get("_stage1_pause_sibling_register_by_invocation") or {})
                    by_inv[inv] = {
                        **rw_fields,
                        "declaration_invocation_id": inv,
                        "script_run_seq": identity.get("script_run_seq"),
                        "diagnostic_run_id": identity.get("diagnostic_run_id"),
                        "metadata_id": identity.get("metadata_id"),
                        "user_key": uk,
                    }
                    session["_stage1_pause_sibling_register_by_invocation"] = by_inv
                    session["_stage1_pause_sibling_current_register_result"] = dict(by_inv[inv])
        except ImportError:
            pass
        return result

    wrapped_register_widget._solo_reg_diag_wrapped = True  # type: ignore[attr-defined]
    SessionState.register_widget = wrapped_register_widget  # type: ignore[method-assign]
    session[REGISTER_WIDGET_PATCHED_KEY] = True


def _diag_enabled(st: Any | None, session: dict[str, Any]) -> bool:
    try:
        from live_draft_stage1_production_ledger import stage1_production_ledger_enabled

        return bool(stage1_production_ledger_enabled(st, session))
    except ImportError:
        return False


def _fn_identity(fn: Any) -> str:
    if fn is None:
        return ""
    try:
        return f"{getattr(fn, '__module__', '')}.{getattr(fn, '__name__', repr(fn))}"[:200]
    except Exception:
        return "unknown"


def _metadata_type_name(metadata: Any) -> str:
    if metadata is None:
        return ""
    return type(metadata).__name__


def get_underlying_streamlit_session_state(st: Any | None) -> Any | None:
    wrapper = get_streamlit_session_state(st)
    if wrapper is None:
        return None
    try:
        from live_draft_stage1_s3_process_global_diag import resolve_sessionstate_objects

        return resolve_sessionstate_objects(wrapper).get("underlying")
    except ImportError:
        return wrapper


def get_streamlit_session_state(st: Any | None) -> Any | None:
    try:
        from streamlit.runtime.scriptrunner import get_script_run_ctx

        ctx = get_script_run_ctx()
        if ctx and getattr(ctx, "session_state", None) is not None:
            inner = ctx.session_state
            if hasattr(inner, "_new_widget_state"):
                return inner
    except Exception:
        pass
    if st is None:
        return None
    try:
        ss = getattr(st, "session_state", None)
        if ss is not None and hasattr(ss, "_new_widget_state"):
            return ss
    except Exception:
        pass
    try:
        from streamlit.runtime.scriptrunner import get_script_run_ctx

        ctx = get_script_run_ctx()
        if ctx and getattr(ctx, "session_state", None) is not None:
            return ctx.session_state
    except Exception:
        pass
    return None


def resolve_authoritative_widget_id(
    st: Any | None, user_key: str, *, component_name: str = ""
) -> tuple[str, str]:
    if not user_key:
        return "", "missing_user_key"
    ss = get_streamlit_session_state(st)
    if ss is not None:
        try:
            meta_map = ss._new_widget_state.widget_metadata
            suffix = f"-{user_key}"
            matches = [wid for wid in meta_map if str(wid).endswith(suffix) or suffix in str(wid)]
            if matches:
                return matches[-1], "widget_metadata_key_suffix"
        except Exception:
            pass
    try:
        from live_draft_stage1_widget_identity import read_actual_registered_widget_id

        wid, src = read_actual_registered_widget_id(st, user_key)
        if wid:
            return wid, src
    except ImportError:
        pass
    if component_name == "solo_countdown_wake":
        try:
            from live_draft_stage1_widget_identity import predict_solo_countdown_component_element_id

            predicted = predict_solo_countdown_component_element_id(user_key)
            if predicted:
                if not predicted.startswith("$$"):
                    predicted = f"$$ID-{predicted}"
                return predicted, "predicted_id"
        except ImportError:
            pass
    return "", "unresolved"


def snapshot_widget_metadata(ss: Any, widget_id: str) -> dict[str, Any]:
    out: dict[str, Any] = {
        "authoritative_widget_id": widget_id,
        "metadata_object_type": "",
        "metadata_callback_present": False,
        "metadata_callback_identity": "",
        "metadata_callbacks_present": False,
        "metadata_callbacks_keys": [],
        "metadata_callbacks_identities": {},
        "callback_args_repr": "",
        "callback_kwargs_repr": "",
        "value_type": "",
        "deserializer_identity": "",
        "serializer_identity": "",
        "fragment_id": "",
        "metadata_missing": True,
    }
    if not widget_id or ss is None:
        return out
    try:
        metadata = ss._get_widget_metadata(widget_id)
    except Exception:
        metadata = None
    if metadata is None:
        return out
    out["metadata_missing"] = False
    out["metadata_object_type"] = _metadata_type_name(metadata)
    out["value_type"] = str(getattr(metadata, "value_type", "") or "")
    out["fragment_id"] = str(getattr(metadata, "fragment_id", "") or "")[:80]
    cb = getattr(metadata, "callback", None)
    out["metadata_callback_present"] = cb is not None
    out["metadata_callback_identity"] = _fn_identity(cb)
    cbs = getattr(metadata, "callbacks", None)
    if isinstance(cbs, dict) and cbs:
        out["metadata_callbacks_present"] = True
        out["metadata_callbacks_keys"] = sorted(str(k) for k in cbs.keys())[:40]
        out["metadata_callbacks_identities"] = {
            str(k): _fn_identity(v) for k, v in list(cbs.items())[:20]
        }
    args = getattr(metadata, "callback_args", None)
    kwargs = getattr(metadata, "callback_kwargs", None)
    try:
        # Types only: callbacks are often handed the session itself, whose text holds every key and value (sign-in
        # values included) and took the whole session's repr on every widget registration.
        out["callback_args_repr"] = repr([type(a).__name__ for a in (args or ())])[:300]
        out["callback_kwargs_repr"] = repr({k: type(v).__name__ for k, v in (kwargs or {}).items()})[:300]
    except Exception:
        pass
    try:
        out["deserializer_identity"] = _fn_identity(getattr(metadata, "deserializer", None))
        out["serializer_identity"] = _fn_identity(getattr(metadata, "serializer", None))
    except Exception:
        pass
    try:
        from streamlit.runtime.state.common import user_key_from_element_id

        out["user_key"] = str(user_key_from_element_id(widget_id) or "")[:160]
    except Exception:
        out["user_key"] = ""
    return out


def metadata_stores_callback(metadata_snap: dict[str, Any]) -> bool:
    if metadata_snap.get("metadata_missing"):
        return False
    if metadata_snap.get("metadata_callback_present"):
        return True
    if metadata_snap.get("metadata_callbacks_present"):
        return True
    return False


def _unwrap_json_map(obj: object) -> dict[str, object]:
    if not isinstance(obj, dict):
        return {}
    if set(obj.keys()) == {"value"}:
        value = obj.get("value")
        if isinstance(value, dict):
            return dict(value)
    return dict(obj)


def _json_value_changed(new_val: object, old_val: object) -> bool:
    new_map = _unwrap_json_map(new_val)
    old_map = _unwrap_json_map(old_val)
    if not new_map and not old_map:
        return new_val != old_val
    all_keys = new_map.keys() | old_map.keys()
    return any(old_map.get(k) != new_map.get(k) for k in all_keys)


def snapshot_backend_widget_state(
    ss: Any,
    widget_id: str,
    *,
    expected_token: str = "",
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "authoritative_widget_id": widget_id,
        "in_new_widget_state": False,
        "serialized_value_field_type": "",
        "serialized_value_present": False,
        "deserialized_value_repr": "",
        "exact_expiration_token_present": False,
        "in_old_state": False,
        "old_deserialized_value_repr": "",
        "widget_changed": False,
        "user_key_from_mapping": "",
        "widget_considered_active": False,
        "metadata_exists_for_id": False,
    }
    if not widget_id or ss is None:
        return out
    try:
        out["in_new_widget_state"] = widget_id in ss._new_widget_state.states
    except Exception:
        pass
    try:
        serialized = ss._new_widget_state.get_serialized(widget_id)
        if serialized is not None:
            out["serialized_value_present"] = True
            if getattr(serialized, "json_value", None):
                out["serialized_value_field_type"] = "json_value"
            elif getattr(serialized, "string_value", None) is not None:
                out["serialized_value_field_type"] = "string_value"
            else:
                out["serialized_value_field_type"] = type(serialized).__name__
    except Exception:
        pass
    try:
        new_val = ss._new_widget_state.get(widget_id)
        rep = repr(new_val)[:400]
        out["deserialized_value_repr"] = rep
        tok = str(expected_token or "")
        if tok and tok in rep:
            out["exact_expiration_token_present"] = True
    except KeyError:
        pass
    except Exception:
        pass
    try:
        if widget_id in ss._old_state:
            out["in_old_state"] = True
            out["old_deserialized_value_repr"] = repr(ss._old_state.get(widget_id))[:400]
    except Exception:
        pass
    try:
        out["widget_changed"] = bool(ss._widget_changed(widget_id))
    except Exception:
        pass
    try:
        wid_map = ss._key_id_mapper.id_key_mapping
        out["user_key_from_mapping"] = str(wid_map.get(widget_id) or "")[:160]
    except Exception:
        pass
    try:
        from streamlit.runtime.scriptrunner import get_script_run_ctx

        ctx = get_script_run_ctx()
        if ctx and getattr(ctx, "session_state", None) is ss:
            active = getattr(ctx, "widget_ids_this_run", None)
            if active is not None:
                out["widget_considered_active"] = widget_id in active
    except Exception:
        pass
    try:
        out["metadata_exists_for_id"] = ss._get_widget_metadata(widget_id) is not None
    except Exception:
        pass
    return out


def evaluate_callback_dispatch(
    ss: Any,
    widget_id: str,
    *,
    prod_entered_count: int = 0,
) -> dict[str, Any]:
    """Mirror Streamlit _call_callbacks selection (diagnostic only; does not invoke)."""
    meta_snap = snapshot_widget_metadata(ss, widget_id)
    state_snap = snapshot_backend_widget_state(ss, widget_id)
    metadata = None
    try:
        metadata = ss._get_widget_metadata(widget_id)
    except Exception:
        pass
    new_val: Any = None
    old_val: Any = None
    new_present = False
    try:
        new_val = ss._new_widget_state.get(widget_id)
        new_present = True
    except KeyError:
        new_present = False
    except Exception:
        new_present = False
    try:
        old_val = ss._old_state.get(widget_id)
    except Exception:
        old_val = None
    changed = False
    try:
        changed = bool(ss._widget_changed(widget_id)) if new_present else False
    except Exception:
        changed = False

    callback_selected = False
    skip_reason = "unknown"
    callback_identity = ""

    if metadata is None:
        skip_reason = "metadata_missing"
    elif not new_present:
        skip_reason = "new_widget_state_missing"
    elif metadata.callback is not None:
        if not changed:
            skip_reason = "widget_value_unchanged"
        else:
            callback_selected = True
            callback_identity = _fn_identity(metadata.callback)
            skip_reason = ""
    elif metadata.callbacks and metadata.value_type == "json_value":
        if _json_value_changed(new_val, old_val):
            for key in _unwrap_json_map(new_val).keys() | _unwrap_json_map(old_val).keys():
                cb = metadata.callbacks.get(key)
                if cb is not None and _unwrap_json_map(new_val).get(key) != _unwrap_json_map(old_val).get(
                    key
                ):
                    callback_selected = True
                    callback_identity = _fn_identity(cb)
                    skip_reason = ""
                    break
            if not callback_selected:
                skip_reason = "callback_missing_from_metadata"
        else:
            skip_reason = "widget_value_unchanged"
    else:
        skip_reason = "callback_missing_from_metadata"

    if callback_selected and prod_entered_count == 0:
        pass  # CM9 detection happens in classifier

    return {
        "widget_id": widget_id,
        "metadata_callback_present": meta_snap.get("metadata_callback_present"),
        "metadata_callbacks_present": meta_snap.get("metadata_callbacks_present"),
        "new_state_present": new_present,
        "old_state_present": state_snap.get("in_old_state"),
        "new_value_repr": widget_value_repr(new_val, key_of_widget(widget_id)) if new_present else "",
        "old_value_repr": widget_value_repr(old_val, key_of_widget(widget_id)) if old_val is not None else "",
        "widget_changed_result": changed,
        "callback_selected": callback_selected,
        "callback_identity": callback_identity,
        "skip_reason": skip_reason or ("none" if callback_selected else "unknown"),
        "value_type": meta_snap.get("value_type"),
    }


def register_watch_user_key(session: dict[str, Any], user_key: str) -> None:
    keys = set(session.get(WATCH_USER_KEYS_KEY) or [])
    if user_key:
        keys.add(str(user_key))
    session[WATCH_USER_KEYS_KEY] = list(keys)


def _record_metadata_history(session: dict[str, Any], widget_id: str, snap: dict[str, Any]) -> None:
    hist = dict(session.get(METADATA_HISTORY_KEY) or {})
    rows = list(hist.get(widget_id) or [])
    rows.append(
        {
            "ts": time.time(),
            "script_run_seq": int(session.get("_solo_stage1_script_run_seq") or 0),
            **snap,
        }
    )
    hist[widget_id] = rows[-12:]
    session[METADATA_HISTORY_KEY] = hist


def _emit(
    session: dict[str, Any],
    event: str,
    *,
    st: Any | None,
    room: dict[str, Any] | None,
    widget_key: str,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    try:
        from live_draft_prod_on_change_observability import _emit_row

        return _emit_row(
            session,
            event,
            st=st,
            room=room,
            widget_key=widget_key,
            extra=extra,
        )
    except ImportError:
        return {}


def probe_after_declaration(
    st: Any,
    session: dict[str, Any],
    *,
    user_key: str,
    component_name: str,
    application_on_change: Any,
    declaration_invocation_id: str = "",
    surface: str = "production",
    room: dict[str, Any] | None = None,
    expected_token: str = "",
    mount_guard_result: str = "",
) -> dict[str, Any]:
    """Read Streamlit WidgetMetadata after register_widget (no mutation)."""
    if not _diag_enabled(st, session):
        return {}
    register_watch_user_key(session, user_key)
    ss = get_streamlit_session_state(st)
    widget_id, id_source = resolve_authoritative_widget_id(st, user_key, component_name=component_name)
    meta_snap = snapshot_widget_metadata(ss, widget_id) if ss and widget_id else {}
    meta_snap["authoritative_widget_id"] = widget_id
    meta_snap["widget_id_source"] = id_source
    meta_snap["component_name"] = component_name
    meta_snap["application_on_change_argument_present"] = application_on_change is not None
    meta_snap["application_on_change_identity"] = _fn_identity(application_on_change)
    meta_snap["registration_script_run_sequence"] = int(session.get("_solo_stage1_script_run_seq") or 0)
    meta_snap["registration_timestamp"] = time.time()
    meta_snap["declaration_invocation_id"] = str(declaration_invocation_id or "")
    meta_snap["diagnostic_surface"] = resolve_diagnostic_surface(
        explicit=surface,
        component_callable_identity=component_name,
        widget_key=user_key,
    )
    meta_snap["post_declaration_scan_authoritative"] = False
    meta_snap["post_declaration_scan_status"] = "not_authoritative_after_registration"
    meta_snap["mount_guard_result"] = str(mount_guard_result or "")[:80]
    meta_snap["callback_registered_in_metadata"] = metadata_stores_callback(meta_snap)
    if widget_id:
        _record_metadata_history(session, widget_id, meta_snap)
    return _emit(
        session,
        INTERNAL_METADATA_REGISTERED,
        st=st,
        room=room,
        widget_key=user_key,
        extra=meta_snap,
    )


def emit_backend_widget_state_probe(
    st: Any,
    session: dict[str, Any],
    *,
    user_key: str,
    widget_id: str,
    expected_token: str = "",
    room: dict[str, Any] | None = None,
    phase: str = "pre_dispatch",
) -> dict[str, Any]:
    if not _diag_enabled(st, session):
        return {}
    ss = get_streamlit_session_state(st)
    if not ss or not widget_id:
        return {}
    snap = snapshot_backend_widget_state(ss, widget_id, expected_token=expected_token)
    snap["phase"] = phase
    snap["diagnostic_surface"] = session.get("_solo_stage1_last_metadata_surface") or ""
    return _emit(
        session,
        BACKEND_WIDGET_STATE,
        st=st,
        room=room,
        widget_key=user_key,
        extra=snap,
    )


def emit_callback_dispatch_evaluated_row(
    st: Any,
    session: dict[str, Any],
    *,
    user_key: str,
    widget_id: str,
    eval_row: dict[str, Any],
    room: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if not _diag_enabled(st, session):
        return {}
    return _emit(
        session,
        CALLBACK_DISPATCH_EVALUATED,
        st=st,
        room=room,
        widget_key=user_key,
        extra=eval_row,
    )


def install_streamlit_callback_dispatch_probe(st: Any | None, session: dict[str, Any]) -> None:
    """Patch SessionState._call_callbacks once per session (observability only)."""
    if session.get(CALLBACKS_PATCHED_KEY):
        return
    if not _diag_enabled(st, session):
        return
    try:
        from streamlit.runtime.state.session_state import SessionState
    except ImportError:
        return
    if getattr(SessionState._call_callbacks, "_solo_metadata_diag_wrapped", False):
        session[CALLBACKS_PATCHED_KEY] = True
        return
    original = SessionState._call_callbacks

    def wrapped_call_callbacks(self: Any) -> None:
        ss = self
        watch_keys = list(session.get(WATCH_USER_KEYS_KEY) or [])
        expected = str(
            session.get("_solo_persistent_wake_last_token")
            or session.get("_solo_parity_expected_token")
            or ""
        )
        prod_entered = int(session.get("_solo_stage1_prod_on_change_entered_count") or 0)
        room = session.get("live_draft_room") if isinstance(session.get("live_draft_room"), dict) else None
        for user_key in watch_keys:
            wid, _ = resolve_authoritative_widget_id(st, str(user_key))
            if not wid:
                continue
            emit_backend_widget_state_probe(
                st,
                session,
                user_key=str(user_key),
                widget_id=wid,
                expected_token=expected,
                room=room,
                phase="pre_dispatch",
            )
            eval_row = evaluate_callback_dispatch(ss, wid, prod_entered_count=prod_entered)
            reg_ctx = registration_diag_context(session)
            surface = resolve_diagnostic_surface(
                explicit=str(reg_ctx.get("diagnostic_surface") or session.get("_solo_stage1_last_metadata_surface") or ""),
                widget_key=str(user_key),
            )
            dispatch_extra = {
                **eval_row,
                "authoritative_widget_id": wid,
                "diagnostic_surface": surface,
                "metadata_found": eval_row.get("metadata_callback_present")
                or bool(ss._get_widget_metadata(wid) if hasattr(ss, "_get_widget_metadata") else False),
                "metadata_callback_present": eval_row.get("metadata_callback_present"),
                "metadata_callback_identity": eval_row.get("callback_identity"),
                "callback_present": eval_row.get("metadata_callback_present"),
                "callback_identity": eval_row.get("callback_identity"),
                "new_widget_state_present": eval_row.get("new_state_present"),
                "old_widget_state_present": eval_row.get("old_state_present"),
                "new_value": eval_row.get("new_value_repr"),
                "old_value": eval_row.get("old_value_repr"),
                "widget_changed_result": eval_row.get("widget_changed_result"),
                "callback_selected": eval_row.get("callback_selected"),
                "dispatch_skip_reason": eval_row.get("skip_reason"),
                "capture_boundary": "streamlit_call_callbacks",
            }
            _emit(
                session,
                METADATA_AT_DISPATCH,
                st=st,
                room=room,
                widget_key=str(user_key),
                extra=dispatch_extra,
            )
            emit_callback_dispatch_evaluated_row(
                st,
                session,
                user_key=str(user_key),
                widget_id=wid,
                eval_row={**eval_row, "diagnostic_surface": surface},
                room=room,
            )
        return original(self)

    wrapped_call_callbacks._solo_metadata_diag_wrapped = True  # type: ignore[attr-defined]
    SessionState._call_callbacks = wrapped_call_callbacks  # type: ignore[method-assign]
    session[CALLBACKS_PATCHED_KEY] = True


def metadata_history_for_widget(session: dict[str, Any], widget_id: str) -> list[dict[str, Any]]:
    hist = session.get(METADATA_HISTORY_KEY) or {}
    rows = hist.get(widget_id) if isinstance(hist, dict) else None
    return list(rows) if isinstance(rows, list) else []
