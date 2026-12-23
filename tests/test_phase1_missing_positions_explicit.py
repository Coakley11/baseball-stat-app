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


if __name__ == "__main__":
    unittest.main()
