"""Phase 3.2: rate statistics from components with the right playing-time basis, missing data as "no data",
and players matched by MLB id (hand-computed expected values)."""
from __future__ import annotations

import unittest
from unittest import mock

import pandas as pd

from fantasy_team_rates import team_rate, team_rate_detail, weighted_rate

# Aaron Judge 2024 (MLB official: .322 AVG, .458 OBP, .701 SLG, 1.159 OPS).
JUDGE_2024 = {"Player": "Aaron Judge", "AB": 559, "H": 180, "2B": 36, "3B": 1, "HR": 58, "BB": 133, "HBP": 9, "SF": 3}


class RateFromComponentsTests(unittest.TestCase):
    def test_single_player_matches_mlb_official_values(self):
        df = pd.DataFrame([JUDGE_2024])
        self.assertAlmostEqual(team_rate(df, "AVG"), 0.322, delta=0.001)
        self.assertAlmostEqual(team_rate(df, "OBP"), 0.458, delta=0.001)
        self.assertAlmostEqual(team_rate(df, "SLG"), 0.701, delta=0.001)
        self.assertAlmostEqual(team_rate(df, "OPS"), 1.159, delta=0.001)
        self.assertFalse(team_rate_detail(df, "OBP")["approx"])

    def test_team_obp_from_summed_parts_and_flagged_without_hbp_sf(self):
        df = pd.DataFrame([JUDGE_2024, {"Player": "Bench", "AB": 41, "H": 10, "2B": 2, "3B": 0, "HR": 1, "BB": 4,
                                         "HBP": 1, "SF": 1}])
        # (180+10 + 133+4 + 9+1) / (559+41 + 133+4 + 9+1 + 3+1) = 337 / 751
        self.assertAlmostEqual(team_rate(df, "OBP"), 337 / 751, places=6)
        self.assertAlmostEqual(team_rate(df, "AVG"), 190 / 600, places=6)  # not the mean of .322 and .244
        no_parts = df.drop(columns=["HBP", "SF"])
        self.assertTrue(team_rate_detail(no_parts, "OBP")["approx"])
        self.assertLess(team_rate(no_parts, "OBP"), team_rate(df, "OBP"))  # understated without HBP

    def test_projection_rates_use_the_right_playing_time(self):
        # A regular and a part-timer: AVG weighted by AB, OBP by PA, a player without a projection left out.
        df = pd.DataFrame([{"proj_BA": 0.250, "proj_OBP": 0.300, "proj_AB": 600, "proj_PA": 650},
                           {"proj_BA": 0.350, "proj_OBP": 0.450, "proj_AB": 100, "proj_PA": 150},
                           {"proj_BA": None, "proj_OBP": None, "proj_AB": None, "proj_PA": None}])
        self.assertAlmostEqual(weighted_rate(df, "proj_BA", "AVG"), (0.25 * 600 + 0.35 * 100) / 700, places=9)
        self.assertAlmostEqual(weighted_rate(df, "proj_OBP", "OBP"), (0.30 * 650 + 0.45 * 150) / 800, places=9)
        self.assertIsNone(weighted_rate(df.iloc[[2]], "proj_BA", "AVG"))

    def test_draft_needs_rate_is_weighted_not_a_plain_mean(self):
        from draft_needs import infer_hitter_category_need_levels

        roster = pd.DataFrame([{"proj_BA": 0.230, "proj_AB": 600, "proj_HR": 20},
                               {"proj_BA": 0.330, "proj_AB": 60, "proj_HR": 1}])
        pool = pd.DataFrame([{"proj_BA": 0.265, "proj_AB": 500, "proj_HR": 15}] * 10)
        labels = {d["label"] for d in infer_hitter_category_need_levels(roster, pool)}
        # Weighted AVG .239 is below .265 x 0.92; the plain mean .280 would have hidden the weakness.
        self.assertIn("AVG", labels)


