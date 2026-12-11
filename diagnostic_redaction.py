"""Diagnostic output (server log lines, page markers, private files) must never carry sign-in tokens or passwords.

Diagnostics serialise whatever they are handed, and Streamlit's session-state object prints every key and value: the
signed-in user's ``_suite_auth_tokens`` included (seen in a QA server log, 2026-12-10). Everything a diagnostic writes
goes through ``redacted_json`` (or ``redact`` for plain text), which blanks the values of secret-looking keys and anything
shaped like a JWT.
"""

from __future__ import annotations

import json
import re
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
_HINTS = ("eyj", "token", "passw", "secret", "bearer", "authori", "apikey", "api_key", "service_role")


def _looks_secret(text: str) -> bool:
    low = text.lower()
    return any(h in low for h in _HINTS)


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
        return redact(str(obj))  # what json.dumps(default=str) would have written, minus the secrets
    except Exception:
        return f"<{type(obj).__name__}>"


def redacted_json(obj: Any, **kwargs: Any) -> str:
    """``json.dumps(obj, default=str)`` for diagnostics, with secret values blanked. Output stays valid JSON."""
    kwargs.pop("default", None)
    text = json.dumps(obj, default=str, **kwargs)  # only returned when nothing in it looks secret
    if not _looks_secret(text):
        return text
    return json.dumps(_clean(obj), **kwargs)
