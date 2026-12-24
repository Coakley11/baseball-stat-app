"""Phase 3.4: earned standings come only from eligible saved starters inside the league's scoring periods
(hand-computed roto expectations; a mid-season start earns nothing before its first day)."""
from __future__ import annotations

import unittest
from datetime import date, datetime, timezone

import pandas as pd

from fantasy_season_ledger import build_lineup_snapshot, configure_season_calendar, get_season_ledger, list_periods, save_period_lineup
from fantasy_season_results import finalize_period, flagged_starters, official_standings

COMM = {"user_id": "local:qa", "acting_as": "owner"}
NOW = datetime(2026, 12, 24, 16, tzinfo=timezone.utc)
POS = {"Aaron Judge": "OF", "Juan Soto": "OF", "Cal Raleigh": "C", "Adley Rutschman": "C"}
IDS = {"Aaron Judge": 592450, "Juan Soto": 665742, "Cal Raleigh": 663728, "Adley Rutschman": 668939}


def _league(first_day="2026-07-06", weeks=2):
    ctx = {"league_context_id": "archive:mid", "context_type": "real_league", "fantasy_format": "5x5 Roto",
           "league_rosters": {"A": {"players": [{"player_name": n} for n in ("Aaron Judge", "Cal Raleigh")]},
                              "B": {"players": [{"player_name": n} for n in ("Juan Soto", "Adley Rutschman")]}}}
    ok, err = configure_season_calendar(ctx, first_day=first_day, period_count=weeks, allow_past_start=True, now=NOW)
    assert ok, err
    return ctx


def _lineup(ctx, week, team, assign):
    roster = pd.DataFrame([{"Player": n, "MLBAM ID": IDS[n], "Primary Position": POS[n], "Eligible Positions": POS[n]}
                           for n in assign.values()])
    snap = build_lineup_snapshot(team=team, slots=list(assign), slot_assignments=assign, roster_df=roster)
    ok, err = save_period_lineup(ctx, number=week, team=team, snapshot=snap, actor=COMM, is_commissioner=True, now=NOW, correction_reason="fixture: lineup recorded after the week")
    assert ok, err


def _stat(name, **c):
    row = {"MLBAM ID": IDS[name], "Player": name}
    for comp in ("PA", "AB", "H", "2B", "3B", "HR", "R", "RBI", "SB", "BB", "HBP", "SF", "TB", "G", "SO", "CS"):
        row[comp] = c.get(comp, 0)
    return row


W1 = pd.DataFrame([_stat("Aaron Judge", AB=10, H=4, HR=2, R=3, RBI=5, SB=0),
                   _stat("Cal Raleigh", AB=10, H=2, HR=1, R=1, RBI=1, SB=1),
                   _stat("Juan Soto", AB=10, H=5, HR=1, R=4, RBI=2, SB=1),
                   _stat("Adley Rutschman", AB=10, H=3, HR=0, R=1, RBI=4, SB=0)])
W2 = pd.DataFrame([_stat("Aaron Judge", AB=10, H=1, HR=0, R=0, RBI=0, SB=2),
                   _stat("Cal Raleigh", AB=10, H=2, HR=2, R=2, RBI=3, SB=0),
                   _stat("Juan Soto", AB=10, H=2, HR=0, R=1, RBI=1, SB=0),
                   _stat("Adley Rutschman", AB=10, H=2, HR=1, R=1, RBI=2, SB=0)])


class ScoringStartTests(unittest.TestCase):
    def test_a_past_first_day_needs_an_explicit_choice(self):
        ctx = {"league_context_id": "archive:x", "league_rosters": {"A": {"players": []}}}
        ok, err = configure_season_calendar(ctx, first_day="2026-07-06", period_count=2, now=NOW)
        self.assertFalse(ok)
        self.assertIn("before today", err)
        ok, _ = configure_season_calendar(ctx, first_day=date(2026, 12, 28), period_count=2, now=NOW)
        self.assertTrue(ok)
        self.assertEqual(get_season_ledger(ctx)["calendar"]["scoring_start"], "2026-12-28")
        self.assertFalse(get_season_ledger(ctx)["calendar"]["past_start_confirmed"])

    def test_mid_season_league_periods_never_reach_before_the_start(self):
        ctx = _league("2026-07-06", weeks=3)
        cal = get_season_ledger(ctx)["calendar"]
        self.assertEqual((cal["scoring_start"], cal["past_start_confirmed"]), ("2026-07-06", True))
        self.assertTrue(all(p["start"] >= "2026-07-06" for p in list_periods(ctx)))
        self.assertEqual(list_periods(ctx)[0]["start"], "2026-07-06")


