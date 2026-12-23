"""Phase 1.5 (Owner QA C4/F1/J4): a league without roster positions gets no invented position needs."""

from __future__ import annotations

import unittest

import pandas as pd

from draft_assistant_ranking import open_positions_from_roster
from fantasy_waiver_wire import compute_position_need_weights, recommend_adds_personalized


def _roster() -> pd.DataFrame:
    return pd.DataFrame([{"fullName": "A", "Primary Position": "SS", "Positions": "SS"},
                         {"fullName": "B", "Primary Position": "OF", "Positions": "OF"}])


class NoInventedNeedsTests(unittest.TestCase):
    def test_draft_assistant_opens_nothing_without_positions(self) -> None:
        self.assertEqual(open_positions_from_roster(_roster(), {}), [])
        self.assertEqual(open_positions_from_roster(_roster(), None, include_pitching=True), [])

    def test_draft_assistant_still_uses_the_leagues_positions(self) -> None:
        self.assertEqual(open_positions_from_roster(_roster(), {"C": 1, "SS": 1}), ["C"])

    def test_waiver_needs_are_empty_without_positions(self) -> None:
        self.assertEqual(compute_position_need_weights({"roster_settings": {}}, _roster()), {})
        self.assertEqual(compute_position_need_weights(None, _roster()), {})

    def test_waiver_adds_still_rank_without_positions(self) -> None:
        pool = pd.DataFrame([
            {"fullName": "Good", "Primary Position": "2B", "Positions": "2B", "Player Grade": 80.0, "HR": 30},
            {"fullName": "Weak", "Primary Position": "C", "Positions": "C", "Player Grade": 40.0, "HR": 5},
        ])
        out = recommend_adds_personalized(pool, {"targets": ["HR"]}, context={"roster_settings": {}}, my_roster=_roster())
        self.assertFalse(out.empty)
        self.assertEqual(str(out.iloc[0]["fullName"]), "Good", "quality and category help decide, not a guessed need")


class LiveDraftLeagueTests(unittest.TestCase):
    def test_a_live_draft_with_no_positions_gets_none_assumed(self) -> None:
        from live_draft_lineup_config import build_live_draft_slot_config

        self.assertEqual(build_live_draft_slot_config(roster_size=10, slots={})["slots"], {})
        self.assertTrue(build_live_draft_slot_config(roster_size=6, slots={"OF": 3})["slots"].get("OF"))

    def test_such_a_league_asks_for_its_positions(self) -> None:
        from fantasy_league_context import CONTEXT_TYPE_LIVE_DRAFT_RESULT
        from fantasy_league_lineup_format import needs_lineup_format_setup

        ctx = {"context_type": CONTEXT_TYPE_LIVE_DRAFT_RESULT, "roster_settings": {"roster_slots": {}}}
        self.assertTrue(needs_lineup_format_setup(ctx))
        ctx["roster_settings"]["roster_slots"] = {"OF": 3}
        self.assertFalse(needs_lineup_format_setup(ctx))


if __name__ == "__main__":
    unittest.main()
