"""Simulated Next Pick: roster from the authoritative context, correct category math, gaps reported.

Owner QA bug: the panel showed Cal Raleigh and Pete Alonso (a stale Draft Room board) instead of
the user's actual roster (Salvador Perez, Matt Olson), zero team baselines and blank positions.
"""

from __future__ import annotations

import ast
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import simulated_next_pick as snp  # noqa: E402


def _pool() -> pd.DataFrame:
    return pd.DataFrame([
        {"fullName": "Salvador Perez", "Primary Position": "C", "proj_HR": 24.0, "proj_RBI": 85.0,
         "proj_R": 60.0, "proj_SB": 0.0, "proj_BA": 0.250, "proj_AB": 500.0, "proj_PA": 540.0,
         "proj_OBP": 0.290, "proj_OPS": 0.720, "Projection Source": "baseline"},
        {"fullName": "Matt Olson", "Primary Position": "1B", "proj_HR": 32.0, "proj_RBI": 100.0,
         "proj_R": 95.0, "proj_SB": 1.0, "proj_BA": 0.260, "proj_AB": 580.0, "proj_PA": 660.0,
         "proj_OBP": 0.350, "proj_OPS": 0.830, "Projection Source": "baseline"},
        {"fullName": "Cal Raleigh", "Primary Position": "C", "proj_HR": 40.0, "proj_RBI": 95.0,
         "proj_R": 85.0, "proj_SB": 4.0, "proj_BA": 0.230, "proj_AB": 540.0, "proj_PA": 610.0,
         "proj_OBP": 0.320, "proj_OPS": 0.800, "Projection Source": "baseline"},
        {"fullName": "Pete Alonso", "Primary Position": "1B", "proj_HR": 35.0, "proj_RBI": 105.0,
         "proj_R": 85.0, "proj_SB": 2.0, "proj_BA": 0.245, "proj_AB": 590.0, "proj_PA": 660.0,
         "proj_OBP": 0.320, "proj_OPS": 0.790, "Projection Source": "baseline"},
        {"fullName": "Bobby Witt Jr.", "primaryPos": "SS", "proj_HR": 30.0, "proj_RBI": 95.0,
         "proj_R": 115.0, "proj_SB": 35.0, "proj_BA": 0.300, "proj_AB": 640.0, "proj_PA": 700.0,
         "proj_OBP": 0.355, "proj_OPS": 0.880, "Projection Source": "baseline"},
    ])


def _league_context(team: str = "Diamond Kings") -> dict:
    return {
        "league_context_id": "lc1",
        "my_team_name": team,
        "fantasy_format": "5x5 Roto",
        "scoring_settings": {"hitter_categories": ["HR", "RBI", "R", "SB", "AVG", "OBP"]},
        "league_rosters": {
            team: {"team_name": team, "is_user_team": True, "players": [
                {"player_name": "Salvador Perez", "positions": ["C"], "source_row": {}},
                {"player_name": "Matt Olson", "positions": [], "source_row": {}},
            ]},
            "Rival": {"team_name": "Rival", "is_user_team": False, "players": [
                {"player_name": "Cal Raleigh", "positions": ["C"], "source_row": {}},
                {"player_name": "Pete Alonso", "positions": ["1B"], "source_row": {}},
            ]},
        },
    }


def _cat(result: snp.SimulatedPickResult, key: str) -> snp.CategoryImpact:
    return next(c for c in result.categories if c.category == key)


