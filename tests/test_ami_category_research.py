"""Category research questions answered directly (cloud QA 2026-12-08: these got the generic reply)."""

from __future__ import annotations

import unittest

from ami_assistant.category_research import floors_in, is_category_research
from ami_assistant.engine import ask
from tests.test_ami_page_settings import DS


class Detection(unittest.TestCase):
    def test_owner_questions(self) -> None:
        for q in ("Find strong RBI producers with a minimum .260 batting average.",
                  "Find power hitters who won't hurt my team batting average.",
                  "Find balanced players with good HR, RBI and SB production.",
                  "Show me reliable established players with strong HR and RBI production."):
            self.assertTrue(is_category_research(q), q)

    def test_not_leaderboards_or_coaching(self) -> None:
        for q in ("Who led in RBI in 2024?", "I want to build a balanced strategy with strong HR and RBI production.",
                  "Compare Aaron Judge and Juan Soto"):
            self.assertFalse(is_category_research(q), q)

    def test_floors(self) -> None:
        self.assertEqual(floors_in("minimum .260 batting average"), {"BA": 0.26})
        self.assertEqual(floors_in("at least a .270 average"), {"BA": 0.27})
        self.assertEqual(floors_in(".280 or better batting average"), {"BA": 0.28})
        self.assertEqual(floors_in("power hitters who won't hurt my team batting average"), {"BA": 0.26})


class Answers(unittest.TestCase):
    def test_rbi_with_floor(self) -> None:
        r = ask("Find strong RBI producers with a minimum .260 batting average.", session_state={}, active_page="Trend Value",
                dataset=DS)
        self.assertEqual(r.intent, "category_research")
        self.assertIn("Strong RBI producers with AVG ≥ .260", r.answer)
        self.assertIn("RBI", r.answer)
        self.assertIn("G/season", r.answer)
        self.assertIn("total hits ÷ total at-bats", r.answer)

    def test_team_average_is_explained_and_default_floor_named(self) -> None:
        r = ask("Find power hitters who won't hurt my team batting average.", session_state={}, active_page="Home", dataset=DS)
        self.assertIn("HR and RBI", r.answer)
        self.assertIn("Team batting average is total hits ÷ total at-bats across your whole lineup", r.answer)
        self.assertIn("You didn't give a number", r.answer)


class WhileCoaching(unittest.TestCase):
    def test_explicit_category_question_is_answered_during_coaching(self) -> None:
        """Cloud QA ami-only-2: after a coaching goal, "Find balanced players with good HR, RBI and SB production"
        fell to the generic reply."""
        s: dict = {}
        ask("I want to build a balanced strategy with strong HR and RBI production without sacrificing batting "
            "average.", session_state=s, active_page="Draft Strategy Assistant", dataset=DS)
        r = ask("Find balanced players with good HR, RBI and SB production.", session_state=s,
                active_page="Draft Strategy Assistant", dataset=DS)
        self.assertEqual(r.intent, "category_research", r.answer[:200])
        follow = ask("Show me more candidates", session_state=s, active_page="Draft Strategy Assistant", dataset=DS)
        self.assertNotEqual(follow.intent, "category_research")


class NoStrategies(unittest.TestCase):
    def test_note_request_without_strategies_is_not_waiver_text(self) -> None:
        from unittest import mock

        import draft_strategy_v2 as v2
        from tests.test_ami_my_strategy import ITEM_TYPES, _Backend

        stores = {t: _Backend() for t in ITEM_TYPES}
        with mock.patch("draft_strategy_store._backend", side_effect=lambda t=v2.ITEM_TYPE: stores[t]), \
                mock.patch("suite_auth.is_auth_enabled", return_value=False):
            r = ask("Add a note to Aaron Judge saying I picked him because he's balanced.",
                    session_state={"_suite_auth_user_id": "uid"}, active_page="Draft Strategy Assistant", dataset=DS)
        self.assertNotIn("waiver", r.answer.lower())
        self.assertIn("saved Draft Strategy", r.answer)


if __name__ == "__main__":
    unittest.main()