class MissingDataAndIdentityTests(unittest.TestCase):
    def test_board_matched_by_id_jr_names_and_unmatched_listed(self):
        from team_category_standing import _team_value, split_teams_detail

        pool = pd.DataFrame([
            {"playerID": "muncyma01", "MLBAM ID": 571970.0, "fullName": "Max Muncy", "proj_HR": 30, "proj_AB": 500},
            {"playerID": "muncyma02", "MLBAM ID": 691777.0, "fullName": "Max Muncy", "proj_HR": 10, "proj_AB": 450},
            {"playerID": "wittbo02", "MLBAM ID": 677951.0, "fullName": "Bobby Witt", "proj_HR": 28, "proj_AB": 620},
            {"playerID": "x", "MLBAM ID": 1.0, "fullName": "Opponent", "proj_HR": 20, "proj_AB": 500},
            {"playerID": "nodata", "MLBAM ID": 2.0, "fullName": "No Data", "proj_HR": None, "proj_AB": None},
        ])
        board = pd.DataFrame([
            {"Team": "Joe", "Player": "Max Muncy", "MLBAM ID": 691777},   # the Athletics' Muncy only
            {"Team": "Joe", "Player": "Bobby Witt Jr."},                  # Jr. spelling, unique name
            {"Team": "Joe", "Player": "No Data"},
            {"Team": "Joe", "Player": "Max Muncy"},                       # no id: ambiguous, listed
            {"Team": "Sam", "Player": "Opponent"},
        ])
        mine, others, missing = split_teams_detail(board, pool, "Joe")
        self.assertEqual(sorted(mine["playerID"]), ["muncyma02", "nodata", "wittbo02"])
        self.assertEqual(missing, {"Joe": ["Max Muncy"]})
        self.assertEqual(list(others), ["Sam"])
        # Per-player HR over the players with a projection: (10 + 28) / 2, not / 3.
        self.assertAlmostEqual(_team_value(mine, "HR"), 19.0)

    def test_period_scoring_matches_by_mlb_id_and_flags_a_shared_name(self):
        from fantasy_season_results import _index_stats, _starter_line

        stats = pd.DataFrame([{"MLBAM ID": 571970, "Player": "Max Muncy", "HR": 3, "AB": 20, "H": 6},
                              {"MLBAM ID": 691777, "Player": "Max Muncy", "HR": 1, "AB": 18, "H": 4}])
        by_id, by_name = _index_stats(stats)
        ath = _starter_line({"player_name": "Max Muncy", "player_id": "muncyma02", "mlbam_id": "691777"}, by_id, by_name)
        self.assertEqual((ath["matched_by"], ath["HR"]), ("mlbam_id", 1.0))
        legacy = _starter_line({"player_name": "Max Muncy", "player_id": "muncyma01"}, by_id, by_name)
        self.assertEqual((legacy["matched_by"], legacy["HR"]), ("ambiguous_name", 0.0))

    def test_lineup_snapshot_records_the_mlb_id(self):
        from fantasy_season_ledger import build_lineup_snapshot

        roster = pd.DataFrame([{"Player": "Max Muncy", "playerID": "muncyma02", "MLBAM ID": 691777.0,
                                "Eligible Positions": "2B, 3B"}])
        snap = build_lineup_snapshot(team="Joe", slots=["3B"], slot_assignments={"3B": "Max Muncy"}, roster_df=roster)
        self.assertEqual(snap["starters"][0]["mlbam_id"], "691777")

    def test_mlb_season_feed_keeps_hbp_sf_pa(self):
        import mlb_hitter_stats as mhs

        payload = {"stats": [{"splits": [{"player": {"id": 592450, "fullName": "Aaron Judge",
                                                     "primaryPosition": {"abbreviation": "RF"}},
                                          "team": {"name": "New York Yankees"},
                                          "stat": {"atBats": 559, "hits": 180, "baseOnBalls": 133, "hitByPitch": 9,
                                                   "sacFlies": 3, "plateAppearances": 704, "homeRuns": 58}}]}]}
        resp = mock.Mock(); resp.json.return_value = payload; resp.raise_for_status.return_value = None
        with mock.patch("requests.get", return_value=resp):
            df = mhs.fetch_mlb_api_hitter_stats(2024)
        row = df.iloc[0]
        self.assertEqual((int(row["HBP"]), int(row["SF"]), int(row["PA"])), (9, 3, 704))
        self.assertAlmostEqual(team_rate(df, "OBP"), 0.458, delta=0.001)


# --- Phase 3.5: Points League ----------------------------------------------------------------------------------------
from datetime import datetime, timezone  # noqa: E402