class PureComputationTests(unittest.TestCase):
    def _run(self, **kw):
        team, players = snp.roster_players_from_league_context(_league_context())
        args = dict(team_name=team, roster_players=players, candidate_name="Bobby Witt Jr.",
                    projection_pool=_pool(), hitting_categories=("HR", "RBI", "R", "SB", "AVG", "OPS"))
        args.update(kw)
        return snp.compute_simulated_next_pick(**args)

    def test_salvador_perez_and_matt_olson_baseline(self):
        res = self._run()
        current = res.current_roster_frame()
        self.assertEqual(current["Player"].tolist(), ["Salvador Perez", "Matt Olson"])
        self.assertNotIn("Cal Raleigh", res.roster_frame()["Player"].tolist())
        hr = _cat(res, "HR")
        self.assertEqual(hr.current, 56.0)
        self.assertEqual(hr.player, 30.0)
        self.assertEqual(hr.resulting, 86.0)
        self.assertEqual(hr.change, 30.0)
        self.assertEqual(hr.status, snp.STATUS_COMPLETE)
        self.assertEqual(_cat(res, "R").current, 155.0)
        self.assertEqual(res.unmatched_players, [])

    def test_positions_present_from_best_field(self):
        res = self._run()
        frame = res.roster_frame()
        self.assertEqual(frame["Position"].tolist(), ["C", "1B", "SS"])  # league, pool Primary Position, pool primaryPos
        self.assertTrue(frame["Player"].iloc[-1].endswith("(Simulated Next Pick)"))

    def test_unknown_position_is_labelled_not_blank(self):
        res = self._run(roster_players=[{"player_name": "Nobody Known", "positions": []}])
        self.assertEqual(res.roster[0].position, snp.UNKNOWN_POSITION)

    def test_avg_is_ab_weighted(self):
        res = self._run()
        avg = _cat(res, "AVG")
        expected_before = (0.250 * 500 + 0.260 * 580) / (500 + 580)
        expected_after = (0.250 * 500 + 0.260 * 580 + 0.300 * 640) / (500 + 580 + 640)
        self.assertAlmostEqual(avg.current, expected_before, places=9)
        self.assertAlmostEqual(avg.resulting, expected_after, places=9)
        self.assertAlmostEqual(avg.change, expected_after - expected_before, places=9)
        self.assertNotAlmostEqual(avg.current, (0.250 + 0.260) / 2, places=6)  # not a plain mean
        self.assertIn("AB-weighted", avg.method)

    def test_two_hitters_with_very_different_ab(self):
        pool = pd.DataFrame([
            {"fullName": "Full Timer", "Primary Position": "OF", "proj_BA": 0.300, "proj_AB": 600.0},
            {"fullName": "Part Timer", "Primary Position": "OF", "proj_BA": 0.200, "proj_AB": 100.0},
            {"fullName": "Pick", "Primary Position": "OF", "proj_BA": 0.250, "proj_AB": 300.0},
        ])
        res = snp.compute_simulated_next_pick(
            team_name="T", roster_players=[{"player_name": "Full Timer"}, {"player_name": "Part Timer"}],
            candidate_name="Pick", projection_pool=pool, hitting_categories=("AVG",))
        avg = _cat(res, "AVG")
        self.assertAlmostEqual(avg.current, (180 + 20) / 700, places=9)  # H/AB = 200/700, not 0.250
        self.assertAlmostEqual(avg.resulting, (180 + 20 + 75) / 1000, places=9)

    def test_obp_uses_pa_weights_when_components_missing(self):
        res = self._run(hitting_categories=("OBP",))
        obp = _cat(res, "OBP")
        self.assertAlmostEqual(obp.current, (0.290 * 540 + 0.350 * 660) / 1200, places=9)
        self.assertIn("PA-weighted", obp.method)

    def test_obp_from_components(self):
        pool = pd.DataFrame([
            {"fullName": "A", "Primary Position": "C", "H": 100, "BB": 50, "HBP": 5, "AB": 400, "SF": 5},
            {"fullName": "B", "Primary Position": "1B", "H": 150, "BB": 60, "HBP": 2, "AB": 550, "SF": 8},
        ])
        res = snp.compute_simulated_next_pick(
            team_name="T", roster_players=[{"player_name": "A"}], candidate_name="B",
            projection_pool=pool, hitting_categories=("OBP",))
        obp = _cat(res, "OBP")
        self.assertAlmostEqual(obp.current, 155 / 460, places=9)
        self.assertAlmostEqual(obp.resulting, (155 + 212) / (460 + 620), places=9)

    def test_rate_without_weights_is_insufficient_not_averaged(self):
        pool = _pool().drop(columns=["proj_AB", "proj_PA"])
        res = self._run(projection_pool=pool)
        for key in ("AVG", "OPS"):
            c = _cat(res, key)
            self.assertEqual(c.status, snp.STATUS_INSUFFICIENT)
            self.assertIsNone(c.current)
            self.assertIsNone(c.resulting)
            self.assertIn("weights are missing", c.note)

    def test_pitching_era_whip_ip_weighted(self):
        pool = pd.DataFrame([
            {"fullName": "Ace", "Primary Position": "SP", "proj_ERA": 2.50, "proj_WHIP": 1.00, "proj_IP": 200.0,
             "proj_W": 15.0},
            {"fullName": "Swingman", "Primary Position": "RP", "proj_ERA": 5.00, "proj_WHIP": 1.50, "proj_IP": 50.0,
             "proj_W": 3.0},
            {"fullName": "Arm", "Primary Position": "SP", "proj_ERA": 4.00, "proj_WHIP": 1.20, "proj_IP": 150.0,
             "proj_W": 10.0},
        ])
        res = snp.compute_simulated_next_pick(
            team_name="T", roster_players=[{"player_name": "Ace"}, {"player_name": "Swingman"}],
            candidate_name="Arm", projection_pool=pool, hitting_categories=(),
            pitching_categories=("W", "ERA", "WHIP"))
        era, whip, w = _cat(res, "ERA"), _cat(res, "WHIP"), _cat(res, "W")
        # 9*ER/IP: ER = 55.56 + 27.78 over 250 IP -> 3.00 (a plain mean would say 3.75).
        self.assertAlmostEqual(era.current, (2.5 * 200 + 5.0 * 50) / 250, places=9)
        self.assertAlmostEqual(era.resulting, (2.5 * 200 + 5.0 * 50 + 4.0 * 150) / 400, places=9)
        self.assertAlmostEqual(whip.current, (1.0 * 200 + 1.5 * 50) / 250, places=9)
        self.assertTrue(era.lower_is_better and whip.lower_is_better)
        self.assertEqual(w.current, 18.0)
        self.assertEqual(w.resulting, 28.0)

    def test_era_from_components(self):
        pool = pd.DataFrame([
            {"fullName": "Ace", "Primary Position": "SP", "ER": 50, "IP": 180},
            {"fullName": "Arm", "Primary Position": "SP", "ER": 40, "IP": 120},
        ])
        res = snp.compute_simulated_next_pick(
            team_name="T", roster_players=[{"player_name": "Ace"}], candidate_name="Arm",
            projection_pool=pool, hitting_categories=(), pitching_categories=("ERA",))
        self.assertAlmostEqual(_cat(res, "ERA").resulting, 9 * 90 / 300, places=9)

    def test_hitter_pick_does_not_touch_pitching(self):
        pool = pd.concat([_pool(), pd.DataFrame([
            {"fullName": "Ace", "Primary Position": "SP", "proj_ERA": 3.0, "proj_IP": 180.0}])], ignore_index=True)
        res = self._run(projection_pool=pool, roster_players=[{"player_name": "Ace"}, {"player_name": "Matt Olson"}],
                        hitting_categories=("HR",), pitching_categories=("ERA",))
        era = _cat(res, "ERA")
        self.assertEqual(era.change, 0.0)
        self.assertAlmostEqual(era.resulting, 3.0)
        self.assertEqual(_cat(res, "HR").current, 32.0)  # the pitcher is not a missing hitter

    def test_missing_projections_reported_not_zeroed(self):
        team, players = snp.roster_players_from_league_context(_league_context())
        players.append({"player_name": "Ghost Prospect", "positions": ["OF"]})
        res = self._run(roster_players=players)
        self.assertEqual(res.unmatched_players, ["Ghost Prospect"])
        hr = _cat(res, "HR")
        self.assertEqual(hr.status, snp.STATUS_PARTIAL)
        self.assertIn("Ghost Prospect", hr.missing_players)
        self.assertTrue(any("Ghost Prospect" in w for w in res.warnings))
        self.assertIn("HR", res.missing_stats())

    def test_nobody_matched_is_insufficient_never_zero(self):
        res = self._run(projection_pool=pd.DataFrame(columns=_pool().columns))
        hr = _cat(res, "HR")
        self.assertEqual(hr.status, snp.STATUS_INSUFFICIENT)
        self.assertIsNone(hr.current)
        self.assertEqual(sorted(res.unmatched_players), ["Matt Olson", "Salvador Perez"])

    def test_missing_stat_column_reported(self):
        res = self._run(hitting_categories=("HR", "TB"))
        tb = _cat(res, "TB")
        self.assertEqual(tb.status, snp.STATUS_INSUFFICIENT)
        self.assertIn("no TB column", tb.note)
        self.assertIsNone(tb.current)

    def test_unmatched_candidate_makes_categories_insufficient(self):
        res = self._run(candidate_name="Unknown Rookie")
        self.assertFalse(res.candidate_matched)
        hr = _cat(res, "HR")
        self.assertEqual(hr.status, snp.STATUS_INSUFFICIENT)
        self.assertIsNone(hr.change)
        self.assertEqual(hr.current, 56.0)

    def test_name_matching_ignores_accents(self):
        pool = _pool()
        pool.loc[pool["fullName"].eq("Bobby Witt Jr."), "fullName"] = "Bobby Witt"
        res = self._run(projection_pool=pool, candidate_name="Bobby Witt Jr.")
        self.assertTrue(res.candidate_matched)

    def test_league_categories_used_and_labelled(self):
        hit, pitch, label = snp.resolve_scoring_categories(_league_context())
        self.assertEqual(hit, ("HR", "RBI", "R", "SB", "AVG", "OBP"))
        self.assertEqual(pitch, ())
        self.assertEqual(label, "League scoring settings")
        ctx = _league_context()
        ctx["scoring_settings"] = {"hitter_categories": ["HR", "BA"], "pitcher_categories": ["ERA", "S", "SO"]}
        hit, pitch, _ = snp.resolve_scoring_categories(ctx)
        self.assertEqual(hit, ("HR", "AVG"))
        self.assertEqual(pitch, ("ERA", "SV", "K"))

    def test_league_format_categories_when_no_explicit_settings(self):
        ctx = {"fantasy_format": "5x5 Roto"}
        hit, pitch, label = snp.resolve_scoring_categories(
            ctx, format_categories_fn=lambda c: ("HR", "RBI", "R", "SB", "AVG", "W", "ERA"))
        self.assertEqual(hit, ("HR", "RBI", "R", "SB", "AVG"))
        self.assertEqual(pitch, ("W", "ERA"))
        self.assertIn("5x5 Roto", label)

    def test_default_categories_labelled(self):
        hit, pitch, label = snp.resolve_scoring_categories(None)
        self.assertEqual(hit, snp.DEFAULT_HITTING_CATEGORIES)
        self.assertIn("Default", label)

    def test_projection_source_labels(self):
        res = self._run()
        self.assertEqual(res.projection_source, "baseline")
        bare = self._run(projection_pool=_pool().drop(columns=["Projection Source"]))
        self.assertEqual(bare.projection_source, snp.SOURCE_NOT_SPECIFIED)
        explicit = self._run(projection_source="Steamer 2027", projection_horizon="Rest of season")
        self.assertEqual((explicit.projection_source, explicit.projection_horizon), ("Steamer 2027", "Rest of season"))

    def test_candidate_already_on_roster_adds_nothing(self):
        res = self._run(candidate_name="Matt Olson")
        hr = _cat(res, "HR")
        self.assertEqual(hr.resulting, hr.current)
        self.assertEqual(len(res.roster), 2)
        self.assertTrue(any("already on" in w for w in res.warnings))

    def test_impact_frame_columns(self):
        frame = self._run().impact_frame()
        self.assertEqual(list(frame.columns), ["Category", "Group", "Current team", "Proposed player",
                                               "Resulting team", "Change", "Status", "Method"])


