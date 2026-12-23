"""Phase 1.3 (Owner QA A1): the league keeps the name the user gave it."""

from __future__ import annotations

import unittest

import pandas as pd

from fantasy_league_context import (
    ensure_fantasy_league_context_state,
    league_display_name,
    save_simulator_league_context,
)


def _board() -> pd.DataFrame:
    return pd.DataFrame([{"Pick": i + 1, "Team": "Joe" if i % 2 == 0 else "Sam", "Player": f"P{i + 1}", "Position": "OF"}
                         for i in range(4)])


class LeagueNameTests(unittest.TestCase):
    def test_a_new_save_stores_the_typed_name_as_the_league_name(self) -> None:
        session = {"room_your_team": "Joe", "draft_shared_settings": {}}
        _e, ctx = save_simulator_league_context(session, _board(), my_team_name="Joe", draft_name="Converted Simulator")
        stored = (ensure_fantasy_league_context_state(session).get("contexts") or {})[ctx["league_context_id"]]
        self.assertEqual(stored["league_name"], "Converted Simulator")
        self.assertEqual(league_display_name(stored), "Converted Simulator")

    def test_an_existing_league_saved_under_the_placeholder_shows_its_typed_name(self) -> None:
        old = {"league_name": "Simulator", "display_name": "Converted Simulator"}
        self.assertEqual(league_display_name(old), "Converted Simulator")

    def test_a_real_league_name_is_left_alone(self) -> None:
        self.assertEqual(league_display_name({"league_name": "Danny vs Barry", "display_name": "x"}), "Danny vs Barry")

    def test_resaving_an_old_placeholder_league_corrects_its_name(self) -> None:
        session = {"room_your_team": "Joe", "draft_shared_settings": {}}
        _e, ctx = save_simulator_league_context(session, _board(), my_team_name="Joe", draft_name="Converted Simulator")
        contexts = ensure_fantasy_league_context_state(session)["contexts"]
        contexts[ctx["league_context_id"]]["league_name"] = "Simulator"  # as saved by Dev before this fix
        save_simulator_league_context(session, _board(), my_team_name="Joe", draft_name="Converted Simulator")
        self.assertEqual(contexts[ctx["league_context_id"]]["league_name"], "Converted Simulator")

    def test_the_settings_every_league_page_reads_use_the_given_name(self) -> None:
        from fantasy_settings_context import _context_values

        self.assertEqual(_context_values({"league_name": "Simulator", "display_name": "Converted Simulator"})["league_name"],
                         "Converted Simulator")


if __name__ == "__main__":
    unittest.main()