_COMM = {"user_id": "local:qa", "acting_as": "owner"}
_AFTER = datetime(2026, 5, 1, 16, tzinfo=timezone.utc)
_IDS = {"Aaron Judge": 592450, "Juan Soto": 665742, "Cal Raleigh": 663728, "Adley Rutschman": 668939, "Bench Guy": 1}
_POINTS = {"HR": 4, "R": 1, "RBI": 1, "SB": 2, "BB": 1, "K": -1}


def _pstat(name, **c):
    row = {"MLBAM ID": _IDS[name], "Player": name}
    for comp in ("PA", "AB", "H", "2B", "3B", "HR", "R", "RBI", "SB", "BB", "HBP", "SF", "TB", "G", "SO", "CS"):
        row[comp] = c.get(comp, 0)
    return row


WEEK1_POINTS = pd.DataFrame([
    _pstat("Aaron Judge", AB=10, H=5, HR=2, R=3, RBI=4, BB=2, SO=3),
    _pstat("Cal Raleigh", AB=10, H=2, HR=1, R=1, RBI=2, SO=4),
    _pstat("Bench Guy", AB=10, H=6, HR=3, R=3, RBI=6, SO=1),       # on the bench: never counts
    _pstat("Juan Soto", AB=12, H=3, HR=1, R=2, RBI=1, BB=3, SO=2),
    _pstat("Adley Rutschman", AB=8, H=4, R=1, RBI=2, SO=1),
])


def _points_league(weights):
    from fantasy_season_ledger import build_lineup_snapshot, configure_season_calendar, save_period_lineup

    ctx = {"league_context_id": "archive:pts", "context_type": "real_league", "fantasy_format": "Points League",
           "scoring_settings": {"scoring_type": "Points League", **({"points_weights": weights} if weights else {})},
           "league_rosters": {"A": {"players": [{"player_name": n} for n in ("Aaron Judge", "Cal Raleigh", "Bench Guy")]},
                              "B": {"players": [{"player_name": n} for n in ("Juan Soto", "Adley Rutschman")]}}}
    assert configure_season_calendar(ctx, first_day="2026-04-06", period_count=3, allow_past_start=True)[0]
    for team, assign, names in (("A", {"C": "Cal Raleigh", "OF": "Aaron Judge"}, ["Aaron Judge", "Cal Raleigh", "Bench Guy"]),
                                ("B", {"C": "Adley Rutschman", "OF": "Juan Soto"}, ["Juan Soto", "Adley Rutschman"])):
        roster = pd.DataFrame([{"Player": n, "MLBAM ID": _IDS[n],
                                "Eligible Positions": "C" if n in ("Cal Raleigh", "Adley Rutschman") else "OF"}
                               for n in names])
        snap = build_lineup_snapshot(team=team, slots=["C", "OF"], slot_assignments=assign, roster_df=roster)
        assert save_period_lineup(ctx, number=1, team=team, snapshot=snap, actor=_COMM, is_commissioner=True, now=_AFTER, correction_reason="fixture: lineup recorded after the week")[0]
    return ctx


