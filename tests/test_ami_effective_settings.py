"""AMI researches with the effective projection window and scoring (owner testing 2026-12-08, Parts 3 and 8).

The Draft Strategy page showed a 4-season window but AMI recommended "the last three seasons" and 2023–2025
candidates; the coach merged leaderboard/trend lists and treated the .260 floor loosely."""

from __future__ import annotations

import unittest
from unittest import mock

from ami_assistant import candidate_ranking as cr
from ami_assistant.engine import ask
from ami_assistant.settings_context import AmiSettings, ami_settings
from tests.test_ami_page_settings import DS

LEAGUE5_POINTS = AmiSettings(window=5, source="official", label="Robbins League (Active League)", league="Robbins League",
                             scoring_format="Points League", is_points=True, categories=(),
                             points={"HR": 4, "RBI": 1, "R": 1, "SB": 2, "H": 1})
LEAGUE3_ROTO = AmiSettings(window=3, source="official", label="Smith League (Active League)", league="Smith League",
                           scoring_format="5x5 Roto", categories=("R", "HR", "RBI", "SB", "AVG"))


class WindowFromSettings(unittest.TestCase):
    def test_app_draft_settings_window_is_used(self) -> None:
        s = {"draft_shared_settings": {"lookback_window": 4}}
        self.assertEqual((ami_settings(s).window, ami_settings(s).source), (4, "app"))

    def test_page_selector_alone_is_not_a_setting(self) -> None:
        self.assertEqual(ami_settings({"trend_lag": 5}).source, "default")

    def test_trends_setup_uses_the_four_season_window(self) -> None:
        s = {"draft_shared_settings": {"lookback_window": 4}}
        a = ask("What min filters should I use?", session_state=s, active_page="Draft Strategy Assistant", dataset=DS).answer
        self.assertIn("**4**", a)
        self.assertIn("2022–2025", a)
        self.assertIn("4-season", a)
        self.assertNotIn("last three seasons", a)

    def test_league_window_drives_leaderboard_years(self) -> None:
        with mock.patch("ami_assistant.settings_context.ami_settings", return_value=LEAGUE5_POINTS):
            a = ask("What settings should I use for my draft research?", session_state={}, active_page="Leaderboards",
                    dataset=DS).answer
        self.assertIn("2021–2025", a)
        self.assertIn("Robbins League", a)


class CandidateRanking(unittest.TestCase):
    def test_pooled_average_and_floor(self) -> None:
        tab = cr.season_table(DS, 3)
        pid = tab.index[0]
        y = DS.yearly[(DS.yearly["playerID"] == pid) & (DS.yearly["yearID"] >= 2023)]
        self.assertAlmostEqual(float(tab.loc[pid, "BA"]), y["H"].sum() / y["AB"].sum())
        r = cr.rank(DS, window=3, cats=["HR", "RBI", "BA"], floors={"BA": 0.270})
        self.assertTrue(all(row["BA"] >= 0.270 for row in r.rows))
        self.assertTrue(all(v < 0.270 for _n, _s, v in r.removed))

    def test_boundary_values_never_look_like_the_floor(self) -> None:
        self.assertEqual(cr.fmt_below(0.25996, 0.260), ".25996")
        self.assertEqual(cr.fmt_below(0.2597, 0.260), ".2597")
        self.assertEqual(cr.fmt_below(0.251, 0.260), ".251")

    def test_points_league_scores_points(self) -> None:
        r = cr.rank(DS, window=5, cats=["HR"], points={"HR": 4, "RBI": 1})
        pts = [row["points"] for row in r.rows]
        self.assertEqual(pts, sorted(pts, reverse=True))
        self.assertIn("pts/season", cr.lines(r))

    def test_reliability_labels(self) -> None:
        r = cr.rank(DS, window=5, cats=["HR", "RBI"], limit=40)
        self.assertTrue({row["type"] for row in r.rows} <= {"Established", "Emerging", "Part-time", "Small sample"})
        note = cr.method_note(r, source="the goal", floors={"BA": 0.26})
        self.assertIn("total hits ÷ total at-bats", note)
        self.assertIn("individual floor", note)

    def test_coach_answer_uses_league_window_and_points(self) -> None:
        with mock.patch("ami_assistant.settings_context.ami_settings", return_value=LEAGUE5_POINTS):
            a = ask("I want to build a balanced strategy with strong HR and RBI production without sacrificing batting "
                    "average.", session_state={}, active_page="Trend Value", dataset=DS).answer
        self.assertIn("2021–2025", a)
        self.assertIn("pts/season", a)
        self.assertIn("Points League", a)
        self.assertNotIn("Which categories does your league score", a)
        self.assertIn("last 5 seasons", a)


class WindowAndScoringQuestions(unittest.TestCase):
    """Follow-up 2026-12-08: window questions on Draft Strategy fell to the projections notice or "Which player?";
    a Points league without saved point values was researched by categories and asked for categories."""

    def _ask(self, q: str, s: dict) -> str:
        return ask(q, session_state=s, active_page="Draft Strategy Assistant", dataset=DS).answer

    def test_window_questions_answer_with_the_effective_window(self) -> None:
        s = {"draft_shared_settings": {"lookback_window": "4"}}
        for q in ("What projection window should I use?", "How many seasons should I use?",
                  "What lookback window should I use?"):
            a = self._ask(q, dict(s))
            self.assertIn("4 seasons (2022–2025)", a, q)
            self.assertIn("I haven't changed it", a, q)
            self.assertNotIn("ML Predictions", a, q)

    def test_window_question_without_settings_is_a_general_recommendation(self) -> None:
        a = self._ask("What projection window should I use?", {})
        self.assertIn("No projection window is set", a)

    def test_points_without_saved_values_uses_documented_defaults(self) -> None:
        s = {"draft_shared_settings": {"lookback_window": "4", "fantasy_format": "Points League"}}
        a = self._ask("Which scoring categories should I focus on?", s)
        self.assertIn("pts/season", a)
        self.assertIn("no point values are saved", a)
        self.assertIn("HR 4, SB 2", a)
        self.assertNotIn("Tell me your league's categories", a)
        self.assertNotIn("with your league's point values", a)

    def test_roto_draft_settings_are_not_asked_again(self) -> None:
        s = {"draft_shared_settings": {"lookback_window": "3", "fantasy_format": "5x5 Roto"}}
        a = self._ask("Which scoring categories should I focus on?", s)
        self.assertIn("5x5 Roto** (R, HR, RBI, SB, AVG)", a)
        self.assertNotIn("Tell me your league's categories", a)


if __name__ == "__main__":
    unittest.main()