class EarnedRotoStandingsTests(unittest.TestCase):
    def test_two_weeks_hand_computed(self):
        ctx = _league()
        for week in (1, 2):
            _lineup(ctx, week, "A", {"OF": "Aaron Judge", "C": "Cal Raleigh"})
            _lineup(ctx, week, "B", {"OF": "Juan Soto", "C": "Adley Rutschman"})
        self.assertTrue(finalize_period(ctx, 1, stats_df=W1, actor=COMM, is_commissioner=True, now=NOW)[0])
        self.assertTrue(finalize_period(ctx, 2, stats_df=W2, actor=COMM, is_commissioner=True, now=NOW)[0])
        t = official_standings(ctx)[0].set_index("Team")
        # Season totals: A HR 5, R 6, RBI 9, SB 3, AVG 9/40 = .225; B HR 2, R 7, RBI 9, SB 1, AVG 12/40 = .300.
        self.assertEqual((t.at["A", "HR"], t.at["A", "R"], t.at["A", "RBI"], t.at["A", "SB"]), (5, 6, 9, 3))
        self.assertAlmostEqual(t.at["A", "AVG"], 9 / 40)
        self.assertAlmostEqual(t.at["B", "AVG"], 12 / 40)
        # Roto (2 teams): HR A 2/B 1; R A 1/B 2; RBI tied 1.5 each; SB A 2/B 1; AVG A 1/B 2 -> A 7.5, B 7.5, tied.
        self.assertEqual((t.at["A", "RBI Points"], t.at["B", "RBI Points"]), (1.5, 1.5))
        self.assertEqual((t.at["A", "Total Points"], t.at["B", "Total Points"]), (7.5, 7.5))
        self.assertEqual((int(t.at["A", "Rank"]), int(t.at["B", "Rank"])), (1, 1))


class EligibleStartersTests(unittest.TestCase):
    def test_ineligible_starter_is_flagged_before_finalize(self):
        ctx = _league()
        _lineup(ctx, 1, "A", {"OF": "Aaron Judge", "C": "Cal Raleigh"})
        # Rutschman (C only) saved at OF: not eligible there.
        roster = pd.DataFrame([{"Player": n, "MLBAM ID": IDS[n], "Primary Position": POS[n], "Eligible Positions": POS[n]}
                               for n in ("Juan Soto", "Adley Rutschman")])
        snap = build_lineup_snapshot(team="B", slots=["OF", "C"],
                                     slot_assignments={"OF": "Adley Rutschman", "C": "Juan Soto"}, roster_df=roster)
        self.assertTrue(save_period_lineup(ctx, number=1, team="B", snapshot=snap, actor=COMM, is_commissioner=True, now=NOW, correction_reason="fixture: lineup recorded after the week")[0])
        flags = flagged_starters(ctx, 1)
        self.assertEqual(sorted((f["player_name"], f["slot"]) for f in flags), [("Adley Rutschman", "OF"), ("Juan Soto", "C")])
        ok, err, _ = finalize_period(ctx, 1, stats_df=W1, actor=COMM, is_commissioner=True, now=NOW)
        self.assertFalse(ok)
        self.assertIn("Adley Rutschman at OF", err)
        ok, err, res = finalize_period(ctx, 1, stats_df=W1, actor=COMM, is_commissioner=True, now=NOW,
                                       accept_flagged_starters=True)
        self.assertTrue(ok, err)
        self.assertEqual(len(res["flagged_starters"]), 2)


if __name__ == "__main__":
    unittest.main()
