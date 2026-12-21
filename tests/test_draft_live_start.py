"""Start Live Draft board resolution and promotion."""

from __future__ import annotations

import unittest

import pandas as pd

from draft_live_start import find_live_pool_row
from simulator_live_conversion import ConversionError, build_converted_room, plan_conversion


class TestDraftLiveStart(unittest.TestCase):
    def test_missing_simulator_player_blocks_instead_of_shifting_picks(self) -> None:
        """Replaces the old replay test: a pick that is not in the pool no longer gets skipped (which
        moved every later pick to another team) — the whole conversion is blocked and nothing is built."""
        pool = pd.DataFrame(
            [
                {"fullName": "Mike Trout", "playerID": "1", "Primary Position": "OF"},
                {"fullName": "Ronald Acuna Jr.", "playerID": "2", "Primary Position": "OF"},
            ]
        )
        board = pd.DataFrame(
            [
                {"Round": 1, "Pick": 1, "Team": "A", "Player": "Mike Trout"},
                {"Round": 1, "Pick": 2, "Team": "B", "Player": "Unknown Player"},
                {"Round": 2, "Pick": 3, "Team": "B", "Player": "Ronald Acuna Jr."},
                {"Round": 2, "Pick": 4, "Team": "A", "Player": ""},
            ]
        )
        plan = plan_conversion(board, your_team="A", slots={"OF": 1, "BN": 1}, slots_source="test", pool=pool)
        self.assertFalse(plan["ok"])
        self.assertTrue(any("Pick 2 (B): Unknown Player" in p for p in plan["problems"]))
        with self.assertRaises(ConversionError):
            build_converted_room(plan, {}, pool, init_room_fn=lambda cfg, p: self.fail("room built"))

    def test_last_name_pool_match(self) -> None:
        pool = pd.DataFrame([{"fullName": "Ronald Acuna Jr.", "playerID": "1"}])
        row = find_live_pool_row(pool, "Ronald Acuña Jr.")
        self.assertIsNotNone(row)


if __name__ == "__main__":
    unittest.main()
