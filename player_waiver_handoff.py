"""Player Action → Waiver Wire / Add-Drop handoff (active real league only)."""

from __future__ import annotations

from typing import Any

from fantasy_waiver_wire import WAIVER_WIRE_PAGE, set_waiver_tx_flash
from player_trade_constants import WAIVER_ACTION_PLAN_ADD, WAIVER_ACTION_PLAN_DROP
from player_trade_handoff import (
    VALIDATION_OK,
    VALIDATION_STALE,
    VALIDATION_TRANSIENT,
    _resolve_active_league_ids,
    _validate_league_identity,
    resolve_active_league_player_trade_eligibility,
)
from waiver_plan import (
    SIDE_ADD,
    SIDE_DROP,
    WAIVER_PLAN_SEED_WIDGETS_KEY,
    add_planned,
    league_plan_id,
    migrate_legacy_plan,
    plan_scope_key,
    planned_adds,
    planned_drops,
)

WAIVER_WIRE_HANDOFF_KEY = "_waiver_wire_handoff"
HANDOFF_DIAG_SUFFIX = "waiver_handoff_diag"


def handoff_diag_key(scope_key: str = "waiver_wire") -> str:
    return f"{scope_key}|{HANDOFF_DIAG_SUFFIX}"


def _display_base(name: str) -> str:
    return str(name or "").split(" (")[0].strip()


def build_waiver_wire_handoff_payload(
    *,
    action: str,
    player_name: str,
    league_context_id: str,
    canonical_league_id: str,
    my_team: str,
    league_label: str,
) -> dict[str, Any]:
    display = _display_base(player_name)
    action_norm = str(action or "").strip().lower()
    return {
        "action": action_norm,
        "source": "player_action",
        "player_name": display,
        "league_context_id": str(league_context_id or "").strip(),
        "canonical_league_id": str(canonical_league_id or "").strip(),
        "my_team": str(my_team or "").strip(),
        "league_label": str(league_label or "").strip(),
    }


def _plan_scope_for_validated(session: dict[str, Any], validated: dict[str, Any]) -> str:
    try:
        from fantasy_league_context import get_active_league_context

        active = get_active_league_context(session) or {}
    except ImportError:
        active = {}
    league_id = league_plan_id(active, str(validated.get("canonical_league_id") or ""))
    if not league_id:
        league_id = str(validated.get("league_context_id") or validated.get("canonical_league_id") or "").strip()
    return plan_scope_key(league_id, str(validated.get("my_team") or ""))


def apply_validated_waiver_handoff(session: dict[str, Any], validated: dict[str, Any]) -> tuple[bool, str]:
    """Put a validated Plan Add / Plan Drop into this league/team's plan.

    Returns (in_plan, message). The message confirms only what really happened: added, or
    already planned, or why it could not be planned.
    """
    action = str(validated.get("action") or "").strip().lower()
    side = SIDE_ADD if action == WAIVER_ACTION_PLAN_ADD else SIDE_DROP
    player = str(validated.get("player_name") or "").strip()
    team = str(validated.get("my_team") or "").strip()
    league_label = str(validated.get("league_label") or "").strip() or "your league"
    scope = _plan_scope_for_validated(session, validated)
    if not scope:
        return False, "Set an active league and claim your team before planning waiver moves."
    migrate_legacy_plan(session, scope)
    added, reason = add_planned(session, scope, side, player, source="player_action")
    if added:
        session[WAIVER_PLAN_SEED_WIDGETS_KEY] = {"side": side, "player": player, "scope": scope}
        try:
            import streamlit as st
            from baseball_persistent_state import force_save_baseball_state

            force_save_baseball_state(st, reason="waiver_plan_handoff")
        except Exception:
            pass
        if side == SIDE_ADD:
            return True, f"{player} added to your planned adds for {team} in {league_label}."
        return True, f"{player} added to your planned drops from {team} in {league_label}."
    already = (planned_adds if side == SIDE_ADD else planned_drops)(session, scope)
    if any(_display_base(x).casefold() == player.casefold() for x in already):
        session[WAIVER_PLAN_SEED_WIDGETS_KEY] = {"side": side, "player": player, "scope": scope}
        return True, reason
    return False, reason or "Could not add this player to your waiver plan."


