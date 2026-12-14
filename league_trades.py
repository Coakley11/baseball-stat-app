"""Trade negotiation inside the League Discussion Room (assignment Parts 4 and 7).

Thin, server-side wrappers over the Trade Center's own functions — ``create_trade_proposal``,
``accept_trade_proposal``, ``decline_trade_proposal``, ``cancel_trade_proposal`` and
``counter_trade_proposal`` — so every ownership, roster-legality, status and commissioner check is the
Trade Center's, unchanged. The room adds:

* the room's league must be the account's active league (those functions act on the active league);
* the account must own a claimed team; partner teams and players are checked against the stored rosters;
* after an accept, the STORED league is re-read to confirm the players actually moved (official roster
  sync), and only then is the trade announced in the room.
"""

from __future__ import annotations

from typing import Any, MutableMapping

import league_discussion as ld


def roster_names(document: dict[str, Any] | None, team: str) -> list[str]:
    roster = ((document or {}).get("league_rosters") or {}).get(team)
    players = roster.get("players") if isinstance(roster, dict) else roster
    out = []
    for p in players if isinstance(players, list) else []:
        name = str(p.get("player_name") or p.get("fullName") or p.get("name") or "") if isinstance(p, dict) else str(p or "")
        if name.strip():
            out.append(name.strip())
    return out


def league_teams(document: dict[str, Any] | None) -> list[str]:
    return sorted(str(t) for t in ((document or {}).get("league_rosters") or {}) if str(t).strip())


def _gate(session: MutableMapping[str, Any], access: ld.RoomAccess) -> str:
    if not access.ok:
        return access.reason
    if not access.teams:
        return "Only managers with a team can trade."
    try:
        from fantasy_league_context import get_active_league_context
        from fantasy_league_identity import resolve_canonical_league_id
    except ImportError:
        return "Trades are unavailable in this build."
    if str(resolve_canonical_league_id(get_active_league_context(session)) or "") != access.league_id:
        return "Make this league your active league (Saved Draft Library → Set active) to trade from here."
    return ""


def _fresh_document(league_id: str) -> dict[str, Any]:
    try:
        from fantasy_shared_league_store import get_shared_league_store

        return get_shared_league_store().load(league_id) or {}
    except Exception:
        return {}


def propose(session: MutableMapping[str, Any], access: ld.RoomAccess, *, partner: str, give: list[str],
            receive: list[str]) -> tuple[bool, str, dict[str, Any] | None]:
    why = _gate(session, access)
    if why:
        return False, why, None
    me = access.team
    if partner == me or partner not in league_teams(access.document):
        return False, "Choose another team in this league.", None
    mine, theirs = set(roster_names(access.document, me)), set(roster_names(access.document, partner))
    if not give or not receive:
        return False, "Pick at least one player on each side.", None
    if not set(give) <= mine:
        return False, "You can only offer players on your roster.", None
    if not set(receive) <= theirs:
        return False, f"You can only ask for players on {partner}'s roster.", None
    from fantasy_trade_proposals import create_trade_proposal

    proposal, err = create_trade_proposal(session, proposer_team=me, recipient_team=partner,
                                          proposer_gives=list(give), proposer_receives=list(receive))
    return (proposal is not None), (err or ""), proposal


def respond(session: MutableMapping[str, Any], access: ld.RoomAccess, proposal_id: str, action: str
            ) -> tuple[bool, str, dict[str, Any] | None]:
    """accept / decline (offers to you) or cancel (your offers). Accept verifies the stored rosters."""
    why = _gate(session, access)
    if why:
        return False, why, None
    from fantasy_trade_proposals import accept_trade_proposal, cancel_trade_proposal, decline_trade_proposal

    if action == "accept":
        proposal, err = accept_trade_proposal(session, proposal_id)
    elif action == "decline":
        proposal, err = decline_trade_proposal(session, proposal_id)
    elif action == "cancel":
        proposal, err = cancel_trade_proposal(session, proposal_id, canceled_by_team=access.team)
    else:
        return False, "Unknown trade action.", None
    if proposal is None:
        return False, err or "The Trade Center refused that.", None
    if action != "accept":
        return True, "", proposal
    ok, why = verify_roster_sync(access.league_id, proposal)
    if not ok:
        return False, why, proposal
    gives = ", ".join(_ref_names(proposal.get("proposer_gives"))) or "—"
    gets = ", ".join(_ref_names(proposal.get("proposer_receives"))) or "—"
    ld.post(session, f"Trade completed: {proposal.get('proposer_team')} sends {gives} to "
                     f"{proposal.get('recipient_team')} for {gets}.", access=access)
    return True, "", proposal


def counter(session: MutableMapping[str, Any], access: ld.RoomAccess, proposal_id: str, *, give: list[str],
            receive: list[str]) -> tuple[bool, str, dict[str, Any] | None]:
    """Counter an offer made to you: you give ``give`` and ask for ``receive`` (a new pending offer back)."""
    why = _gate(session, access)
    if why:
        return False, why, None
    if not give or not receive:
        return False, "Pick at least one player on each side.", None
    from fantasy_trade_proposals import counter_trade_proposal

    proposal, err = counter_trade_proposal(session, proposal_id, countered_by_team=access.team,
                                           counter_gives=list(give), counter_receives=list(receive))
    return (proposal is not None), (err or ""), proposal


def _ref_names(refs: Any) -> list[str]:
    return [str(r.get("player_name") or "") if isinstance(r, dict) else str(r) for r in refs or [] if r]


def verify_roster_sync(league_id: str, proposal: dict[str, Any]) -> tuple[bool, str]:
    """Official rosters: in the STORED league, each side's players are now on the other team."""
    doc = _fresh_document(league_id)
    a, b = str(proposal.get("proposer_team") or ""), str(proposal.get("recipient_team") or "")
    on_a, on_b = set(roster_names(doc, a)), set(roster_names(doc, b))
    a_gave, b_gave = set(_ref_names(proposal.get("proposer_gives"))), set(_ref_names(proposal.get("proposer_receives")))
    if a_gave <= on_b and b_gave <= on_a and not (a_gave & on_a) and not (b_gave & on_b):
        return True, ""
    return False, ("The trade was accepted, but the league's official rosters don't show it yet. Open the Trade "
                   "Center to retry the roster sync; nothing was announced.")
