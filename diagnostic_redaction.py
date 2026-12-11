"""Diagnostic output (server log lines, page markers, private files) must never carry sign-in tokens or passwords.

Diagnostics serialise whatever they are handed, and Streamlit's session-state object prints every key and value: the
signed-in user's ``_suite_auth_tokens`` included (seen in a QA server log, 2026-12-10). Everything a diagnostic writes
goes through ``redacted_json`` (or ``redact`` for plain text), which blanks the values of secret-looking keys and anything
shaped like a JWT.
"""

from __future__ import annotations

import json
import re
import threading
import time
from collections import OrderedDict
from typing import Any

REDACTED = "[redacted]"
_NAMES = (
    "_suite_auth_tokens|access_token|refresh_token|provider_token|provider_refresh_token|id_token|"
    "password|passwd|api_?key|authorization|service_role(?:_key)?|client_secret|secret_key"
)
# key (bare, quoted or JSON-escaped quoted), then ':' or '=', then a {...} block, a quoted string or a bare word
_KEYED = re.compile(
    r"(?i)(?<![A-Za-z0-9])((?:%s)(?:\\?[\"'])?\s*[:=]\s*)"
    r"(\{[^{}]*\}|\\?\"[^\"\\]*\\?\"|'[^']*'|[^\s,;}\]&]+)" % _NAMES
)
_JWT = re.compile(r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]*")
_BEARER = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{12,}")


def _replacement(value: str) -> str:
    if value.startswith('\\"'):
        return '\\"' + REDACTED + '\\"'
    if value.startswith('"') or (value.startswith("{") and '"' in value):
        return '"' + REDACTED + '"'
    return "'" + REDACTED + "'"


def redact(text: Any) -> str:
    """Blank secrets in free text (a repr, a log line); the value keeps its quoting so embedded JSON stays valid."""
    s = text if isinstance(text, str) else str(text)
    s = _JWT.sub(REDACTED, s)
    s = _BEARER.sub("Bearer " + REDACTED, s)
    return _KEYED.sub(lambda m: m.group(1) + _replacement(m.group(2)), s)


_SECRET_KEY = re.compile(r"(?i)^(?:%s)$" % _NAMES)
# A row about a sign-in or password widget (its key is named in some field) may record that widget's value under a
# neutral name such as "session_state_widget_value": blank every *value* field of such a row.
_VALUE_FIELD = re.compile(r"(?i)value")
# One fast scan of the finished JSON decides whether the slower structural clean is needed at all.
# Only the names secrets actually have: plain "token" is in many ordinary fields (expected_token, solo_expire_token) and
# sent large diagnostic payloads down the slow path (2-4x slower sign-in with diagnostics on, QA 2026-12-11).
# "authorization", not "authori": every widget-registration row carries "authoritative_widget_id" and went down the slow
# path (a quarter of all script time with diagnostics on, sampled profile 2026-12-11).
_HINTS = ("eyj", "access_token", "refresh_token", "provider_token", "id_token", "_suite_auth_tokens", "passw", "secret",
          "bearer", "authorization", "apikey", "api_key", "service_role")


def _looks_secret(text: str) -> bool:
    low = text.lower()
    return any(h in low for h in _HINTS)


# Streamlit's session-state objects print every key and value (megabytes, sign-in values included): never recorded.
_STATE_TYPES = frozenset({"SafeSessionState", "SessionStateProxy", "SessionState"})
NOT_RECORDED_STATE = "<session state: not recorded>"


def _as_text(obj: Any) -> str:
    """What json.dumps(default=str) wrote for an unknown object, except a whole session state."""
    if type(obj).__name__ in _STATE_TYPES:
        return NOT_RECORDED_STATE
    return str(obj)


def _clean(obj: Any, depth: int = 0) -> Any:
    if depth > 40:
        return f"<{type(obj).__name__}>"
    if isinstance(obj, str):
        return redact(obj) if _looks_secret(obj) else obj
    if obj is None or isinstance(obj, (bool, int, float)):
        return obj
    if isinstance(obj, dict):
        auth_row = any(isinstance(v, str) and ("suite_auth_" in v or "passw" in v.lower()) for v in obj.values())
        return {
            k: (REDACTED if _SECRET_KEY.match(str(k)) or (auth_row and _VALUE_FIELD.search(str(k))) else _clean(v, depth + 1))
            for k, v in obj.items()
        }
    if isinstance(obj, (list, tuple)):
        return [_clean(v, depth + 1) for v in obj]
    try:
        return redact(_as_text(obj))  # what json.dumps(default=str) would have written, minus the secrets
    except Exception:
        return f"<{type(obj).__name__}>"


# --- the actual sign-in values -----------------------------------------------------------------------------------
# Field names cannot catch everything: a widget's value can be recorded under a neutral name by code that does not know
# which widget it was (QA 2026-12-10: a typed password as "new_value_repr"). So the values themselves are known here:
# the typed email and password and the tokens of every session that wrote diagnostics, and they are blanked in any output.

