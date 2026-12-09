"""Effective fantasy settings follow the Active League (owner requirement 2026-12-08).

Robbins League: 5-season window, Points. Smith League: 3-season window, 5x5 Roto. Selecting one as the Active League
makes its settings the defaults; a Simulator override is temporary; turning it off returns to the league; neither
league record is modified."""

from __future__ import annotations

import copy
import unittest

import pandas as pd

import fantasy_settings_context as fsc
from fantasy_league_context import activate_league_context, create_league_context, get_league_context, save_league_context
from shared_draft_context import read_canonical_draft_settings, write_canonical_draft_settings


def _league(cid: str, name: str, *, window: int, fmt: str, style: str = "Balanced", teams: int = 10,
            rounds: int = 23, points: dict | None = None) -> dict:
    rosters = {f"Team {i}": {"players": []} for i in range(teams)}
    rosters["Daniel"] = {"players": [{"name": "Aaron Judge", "position": "OF"}]}
    scoring = {"projection_window": window, "projection_style": style, "scoring_type": fmt}
    if points:
        scoring["points_weights"] = points
    return create_league_context(
        league_context_id=cid, context_type="live_draft_result", league_name=name, my_team_name="Daniel",
        league_rosters=rosters, fantasy_format=fmt, scoring_settings=scoring,
        roster_settings={"roster_slots": {"C": 1, "1B": 1, "OF": 3}, "slot_instances": [],
                         "live_draft_lineup_config": {"team_count": teams, "draft_rounds": rounds}})


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.s: dict = {}
        self.robbins = save_league_context(self.s, _league("live:robbins", "Robbins League", window=5, fmt="Points",
                                                           teams=12, rounds=25, points={"HR": 4, "RBI": 1}))
        self.smith = save_league_context(self.s, _league("live:smith", "Smith League", window=3, fmt="5x5 Roto",
                                                         style="Recent", teams=10, rounds=20))
        self.records = {cid: copy.deepcopy(get_league_context(self.s, cid)) for cid in ("live:robbins", "live:smith")}

    def assertLeaguesUnchanged(self) -> None:
        for cid, before in self.records.items():
            after = get_league_context(self.s, cid)
            self.assertEqual(after["scoring_settings"], before["scoring_settings"], cid)
            self.assertEqual(after["fantasy_format"], before["fantasy_format"], cid)
            self.assertEqual(after["roster_settings"], before["roster_settings"], cid)


class ActiveLeagueSettings(Base):
    def test_robbins_then_smith(self) -> None:
        activate_league_context(self.s, "live:robbins")
        e = fsc.effective_fantasy_settings(self.s)
        self.assertEqual((e.source, e.league_name, e.projection_window, e.scoring_type), ("official", "Robbins League", 5, "points"))
        self.assertEqual(e.points_weights, {"HR": 4.0, "RBI": 1.0})
        self.assertEqual((e.team_count, e.rounds), (12, 25))
        self.assertIn("Robbins League (Active League): 5-season window", e.summary())
        self.assertTrue(fsc.sync_league_defaults(self.s))
        self.assertEqual(read_canonical_draft_settings(self.s)["lookback_window"], 5)
        self.assertEqual(read_canonical_draft_settings(self.s)["fantasy_format"], "Points League")
        self.assertEqual(self.s["trend_lag"], 5)
        self.assertEqual((self.s["room_team_count"], self.s["room_rounds"]), (12, 25))

        activate_league_context(self.s, "live:smith")
        e = fsc.effective_fantasy_settings(self.s)
        self.assertEqual((e.league_name, e.projection_window, e.scoring_format), ("Smith League", 3, "5x5 Roto"))
        self.assertEqual(e.categories, ("R", "HR", "RBI", "SB", "AVG"))
        self.assertEqual(e.points_weights, {}, "no Points weights leak from Robbins")
        self.assertTrue(fsc.sync_league_defaults(self.s))
        cur = read_canonical_draft_settings(self.s)
        self.assertEqual((cur["lookback_window"], cur["fantasy_format"]), (3, "5x5 Roto"))
        self.assertLeaguesUnchanged()

    def test_page_override_is_kept_until_the_league_changes_or_restore(self) -> None:
        activate_league_context(self.s, "live:smith")
        fsc.sync_league_defaults(self.s)
        write_canonical_draft_settings(self.s, lookback_window=5, source_page="Trend Value")  # research-page choice
        self.assertFalse(fsc.sync_league_defaults(self.s), "not re-applied every run")
        self.assertEqual(read_canonical_draft_settings(self.s)["lookback_window"], 5)
        self.assertEqual(fsc.differs_from_league(self.s), ["projection window 5 (league: 3)"])
        self.assertTrue(fsc.restore_league_defaults(self.s))
        self.assertEqual(read_canonical_draft_settings(self.s)["lookback_window"], 3)
        self.assertEqual(fsc.differs_from_league(self.s), [])
        self.assertLeaguesUnchanged()

    def test_no_active_league_is_app_settings(self) -> None:
        e = fsc.effective_fantasy_settings({})
        self.assertEqual(e.source, "app")
        self.assertEqual(e.projection_window, 3)
        self.assertFalse(fsc.sync_league_defaults({}))


