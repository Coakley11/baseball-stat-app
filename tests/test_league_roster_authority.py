"""G6 (2026-12-12): the official Shared League document is the roster authority for every page.

* A trade and its later reversal are never replayed onto the official rosters (the stale-roster
  "Players I Give" list in QA Identity Y).
* A manager whose offer another manager accepted sees the official post-trade rosters on the next
  page read, without opening the Trade Center first; a completed Live Draft in the session does not
  take over, and nothing is written back to the league.
* The completed draft stays an unchanged historical record after a trade.
"""

from __future__ import annotations

import copy
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from fantasy_league_context import get_active_league_context, get_league_context, save_imported_league_context, upsert_league_context
from fantasy_league_team_ownership import assign_team_owner_to_context
from fantasy_shared_league_store import (
    LocalFileSharedLeagueStore,
    load_shared_league,
    merge_shared_into_context,
    set_shared_league_store,
    sync_context_with_shared_store,
)
from fantasy_trade_proposals import TRADE_PROPOSAL_STATUS_ACCEPTED
from fantasy_trade_roster_sync import reconcile_accepted_trades_in_context
from tests.test_fantasy_trade_proposals import (
    _SHARED_DRAFT_CFG,
    _accept_proposal,
    _as_user,
    _create_proposal,
    _league_board,
    _seed_league,
)


def _p(name: str) -> dict:
    return {"player_name": name, "player_key": name.lower()}


def _roster(context: dict, team: str) -> list[str]:
    return sorted(str(p.get("player_name") or "") for p in ((context.get("league_rosters") or {}).get(team) or {}).get("players") or [])


def _identity_y_context(*, reversal_by: str) -> dict:
    """Danny traded Vladimir for Nick Kurtz, then the trade was reversed; the official rosters are back
    to the original ones. Proposals are stored newest first, as the shared-store merge sorts them."""
    first = {
        "proposal_id": "t1", "status": TRADE_PROPOSAL_STATUS_ACCEPTED,
        "proposer_team": "Danny", "recipient_team": "Barry",
        "proposer_gives": [_p("Vladimir Guerrero")], "proposer_receives": [_p("Nick Kurtz")],
        "created_at": "2026-12-12T09:00:00+00:00", "accepted_at": "2026-12-12T09:01:00+00:00",
        "updated_at": "2026-12-12T09:01:00+00:00",
    }
    if reversal_by == "Barry":
        reversal = {"proposer_team": "Barry", "recipient_team": "Danny",
                    "proposer_gives": [_p("Vladimir Guerrero")], "proposer_receives": [_p("Nick Kurtz")]}
    else:
        reversal = {"proposer_team": "Danny", "recipient_team": "Barry",
                    "proposer_gives": [_p("Nick Kurtz")], "proposer_receives": [_p("Vladimir Guerrero")]}
    second = {
        "proposal_id": "t2", "status": TRADE_PROPOSAL_STATUS_ACCEPTED, **reversal,
        "created_at": "2026-12-12T09:10:00+00:00", "accepted_at": "2026-12-12T09:11:00+00:00",
        "updated_at": "2026-12-12T09:11:00+00:00",
    }
    return {
        "league_context_id": "league:qa-identity-y",
        "league_rosters": {
            "Danny": {"players": [_p("Vladimir Guerrero"), _p("William Contreras")]},
            "Barry": {"players": [_p("Cal Raleigh"), _p("Nick Kurtz")]},
        },
        "workflow": {"trade_proposals": [second, first]},
        "metadata": {"league_id": "league:qa-identity-y", "shared_revision": 5},
    }


