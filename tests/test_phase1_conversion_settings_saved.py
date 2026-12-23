"""Phase 1.2 (Owner QA B1/C1/C2): a mock draft saved from a board mirrored from a (converted) Live Draft keeps that
draft's roster positions, rounds, scoring format and projection window/approach."""

from __future__ import annotations

import unittest

import pandas as pd

import simulator_board_history as sbh
from draft_room_state import DRAFT_ROOM_TABLE_KEY
from fantasy_league_context import ensure_fantasy_league_context_state, save_simulator_league_context
from league_official_settings import read_official_settings

SLOTS = {"C": 0, "1B": 0, "2B": 0, "3B": 1, "SS": 2, "OF": 2, "DH": 1, "P": 0, "BN": 0}


def _board() -> pd.DataFrame:
    order = ["Joe", "Sam", "Sam", "Joe", "Joe", "Sam", "Sam", "Joe", "Joe", "Sam", "Sam", "Joe"]
    return pd.DataFrame([{"Pick": i + 1, "Round": i // 2 + 1, "Team": t, "Player": f"Player {i + 1}", "Position": "OF"}
                         for i, t in enumerate(order)])


def _room() -> dict:
    return {"draft_room_id": "LIVE1", "status": "complete", "config": {
        "league_name": "My Fantasy League", "picks_per_team": 6, "slots": dict(SLOTS), "slot_instances": [],
        "fantasy_format": "Points League", "scoring_type": "Points League", "projection_window": 5,
        "projection_style": "Conservative", "timer_seconds": 30, "auto_pick_rule": "Best Available"}}


def _session() -> dict:
    return {"_suite_auth_user_id": "owner-1", "_suite_active_workspace_id": "ws-1", "room_your_team": "Joe",
            DRAFT_ROOM_TABLE_KEY: _board(),
            "draft_shared_settings": {"projection_window": 3, "lookback_window": 3, "projection_style": "Balanced",
                                      "fantasy_format": "5x5 Roto"}}


class LiveSettingsTests(unittest.TestCase):
    def test_the_live_draft_league_settings_are_recorded_with_the_mirror(self) -> None:
        settings = sbh.live_league_settings(_room())
        self.assertEqual(settings["slots"], SLOTS)
        self.assertEqual(settings["rounds"], 6)
        self.assertEqual(settings["projection_window"], 5)
        self.assertEqual(settings["projection_style"], "Conservative")
        self.assertEqual(settings["fantasy_format"], "Points League")
        self.assertNotIn("timer_seconds", settings, "timer and auto-pick stay Live-Draft-only")
        self.assertNotIn("auto_pick_rule", settings)

    def test_the_settings_apply_only_to_this_accounts_board_of_that_draft(self) -> None:
        session = _session()
        sbh.after_live_board_mirror(session, _room())
        self.assertEqual(sbh.converted_draft_settings(session)["rounds"], 6)
        other = dict(session, _suite_auth_user_id="someone-else")
        self.assertEqual(sbh.converted_draft_settings(other), {})
        renamed = dict(session)
        renamed[DRAFT_ROOM_TABLE_KEY] = _board().assign(Team=lambda d: d["Team"].replace({"Joe": "Ann"}))
        self.assertEqual(sbh.converted_draft_settings(renamed), {}, "a board for other teams is another draft")


class SavedLeagueTests(unittest.TestCase):
    def test_the_owners_workflow_saves_positions_rounds_scoring_window_and_approach(self) -> None:
        session = _session()
        sbh.after_live_board_mirror(session, _room())
        cfg = dict(session["draft_shared_settings"])
        cfg.update({k: v for k, v in sbh.converted_draft_settings(session).items() if k != "league_name"})
        _entry, ctx = save_simulator_league_context(session, _board(), my_team_name="Joe",
                                                    draft_name="Converted Simulator", config=cfg)
        stored = (ensure_fantasy_league_context_state(session).get("contexts") or {})[ctx["league_context_id"]]
        self.assertEqual(stored["roster_settings"]["roster_slots"], SLOTS)
        self.assertEqual(stored["roster_settings"]["rounds"], 6)
        self.assertEqual(stored["scoring_settings"]["projection_window"], 5)
        self.assertEqual(stored["scoring_settings"]["projection_style"], "Conservative")
        self.assertEqual(stored["fantasy_format"], "Points League")
        lineup = read_official_settings(stored).get("lineup") or {}
        self.assertEqual(sorted(lineup.get("lineup_slots") or []), sorted(["3B", "SS", "SS", "OF", "OF", "DH"]),
                         "League Settings no longer says 'Lineup positions: not set'")


if __name__ == "__main__":
    unittest.main()
