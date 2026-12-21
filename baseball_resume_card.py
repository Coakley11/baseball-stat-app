"""Write and retire a Command Center Recent Work card for Baseball, updating an existing card in place.

The shared ``upsert_resume_item`` inserts with a plain POST: when the card already exists the database answers with a
duplicate-key conflict, so an update of an existing card fails (and ``record_activity`` then skips the history row it
would have written next). Here an existing card is updated by a PATCH of just its own row (same app, key and account),
and a card that does not exist yet is created. Retiring a card sets ``valid`` false on that row. Both return what
happened and raise on a database error, so the caller decides how to report it. Nothing here changes the shared module.
"""
from __future__ import annotations

from typing import Any


def _row_filter(key: str) -> tuple[str, dict[str, str]]:
    from suite_storage_supabase import _cloud_user_id, _logical_active_app

    target = _logical_active_app("baseball")
    if target is None:
        raise RuntimeError("baseball is not an active app here")
    app_key = target[0]
    params = {"app": f"eq.{app_key}", "item_key": f"eq.{key}"}
    uid = _cloud_user_id()
    if uid:
        params["user_id"] = f"eq.{uid}"
    return app_key, params


def write_card(key: str, title: str, subtitle: str = "", action_url: str = "") -> str:
    """"updated" when the card existed, "created" when it did not."""
    from suite_storage_supabase import _TABLE_RESUME, _now_iso, _request, upsert_resume_item

    _app, params = _row_filter(key)
    body: dict[str, Any] = {"title": title, "subtitle": subtitle or "", "valid": True, "updated_at": _now_iso()}
    if action_url:
        body["action_url"] = action_url
    rows = _request("PATCH", _TABLE_RESUME, params=params, json_body=body, prefer="return=representation")
    if isinstance(rows, list) and rows:
        return "updated"
    upsert_resume_item("baseball", key, title=title, subtitle=subtitle, action_url=action_url)
    return "created"


def claim_card(key: str, title: str, subtitle: str, state: str) -> bool:
    """Move the card to ``state`` (the end of its subtitle), once: True for the one caller that changed it.

    The condition is part of the update itself, so two tabs arriving together cannot both succeed. A card that does
    not exist yet is created, which also counts as claiming it."""
    from suite_storage_supabase import _TABLE_RESUME, _now_iso, _request, upsert_resume_item

    _app, params = _row_filter(key)
    body: dict[str, Any] = {"title": title, "subtitle": subtitle, "valid": True, "updated_at": _now_iso()}
    rows = _request("PATCH", _TABLE_RESUME, params={**params, "subtitle": f"not.like.*{state}"}, json_body=body,
                    prefer="return=representation")
    if isinstance(rows, list) and rows:
        return True
    if _request("GET", _TABLE_RESUME, params={**params, "select": "item_key"}):
        return False
    upsert_resume_item("baseball", key, title=title, subtitle=subtitle)
    return True


def retire_card(key: str, *, only_valid: bool = False) -> int:
    """Mark the card no longer valid; returns how many rows it matched (0 when there was none).
    ``only_valid``: match only a card still offered, so that one caller sees 1 and any later one 0."""
    from suite_storage_supabase import _TABLE_RESUME, _now_iso, _request

    _app, params = _row_filter(key)
    if only_valid:
        params["valid"] = "eq.true"
    rows = _request("PATCH", _TABLE_RESUME, params=params, json_body={"valid": False, "updated_at": _now_iso()},
                    prefer="return=representation")
    return len(rows) if isinstance(rows, list) else 0
