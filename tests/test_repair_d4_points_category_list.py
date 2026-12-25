"""D4 (manual acceptance 2026-12-24, QA League Two): a Points League whose saved settings also hold a Roto category
list (R, HR, RBI, SB, AVG, kept by League settings) could not save a weekly lineup or finalize:
"Missing point weights for: AVG". In a points league the scored stats are the weighted stats; the category list is
for Roto and supplemental views only.

Benchmark (hand-calculated from the real MLB lines of QA League Two, Aug 3-9 2026, with the league's point values
H 1, R 1, BB 1, HR 5, SB 3, RBI 1):
  C  (William Contreras' line)  H 4, R 3, BB 1, HR 1, SB 0, RBI 2  ->  4 + 3 + 1 + 5 + 0 + 2 = 15
  OF (Matt Olson's line)        H 6, R 5, BB 2, HR 3, SB 0, RBI 3  ->  6 + 5 + 2 + 15 + 0 + 3 = 31
  Team A = 46 · Team B and Team C (no lineup, scored as zero) = 0
"""
from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

from fantasy_league_context import get_active_league_context, upsert_league_context
from fantasy_season_ledger import configure_season_calendar, get_period, league_today
from fantasy_season_results import finalize_period, official_standings
from fantasy_shared_league_store import LocalFileSharedLeagueStore, set_shared_league_store
from fantasy_weekly_hitter_scoring import resolve_hitter_scoring_profile
from fantasy_weekly_lineup import save_weekly_lineup
from tests.test_team_control_and_local_saves import STATS, _as, _league

COMM = {"user_id": "local:qa", "acting_as": "owner"}
QA_LEAGUE_TWO_POINTS = {"H": 1.0, "R": 1.0, "BB": 1.0, "HR": 5.0, "SB": 3.0, "RBI": 1.0}
ROTO_LIST = ["R", "HR", "RBI", "SB", "AVG"]


def _line(name, h, ab, hr, r, rbi, sb, bb):
    return {"Player": name, "MLBAM ID": None, "PA": ab + bb, "AB": ab, "H": h, "2B": 0, "3B": 0, "HR": hr, "R": r,
            "RBI": rbi, "SB": sb, "BB": bb, "HBP": 0, "SF": 0, "TB": h + 3 * hr, "G": 6, "SO": 5, "CS": 0}


WEEK1 = pd.DataFrame([_line("Cal Raleigh", 4, 24, 1, 3, 2, 0, 1),     # Contreras' Aug 3-9 line
                      _line("Aaron Judge", 6, 22, 3, 5, 3, 0, 2)])    # Olson's Aug 3-9 line


def _roster_df(team, names):
    df = STATS[STATS["Player"].isin(names)].copy()
    df["Team"] = team
    return df


class _PointsLeague:
    def __init__(self, test, *, weights=QA_LEAGUE_TWO_POINTS, categories=ROTO_LIST):
        self.t = test
        self.session: dict = {}
        _league(self.session)
        self.first_day = league_today() + timedelta(days=3)
        self.after = datetime.combine(self.first_day + timedelta(days=10), time(12), ZoneInfo("America/New_York"))
        with _as("local:qa"):
            ctx = get_active_league_context(self.session)
            ctx["fantasy_format"] = "Points League"
            settings = {**(ctx.get("scoring_settings") or {}), "scoring_type": "Points"}
            if weights is not None:
                settings["points_weights"] = dict(weights)
            if categories is not None:
                settings["hitter_categories"] = list(categories)
            ctx["scoring_settings"] = settings
            ok, err = configure_season_calendar(ctx, first_day=self.first_day, period_count=2)
            test.assertTrue(ok, err)
            upsert_league_context(self.session, ctx)

    def ctx(self):
        return get_active_league_context(self.session)

    def save_week1(self):
        with _as("local:qa"):
            return save_weekly_lineup(self.session, week=1, slots=["C", "OF"],
                                      assignments={"C": "Cal Raleigh", "OF": "Aaron Judge"}, my_team="Team A",
                                      roster_df=_roster_df("Team A", ["Cal Raleigh", "Aaron Judge"]))


class PointsLeagueWithRotoCategoryList(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        set_shared_league_store(LocalFileSharedLeagueStore(root=Path(self._tmp.name)))

    def tearDown(self):
        set_shared_league_store(None)
        self._tmp.cleanup()

    def test_scoring_profile_uses_the_weighted_stats(self):
        league = _PointsLeague(self)
        profile = resolve_hitter_scoring_profile(league.ctx())
        self.assertFalse(profile.blocked, profile.block_message)
        self.assertEqual(profile.scoring_mode, "points")
        self.assertEqual(dict(profile.points_weights), QA_LEAGUE_TWO_POINTS)
        self.assertEqual(sorted(profile.display_categories), sorted(QA_LEAGUE_TWO_POINTS))

    def test_weekly_lineup_saves(self):
        league = _PointsLeague(self)
        res = league.save_week1()
        self.assertTrue(res["ok"], res)
        self.assertEqual(sorted((get_period(league.ctx(), 1) or {}).get("lineups") or {}), ["Team A"])

    def test_finalize_gives_the_benchmark_46_and_0(self):
        league = _PointsLeague(self)
        self.assertTrue(league.save_week1()["ok"])
        ctx = league.ctx()
        ok, err, res = finalize_period(ctx, 1, stats_df=WEEK1, actor=COMM, is_commissioner=True, now=league.after,
                                       score_missing_lineups_as_zero=True)
        self.assertTrue(ok, err)
        self.assertEqual(res["scoring"]["mode"], "points")
        self.assertEqual(res["teams"]["Team A"]["points"], 46)
        self.assertEqual(res["teams"]["Team B"]["points"], 0)
        upsert_league_context(league.session, ctx)
        table, weeks = official_standings(league.ctx())
        t = table.set_index("Team")
        self.assertEqual(weeks, [1])
        self.assertEqual((t.at["Team A", "Total Points"], t.at["Team B", "Total Points"]), (46, 0))
        self.assertEqual(int(t.at["Team A", "Rank"]), 1)
        self.assertNotIn("AVG Points", table.columns)


class PointsLeagueStillNeedsWeights(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        set_shared_league_store(LocalFileSharedLeagueStore(root=Path(self._tmp.name)))

    def tearDown(self):
        set_shared_league_store(None)
        self._tmp.cleanup()

    def test_no_weights_blocks_and_writes_nothing(self):
        league = _PointsLeague(self, weights=None)
        self.assertTrue(resolve_hitter_scoring_profile(league.ctx()).blocked)
        res = league.save_week1()
        self.assertFalse(res["ok"])
        # A refused save must not leave a lineup snapshot behind, even in memory (seen 2026-12-24: written before the check).
        self.assertEqual((get_period(league.ctx(), 1) or {}).get("lineups") or {}, {})


if __name__ == "__main__":
    unittest.main()