class PointsLeagueTests(unittest.TestCase):
    def test_week_scored_with_the_league_point_values_including_a_negative(self):
        from fantasy_season_results import finalize_period, official_standings, period_category_table

        ctx = _points_league(_POINTS)
        ok, err, _res = finalize_period(ctx, 1, stats_df=WEEK1_POINTS, actor=_COMM, is_commissioner=True, now=_AFTER)
        self.assertTrue(ok, err)
        table, weeks = official_standings(ctx)
        by = table.set_index("Team")
        # A: HR 3x4 + R 4 + RBI 6 + BB 2 - K 7 = 17 (Bench Guy excluded). B: HR 1x4 + R 3 + RBI 3 + BB 3 - K 3 = 10.
        self.assertEqual((by.at["A", "Total Points"], by.at["B", "Total Points"]), (17.0, 10.0))
        self.assertEqual((int(by.at["A", "Rank"]), int(by.at["B", "Rank"])), (1, 2))
        self.assertEqual((by.at["A", "HR Points"], by.at["A", "SO Points"]), (12.0, -7.0))
        self.assertEqual(weeks, [1])
        week = period_category_table(ctx, 1).set_index("Team")
        self.assertEqual(week.at["A", "Total Points"], 17.0)

    def test_finalized_week_keeps_its_point_values_after_a_settings_change(self):
        from fantasy_season_results import finalize_period, official_standings

        ctx = _points_league(_POINTS)
        self.assertTrue(finalize_period(ctx, 1, stats_df=WEEK1_POINTS, actor=_COMM, is_commissioner=True, now=_AFTER)[0])
        ctx["scoring_settings"]["points_weights"] = {"HR": 10, "R": 1, "RBI": 1, "SB": 2, "BB": 1, "K": -1}
        table, _ = official_standings(ctx)
        self.assertEqual(table.set_index("Team").at["A", "Total Points"], 17.0)

    def test_points_league_without_saved_values_is_not_scored_with_defaults(self):
        from fantasy_season_results import finalize_period

        ctx = _points_league(None)
        ok, err, res = finalize_period(ctx, 1, stats_df=WEEK1_POINTS, actor=_COMM, is_commissioner=True, now=_AFTER)
        self.assertFalse(ok)
        self.assertIsNone(res)
        self.assertIn("point", err.lower())

    def test_roster_snapshot_uses_league_point_values(self):
        from fantasy_standings_snapshot import score_current_roster_standings

        roster = pd.DataFrame([{"Team": "A", "Player": "x", "HR": 10, "R": 5, "RBI": 5, "SB": 1, "BB": 4, "SO": 20},
                               {"Team": "B", "Player": "y", "HR": 2, "R": 9, "RBI": 9, "SB": 0, "BB": 0, "SO": 2}])
        out = score_current_roster_standings(roster, "Points League", points_weights=_POINTS).set_index("Fantasy Team")
        self.assertEqual(out.at["A", "Estimated Points"], 10 * 4 + 5 + 5 + 2 + 4 - 20)   # 36
        self.assertEqual(out.at["B", "Estimated Points"], 2 * 4 + 9 + 9 + 0 + 0 - 2)     # 24
        self.assertEqual(out.at["A", "Points Basis"], "league point values")


# --- Owner verification 2026-12-24: team aggregation with very different playing time -----------------------------
THREE = pd.DataFrame([
    {"Player": "Regular", "AB": 600, "H": 180, "2B": 35, "3B": 2, "HR": 30, "BB": 80, "HBP": 10, "SF": 8},
    {"Player": "Walker", "AB": 150, "H": 30, "2B": 5, "3B": 0, "HR": 2, "BB": 40, "HBP": 1, "SF": 0},
    {"Player": "Plunked", "AB": 400, "H": 110, "2B": 20, "3B": 5, "HR": 15, "BB": 20, "HBP": 15, "SF": 6},
])
# By hand: AB 1150, H 320, 2B 60, 3B 7, HR 47, BB 140, HBP 26, SF 14; TB = 320 + 60 + 2x7 + 3x47 = 535.
T_AVG, T_SLG = 320 / 1150, 535 / 1150                      # .278261, .465217
T_OBP = (320 + 140 + 26) / (1150 + 140 + 26 + 14)          # 486 / 1330 = .365414
T_OPS = T_OBP + T_SLG                                      # .830631


class TeamAggregationTests(unittest.TestCase):
    def test_actual_team_rates_from_summed_components(self):
        self.assertAlmostEqual(team_rate(THREE, "AVG"), T_AVG, places=9)
        self.assertAlmostEqual(team_rate(THREE, "SLG"), T_SLG, places=9)
        self.assertAlmostEqual(team_rate(THREE, "OBP"), T_OBP, places=9)
        self.assertAlmostEqual(team_rate(THREE, "OPS"), T_OPS, places=9)
        self.assertAlmostEqual(T_OPS, 0.830631, places=6)

    def test_team_ops_is_not_a_weighted_mean_of_player_ops(self):
        pa = THREE["AB"] + THREE["BB"] + THREE["HBP"] + THREE["SF"]
        obp = (THREE["H"] + THREE["BB"] + THREE["HBP"]) / pa
        slg = (THREE["H"] + THREE["2B"] + 2 * THREE["3B"] + 3 * THREE["HR"]) / THREE["AB"]
        pa_weighted_ops = float(((obp + slg) * pa).sum() / pa.sum())
        self.assertAlmostEqual(pa_weighted_ops, 0.8283, places=4)  # the wrong method is visibly different
        self.assertGreater(abs(pa_weighted_ops - T_OPS), 0.002)
        # Projected pools carry per-player rates: OBP weighted by PA plus SLG weighted by AB gives the team ratios.
        proj = pd.DataFrame({"proj_OBP": obp, "proj_SLG": slg, "proj_OPS": obp + slg, "proj_AB": THREE["AB"],
                             "proj_PA": pa, "proj_BA": THREE["H"] / THREE["AB"]})
        self.assertAlmostEqual(weighted_rate(proj, "proj_OPS", "OPS"), T_OPS, places=9)
        self.assertAlmostEqual(weighted_rate(proj, "proj_OBP", "OBP"), T_OBP, places=9)
        self.assertAlmostEqual(weighted_rate(proj, "proj_BA", "AVG"), T_AVG, places=9)


