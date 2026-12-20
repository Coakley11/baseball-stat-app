"""Page-settings advice (owner mobile testing 2026-12-07): on Trend Value with Lindor, last 4 seasons, OPS and the
strategy "Good balanced lineup", "What min filters should I use?" got generic Judge/Soto suggestions.

The fix is general: a settings question = an advice cue + a control concept of the current page; the answer
comes from the page's control contract, its current values, the app's data and the selected strategy."""

from __future__ import annotations

import random
import unittest

import pandas as pd

from ami_assistant.data import dataset_from_yearly
from ami_assistant.engine import ask
from ami_assistant.page_advisor import (PAGE_SETTINGS, detect_topics, is_settings_question, suggest_thresholds,
                                        window_pool)
from ami_assistant.page_contract import CONTRACTS, contract_for, current_values
from ami_assistant.strategy_context import StrategyProfile, strategy_profile


def _yearly() -> pd.DataFrame:
    rng = random.Random(7)
    rows = []
    names = ["Francisco Lindor", "Elly De La Cruz", "Aaron Judge", "Juan Soto", "Mookie Betts"] + [
        f"Hitter Number{i}" for i in range(80)]
    for i, name in enumerate(names):
        regular = i < 45
        for year in range(2019, 2026):
            if name == "Elly De La Cruz" and year < 2023:
                continue
            g = rng.randint(120, 160) if regular else rng.randint(5, 60)
            ab = int(g * rng.uniform(3.4, 4.0))
            h = int(ab * rng.uniform(0.21, 0.31))
            rows.append({"playerID": f"p{i:03d}", "fullName": name, "yearID": year, "G": g, "AB": ab, "H": h,
                         "HR": rng.randint(0, 40), "RBI": rng.randint(10, 110), "R": rng.randint(10, 110),
                         "SB": rng.randint(0, 40), "BB": rng.randint(5, 90), "HBP": 3, "SF": 4,
                         "2B": rng.randint(5, 40), "3B": rng.randint(0, 6), "careerPrimaryPos": "SS"})
    return pd.DataFrame(rows)


DS = dataset_from_yearly(_yearly(), source="test")

STRATEGY_SESSION = {
    "_draft_strategy_open_id": "s1",
    "selected_draft_strategy_id": "s1",
    "_draft_strategy_work": {"s1": {"strategy": {"name": "Good balanced lineup", "approach": "balanced",
                                                 "preferences": {"category_priorities": ["AVG", "HR", "RBI"]}}}},
}


def _trend_session(**extra) -> dict:
    return {"single_trend_dashboard_player": "Francisco Lindor", "trend_lag": 4, "trend_min_g": 50,
            "trend_sort_col": "OPS Δ", **STRATEGY_SESSION, **extra}


class SettingsQuestionDetection(unittest.TestCase):
    def test_owner_phrasings_on_trend_value_are_settings_questions(self) -> None:
        for q in ("What min filters should I use?", "What minimum filters should I use?", "What minimum PA should I use?",
                  "Should I increase this minimum?", "What settings would you recommend?",
                  "Should I use three or four seasons?", "What filters make sense for my strategy?",
                  "How should I set this up?", "Is this enough data?", "Should I use a larger sample?",
                  "What should I change here?", "What min filters?"):
            self.assertTrue(is_settings_question(q, "Trend Value"), q)

    def test_research_and_draft_questions_are_not(self) -> None:
        for q in ("How has Lindor's OPS changed over four seasons?", "Who should I draft next?",
                  "Which positions should I prioritize?", "Compare Lindor and Elly De La Cruz",
                  "Should I take a catcher now or wait?", "Does Lindor fit my strategy?"):
            self.assertFalse(is_settings_question(q, "Trend Value"), q)

    def test_pages_without_a_contract_never_intercept(self) -> None:
        self.assertFalse(is_settings_question("What settings would you recommend?", "Live Draft Room"))
        self.assertFalse(is_settings_question("What min filters should I use?", "Home"))

    def test_topics(self) -> None:
        self.assertIn("window", detect_topics("Should I use three or four seasons?"))
        self.assertIn("min_games", detect_topics("Is this enough data?"))
        self.assertIn("weights", detect_topics("Should I increase the trend weight?"))


class ContractReadsOnlyItsKeys(unittest.TestCase):
    def test_current_values_and_defaults(self) -> None:
        c = contract_for("Trend Value")
        now = current_values({"trend_lag": 4, "trend_min_g": 100, "trend_AB_min": 800, "trend_BA_min": 0.26,
                              "secret_token": "x"}, c)
        self.assertEqual(now["window"], 4)
        self.assertEqual(now["min_games"], 100)
        self.assertEqual(now["stat_min"], {"AB": 800.0, "BA": 0.26})
        self.assertEqual(current_values({}, c)["min_games"], 50)  # page default

    def test_contract_only_names_real_controls(self) -> None:
        # Owner rule: never invent controls. Trend Value has no PA filter; its window offers 3/4/5 only.
        trend = CONTRACTS["Trend Value"]
        self.assertEqual(trend.control("window").options, (3, 4, 5))
        self.assertNotIn("PA", " ".join(c.label for c in trend.controls))
        self.assertEqual(CONTRACTS["Valuation"].control("weights").hi, 10.0)


