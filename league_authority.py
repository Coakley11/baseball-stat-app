"""Who may change a league's rules, and what kind of league it is (Owner QA Phase 1.6 / 1.7, 2026-12-23).

One rule for every page (official settings, lineup format, team control):

* **Shared Multiplayer League**: a Shared League document exists for the league on the server, or the league records
  another account as a team owner or an accepted invitee. Its commissioner is the stored commissioner: decided from
  the server document when it can be read, never from this account's own copy alone.
* **Private Practice League**: everything else. One person's league; its commissioner is its owner, the account
  recorded as ``commissioner_user_id`` or as the owner of the user's team. A legacy private league that recorded
  neither belongs to the account that holds it (its own workspace data).

Kind is decided from ownership and membership, never from the league's name or where its draft came from.
Commissioners may set missing rules for the first time and change existing ones (with review and history, in
league_official_settings); managers always set their own lineups.
"""

from __future__ import annotations

from typing import Any, Mapping

KIND_PRIVATE = "private"
KIND_SHARED = "shared"
KIND_LABELS = {KIND_PRIVATE: "Private Practice League", KIND_SHARED: "Shared Multiplayer League"}


def _uid(session: Mapping[str, Any] | None) -> str:
    """The signed-in account: the session's own verified id, else the app's account resolver (as other checks use)."""
    if isinstance(session, Mapping):
        uid = str(session.get("_suite_auth_user_id") or session.get("_suite_cloud_user_id") or "").strip()
        if uid:
            return uid
    try:
        from fantasy_league_team_ownership import _resolve_user_id

        return str(_resolve_user_id() or "").strip()
    except Exception:
        return ""


def _sign_in_enabled() -> bool:
    """With sign-in off the app runs as its one local account, which owns every private league it holds."""
    try:
        from suite_auth import is_auth_enabled

        return bool(is_auth_enabled())
    except Exception:
        return True


def _ids_match(a: str, b: str) -> bool:
    if not a or not b:
        return False
    if a == b:
        return True
    try:
        from fantasy_league_team_ownership import account_user_ids_match

        return bool(account_user_ids_match(a, b))
    except ImportError:
        return False


def _stored_shared_document(context: Mapping[str, Any]) -> tuple[str, dict[str, Any] | None]:
    """(status, document): "found" | "missing" | "error"."""
    try:
        from fantasy_league_identity import resolve_canonical_league_id
        from fantasy_shared_league_authz import checked_load

        lid = str(resolve_canonical_league_id(dict(context)) or "").strip()
        if not lid:
            return "missing", None
        status, doc = checked_load(lid)
        return status, (doc if isinstance(doc, dict) else None)
    except Exception:
        return "error", None


def _other_members(context: Mapping[str, Any], owner: str) -> bool:
    """Another account recorded as a team owner or an accepted invitee."""
    ownership = context.get("team_ownership") if isinstance(context.get("team_ownership"), Mapping) else {}
    for record in ownership.values():
        user = str((record or {}).get("user_id") or "").strip() if isinstance(record, Mapping) else ""
        if user and owner and not _ids_match(user, owner):
            return True
    for invite in list(context.get("league_invites") or []):
        if isinstance(invite, Mapping) and str(invite.get("status") or "") == "accepted":
            invitee = str(invite.get("invitee_user_id") or "").strip()
            if invitee and not _ids_match(invitee, owner):
                return True
    return False


def private_owner(context: Mapping[str, Any] | None) -> str:
    """The account that owns a private league: its recorded commissioner, else the owner of the user's team."""
    if not isinstance(context, Mapping):
        return ""
    meta = context.get("metadata") if isinstance(context.get("metadata"), Mapping) else {}
    owner = str(meta.get("commissioner_user_id") or "").strip()
    if owner:
        return owner
    my_team = str(context.get("my_team_name") or "").strip()
    ownership = context.get("team_ownership") if isinstance(context.get("team_ownership"), Mapping) else {}
    record = ownership.get(my_team) if my_team else None
    return str((record or {}).get("user_id") or "").strip() if isinstance(record, Mapping) else ""


def league_kind(context: Mapping[str, Any] | None, *, _doc_status: tuple[str, Any] | None = None) -> str:
    if not isinstance(context, Mapping):
        return KIND_PRIVATE
    status, _doc = _doc_status if _doc_status is not None else _stored_shared_document(context)
    if status == "found":
        return KIND_SHARED
    meta = context.get("metadata") if isinstance(context.get("metadata"), Mapping) else {}
    if meta.get("joined_via_invite") or meta.get("joined_via_live_draft"):
        return KIND_SHARED  # this account joined someone else's league
    return KIND_SHARED if _other_members(context, private_owner(context)) else KIND_PRIVATE


def league_authority(session: Mapping[str, Any] | None, context: Mapping[str, Any] | None) -> dict[str, Any]:
    """{kind, kind_label, is_commissioner, can_change_rules, can_configure_missing, can_set_own_lineup, reason}."""
    out = {"kind": KIND_PRIVATE, "kind_label": KIND_LABELS[KIND_PRIVATE], "is_commissioner": False,
           "can_change_rules": False, "can_configure_missing": False, "can_set_own_lineup": True, "reason": ""}
    if not isinstance(context, Mapping):
        out["reason"] = "No league selected."
        return out
    doc_status = _stored_shared_document(context)
    kind = league_kind(context, _doc_status=doc_status)
    out["kind"], out["kind_label"] = kind, KIND_LABELS[kind]
    uid = _uid(session)
    if kind == KIND_SHARED:
        status, doc = doc_status
        if status == "found" and doc:
            try:
                from fantasy_shared_league_authz import is_league_commissioner as stored_is_commissioner

                is_comm = bool(stored_is_commissioner(session, doc))  # type: ignore[arg-type]
            except Exception:
                is_comm = False
            if not is_comm:
                # The stored (server) document's commissioner, matched against the signed-in account as the app's
                # other ownership checks resolve it; never this account's own copy of the league.
                is_comm = _ids_match(str(doc.get("commissioner_user_id") or ""), uid)
        elif status == "error":
            out["reason"] = "The league couldn't be checked just now. Try again."
            return out
        else:
            meta = context.get("metadata") if isinstance(context.get("metadata"), Mapping) else {}
            is_comm = _ids_match(str(meta.get("commissioner_user_id") or ""), uid)
    else:
        owner = private_owner(context)
        is_comm = (not owner) or _ids_match(owner, uid) or (not uid and not _sign_in_enabled())
    out["is_commissioner"] = is_comm
    out["can_change_rules"] = is_comm
    out["can_configure_missing"] = is_comm
    if not is_comm:
        out["reason"] = "Only the league's commissioner can change its rules."
    return out