def queue_player_action_waiver_handoff(
    session: dict[str, Any],
    *,
    player_name: str,
    mode: str,
) -> tuple[bool, str]:
    """Validate active-league ownership and queue durable Waiver Wire handoff."""
    eligibility = resolve_active_league_player_trade_eligibility(session, player_name)
    display = str(eligibility.get("player_name") or "").strip()
    mode_norm = str(mode or "").strip().lower()

    if mode_norm == WAIVER_ACTION_PLAN_ADD:
        if not eligibility.get("plan_add_enabled"):
            return False, str(
                eligibility.get("plan_add_help")
                or eligibility.get("block_message")
                or "Plan Add unavailable."
            )
    elif mode_norm == WAIVER_ACTION_PLAN_DROP:
        if not eligibility.get("plan_drop_enabled"):
            return False, str(
                eligibility.get("plan_drop_help")
                or eligibility.get("block_message")
                or "Plan Drop unavailable."
            )
    else:
        return False, "Unknown waiver action."

    league_context_id = str(eligibility.get("league_context_id") or "").strip()
    if league_context_id:
        try:
            from fantasy_league_context import schedule_league_context_activation

            schedule_league_context_activation(session, league_context_id)
        except ImportError:
            pass

    active_context_id, canonical_league_id = _resolve_active_league_ids(session)
    league_label = str(eligibility.get("league_label") or "active league")
    handoff = build_waiver_wire_handoff_payload(
        action=mode_norm,
        player_name=display,
        league_context_id=league_context_id,
        canonical_league_id=canonical_league_id,
        my_team=str(eligibility.get("my_team") or ""),
        league_label=league_label,
    )
    validated, err, status = validate_waiver_wire_handoff(
        handoff,
        session,
        active_context_id=active_context_id,
        active_canonical_league_id=canonical_league_id,
    )
    if validated is None and status == VALIDATION_TRANSIENT:
        # League still loading: the Waiver Wire page finishes this and reports the outcome there.
        session[WAIVER_WIRE_HANDOFF_KEY] = handoff
        session["_navigate_to_page"] = WAIVER_WIRE_PAGE
        session["_skip_page_restore_for"] = WAIVER_WIRE_PAGE
        return True, (
            f"Opening Waiver Wire / Add-Drop Center. {display} is not planned yet: "
            f"{league_label} is still loading, the result shows there."
        )
    if validated is None:
        return False, err or "This player could not be added to your waiver plan."

    in_plan, message = apply_validated_waiver_handoff(session, validated)
    scope = _plan_scope_for_validated(session, validated)
    _record_handoff_diag(
        session,
        handoff=validated,
        active_context_id=active_context_id,
        active_canonical_league_id=canonical_league_id,
        validation_result=VALIDATION_OK if in_plan else VALIDATION_STALE,
        rejection_reason="" if in_plan else message,
        applied=in_plan,
        planned_add=planned_adds(session, scope),
        planned_drop=planned_drops(session, scope),
    )
    if not in_plan:
        return False, message
    session.pop(WAIVER_WIRE_HANDOFF_KEY, None)
    session["_navigate_to_page"] = WAIVER_WIRE_PAGE
    session["_skip_page_restore_for"] = WAIVER_WIRE_PAGE
    return True, f"{message} Opening Waiver Wire / Add-Drop Center."


def _record_handoff_diag(
    session: dict[str, Any],
    *,
    handoff: dict[str, Any] | None,
    active_context_id: str,
    active_canonical_league_id: str,
    validation_result: str,
    rejection_reason: str = "",
    applied: bool = False,
    planned_add: list[str] | None = None,
    planned_drop: list[str] | None = None,
) -> None:
    session[handoff_diag_key()] = {
        "handoff_present": isinstance(handoff, dict),
        "handoff_context_id": str((handoff or {}).get("league_context_id") or ""),
        "handoff_canonical_league_id": str((handoff or {}).get("canonical_league_id") or ""),
        "active_context_id": str(active_context_id or ""),
        "active_canonical_league_id": str(active_canonical_league_id or ""),
        "validation_result": str(validation_result or ""),
        "rejection_reason": str(rejection_reason or ""),
        "applied": bool(applied),
        "planned_add": list(planned_add or []),
        "planned_drop": list(planned_drop or []),
    }


def _player_owner_team(active: dict[str, Any], player_name: str) -> str:
    try:
        from fantasy_league_context import normalize_player_key
    except ImportError:
        return ""
    ownership = active.get("ownership_map") or {}
    if not isinstance(ownership, dict):
        return ""
    key = normalize_player_key(_display_base(player_name))
    rec = ownership.get(key) if key else None
    if not isinstance(rec, dict):
        return ""
    return str(rec.get("owner_team") or "").strip()


