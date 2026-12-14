"""Team ownership mapping and trade eligibility for shared saved leagues."""

from __future__ import annotations

import copy
from datetime import datetime, timezone
from typing import Any

from fantasy_league_context import (
    CONTEXT_TYPE_REAL_LEAGUE,
    MIGRATION_STATUS_SINGLE_TEAM_LEGACY,
    get_active_league_context,
    get_league_context,
    upsert_league_context,
)
from fantasy_league_identity import ensure_league_identity, resolve_canonical_league_id

TRADES_MOCK_SIM_DISABLED_MESSAGE = (
    "Trades are unavailable for solo mock drafts and draft simulations."
)
TRADES_AWAITING_CLAIMS_MESSAGE = (
    "Trades unlock after at least two teams are claimed by different accounts."
)
TRADES_DISABLED_MESSAGE = TRADES_AWAITING_CLAIMS_MESSAGE
TEAM_ASSIGNMENT_PROMPT = "Which team is yours?"


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _resolve_user_id() -> str:
    try:
        from suite_user import get_account_user_id

        return str(get_account_user_id() or "").strip()
    except ImportError:
        return ""


def account_user_ids_match(stored_id: str, current_id: str = "") -> bool:
    """True when two persisted account ids refer to the same signed-in user."""
    stored = str(stored_id or "").strip()
    current = str(current_id or _resolve_user_id()).strip()
    if not stored or not current:
        return False
    if stored == current:
        return True
    try:
        from suite_user import get_account_user_id, get_external_user_id

        ext = str(get_external_user_id() or "").strip().lower()
        canonical = str(get_account_user_id() or "").strip()
        session_aliases: set[str] = set()
        try:
            import streamlit as st

            from collections.abc import Mapping

            ss = getattr(st, "session_state", None)
            # Any mapping: the running app's session is a SessionStateProxy, not a dict, and skipping it
            # made the owner's own team read "managed by <them>" (owner review 2026-11-08).
            if isinstance(ss, Mapping):
                for key in (
                    "_suite_auth_user_id",
                    "_suite_cloud_user_id",
                    "_suite_auth_external_id",
                ):
                    token = str(ss.get(key) or "").strip()
                    if token:
                        session_aliases.add(token)
                        session_aliases.add(token.lower())
        except Exception:
            pass
        if canonical:
            session_aliases.add(canonical)
        if ext:
            session_aliases.update(
                {
                    ext,
                    f"user:{ext}",
                    f"local:{ext}",
                    f"local:{ext.lower()}",
                }
            )
        # Auth UUID written during Live Draft join must match suite/cloud ids on library sync.
        if stored in session_aliases and current in session_aliases:
            return True
        if not ext:
            return False
        local_keys = {f"local:{ext}", f"local:{ext.lower()}"}
        if stored in local_keys and current == canonical:
            return True
        if current in local_keys and stored == canonical:
            return True
        if stored in local_keys and current in local_keys:
            return True
        if stored.startswith("user:") and stored[5:].lower() == ext and current == canonical:
            return True
        if current.startswith("user:") and current[5:].lower() == ext and stored == canonical:
            return True
    except ImportError:
        pass
    return False


def repair_upload_team_ownership_identity(
    context: dict[str, Any],
    session: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], bool]:
    """Normalize upload-owner team_ownership user_id to the canonical cloud account id."""
    if not isinstance(context, dict):
        return context, False
    uid = _resolve_user_id()
    if not uid:
        return context, False
    my_team = str(context.get("my_team_name") or "").strip()
    if not my_team:
        return context, False
    ownership = get_team_ownership(context)
    record = ownership.get(my_team) or {}
    stored = str(record.get("user_id") or "").strip()
    if not stored or stored == uid or not account_user_ids_match(stored, uid):
        return context, False
    ownership[my_team] = {**record, "user_id": uid}
    _set_team_ownership(context, ownership)
    if isinstance(session, dict):
        context = upsert_league_context(session, context)
        try:
            from workflow_persist_guard import mark_workflow_persist_authoritative

            mark_workflow_persist_authoritative(session)
        except ImportError:
            pass
    return context, True


