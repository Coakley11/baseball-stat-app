"""Phase 3 acceptance: complete hitters-only seasons, Roto and Points, against hand-calculated results.

League from a completed draft (3 teams, C + OF), a season calendar that starts after the draft, three weekly lineups,
a waiver move and a trade between weeks, a missing lineup, a starter with no games, finalized weeks, season
standings, saving and reopening, and protection of finalized weeks against later changes.

Hand calculation (every number below is computed from the stat lines in this file, not by the app):

  Lineups   W1  A: Raleigh, Judge   B: Rutschman, Soto   C: Perez, Tucker
            (then C drops Perez for Will Smith; A trades Judge to B for Soto)
            W2  A: Raleigh, Soto    B: Rutschman, Judge  C: Smith, Tucker
            W3  A: Raleigh, Soto    B: no lineup (zero)  C: Smith, Tucker (Tucker: no games)

  Season    A  H 33 AB 120 HR 6 R 14 RBI 15 SB 3 BB 12 SO 28  AVG .2750
            B  H 25 AB  80 HR 6 R 13 RBI 15 SB 2 BB  9 SO 17  AVG .3125
            C  H 25 AB 100 HR 7 R 12 RBI 16 SB 3 BB  6 SO 21  AVG .2500

  Roto (5x5, 3 teams; ties split)   R A3 B2 C1 · HR C3 A1.5 B1.5 · RBI C3 A1.5 B1.5 · SB A2.5 C2.5 B1 · AVG B3 A2 C1
            -> A 10.5, C 10.5 (tied 1st), B 9
  Points (HR 4, R 1, RBI 1, SB 2, BB 1, SO -1)
            A = 24+14+15+6+12-28 = 43 (weeks 19, 1, 23) · B = 24+13+15+4+9-17 = 48 (17, 31, 0) · C = 28+12+16+6+6-21 = 47 (17, 23, 7)
            -> B 48, C 47, A 43
"""
from __future__ import annotations

import copy
import json
import tempfile
import unittest
from datetime import datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

from fantasy_league_context import get_active_league_context, upsert_league_context
from fantasy_season_ledger import configure_season_calendar, league_today
from fantasy_season_results import finalize_period, official_standings, period_result
from fantasy_shared_league_store import LocalFileSharedLeagueStore, set_shared_league_store
from fantasy_weekly_lineup import save_weekly_lineup
from tests.test_team_control_and_local_saves import STATS, _as, _league

COMM = {"user_id": "local:qa", "acting_as": "owner"}
POINTS = {"HR": 4, "R": 1, "RBI": 1, "SB": 2, "BB": 1, "K": -1}


def _week(**lines):
    """name=(H, AB, HR, R, RBI, SB, BB, SO) -> that week's date-range stat rows (a player absent = no games)."""
    rows = []
    for name, (h, ab, hr, r, rbi, sb, bb, so) in lines.items():
        rows.append({"Player": name.replace("_", " "), "MLBAM ID": None, "PA": ab + bb, "AB": ab, "H": h, "2B": 0,
                     "3B": 0, "HR": hr, "R": r, "RBI": rbi, "SB": sb, "BB": bb, "HBP": 0, "SF": 0, "TB": h + 3 * hr,
                     "G": 6, "SO": so, "CS": 0})
    return pd.DataFrame(rows)


W1 = _week(Cal_Raleigh=(5, 20, 1, 2, 3, 0, 1, 6), Aaron_Judge=(6, 20, 2, 3, 4, 1, 3, 5),
           Adley_Rutschman=(7, 20, 0, 2, 2, 0, 2, 3), Juan_Soto=(6, 20, 1, 4, 2, 2, 4, 4),
           Salvador_Perez=(5, 20, 2, 2, 5, 0, 0, 6), Kyle_Tucker=(4, 20, 1, 3, 2, 1, 2, 5),
           Will_Smith=(8, 20, 3, 3, 6, 0, 1, 2))      # Smith is not on a roster in Week 1: never counts
W2 = _week(Cal_Raleigh=(4, 20, 0, 1, 1, 0, 1, 7), Aaron_Judge=(7, 20, 4, 5, 8, 0, 2, 6),
           Adley_Rutschman=(5, 20, 1, 2, 3, 0, 1, 4), Juan_Soto=(5, 20, 0, 2, 1, 1, 3, 3),
           Salvador_Perez=(9, 20, 5, 6, 9, 0, 1, 2),   # dropped: his big week counts for nobody
           Kyle_Tucker=(5, 20, 1, 2, 2, 2, 1, 4), Will_Smith=(6, 20, 2, 3, 4, 0, 2, 3))