class ReversedTradeIsNeverReplayedTests(unittest.TestCase):
    def test_reversal_proposed_by_the_other_team(self) -> None:
        ctx = _identity_y_context(reversal_by="Barry")
        out, changed, traces = reconcile_accepted_trades_in_context(ctx)
        self.assertFalse(changed, traces)
        self.assertEqual(_roster(out, "Danny"), ["Vladimir Guerrero", "William Contreras"])
        self.assertEqual(_roster(out, "Barry"), ["Cal Raleigh", "Nick Kurtz"])

    def test_reversal_proposed_by_the_same_team(self) -> None:
        ctx = _identity_y_context(reversal_by="Danny")
        out, changed, traces = reconcile_accepted_trades_in_context(ctx)
        self.assertFalse(changed, traces)
        self.assertEqual(_roster(out, "Danny"), ["Vladimir Guerrero", "William Contreras"])

    def test_pulling_the_official_document_keeps_its_rosters(self) -> None:
        """A stale local copy (the rosters between the two trades) is replaced by the official rosters,
        and the official rosters are not then rewritten by a replayed trade."""
        official = _identity_y_context(reversal_by="Barry")
        shared = {
            "league_id": "league:qa-identity-y", "revision": 6,
            "league_rosters": copy.deepcopy(official["league_rosters"]),
            "trade_proposals": copy.deepcopy(official["workflow"]["trade_proposals"]),
            "team_ownership": {},
        }
        stale = copy.deepcopy(official)
        stale["league_rosters"] = {
            "Danny": {"players": [_p("Nick Kurtz"), _p("William Contreras")]},
            "Barry": {"players": [_p("Cal Raleigh"), _p("Vladimir Guerrero")]},
        }
        stale["workflow"]["trade_proposals"] = [official["workflow"]["trade_proposals"][1]]
        merged = merge_shared_into_context(stale, shared)
        self.assertEqual(_roster(merged, "Danny"), ["Vladimir Guerrero", "William Contreras"])
        self.assertEqual(_roster(merged, "Barry"), ["Cal Raleigh", "Nick Kurtz"])

    def test_an_unapplied_single_trade_is_still_repaired(self) -> None:
        """Unchanged behaviour: an accepted trade whose players never moved (and no later trade touched
        them) is still applied once."""
        ctx = _identity_y_context(reversal_by="Barry")
        ctx["workflow"]["trade_proposals"] = [ctx["workflow"]["trade_proposals"][1]]  # only the first trade
        out, changed, _ = reconcile_accepted_trades_in_context(ctx)
        self.assertTrue(changed)
        self.assertEqual(_roster(out, "Danny"), ["Nick Kurtz", "William Contreras"])