def _resolve_user_email() -> str:
    try:
        from suite_user import get_user_email

        return str(get_user_email() or "").strip()
    except ImportError:
        return ""


def _resolve_display_name() -> str:
    try:
        from suite_user import get_display_name

        name = str(get_display_name() or "").strip()
        if name:
            return name
    except ImportError:
        pass
    email = _resolve_user_email()
    if email and "@" in email:
        return email.split("@", 1)[0]
    return ""


def get_team_ownership(context: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    if not isinstance(context, dict):
        return {}
    raw = context.get("team_ownership")
    if not isinstance(raw, dict):
        meta = context.get("metadata") or {}
        raw = meta.get("team_ownership")
    if not isinstance(raw, dict):
        return {}
    out: dict[str, dict[str, Any]] = {}
    for team_name, record in raw.items():
        team = str(team_name or "").strip()
        if not team or not isinstance(record, dict):
            continue
        out[team] = dict(record)
    return out


def _set_team_ownership(context: dict[str, Any], ownership: dict[str, dict[str, Any]]) -> None:
    context["team_ownership"] = copy.deepcopy(ownership)  # type: ignore[name-defined]
    meta = dict(context.get("metadata") or {})
    meta["team_ownership"] = copy.deepcopy(ownership)  # type: ignore[name-defined]
    context["metadata"] = meta


def ownership_is_provisional(record: dict[str, Any] | None) -> bool:
    """True when a Live Draft reservation exists but the manager has not accepted/claimed yet."""
    if not isinstance(record, dict):
        return False
    if bool(record.get("provisional")):
        return True
    status = str(record.get("claim_status") or "").strip().lower()
    return status in {"reserved", "reserved_live_draft", "pending_invite", "suggested"}


def ownership_is_firm_claim(record: dict[str, Any] | None) -> bool:
    """True when a team is actually claimed (firm user_id, not a provisional reservation)."""
    if not isinstance(record, dict):
        return False
    if ownership_is_provisional(record):
        return False
    return bool(str(record.get("user_id") or "").strip())


def assign_team_owner_to_context(
    context: dict[str, Any],
    team_name: str,
    *,
    user_id: str = "",
    email: str = "",
    display_name: str = "",
    external_id: str = "",
) -> dict[str, Any]:
    team = str(team_name or "").strip()
    if not team:
        return context
    context = ensure_league_identity(context)
    league_id = resolve_canonical_league_id(context)
    ownership = get_team_ownership(context)
    uid = str(user_id or _resolve_user_id()).strip()
    resolved_email = str(email or _resolve_user_email()).strip().lower()
    resolved_external = str(external_id or "").strip().lower()
    if not resolved_external and resolved_email and "@" in resolved_email:
        resolved_external = resolved_email.split("@", 1)[0].strip().lower()
    if not resolved_external:
        try:
            from suite_user import get_external_user_id

            resolved_external = str(get_external_user_id() or "").strip().lower()
        except ImportError:
            pass
    ownership[team] = {
        "team_name": team,
        "team_id": team,
        "user_id": uid,
        "email": resolved_email,
        "external_id": resolved_external,
        "display_name": str(display_name or _resolve_display_name()).strip(),
        "league_id": league_id,
        "assigned_at": _utc_now_iso(),
        "provisional": False,
        "claim_status": "claimed",
    }
    _set_team_ownership(context, ownership)
    return context


def assign_participant_team_owner(
    context: dict[str, Any],
    team_name: str,
    *,
    user_id: str,
    email: str = "",
    display_name: str = "",
    external_id: str = "",
) -> dict[str, Any]:
    """A Shared Live Draft participant's team, claimed for that participant (automatic league membership, owner
    2026-12-11). Only the participant's own verified identity is used, never the signed-in account's (unlike
    assign_team_owner_to_context, which falls back to it). Idempotent: the same owner keeps the record as it is, and a
    team already claimed by someone else is never transferred."""
    team = str(team_name or "").strip()
    uid = str(user_id or "").strip()
    if not team or not uid:
        return context
    context = ensure_league_identity(context)
    ownership = get_team_ownership(context)
    current = ownership.get(team) if isinstance(ownership.get(team), dict) else {}
    current_uid = str(current.get("user_id") or "").strip()
    if str(current.get("claim_status") or "") == "claimed" and current_uid:
        return context  # already this manager's (nothing to do) or another's (never transferred)
    resolved_email = str(email or "").strip().lower()
    resolved_external = str(external_id or "").strip().lower()
    if not resolved_external and "@" in resolved_email:
        resolved_external = resolved_email.split("@", 1)[0].strip().lower()
    ownership[team] = {
        "team_name": team,
        "team_id": team,
        "user_id": uid,
        "email": resolved_email,
        "external_id": resolved_external,
        "display_name": str(display_name or resolved_external or resolved_email).strip(),
        "league_id": resolve_canonical_league_id(context),
        "assigned_at": _utc_now_iso(),
        "provisional": False,
        "claim_status": "claimed",
        "claim_source": "shared_live_draft",
    }
    _set_team_ownership(context, ownership)
    return context


def reserve_team_for_invite_claim(
    context: dict[str, Any],
    team_name: str,
    *,
    user_id: str = "",
    email: str = "",
    display_name: str = "",
    external_id: str = "",
) -> dict[str, Any]:
    """Reserve a team for a Live Draft participant without counting it as claimed."""
    team = str(team_name or "").strip()
    if not team:
        return context
    context = ensure_league_identity(context)
    league_id = resolve_canonical_league_id(context)
    ownership = get_team_ownership(context)
    uid = str(user_id or "").strip()
    resolved_email = str(email or "").strip().lower()
    resolved_external = str(external_id or "").strip().lower()
    if not resolved_external and resolved_email and "@" in resolved_email:
        resolved_external = resolved_email.split("@", 1)[0].strip().lower()
    ownership[team] = {
        "team_name": team,
        "team_id": team,
        # Keep empty so invite UI treats the team as unclaimed until Accept.
        "user_id": "",
        "email": resolved_email,
        "external_id": "",
        "display_name": str(display_name or "").strip(),
        "league_id": league_id,
        "assigned_at": "",
        "reserved_at": _utc_now_iso(),
        "reserved_for_user_id": uid,
        "reserved_for_external_id": resolved_external,
        "reserved_for_email": resolved_email,
        "provisional": True,
        "claim_status": "reserved_live_draft",
    }
    _set_team_ownership(context, ownership)
    return context


def _shared_claim_error(session: dict[str, Any], context: dict[str, Any] | None) -> str:
    """'' unless this is a Shared League (stored in the shared store) and this request has no
    verified sign-in: claiming a team in a Shared League needs one (owner decision 2026-11-05).
    Private leagues on this device are unchanged."""
    try:
        from fantasy_league_identity import resolve_canonical_league_id
        from fantasy_shared_league_authz import LOAD_MISSING, shared_league_sign_in_error, stored_commissioner
    except ImportError:
        return ""
    message = shared_league_sign_in_error(session)
    if not message or not isinstance(context, dict):
        return ""
    status, _commissioner = stored_commissioner(str(resolve_canonical_league_id(context) or ""))
    return "" if status == LOAD_MISSING else message


def assign_my_team(
    session: dict[str, Any],
    team_name: str,
    *,
    user_id: str = "",
    email: str = "",
    display_name: str = "",
) -> tuple[dict[str, Any] | None, str]:
    context = get_active_league_context(session)
    if not context:
        return None, "Set an active league context before assigning your team."
    league_context_id = str(context.get("league_context_id") or "").strip()
    context = get_league_context(session, league_context_id)
    if not context:
        return None, "Active league context could not be loaded."
    claim_error = _shared_claim_error(session, context)
    if claim_error:
        return None, claim_error
    team = str(team_name or "").strip()
    teams = set((context.get("league_rosters") or {}).keys())
    if team not in teams:
        return None, f"Team '{team}' is not in this league."
    ownership = get_team_ownership(context)
    uid = str(user_id or _resolve_user_id()).strip()
    for owned_team, record in ownership.items():
        other_uid = str(record.get("user_id") or "").strip()
        if account_user_ids_match(other_uid, uid) and owned_team != team:
            return None, f"Your account is already assigned to {owned_team}."
        if owned_team == team:
            if other_uid and not account_user_ids_match(other_uid, uid):
                return None, f"{team} is already owned by another account."
    context = assign_team_owner_to_context(
        context,
        team,
        user_id=uid,
        email=email,
        display_name=display_name,
    )
    context["my_team_name"] = team
    saved = upsert_league_context(session, context)
    try:
        from fantasy_shared_league_store import push_league_context_to_shared

        push_league_context_to_shared(session, saved)
    except ImportError:
        pass
    return saved, ""


def claim_team_in_league_context(
    session: dict[str, Any],
    league_context_id: str,
    team_name: str,
    *,
    user_id: str = "",
    email: str = "",
    display_name: str = "",
) -> tuple[dict[str, Any] | None, str]:
    """Claim a team on a specific league context (invite accept / library claim)."""
    league_context_id = str(league_context_id or "").strip()
    context = get_league_context(session, league_context_id)
    if not context:
        return None, "League context could not be loaded."
    claim_error = _shared_claim_error(session, context)
    if claim_error:
        return None, claim_error
    team = str(team_name or "").strip()
    teams = set((context.get("league_rosters") or {}).keys())
    if team not in teams:
        return None, f"Team '{team}' is not in this league."
    ownership = get_team_ownership(context)
    uid = str(user_id or _resolve_user_id()).strip()
    for owned_team, record in ownership.items():
        other_uid = str(record.get("user_id") or "").strip()
        if account_user_ids_match(other_uid, uid) and owned_team != team:
            return None, f"Your account is already assigned to {owned_team}."
        if owned_team == team:
            if other_uid and not account_user_ids_match(other_uid, uid):
                return None, f"{team} is already owned by another account."
    context = assign_team_owner_to_context(
        context,
        team,
        user_id=uid,
        email=email,
        display_name=display_name,
    )
    context["my_team_name"] = team
    saved = upsert_league_context(session, context)
    try:
        from fantasy_shared_league_store import push_league_context_to_shared

        push_league_context_to_shared(session, saved)
    except ImportError:
        pass
    try:
        from baseball_fantasy_activity import log_team_claimed

        log_team_claimed(saved, team=team)
    except Exception:
        pass
    return saved, ""


def owned_team_for_user(context: dict[str, Any] | None, user_id: str = "") -> str:
    uid = str(user_id or _resolve_user_id()).strip()
    if not uid:
        return ""
    soft_match = ""
    for team, record in get_team_ownership(context).items():
        if not account_user_ids_match(str(record.get("user_id") or "").strip(), uid):
            continue
        if ownership_is_firm_claim(record):
            return team
        if not soft_match:
            soft_match = team
    return soft_match


def owner_user_id_for_team(context: dict[str, Any] | None, team_name: str) -> str:
    team = str(team_name or "").strip()
    if not team:
        return ""
    record = get_team_ownership(context).get(team) or {}
    return str(record.get("user_id") or "").strip()


def owner_display_for_team(context: dict[str, Any] | None, team_name: str) -> str:
    team = str(team_name or "").strip()
    if not team:
        return ""
    record = get_team_ownership(context).get(team) or {}
    display = str(record.get("display_name") or "").strip()
    if display:
        return display
    email = str(record.get("email") or "").strip()
    if email and "@" in email:
        return email.split("@", 1)[0]
    return team


def distinct_account_owner_count(context: dict[str, Any] | None) -> int:
    user_ids = {
        str(record.get("user_id") or "").strip()
        for record in get_team_ownership(context).values()
        if ownership_is_firm_claim(record if isinstance(record, dict) else None)
    }
    return len(user_ids)


def claimed_team_count(context: dict[str, Any] | None) -> int:
    return sum(
        1
        for record in get_team_ownership(context).values()
        if ownership_is_firm_claim(record if isinstance(record, dict) else None)
    )


def needs_team_assignment(context: dict[str, Any] | None, user_id: str = "") -> bool:
    if not isinstance(context, dict):
        return False
    uid = str(user_id or _resolve_user_id()).strip()
    if not uid:
        return False
    if owned_team_for_user(context, uid):
        return False
    teams = list((context.get("league_rosters") or {}).keys())
    return len(teams) >= 1


def team_claim_prompt_for_session(
    context: dict[str, Any] | None, session: dict[str, Any] | None
) -> tuple[str, list[str]]:
    """(verified_team, claimable_teams) for the "claim your team" prompt.

    verified_team: the team this signed-in account already controls as owner, read from the
    shared league's current claims; when set, no prompt is shown. claimable_teams: teams with no
    firm claim and no invitee reservation — empty for mock / simulator leagues, where real league
    trades are off and no team needs claiming. The prompt never grants anything by itself:
    ``assign_my_team`` re-checks every claim.
    """
    if not isinstance(context, dict):
        return "", []
    ctx = context
    try:
        if isinstance(session, dict) and resolve_canonical_league_id(ctx):
            from fantasy_shared_league_store import sync_context_with_shared_store

            ctx = sync_context_with_shared_store(session, ctx) or ctx
    except Exception:
        ctx = context
    try:
        from fantasy_team_control import MODE_OWNER, resolve_team_control
    except ImportError:
        return "", []
    teams = sorted(str(t) for t in (ctx.get("league_rosters") or {}) if str(t).strip())
    for team in teams:
        if resolve_team_control(session, ctx, team).mode == MODE_OWNER:
            return team, []
    if str(ctx.get("context_type") or "").strip() != CONTEXT_TYPE_REAL_LEAGUE:
        return "", []
    ownership = get_team_ownership(ctx)
    claimable = [
        t for t in teams
        if not ownership_is_firm_claim(ownership.get(t)) and not ownership_is_provisional(ownership.get(t))
    ]
    return "", claimable


def trades_enabled(context: dict[str, Any] | None, session: dict[str, Any] | None = None) -> tuple[bool, str]:
    del session
    if not isinstance(context, dict):
        return False, TRADES_MOCK_SIM_DISABLED_MESSAGE

    context_type = str(context.get("context_type") or "").strip()
    if context_type != CONTEXT_TYPE_REAL_LEAGUE:
        return False, TRADES_MOCK_SIM_DISABLED_MESSAGE

    context = ensure_league_identity(context)
    league_id = resolve_canonical_league_id(context)
    if not league_id:
        return False, TRADES_MOCK_SIM_DISABLED_MESSAGE

    meta = context.get("metadata") or {}
    source_draft_id = str(meta.get("source_draft_id") or meta.get("draft_id") or "").strip()
    if not source_draft_id:
        return False, TRADES_MOCK_SIM_DISABLED_MESSAGE

    if str(meta.get("migration_status") or "") == MIGRATION_STATUS_SINGLE_TEAM_LEGACY:
        return False, TRADES_MOCK_SIM_DISABLED_MESSAGE

    rosters = context.get("league_rosters") or {}
    if not isinstance(rosters, dict) or len(rosters) < 2:
        return False, TRADES_MOCK_SIM_DISABLED_MESSAGE

    uid = _resolve_user_id()
    if claimed_team_count(context) < 2 or distinct_account_owner_count(context) < 2:
        # A solo/imported league can still trade: the commissioner acts for unclaimed teams
        # (explicit proxy, see fantasy_team_control). Claimed teams are never overridden.
        if not _commissioner_can_trade_for_unclaimed(context, uid):
            return False, TRADES_AWAITING_CLAIMS_MESSAGE

    my_team = owned_team_for_user(context, uid)
    if not my_team and not _commissioner_can_trade_for_unclaimed(context, uid):
        return False, TEAM_ASSIGNMENT_PROMPT

    return True, ""


def _commissioner_can_trade_for_unclaimed(context: dict[str, Any], uid: str) -> bool:
    if not uid:
        return False
    try:
        from fantasy_league_invites import is_league_commissioner

        if not is_league_commissioner(context, uid):
            return False
    except ImportError:
        return False
    ownership = get_team_ownership(context)
    teams = [str(t) for t in (context.get("league_rosters") or {})]
    # Truly unclaimed only: a seat reserved for an invitee is not the commissioner's to trade.
    return any(
        not ownership_is_firm_claim(ownership.get(t)) and not ownership_is_provisional(ownership.get(t))
        for t in teams
    )


def resolve_trade_team_for_session(context: dict[str, Any] | None, session: dict[str, Any] | None = None) -> str:
    """Resolve my_team exclusively from shared-league ownership for the auth account.

    Syncs firm claims from the shared store when a session is provided. Never falls
    back to stale local/cached ``my_team_name`` (or page lineup team) when any firm
    ownership claims already exist in the league.
    """
    ctx = context if isinstance(context, dict) else None
    if isinstance(session, dict) and ctx is not None:
        try:
            league_id = str(resolve_canonical_league_id(ctx) or "").strip()
            if league_id:
                from fantasy_shared_league_store import sync_context_with_shared_store

                synced = sync_context_with_shared_store(session, ctx)
                if isinstance(synced, dict):
                    ctx = synced
        except Exception:
            pass

    uid = ""
    if isinstance(session, dict):
        try:
            from fantasy_workspace_team_identity import session_account_identity

            uid, *_rest = session_account_identity(session)
            uid = str(uid or "").strip()
        except Exception:
            uid = ""
    owned = owned_team_for_user(ctx, uid)
    if owned:
        if isinstance(session, dict) and isinstance(ctx, dict):
            if str(ctx.get("my_team_name") or "").strip() != owned:
                healed = dict(ctx)
                healed["my_team_name"] = owned
                try:
                    upsert_league_context(session, healed, mark_persist_authoritative=False)
                except TypeError:
                    upsert_league_context(session, healed)
                except Exception:
                    pass
        return owned

    ownership = get_team_ownership(ctx)
    if any(ownership_is_firm_claim(record) for record in ownership.values()):
        # Shared league has claims, but not for this account — force claim UI.
        return ""
    if isinstance(ctx, dict):
        return str(ctx.get("my_team_name") or "").strip()
    return ""


def resolve_account_fantasy_team(
    session: dict[str, Any] | None,
    context: dict[str, Any] | None = None,
) -> str:
    """Single source of truth for 'your team' on Fantasy analysis pages.

    Prefer authenticated shared-league ownership over Active Draft archive
    ``team_name``, lineup cache, or temporary Live Draft aliases.
    """
    ctx = context
    # Any mapping: the running app's session is Streamlit's own SessionStateProxy, not a dict, so this never applied
    # there and the Lineup page fell back to a temporary Live Draft name ("Team A: set this week's starters" while the
    # account's league team is "Danny"; browser QA 2026-12-11).
    if ctx is None and session is not None and hasattr(session, "get"):
        try:
            ctx = get_active_league_context(session)
        except Exception:
            ctx = None
    return resolve_trade_team_for_session(ctx, session)


def context_is_shared_league(context: dict[str, Any] | None) -> bool:
    if not isinstance(context, dict):
        return False
    return bool(str(resolve_canonical_league_id(context) or "").strip())


def ownership_blocks_archive_team_fallback(context: dict[str, Any] | None) -> bool:
    """True when archive Team 1/2 names must not override ownership identity."""
    if not isinstance(context, dict):
        return False
    ownership = get_team_ownership(context)
    if any(ownership_is_firm_claim(record) for record in ownership.values()):
        return True
    return context_is_shared_league(context)
