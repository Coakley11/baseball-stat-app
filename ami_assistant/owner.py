"""AMI's temporary session state belongs to one account.

Sign-out / a different account in the same browser clears the draft queue and strategy editor state
(``draft_queue_contract.clear_queue_for_account_change``) but not AMI's own keys — the conversation, the coaching
goal, a pending save proposal, the last answer. Owner review 2026-12-07 asks that conversation history and
temporary context never leak between accounts, so the conversation record carries a hash of the account it was
made under (``ConversationState.owner``); when a different account asks, all of AMI's temporary state is
dropped first. Saved strategies and notes are untouched (they live in the account's own storage).

AMI never imports auth/storage modules (tests/test_ami_assistant_safety.py): the signed-in user id is read
from its session key by name, like every other key AMI may read.
"""

from __future__ import annotations

import hashlib
from typing import Any, MutableMapping

AUTH_USER_ID_KEY = "_suite_auth_user_id"  # suite_auth.AUTH_USER_ID_KEY (read only)
TEMP_KEYS = ("_ami_assistant_conversation", "_ami_strategy_coach", "_ami_strategy_proposal",
             "_ami_strategy_save_result", "_ami_assistant_last", "_ami_assistant_pending_question",
             "_ami_assistant_full_analysis")


def owner_key(session: MutableMapping[str, Any] | None) -> str:
    """A short hash of the signed-in account (Supabase user id), or ``signed-out``. Never the raw id."""
    uid = str((session or {}).get(AUTH_USER_ID_KEY) or "").strip()
    if not uid:
        return "signed-out"
    return hashlib.sha256(("ami:" + uid).encode()).hexdigest()[:16]


def ensure_owner(session: MutableMapping[str, Any] | None) -> bool:
    """Drop AMI's temporary state if its conversation was made under another account. Reads only otherwise."""
    if session is None:
        return False
    raw = session.get("_ami_assistant_conversation")
    stamped = raw.get("owner") if isinstance(raw, dict) else None
    if not stamped or stamped == owner_key(session):
        return False
    for key in TEMP_KEYS:
        session.pop(key, None)
    return True


def clear_temporary_context(session: MutableMapping[str, Any] | None) -> None:
    """“New conversation”: forget the conversation, research focus and coaching goal (temporary only).
    Saved strategies, research findings and player notes are not touched; a pending proposal is dismissed."""
    if session is None:
        return
    for key in TEMP_KEYS:
        session.pop(key, None)