class StrategyProfileUsesSelectedStrategy(unittest.TestCase):
    def test_selected_strategy_infers_balanced_goal(self) -> None:
        p = strategy_profile(dict(STRATEGY_SESSION))
        self.assertEqual(p.name, "Good balanced lineup")
        self.assertIn("balanced", p.objectives)
        self.assertEqual(p.objective_source, "strategy")

    def test_switching_strategy_changes_the_profile_immediately(self) -> None:
        s = dict(STRATEGY_SESSION)
        s["_draft_strategy_work"] = {**s["_draft_strategy_work"],
                                     "s2": {"strategy": {"name": "Power bats", "approach": "best_available"}}}
        s["_draft_strategy_open_id"] = "s2"
        s["selected_draft_strategy_id"] = "s2"  # "Make this my selected strategy"
        p = strategy_profile(s)
        self.assertEqual(p.name, "Power bats")
        self.assertIn("power", p.objectives)
        self.assertNotIn("balanced", p.objectives)


class Thresholds(unittest.TestCase):
    def test_scale_with_window_and_goal(self) -> None:
        pool, _ = window_pool(DS, 4)
        est = suggest_thresholds(pool, 4, StrategyProfile(objectives=("balanced",)))
        self.assertEqual((est.min_games, est.min_ab), (320, 1200))
        self.assertIsNotNone(est.ba_floor)
        young = suggest_thresholds(pool, 3, StrategyProfile(objectives=("young_value",)))
        self.assertEqual((young.min_games, young.min_ab), (120, 450))
        self.assertIsNone(young.ba_floor)


class EngineAnswersFromContext(unittest.TestCase):
    def _ask(self, q: str, session: dict, page: str = "Trend Value"):
        return ask(q, session_state=session, active_page=page, dataset=DS)

    def test_owner_case_min_filters(self) -> None:
        r = self._ask("What min filters should I use?", _trend_session())
        self.assertEqual(r.intent, PAGE_SETTINGS)
        a = r.answer
        self.assertIn("Minimum Games Played", a)
        self.assertIn("320", a)            # 80 games a season × 4-season window
        self.assertIn("1,200", a)          # 300 AB a season × 4
        self.assertIn("Good balanced lineup", a)
        self.assertIn("Francisco Lindor", a)
        self.assertNotIn("Aaron Judge and Juan Soto", a)
        self.assertIn("haven't changed anything", a)
        self.assertTrue(r.followups)

    def test_pa_question_says_there_is_no_pa_filter(self) -> None:
        a = self._ask("What minimum PA should I use?", _trend_session()).answer
        self.assertIn("no plate-appearance (PA) filter", a)

    def test_window_choice(self) -> None:
        r = self._ask("Should I use three or four seasons?", _trend_session())
        self.assertEqual(r.intent, PAGE_SETTINGS)
        self.assertIn("use 4 seasons", r.answer)
        self.assertIn("2022–2025", r.answer)
        self.assertNotIn("5 seasons", r.answer.split("**Why**")[0])  # only the two windows asked about

    def test_young_goal_prefers_three(self) -> None:
        s = _trend_session()
        s["_draft_strategy_work"] = {"s1": {"strategy": {"name": "Young breakout upside", "approach": "value_based"}}}
        self.assertIn("use 3 seasons", self._ask("Should I use three or four seasons?", s).answer)

    def test_enough_data_answers_directly_first(self) -> None:
        a = self._ask("Is this enough data?", _trend_session()).answer
        self.assertTrue(a.startswith("**Short answer: for Francisco Lindor"), a[:120])

    def test_setup_recommends_values(self) -> None:
        a = self._ask("What settings would you recommend?", _trend_session()).answer
        self.assertIn("Recommended setup for Trend Value", a)
        self.assertIn("OPS Δ", a)

    def test_valuation_weights_follow_strategy(self) -> None:
        s = {"value_lag": 3, "value_min_g": 50, "value_w_current": 1.0, "value_w_trend": 1.0, **STRATEGY_SESSION}
        r = self._ask("Should I increase the trend weight?", s, page="Valuation")
        self.assertEqual(r.intent, PAGE_SETTINGS)
        self.assertIn("Current 1.5 : Trend 1", r.answer)

    def test_trend_weight_on_trend_value_points_to_valuation(self) -> None:
        a = self._ask("Should I increase the trend weight?", _trend_session()).answer
        self.assertIn("no weight setting on this page", a)

    def test_ordinary_trend_question_still_routes_to_stats(self) -> None:
        r = self._ask("How has his OPS changed?", _trend_session())
        self.assertNotEqual(r.intent, PAGE_SETTINGS)

    def test_settings_never_written(self) -> None:
        s = _trend_session()
        before = dict(s)
        self._ask("What min filters should I use?", s)
        for k, v in before.items():
            self.assertEqual(s[k], v, k)


if __name__ == "__main__":
    unittest.main()