def validate_waiver_wire_handoff(
    handoff: dict[str, Any],
    session: dict[str, Any],
    *,
    active_context_id: str = "",
    active_canonical_league_id: str = "",
) -> tuple[dict[str, Any] | None, str, str]:
    try:
        from fantasy_league_context import CONTEXT_TYPE_REAL_LEAGUE, get_active_league_context
        from fantasy_league_team_ownership import owned_team_for_user, trades_enabled
    except ImportError:
        return None, "Waiver Wire handoff validation unavailable.", VALIDATION_STALE

    if not active_context_id or not active_canonical_league_id:
        resolved_context_id, resolved_canonical_id = _resolve_active_league_ids(session)
        active_context_id = active_context_id or resolved_context_id
        active_canonical_league_id = active_canonical_league_id or resolved_canonical_id

    ok, err, status = _validate_league_identity(
        handoff,
        session,
        active_context_id=active_context_id,
        active_canonical_league_id=active_canonical_league_id,
    )
    if not ok:
        return None, err, status

    active = get_active_league_context(session) or {}
    if str(active.get("context_type") or "").strip() != CONTEXT_TYPE_REAL_LEAGUE:
        return None, "Waiver actions require an active real shared league.", VALIDATION_STALE

    ok_trade, trade_msg = trades_enabled(active, session)
    if not ok_trade:
        return None, trade_msg or "Waiver actions require an active shared league.", VALIDATION_STALE

    owned_team = owned_team_for_user(active) or str(active.get("my_team_name") or "").strip()
    handoff_team = str(handoff.get("my_team") or "").strip()
    if handoff_team and owned_team and handoff_team != owned_team:
        return None, "Waiver target could not be loaded because your owned team changed.", VALIDATION_STALE
    if not owned_team:
        return None, "Claim your team in this league before using Waiver Wire.", VALIDATION_STALE

    player_name = _display_base(str(handoff.get("player_name") or ""))
    action = str(handoff.get("action") or "").strip().lower()
    owner_team = _player_owner_team(active, player_name)

    if action == WAIVER_ACTION_PLAN_ADD:
        if owner_team:
            return (
                None,
                f"{player_name} is rostered by {owner_team}. Use Acquire in Trade Center instead.",
                VALIDATION_STALE,
            )
    elif action == WAIVER_ACTION_PLAN_DROP:
        if owner_team != owned_team:
            if owner_team:
                return (
                    None,
                    f"{player_name} is rostered by {owner_team}. You can only plan drops from {owned_team}.",
                    VALIDATION_STALE,
                )
            return None, f"{player_name} is not on {owned_team}. Plan Drop is unavailable.", VALIDATION_STALE
    else:
        return None, "Unknown waiver handoff action.", VALIDATION_STALE

    payload = dict(handoff)
    payload["player_name"] = player_name
    payload["my_team"] = owned_team
    if action == WAIVER_ACTION_PLAN_ADD:
        payload["planned_add"] = [player_name]
        payload["planned_drop"] = []
    else:
        payload["planned_add"] = []
        payload["planned_drop"] = [player_name]
    return payload, "", VALIDATION_OK


def consume_waiver_wire_handoff_into_planner(
    session: dict[str, Any],
    *,
    active_context_id: str = "",
    active_canonical_league_id: str = "",
) -> bool:
    """Finish a `_waiver_wire_handoff` queued while the league was loading (plan list).

    Player Actions normally apply the plan immediately (queue_player_action_waiver_handoff);
    this only completes a handoff that could not be validated yet, and reports the outcome.
    """
    handoff = session.get(WAIVER_WIRE_HANDOFF_KEY)
    if not isinstance(handoff, dict):
        _record_handoff_diag(
            session,
            handoff=None,
            active_context_id=active_context_id,
            active_canonical_league_id=active_canonical_league_id,
            validation_result="absent",
        )
        return False

    if not active_context_id or not active_canonical_league_id:
        resolved_context_id, resolved_canonical_id = _resolve_active_league_ids(session)
        active_context_id = active_context_id or resolved_context_id
        active_canonical_league_id = active_canonical_league_id or resolved_canonical_id

    validated, err, status = validate_waiver_wire_handoff(
        handoff,
        session,
        active_context_id=active_context_id,
        active_canonical_league_id=active_canonical_league_id,
    )
    if validated is None:
        _record_handoff_diag(
            session,
            handoff=handoff,
            active_context_id=active_context_id,
            active_canonical_league_id=active_canonical_league_id,
            validation_result=status,
            rejection_reason=err or "Waiver target could not be loaded.",
        )
        if err:
            set_waiver_tx_flash(session, level="warning", message=err)
        if status == VALIDATION_STALE:
            session.pop(WAIVER_WIRE_HANDOFF_KEY, None)
        return False

    in_plan, message = apply_validated_waiver_handoff(session, validated)
    scope = _plan_scope_for_validated(session, validated)
    planned_add = planned_adds(session, scope)
    planned_drop = planned_drops(session, scope)
    if message:
        set_waiver_tx_flash(session, level="info" if in_plan else "warning", message=message)
    if not in_plan:
        session.pop(WAIVER_WIRE_HANDOFF_KEY, None)
        _record_handoff_diag(
            session,
            handoff=validated,
            active_context_id=active_context_id,
            active_canonical_league_id=active_canonical_league_id,
            validation_result=VALIDATION_STALE,
            rejection_reason=message,
            planned_add=planned_add,
            planned_drop=planned_drop,
        )
        return False

    session.pop(WAIVER_WIRE_HANDOFF_KEY, None)
    _record_handoff_diag(
        session,
        handoff=validated,
        active_context_id=active_context_id,
        active_canonical_league_id=active_canonical_league_id,
        validation_result=VALIDATION_OK,
        applied=True,
        planned_add=planned_add,
        planned_drop=planned_drop,
    )
    return True