_SENSITIVE_KEY = re.compile(r"(?i)^suite_auth_|passw|^_suite_auth_tokens$|^(?:access|refresh|provider)_token$")
_SECRETS: "OrderedDict[str, None]" = OrderedDict()
_SECRETS_LOCK = threading.Lock()
_MAX_SECRETS = 512
_MIN_LEN = 6  # shorter values (and booleans, empty fields) are too common to blank everywhere


def is_sensitive_key(key: Any) -> bool:
    """A session key whose value must never be recorded: the Suite's sign-in fields, passwords and tokens."""
    return bool(_SENSITIVE_KEY.search(str(key or "")))


def _strings(value: Any, depth: int = 0) -> list[str]:
    if isinstance(value, str):
        return [value] if len(value) >= _MIN_LEN else []
    if depth < 3 and isinstance(value, dict):
        return [s for v in value.values() for s in _strings(v, depth + 1)]
    if depth < 3 and isinstance(value, (list, tuple)):
        return [s for v in value for s in _strings(v, depth + 1)]
    return []


def note_secrets(state: Any) -> None:
    """Remember the sensitive values held in a session's state (a mapping of key to value)."""
    try:
        items = list(state.items())
    except Exception:
        return
    found = [s for k, v in items if is_sensitive_key(k) for s in _strings(v)]
    if not found:
        return
    with _SECRETS_LOCK:
        for s in found:
            _SECRETS[s] = None
            _SECRETS.move_to_end(s)
        while len(_SECRETS) > _MAX_SECRETS:
            _SECRETS.popitem(last=False)


# The Suite's sign-in, sign-up and recovery fields and its token store (suite_auth.py). Looked up directly on every
# diagnostic line; listing every session key (SessionState._keys() rebuilds three sets over the whole state) is done at
# most once a minute per session: per line it made sign-in and Solo start ~3x slower with diagnostics on (QA 2026-12-11).
KNOWN_SENSITIVE_KEYS = (
    "_suite_auth_tokens", "suite_auth_login_email", "suite_auth_login_password", "suite_auth_signup_email",
    "suite_auth_signup_password", "suite_auth_reset_email", "suite_auth_recovery_pw1", "suite_auth_recovery_pw2",
)
_FULL_SCAN_EVERY_S = 60.0
_LAST_FULL_SCAN: dict[str, float] = {}


def _note_current_session() -> None:
    try:
        from streamlit.runtime.scriptrunner import get_script_run_ctx

        ctx = get_script_run_ctx(suppress_warning=True)
        if ctx is None:
            return
        inner = getattr(ctx.session_state, "_state", None)  # SafeSessionState wraps SessionState
        if inner is None:
            return
        found: dict[str, Any] = {}
        for k in KNOWN_SENSITIVE_KEYS:
            try:
                found[k] = inner[k]
            except Exception:
                continue
        sid = str(getattr(ctx, "session_id", "") or "")
        now = time.monotonic()
        if now - _LAST_FULL_SCAN.get(sid, -_FULL_SCAN_EVERY_S) >= _FULL_SCAN_EVERY_S and hasattr(inner, "_keys"):
            _LAST_FULL_SCAN[sid] = now
            for k in inner._keys():
                if k not in found and is_sensitive_key(k):
                    try:
                        found[k] = inner[k]
                    except Exception:
                        continue
        note_secrets(found)
    except Exception:
        pass


def _blank_known(text: str) -> str:
    with _SECRETS_LOCK:
        known = list(_SECRETS)
    for s in known:
        if s in text:
            text = text.replace(s, REDACTED)
        esc = json.dumps(s)[1:-1]
        if esc != s and esc in text:
            text = text.replace(esc, REDACTED)
    return text


def widget_value_repr(value: Any, key: Any = "", limit: int = 400) -> str:
    """repr() of a widget's value for a diagnostic, or a placeholder for a sign-in or password field."""
    if is_sensitive_key(key):
        return "<sign-in field: not recorded>"
    if type(value).__name__ in _STATE_TYPES:
        return NOT_RECORDED_STATE
    return repr(value)[:limit]


def key_of_widget(widget_id: Any) -> str:
    """The user key of a widget id, from Streamlit's own mapping when the id does not carry it."""
    wid = str(widget_id or "")
    try:
        from streamlit.runtime.state import get_session_state

        key = get_session_state()._state._key_id_mapper.id_key_mapping.get(wid)
        if key:
            return str(key)
    except Exception:
        pass
    try:
        from streamlit.runtime.state.common import user_key_from_element_id

        return str(user_key_from_element_id(wid) or "")
    except Exception:
        return ""


def redacted_json(obj: Any, **kwargs: Any) -> str:
    """``json.dumps(obj, default=str)`` for diagnostics, with secret values blanked. Output stays valid JSON."""
    kwargs.pop("default", None)
    _note_current_session()
    text = json.dumps(obj, default=_as_text, **kwargs)
    if _looks_secret(text):
        text = json.dumps(_clean(obj), **kwargs)
    return _blank_known(text)
