"""Diagnostics that are switched on by the web address (``?solo_component_diag=1`` and the like).

They were written for browser tests. On a hosted app any visitor could add them to the address, and they record session
details of that visitor and, in shared lists, of others. They are off unless the server itself allows them:
``BASEBALL_URL_DIAGNOSTICS=1`` in its environment (test servers and the test suite).
"""

from __future__ import annotations

import os

_NAMES = ("ld_canary", "ld_accept")
_NOT_DIAGNOSTIC = ("solo_expire_token",)  # the Solo timer's own message


def is_diagnostic(name: str) -> bool:
    n = str(name or "").strip().lower()
    return n in _NAMES or (n.startswith("solo_") and n not in _NOT_DIAGNOSTIC)


def blocked(name: str) -> bool:
    """True when this address parameter must be ignored."""
    return is_diagnostic(name) and os.environ.get("BASEBALL_URL_DIAGNOSTICS", "").strip() != "1"