class OfficialRostersWinOnPageReadTests(unittest.TestCase):
    """Two accounts: Donny proposes, Seal11 (Team 2) accepts in their own session."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        set_shared_league_store(LocalFileSharedLeagueStore(root=Path(self._tmp.name)))

    def tearDown(self) -> None:
        set_shared_league_store(None)
        self._tmp.cleanup()

    def _second_account(self) -> dict:
        session_b: dict = {"draft_shared_settings": dict(_SHARED_DRAFT_CFG)}
        _, ctx_b = save_imported_league_context(
            session_b, _league_board(), my_team_name="Team 2", draft_name="Trade Test League",
            league_name="Trade Test League", config=_SHARED_DRAFT_CFG, assign_team=False,
        )
        loaded = get_league_context(session_b, str(ctx_b.get("league_context_id") or ""))
        loaded = assign_team_owner_to_context(loaded, "Donny", user_id="user:donny", email="donny@test", display_name="Daniel")
        loaded = assign_team_owner_to_context(loaded, "Team 2", user_id="user:seal11", email="seal11@test", display_name="Seal11")
        upsert_league_context(session_b, loaded)
        with _as_user("user:seal11"):
            sync_context_with_shared_store(session_b, loaded)
        return session_b

    def _trade_accepted_elsewhere(self) -> tuple[dict, dict, str, dict]:
        session_a: dict = {"draft_shared_settings": dict(_SHARED_DRAFT_CFG)}
        context = _seed_league(session_a)
        league_id = str(context.get("league_id") or (context.get("metadata") or {}).get("league_id") or "")
        draft_record = copy.deepcopy([a for a in session_a.get("draft_archive_teams") or []])
        proposal, err = _create_proposal(
            session_a, proposer_team="Donny", recipient_team="Team 2",
            proposer_gives=["Player A"], proposer_receives=["Player B"],
        )
        self.assertEqual(err, "")
        session_b = self._second_account()
        accepted, err = _accept_proposal(session_b, str(proposal["proposal_id"]))
        self.assertEqual(err, "")
        self.assertEqual(accepted["status"], TRADE_PROPOSAL_STATUS_ACCEPTED)
        official = load_shared_league(league_id)
        self.assertIn("Player B", _roster(official, "Donny"))
        return session_a, session_b, league_id, {"archives": draft_record}

    def test_proposer_sees_official_rosters_without_opening_the_trade_center(self) -> None:
        session_a, _b, league_id, _ = self._trade_accepted_elsewhere()
        later = time.monotonic() + 60.0  # past the shared-league read cache, like a page opened a minute later
        with _as_user("user:donny"), patch("time.monotonic", return_value=later):
            ctx = get_active_league_context(session_a)
            self.assertEqual(_roster(ctx, "Donny"), ["Player B"])
            self.assertEqual(_roster(ctx, "Team 2"), ["Player A"])
            from resolved_fantasy_context import resolve_fantasy_context_for_page

            resolved = resolve_fantasy_context_for_page(session_a, force=True)
            self.assertEqual(_roster({"league_rosters": resolved.league_rosters}, "Donny"), ["Player B"])

    def test_completed_live_draft_in_session_does_not_replace_the_official_league(self) -> None:
        session_a, _b, league_id, _ = self._trade_accepted_elsewhere()
        live_board = [{"Pick": 1, "Round": 1, "Team": "Donny", "fullName": "Player A", "Player": "Player A"},
                      {"Pick": 2, "Round": 1, "Team": "Team 2", "fullName": "Player B", "Player": "Player B"}]
        session_a["live_draft_room"] = {"draft_room_id": "room-x", "status": "complete", "teams": ["Donny", "Team 2"],
                                        "draft_board": copy.deepcopy(live_board), "config": {"league_name": "Trade Test League"}}
        later = time.monotonic() + 60.0
        with _as_user("user:donny"), patch("time.monotonic", return_value=later):
            from fantasy_context_source import SOURCE_ACTIVE_DRAFT, resolve_fantasy_context_source, resolve_fantasy_workflow_source_descriptor

            self.assertEqual(resolve_fantasy_context_source(session_a).kind, SOURCE_ACTIVE_DRAFT)
            desc = resolve_fantasy_workflow_source_descriptor(session_a)
            self.assertFalse(desc.get("is_temporary_source"))
            self.assertEqual(_roster(desc["context"], "Donny"), ["Player B"])
        self.assertEqual(session_a["live_draft_room"]["draft_board"], live_board)  # the draft is not rewritten

    def test_stale_local_copy_never_overrides_or_rewrites_the_official_document(self) -> None:
        session_a, _b, league_id, _ = self._trade_accepted_elsewhere()
        official_before = load_shared_league(league_id)
        later = time.monotonic() + 60.0
        with _as_user("user:donny"), patch("time.monotonic", return_value=later):
            get_active_league_context(session_a)
        official_after = load_shared_league(league_id)
        self.assertEqual(official_after.get("revision"), official_before.get("revision"))  # a read writes nothing
        self.assertEqual(official_after.get("league_rosters"), official_before.get("league_rosters"))

    def test_historical_draft_record_is_unchanged_by_the_trade(self) -> None:
        session_a, session_b, league_id, before = self._trade_accepted_elsewhere()
        later = time.monotonic() + 60.0
        with _as_user("user:donny"), patch("time.monotonic", return_value=later):
            get_active_league_context(session_a)
        for old in before["archives"]:
            now = next(a for a in session_a.get("draft_archive_teams") or [] if a.get("draft_id") == old.get("draft_id"))
            self.assertEqual(now.get("draft_board"), old.get("draft_board"))
            self.assertEqual(now.get("picks"), old.get("picks"))
        for archive in session_b.get("draft_archive_teams") or []:  # the accepting manager's saved draft too
            self.assertEqual([r.get("Player") for r in archive.get("draft_board") or []], ["Player A", "Player B"])


if __name__ == "__main__":
    unittest.main()
