"""Phase 3.3: only the league's scoring categories are ranked; one "Behind 1st" gap definition; Status visible with its
basis; low confidence in leagues of fewer than 4 teams."""
from __future__ import annotations

import unittest

from fantasy_waiver_wire import build_category_action_table, supplemental_categories, waiver_categories_for_context


def _needs(values, totals, n, basis="league"):
    ranks = {}
    for cat, mine in values.items():
        better = sum(1 for v in totals[cat] if v > mine)
        ranks[cat] = better + 1
    return {"category_ranks": ranks, "category_values": values, "team_totals_by_category": totals, "n_teams": n,
            "category_standing": {c: ("Leading" if r == 1 else "Trailing") for c, r in ranks.items()},
            "category_status": {c: "Middle" for c in ranks}, "strength_basis": basis}


class LeagueCategoriesTests(unittest.TestCase):
    def test_5x5_league_scores_exactly_the_five(self):
        ctx = {"fantasy_format": "5x5 Roto", "league_rosters": {}}
        self.assertEqual(set(waiver_categories_for_context(ctx)), {"R", "HR", "RBI", "SB", "AVG"})
        self.assertEqual(set(supplemental_categories(waiver_categories_for_context(ctx))), {"OPS", "OBP"})

    def test_custom_obp_league_uses_obp_not_avg(self):
        ctx = {"fantasy_format": "5x5 Roto", "scoring_settings": {"hitter_categories": ["R", "HR", "RBI", "SB", "OBP"]}}
        cats = set(waiver_categories_for_context(ctx))
        self.assertIn("OBP", cats)
        self.assertNotIn("AVG", cats)

    def test_points_league_ranks_the_stats_it_gives_points_to(self):
        ctx = {"fantasy_format": "Points League",
               "scoring_settings": {"scoring_type": "Points League", "points_weights": {"HR": 4, "R": 1, "SB": 2}}}
        self.assertEqual(set(waiver_categories_for_context(ctx)), {"HR", "R", "SB"})


class BehindFirstTests(unittest.TestCase):
    def test_leader_tie_and_trailer(self):
        totals = {"HR": [159, 150, 140, 120], "RBI": [426, 426, 400, 380], "SB": [131, 140, 90, 80]}
        mine = {"HR": 159, "RBI": 426, "SB": 131}
        table = build_category_action_table(_needs(mine, totals, 4), categories=("HR", "RBI", "SB")).set_index("Category")
        self.assertEqual(table.at["HR", "Behind 1st"], "Lead over 2nd: +9")
        self.assertEqual(table.at["RBI", "Behind 1st"], "Tied for 1st")
        self.assertEqual(table.at["SB", "Behind 1st"], "9")   # 140 - 131
        self.assertIn("Status (vs league teams)", table.columns)
        self.assertNotIn("Gap To Improve", table.columns)

    def test_two_team_league_marks_standing_low_confidence(self):
        table = build_category_action_table(_needs({"HR": 159}, {"HR": [159, 150]}, 2), categories=("HR",))
        self.assertEqual(table.iloc[0]["Standing"], "Leading (low confidence: 2 teams)")


if __name__ == "__main__":
    unittest.main()