# ── Streamlit glue: the roster must come from the authoritative context ─────

APP_SRC = ROOT / "streamlit_app.py"
_GLUE = (
    "_simulated_pick_roster_source",
    "has_draft_room_context",
    "_simulated_pick_projection_description",
    "build_simulated_draft_impact",
    "draft_simulation_summary",
    "build_draft_simulation_result",
)


def _load_glue(ns: dict) -> dict:
    tree = ast.parse(APP_SRC.read_text(encoding="utf-8"))
    nodes = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in _GLUE]
    assert {n.name for n in nodes} == set(_GLUE), {n.name for n in nodes}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(APP_SRC), "exec"), ns)
    return ns


class _Source:
    def __init__(self, kind: str, label: str = ""):
        self.kind = kind
        self.label = label


class GlueTests(unittest.TestCase):
    def setUp(self):
        # Stale runtime board: the old code read the roster from here.
        self.session = {
            "draft_room_table": pd.DataFrame([
                {"Round": 1, "Pick": 1, "Team": "Diamond Kings", "Player": "Cal Raleigh"},
                {"Round": 2, "Pick": 2, "Team": "Diamond Kings", "Player": "Pete Alonso"},
            ]),
            "room_your_team": "Diamond Kings",
        }
        self.board_calls: list = []
        st = types.SimpleNamespace(session_state=self.session)
        from player_name_normalization import normalize_player_name_for_merge

        self.ns = _load_glue({
            "st": st,
            "pd": pd,
            "year_max": 2025,
            "_NO_DRAFT_CONTEXT_MSG": "Start or load a draft first to simulate this pick.",
            "normalize_player_name_for_merge": normalize_player_name_for_merge,
            "default_draft_simulation_lookup": _pool,
            "_draft_projection_session_kwargs": lambda: {
                "draft_window": 3, "projection_style": "Balanced", "use_ml_blend": False, "ml_blend_weight": 0.12},
            "simulate_drafting_player": lambda p, t: (self.board_calls.append((p, t)) or pd.DataFrame(), "board msg"),
        })

    def _patch(self, kind: str, context):
        import fantasy_context_source as fcs
        import fantasy_league_context as flc

        return [
            mock.patch.object(fcs, "resolve_fantasy_context_source", return_value=_Source(kind, "Active League: Home")),
            mock.patch.object(fcs, "_context_team_name", return_value=(context or {}).get("my_team_name", "")),
            mock.patch.object(flc, "get_active_league_context", return_value=context),
        ]

    def _run(self, kind: str, context, team_arg="Team 1"):
        patches = self._patch(kind, context)
        for p in patches:
            p.start()
        try:
            return self.ns["build_draft_simulation_result"]("Bobby Witt Jr.", team_arg, None, "fullName")
        finally:
            for p in patches:
                p.stop()

    def test_active_league_roster_not_stale_board(self):
        result = self._run("active_draft", _league_context())
        self.assertFalse(result.get("no_context"))
        self.assertEqual(result["team"], "Diamond Kings")
        players = result["current_roster"]["Player"].tolist()
        self.assertEqual(players, ["Salvador Perez", "Matt Olson"])
        self.assertNotIn("Cal Raleigh", result["roster"]["Player"].tolist())
        self.assertNotIn("Pete Alonso", result["roster"]["Player"].tolist())
        impact = result["impact"].set_index("Category")
        self.assertEqual(impact.loc["HR", "Current team"], 56.0)  # not zero
        self.assertIn("OBP", impact.index)  # league categories, not the hard-coded six
        self.assertNotIn("OPS", impact.index)
        self.assertEqual(result["current_roster"]["Position"].tolist(), ["C", "1B"])
        self.assertEqual(result["sim"].category_source, "League scoring settings")
        self.assertIn("3-season window through 2025", result["sim"].projection_source)
        self.assertEqual(self.board_calls, [], "a saved league never writes the runtime board")

    def test_simulator_override_uses_mock_board_team(self):
        ctx = _league_context("Mock Team 3")
        result = self._run("simulator_board", ctx)
        self.assertEqual(result["team"], "Mock Team 3")
        self.assertEqual(self.board_calls, [("Bobby Witt Jr.", "Mock Team 3")])
        self.assertEqual(result["current_roster"]["Player"].tolist(), ["Salvador Perez", "Matt Olson"])

    def test_no_context_does_not_fall_back_to_board(self):
        result = self._run("generic", None)
        self.assertTrue(result.get("no_context"))
        self.assertEqual(self.board_calls, [])

    def test_player_owned_elsewhere_is_flagged(self):
        patches = self._patch("active_draft", _league_context())
        for p in patches:
            p.start()
        try:
            result = self.ns["build_draft_simulation_result"]("Cal Raleigh", "Team 1", None, "fullName")
        finally:
            for p in patches:
                p.stop()
        self.assertIn("already rostered by Rival", result["message"])


if __name__ == "__main__":
    unittest.main()
