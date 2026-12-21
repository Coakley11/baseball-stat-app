"""AMI A5 (owner, 2026-11-28): the conversational Draft Strategy coach.

A strategic objective is recognised from concepts (not exact phrases), answered with categories, trade-offs,
page-by-page research steps and candidates from the app's own data, and kept as temporary coaching context
across pages. Only confirmed proposals (A3/A4/create) write; Free users keep all the research guidance.
"""
from __future__ import annotations

import unittest
from unittest import mock

import draft_strategy_store as dss
import draft_strategy_v2 as v2
from ami_assistant import strategy_coach as sc
from ami_assistant import strategy_proposals as sp
from tests.test_ami_my_strategy import _Base


class ObjectiveDetectionTests(unittest.TestCase):
    OWNER = {
        "I want to build a draft strategy focused on good power hitters.": "power",
        "I want to draft power hitters": "power",
        "I want to build a speed-focused team": "speed",
        "I want balanced production without sacrificing batting average": "balanced",
        "I want to find undervalued young players": "young_value",
        "I want to prioritize scarce positions early": "scarcity",
        "I want to construct a strategy around my league's scoring categories": "league_categories",
        "Help me put together a team built on stolen bases": "speed",
        "Let's target sluggers with real pop": "power",
    }

    def test_the_owners_objectives(self) -> None:
        for q, want in self.OWNER.items():
            objs = sc.detect_objective(q)
            self.assertTrue(objs, q)
            self.assertEqual(objs[0].id, want, q)

    def test_ordinary_questions_are_not_objectives(self) -> None:
        for q in ("Who hit the most HR in 2024?", "What is a good draft strategy?", "Compare Aaron Judge and Juan Soto",
                  "What players are in my Power-Hitting Strategy?", "Where did I rank Aaron Judge?",
                  "Should I draft for need or best available?", "How many catchers do I have in this strategy?",
                  "Is Juan Soto improving?"):
            self.assertEqual(sc.detect_objective(q), [], q)


class CoachFlowTests(_Base):
    def test_an_objective_gets_categories_steps_and_candidates_without_writing(self) -> None:
        resp = self.ask("I want to build a draft strategy focused on good power hitters.", page="Trend Value")
        self.assertEqual(resp.intent, "strategy_coach")
        for part in ("Power hitting", "HR", "Trade-offs", "Trends", "Valuation", "Compare Players", "Candidates"):
            self.assertIn(part, resp.answer)
        st = sc.load_coach(self.s)
        self.assertEqual(st.objectives[0], "power")
        self.assertTrue(st.candidates, "candidates come from the app's data")
        self.assertTrue({t["tool"] for t in resp.tools} <= {"get_leaderboard", "get_trend_leaders", "get_player_valuation",
                                                         "get_active_draft_context", "get_draft_recommendations",
                                                         "get_my_strategy"})  # all read-only
        self.assertEqual(self.writes(), [])

    def test_more_candidates_and_status_follow_ups(self) -> None:
        self.ask("I want to draft power hitters")
        more = self.ask("show me more candidates")
        self.assertEqual(more.intent, "strategy_coach")
        self.assertIn("More candidates", more.answer + " ")  # or "every candidate" when the list is short
        recap = self.ask("where are we?")
        self.assertIn("Power hitting", recap.answer)

    def test_adding_the_top_candidates_is_a_confirmed_ranking_change(self) -> None:
        self.ask("I want to draft power hitters into my Power-Hitting strategy")
        names = [c["name"] for c in sc.load_coach(self.s).candidates[:3]]
        resp = self.ask("add the top three")
        p = sp.pending(self.s)
        self.assertIsNotNone(p, resp.answer)
        self.assertEqual((p.kind, p.strategy_id), (sp.QUEUE, "P"))
        self.assertEqual([op["name"] for op in p.ops if op["op"] == "add"] + [n for n in names if self._in_p(n)],
                         [n for n in names if not self._in_p(n)] + [n for n in names if self._in_p(n)])
        self.assertEqual(self.writes(), [])
        if p.ops:
            self.assertTrue(sp.apply_proposal(self.s, p.id)["ok"])

    def _in_p(self, name: str) -> bool:
        return name in [e["name"] for e in self.stores["A"][v2.ITEM_TYPE].rows["P"]["queue"]]

    def test_creating_the_strategy_is_proposed_then_saved_on_confirm(self) -> None:
        self.ask("I want to build a speed-focused team")
        resp = self.ask("create a strategy called Speed Demons")
        p = sp.pending(self.s)
        self.assertEqual((p.kind, p.strategy_name), (sp.CREATE, "Speed Demons"))
        self.assertIn("SB", p.categories)
        self.assertEqual(self.writes(), [])
        out = sp.apply_proposal(self.s, p.id)
        self.assertTrue(out["ok"], out)
        made = [r for r in self.stores["A"][v2.ITEM_TYPE].rows.values() if r.get("name") == "Speed Demons"]
        self.assertEqual(len(made), 1)
        self.assertIn("SB", made[0]["preferences"]["category_priorities"])
        self.assertIn("Speed", resp.answer)

    def test_the_objective_follows_the_user_across_pages_for_saves(self) -> None:
        self.ask("I want to draft power hitters into my Power-Hitting strategy", page="Trend Value")
        self.ask("Where did I rank Aaron Judge?", page="Comparison Tool")
        self.s.pop("_draft_strategy_open_id", None)  # no strategy open in the editor ...
        self.s.pop("selected_draft_strategy_id", None)  # ... and none selected
        self.ask("Save this finding to my strategy", page="Comparison Tool")
        p = sp.pending(self.s)
        self.assertIsNotNone(p)
        self.assertEqual(p.strategy_id, "P", "the strategy being built is the default target")

    def test_stop_coaching(self) -> None:
        self.ask("I want to draft power hitters")
        self.assertIn("stopped", self.ask("stop coaching").answer)
        self.assertIsNone(sc.load_coach(self.s))

    def test_free_users_keep_the_guidance_and_get_a_clear_save_explanation(self) -> None:
        with mock.patch("draft_strategy_store._require_access",
                        side_effect=dss.StrategyError("Saved Draft Strategies are a Pro feature.")):
            resp = self.ask("I want to draft power hitters")
            self.assertEqual(resp.intent, "strategy_coach")
            self.assertIn("Trends", resp.answer)
            self.assertIn("Pro feature", resp.answer)
            create = self.ask("create a strategy called Bombers")
            self.assertIn("Pro feature", create.answer)
            self.assertIsNone(sp.pending(self.s))
        self.assertEqual(self.writes(), [])

    def test_my_strategy_questions_still_reach_the_strategy_tools(self) -> None:
        self.ask("I want to draft power hitters")
        self.assertEqual(self.ask("What players are in my Power-Hitting Strategy?").intent, "my_strategy")