class SimulatorOverride(Base):
    def _board(self) -> None:
        from draft_room_state import DRAFT_ROOM_TABLE_KEY

        self.s[DRAFT_ROOM_TABLE_KEY] = pd.DataFrame([{"Pick": 1, "Round": 1, "Team": "Daniel", "Player": "Aaron Judge"},
                                                     {"Pick": 2, "Round": 1, "Team": "Bot", "Player": "Juan Soto"}])

    def test_temporary_override_then_back_to_the_league(self) -> None:
        activate_league_context(self.s, "live:smith")
        fsc.sync_league_defaults(self.s)
        # The user sets up a 5-season Points mock draft in the Simulator and turns its override on.
        write_canonical_draft_settings(self.s, lookback_window=5, fantasy_format="Points", source_page="Draft Room Simulator")
        self._board()
        self.s["use_simulator_board_as_fantasy_context"] = True
        e = fsc.effective_fantasy_settings(self.s)
        self.assertEqual(e.source, "temporary")
        self.assertEqual((e.projection_window, e.scoring_type), (5, "points"))
        self.assertIn("temporary", e.source_label)
        self.assertIn("Smith League", e.source_label)
        self.assertFalse(fsc.sync_league_defaults(self.s), "the override's settings are not replaced")
        self.assertEqual(read_canonical_draft_settings(self.s)["lookback_window"], 5)

        self.s["use_simulator_board_as_fantasy_context"] = False  # override off: the official league again
        e = fsc.effective_fantasy_settings(self.s)
        self.assertEqual((e.source, e.projection_window, e.scoring_format), ("official", 3, "5x5 Roto"))
        self.assertTrue(fsc.sync_league_defaults(self.s), "returning to the league re-applies its settings")
        self.assertEqual(read_canonical_draft_settings(self.s)["lookback_window"], 3)
        self.assertLeaguesUnchanged()

    def test_stale_board_without_override_never_replaces_the_league(self) -> None:
        activate_league_context(self.s, "live:robbins")
        self._board()
        e = fsc.effective_fantasy_settings(self.s)
        self.assertEqual((e.source, e.league_name, e.projection_window), ("official", "Robbins League", 5))

    def test_simulator_setup_size_not_overwritten_mid_draft(self) -> None:
        activate_league_context(self.s, "live:robbins")
        self._board()
        self.s["room_team_count"], self.s["room_rounds"] = 2, 3
        fsc.sync_league_defaults(self.s)
        self.assertEqual((self.s["room_team_count"], self.s["room_rounds"]), (2, 3))


class SimulatorWindowKey(unittest.TestCase):
    """D3: the Simulator's shared settings call the window lookback_window; saved records kept projection_window=None."""

    def test_simulator_context_keeps_its_window(self) -> None:
        from fantasy_league_context import create_league_context_from_simulator_board

        s: dict = {"draft_shared_settings": {"lookback_window": 4, "fantasy_format": "5x5 Roto"}}
        board = pd.DataFrame([{"Team": "Daniel", "Player": "Aaron Judge", "Pick": 1, "Round": 1}])
        ctx = create_league_context_from_simulator_board(s, board, my_team_name="Daniel", league_context_id="sim:w4")
        self.assertEqual(ctx["scoring_settings"]["projection_window"], 4)


if __name__ == "__main__":
    unittest.main()
