"""Phase 3.1: every comparison names its basis (projection vs MLB statistics vs earned results, season, settings,
population, unit); the MLB season follows the league calendar, not a fixed year."""
from __future__ import annotations

import unittest
from datetime import date
from unittest import mock

import stat_basis as sb


class BasisLabelTests(unittest.TestCase):
    def test_projection_label_changes_with_window_and_approach(self):
        a = sb.projection_basis(window=3, approach="Balanced")
        b = sb.projection_basis(window=5, approach="Aggressive")
        self.assertIn(f"{sb.projection_season()} projections", a)
        self.assertIn("3-season window", a)
        self.assertIn("Balanced", a)
        self.assertIn("(per player)", a)
        self.assertNotEqual(a, b)
        self.assertIn("5-season window", b)

    def test_after_the_season_starts_draft_pages_say_draft_time_view(self):
        self.assertTrue(sb.projection_basis(window=3, started=True).startswith("Pre-season projection (draft-time view)"))

    def test_draft_assistant_and_draft_strategy_get_the_same_label(self):
        from fantasy_settings_context import FantasySettings

        eff = FantasySettings(projection_window=4, projection_style="Conservative")
        with mock.patch("fantasy_settings_context.effective_fantasy_settings", return_value=eff):
            one = sb.draft_projection_basis({}, None)
            two = sb.draft_projection_basis({}, None)
        self.assertEqual(one, two)
        self.assertIn("4-season window · Conservative", one)

    def test_mlb_and_earned_labels(self):
        text = sb.mlb_stats_basis(2026, as_of="2026-12-24")
        self.assertIn("2026 MLB statistics as of 2026-12-24", text)
        self.assertIn("not the league's official results", text)
        self.assertIn("finalized weeks 1, 2", sb.earned_basis([1, 2]))
        self.assertIn("no week is final", sb.earned_basis([]))

    def test_stats_season_from_league_calendar_else_current_season(self):
        from fantasy_season_ledger import configure_season_calendar

        ctx = {"league_context_id": "archive:s", "league_rosters": {}}
        self.assertTrue(configure_season_calendar(ctx, first_day="2027-04-05", period_count=2, season=2027,
                                                  allow_past_start=True)[0])
        self.assertEqual(sb.stats_season(ctx), 2027)
        self.assertEqual(sb.stats_season(None, today=date(2027, 2, 1)), 2026)   # off-season: the season just played
        self.assertEqual(sb.stats_season(None, today=date(2027, 6, 1)), 2027)


if __name__ == "__main__":
    unittest.main()