if __name__ == "__main__":
    unittest.main()


class DraftAwareCoachTests(_Base):
    def test_the_selected_strategy_is_the_default_target(self) -> None:
        self.ask("I want to draft power hitters")  # setUp selected "Power-Hitting"
        self.assertEqual(sc.load_coach(self.s).strategy_name, "Power-Hitting")

    def test_my_strategy_is_not_a_strategy_name(self) -> None:
        from ami_assistant.strategy_router import strategy_name_hint

        self.assertEqual(strategy_name_hint("Who are the top players in my strategy?"), "")
        self.assertEqual(strategy_name_hint("What players are in my Power-Hitting Strategy?"), "power-hitting")

    def test_during_a_draft_the_goal_meets_the_draft_context(self) -> None:
        from ami_assistant.tools.registry import ToolResult

        def fake(name, args, **_kw):
            if name == "get_active_draft_context":
                return ToolResult(name, True, {"current_pick": 6, "needed_positions": ["C", "SS"],
                                               "category_needs": ["HR", "SB"]})
            if name == "get_draft_recommendations":
                return ToolResult(name, True, {"recommendations": [
                    {"player": "Aaron Judge", "Primary Position": "OF", "Player Grade": 90.0}]})
            return real(name, args, **_kw)

        from ami_assistant.tools import REGISTRY

        real = REGISTRY.call
        with mock.patch.object(REGISTRY, "call", side_effect=fake):
            resp = self.ask("I want to draft power hitters", page="Draft Assistant Simulator")
        self.assertIn("This draft (pick 6)", resp.answer)
        self.assertIn("open positions C, SS", resp.answer)


class TopOfStrategyTests(_Base):
    def test_top_players_in_my_strategy_lists_the_ranking(self) -> None:
        resp = self.ask("Who are the top players in my strategy?")
        self.assertEqual(resp.intent, "my_strategy")
        self.assertIn("Aaron Judge", resp.answer)
        self.assertNotIn("Which player", resp.answer)