W3 = _week(Cal_Raleigh=(6, 20, 2, 3, 4, 0, 2, 5), Aaron_Judge=(5, 20, 1, 2, 3, 0, 1, 6),
           Adley_Rutschman=(4, 20, 0, 1, 1, 0, 0, 4), Juan_Soto=(7, 20, 1, 3, 2, 1, 2, 2),
           Will_Smith=(5, 20, 1, 2, 3, 0, 1, 3))      # Tucker: no games this week


def _roster_df(team, names):
    df = STATS[STATS["Player"].isin(names)].copy()
    df["Team"] = team
    return df


class _Season:
    """Runs the season above on a fresh league; ``points`` switches the league to points scoring."""

    def __init__(self, test: unittest.TestCase, *, points: bool):
        self.t = test
        self.session: dict = {}
        _league(self.session)
        self.first_day = league_today() + timedelta(days=3)
        self.after = datetime.combine(self.first_day + timedelta(days=25), time(12), ZoneInfo("America/New_York"))
        with _as("local:qa"):
            ctx = get_active_league_context(self.session)
            if points:
                ctx["fantasy_format"] = "Points League"
                ctx["scoring_settings"] = {**(ctx.get("scoring_settings") or {}), "scoring_type": "Points League",
                                           "points_weights": dict(POINTS)}
            ok, err = configure_season_calendar(ctx, first_day=self.first_day, period_count=3)
            self.t.assertTrue(ok, err)
            upsert_league_context(self.session, ctx)

    def ctx(self):
        return get_active_league_context(self.session)

    def lineup(self, week, team, c, of):
        with _as("local:qa"):
            res = save_weekly_lineup(self.session, week=week, slots=["C", "OF"], assignments={"C": c, "OF": of},
                                     my_team=team, roster_df=_roster_df(team, [c, of]))
        self.t.assertTrue(res["ok"], res)

    def finalize(self, week, stats, **kw):
        ctx = self.ctx()
        ok, err, res = finalize_period(ctx, week, stats_df=stats, actor=COMM, is_commissioner=True, now=self.after, **kw)
        self.t.assertTrue(ok, err)
        upsert_league_context(self.session, ctx)
        return res

    def play(self):
        from fantasy_trade_proposals import execute_commissioner_trade
        from fantasy_waiver_wire import apply_waiver_move_pairs

        self.lineup(1, "Team A", "Cal Raleigh", "Aaron Judge")
        self.lineup(1, "Team B", "Adley Rutschman", "Juan Soto")
        self.lineup(1, "Team C", "Salvador Perez", "Kyle Tucker")
        with _as("local:qa"):
            moved = apply_waiver_move_pairs(self.session, [{"add_player": "Will Smith", "drop_player": "Salvador Perez"}],
                                            stats_pool=STATS, team="Team C")
            self.t.assertTrue(moved["ok"], moved)
            _p, err = execute_commissioner_trade(self.session, team_a="Team A", team_b="Team B", team_a_gives=["Aaron Judge"],
                                                 team_b_gives=["Juan Soto"], confirmed=True)
            self.t.assertEqual(err, "")
        self.lineup(2, "Team A", "Cal Raleigh", "Juan Soto")
        self.lineup(2, "Team B", "Adley Rutschman", "Aaron Judge")
        self.lineup(2, "Team C", "Will Smith", "Kyle Tucker")
        self.lineup(3, "Team A", "Cal Raleigh", "Juan Soto")
        self.lineup(3, "Team C", "Will Smith", "Kyle Tucker")
        r1 = self.finalize(1, W1, accept_flagged_starters=True)   # Judge, Soto traded and Perez dropped since Week 1
        self.t.assertEqual(sorted(f["player_name"] for f in r1["flagged_starters"]),
                           ["Aaron Judge", "Juan Soto", "Salvador Perez"])
        r2 = self.finalize(2, W2)
        ctx = self.ctx()
        ok, err, _ = finalize_period(ctx, 3, stats_df=W3, actor=COMM, is_commissioner=True, now=self.after)
        self.t.assertFalse(ok)
        self.t.assertIn("Team B", err)                              # missing lineup must be confirmed as zero
        r3 = self.finalize(3, W3, score_missing_lineups_as_zero=True)
        return r1, r2, r3