class PointsVerificationTests(unittest.TestCase):
    def _finalize(self, weights):
        from fantasy_season_results import finalize_period, official_standings

        ctx = _points_league(weights)
        ok, err, res = finalize_period(ctx, 1, stats_df=WEEK1_POINTS, actor=_COMM, is_commissioner=True, now=_AFTER)
        self.assertTrue(ok, err)
        return ctx, res, official_standings(ctx)[0].set_index("Team")

    def test_scoring_configuration_changes_the_standings(self):
        _ctx, _res, base = self._finalize(_POINTS)
        _ctx, _res, harsh = self._finalize({**_POINTS, "K": -3})
        self.assertEqual(list(base.sort_values("Rank").index), ["A", "B"])
        # K -3: A = 12 + 4 + 6 + 2 - 21 = 3; B = 4 + 3 + 3 + 3 - 9 = 4 -> B leads.
        self.assertEqual((harsh.at["A", "Total Points"], harsh.at["B", "Total Points"]), (3.0, 4.0))
        self.assertEqual(list(harsh.sort_values("Rank").index), ["B", "A"])

    def test_bench_never_counts_and_the_week_keeps_its_lineup_record(self):
        from fantasy_season_results import official_standings, period_result

        ctx, res, table = self._finalize(_POINTS)
        self.assertEqual(res["teams"]["A"]["bench"], ["Bench Guy"])
        self.assertEqual(sorted(l["player_name"] for l in res["teams"]["A"]["starters"]), ["Aaron Judge", "Cal Raleigh"])
        # Later: Bench Guy moved into the active roster, settings changed, Judge traded away.
        ctx["league_rosters"]["A"]["players"] = [{"player_name": "Bench Guy"}]
        ctx["league_rosters"]["B"]["players"].append({"player_name": "Aaron Judge"})
        ctx["scoring_settings"]["points_weights"] = {"HR": 10}
        stored = period_result(ctx, 1)
        self.assertEqual(sorted(l["player_name"] for l in stored["teams"]["A"]["starters"]), ["Aaron Judge", "Cal Raleigh"])
        self.assertEqual(stored["scoring"]["weights"]["SO"], -1.0)
        self.assertEqual(official_standings(ctx)[0].set_index("Team").at["A", "Total Points"], 17.0)

    def test_missing_data_is_not_a_zero(self):
        from fantasy_season_results import compute_period_result

        ctx = _points_league(_POINTS)
        stats = WEEK1_POINTS[WEEK1_POINTS["Player"] != "Cal Raleigh"]     # Raleigh: no MLB games this week
        res = compute_period_result(ctx, 1, stats)
        self.assertEqual(res["teams"]["A"]["no_games"], ["Cal Raleigh"])
        self.assertEqual(res["teams"]["A"]["unmatched"], [])
        self.assertEqual(res["teams"]["B"]["no_games"], [])


class PointSettingsTests(unittest.TestCase):
    def test_strikeouts_and_caught_stealing_can_be_saved_negative(self):
        from league_official_settings import read_official_settings

        ctx = {"fantasy_format": "Points League",
               "scoring_settings": {"scoring_type": "Points League", "points_weights": {"HR": 4, "K": -1, "CS": -2}}}
        self.assertEqual(read_official_settings(ctx)["points_weights"], {"HR": 4.0, "SO": -1.0, "CS": -2.0})


if __name__ == "__main__":
    unittest.main()