class RotoSeasonAcceptance(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        set_shared_league_store(LocalFileSharedLeagueStore(root=Path(self._tmp.name)))

    def tearDown(self):
        set_shared_league_store(None)
        self._tmp.cleanup()

    def test_full_roto_season(self):
        season = _Season(self, points=False)
        r1, r2, r3 = season.play()
        # Week by week: only saved starters count.
        self.assertEqual(r1["teams"]["Team A"]["totals"]["HR"], 1 + 2)
        self.assertEqual(r1["teams"]["Team C"]["totals"]["HR"], 2 + 1)                 # Perez counts in Week 1
        self.assertEqual(r2["teams"]["Team C"]["totals"]["HR"], 2 + 1)                 # Smith + Tucker, not Perez
        self.assertEqual(r3["teams"]["Team C"]["no_games"], ["Kyle Tucker"])           # a real zero, listed
        self.assertTrue(r3["teams"]["Team B"]["lineup_missing"])
        table, weeks = official_standings(season.ctx())
        self.assertEqual(weeks, [1, 2, 3])
        t = table.set_index("Team")
        expected = {"Team A": (6, 14, 15, 3, 33 / 120), "Team B": (6, 13, 15, 2, 25 / 80), "Team C": (7, 12, 16, 3, 25 / 100)}
        for team, (hr, r, rbi, sb, avg) in expected.items():
            self.assertEqual((t.at[team, "HR"], t.at[team, "R"], t.at[team, "RBI"], t.at[team, "SB"]), (hr, r, rbi, sb), team)
            self.assertAlmostEqual(t.at[team, "AVG"], avg, places=9)
        self.assertEqual((t.at["Team A", "HR Points"], t.at["Team B", "HR Points"], t.at["Team C", "HR Points"]), (1.5, 1.5, 3.0))
        self.assertEqual((t.at["Team A", "SB Points"], t.at["Team C", "SB Points"], t.at["Team B", "SB Points"]), (2.5, 2.5, 1.0))
        self.assertEqual((t.at["Team A", "Total Points"], t.at["Team B", "Total Points"], t.at["Team C", "Total Points"]),
                         (10.5, 9.0, 10.5))
        self.assertEqual((int(t.at["Team A", "Rank"]), int(t.at["Team C", "Rank"]), int(t.at["Team B", "Rank"])), (1, 1, 3))
        self._saving_reopening_and_protection(season, table)

    def _saving_reopening_and_protection(self, season, table):
        from league_official_settings import scoring_lock

        ctx = season.ctx()
        # Saving and reopening: the stored league (JSON) gives the same standings and week results.
        reopened = json.loads(json.dumps(ctx, default=str))
        pd.testing.assert_frame_equal(official_standings(reopened)[0], table)
        self.assertEqual(period_result(reopened, 1), period_result(ctx, 1))
        # Finalized weeks lock the scoring settings, and later roster changes never touch them.
        self.assertTrue(scoring_lock(ctx))
        before = copy.deepcopy(period_result(ctx, 1))
        ctx["league_rosters"]["Team A"]["players"] = []
        self.assertEqual(period_result(ctx, 1), before)
        pd.testing.assert_frame_equal(official_standings(ctx)[0], table)


class PointsSeasonAcceptance(RotoSeasonAcceptance):
    def test_full_roto_season(self):  # replaced by the points season below
        pass

    def test_full_points_season(self):
        season = _Season(self, points=True)
        r1, r2, r3 = season.play()
        self.assertEqual((r1["teams"]["Team A"]["points"], r2["teams"]["Team A"]["points"], r3["teams"]["Team A"]["points"]),
                         (19.0, 1.0, 23.0))
        self.assertEqual((r1["teams"]["Team B"]["points"], r2["teams"]["Team B"]["points"], r3["teams"]["Team B"]["points"]),
                         (17.0, 31.0, 0.0))
        self.assertEqual((r1["teams"]["Team C"]["points"], r2["teams"]["Team C"]["points"], r3["teams"]["Team C"]["points"]),
                         (17.0, 23.0, 7.0))
        table, weeks = official_standings(season.ctx())
        t = table.set_index("Team")
        self.assertEqual((t.at["Team A", "Total Points"], t.at["Team B", "Total Points"], t.at["Team C", "Total Points"]),
                         (43.0, 48.0, 47.0))
        self.assertEqual(list(table.sort_values("Rank")["Team"]), ["Team B", "Team C", "Team A"])
        self.assertEqual(t.at["Team A", "SO Points"], -28.0)
        self._saving_reopening_and_protection(season, table)


if __name__ == "__main__":
    unittest.main()
