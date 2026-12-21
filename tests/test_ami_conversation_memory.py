"""Conversation memory, references and active-strategy awareness (owner mobile testing 2026-12-07).

Owner script: "Let's look at Francisco Lindor." → "How does he compare with Elly?" → "Which one should I rank
higher?" → "Save that finding." → "Move him higher in my queue." — AMI must keep the players, the comparison and
the selected strategy without being told again, and every write still waits for the user's confirmation."""

from __future__ import annotations

import unittest
from unittest import mock

import draft_strategy_v2 as v2
import draft_strategy_work as work
from ami_assistant import strategy_proposals as sp
from ami_assistant.conversation import ConversationState, load_conversation
from ami_assistant.engine import ask
from ami_assistant.owner import clear_temporary_context
from ami_assistant.references import resolve_references
from tests.test_ami_my_strategy import ITEM_TYPES, _Backend, _strategy
from tests.test_ami_page_settings import DS

PAGE = "Draft Strategy Assistant"


class _Store(unittest.TestCase):
    def setUp(self) -> None:
        self.stores = {acct: {t: _Backend() for t in ITEM_TYPES} for acct in ("A", "B")}
        self.account = "A"
        for p in (mock.patch("draft_strategy_store._backend",
                             side_effect=lambda t=v2.ITEM_TYPE: self.stores[self.account][t]),
                  mock.patch("suite_auth.is_auth_enabled", return_value=False)):
            p.start()
            self.addCleanup(p.stop)
        rows = self.stores["A"][v2.ITEM_TYPE].rows
        rows["G"] = v2.set_preferences(_strategy("G", "Good balanced lineup", [
            ("Elly De La Cruz", "SS", ""), ("Francisco Lindor", "SS", ""), ("Juan Soto", "OF", "")]),
            {"category_priorities": ["AVG", "R", "RBI", "HR", "SB"]})
        rows["P"] = _strategy("P", "Power bats", [("Aaron Judge", "OF", ""), ("Mookie Betts", "OF", "")])
        for b in self.stores["A"].values():
            b.writes.clear()
        self.s: dict = {"draft_queue": ["Aaron Judge", "Juan Soto"],
                        "draft_queue_plan": {"pins": [], "notes": {}, "moves": []}, "_suite_auth_user_id": "uid-A"}
        work.open_strategy(self.s, "G")
        work.select(self.s, "G")  # selected explicitly (owner 2026-12-13: opening in the editor never selects)

    def ask(self, q: str, page: str = PAGE):
        return ask(q, session_state=self.s, active_page=page, dataset=DS)

    def research(self, sid: str) -> list[dict]:
        return (self.stores["A"][v2.RESEARCH_ITEM_TYPE].rows.get(sid) or {}).get("entries") or []

    def queue(self, sid: str) -> list[str]:
        return [e["name"] for e in self.stores["A"][v2.ITEM_TYPE].rows[sid].get("queue") or []]


class OwnerScript(_Store):
    def test_full_research_conversation(self) -> None:
        self.ask("Let's look at Francisco Lindor.")
        r = self.ask("How does he compare with Elly?")
        self.assertEqual(r.intent, "compare")
        self.assertIn("“he” as **Francisco Lindor**", r.answer)
        self.assertIn("“Elly” as **Elly De La Cruz**", r.answer)

        r = self.ask("Which one should I rank higher?")
        self.assertEqual(r.intent, "rank_between")
        self.assertIn("Good balanced lineup", r.answer)
        winner = load_conversation(self.s).recommended
        self.assertIn(winner, ("Francisco Lindor", "Elly De La Cruz"))

        r = self.ask("Save that finding.")
        self.assertEqual(r.intent, "strategy_save")
        p = sp.pending(self.s)
        self.assertEqual((p.kind, p.strategy_id, p.player), (sp.FINDING, "G", winner))
        self.assertIn(winner, p.text)
        self.assertEqual(self.research("G"), [], "nothing is written before confirmation")
        self.assertTrue(sp.apply_proposal(self.s, p.id)["ok"])
        self.assertEqual(len(self.research("G")), 1)
        self.assertEqual(self.research("P"), [])

        before_global = list(self.s["draft_queue"])
        r = self.ask("Move him higher in my queue.")
        self.assertIn(f"“him” as **{winner}**", r.answer)
        self.assertIn("ranked queue of your selected strategy **Good balanced lineup**", r.answer)
        p = sp.pending(self.s)
        self.assertEqual((p.kind, p.strategy_id), ("queue", "G"))
        old_rank = self.queue("G").index(winner)
        self.assertTrue(sp.apply_proposal(self.s, p.id)["ok"])
        self.assertLessEqual(self.queue("G").index(winner), max(old_rank - 1, 0))
        self.assertEqual(self.s["draft_queue"], before_global, "Global Queue unchanged")
        self.assertEqual(self.queue("P"), ["Aaron Judge", "Mookie Betts"], "other strategy unchanged")


class StrategySwitching(_Store):
    def test_save_goes_to_newly_selected_strategy(self) -> None:
        self.ask("Compare Aaron Judge and Mookie Betts")
        work.open_strategy(self.s, "P")
        work.select(self.s, "P")  # "Make this my selected strategy"
        r = self.ask("Save that finding.")
        self.assertIn("**Power bats**", r.answer)
        p = sp.pending(self.s)
        self.assertEqual(p.strategy_id, "P")

    def test_pending_confirmation_stays_bound_to_its_strategy(self) -> None:
        self.ask("Compare Aaron Judge and Mookie Betts")
        self.ask("Save that finding.")
        p = sp.pending(self.s)
        self.assertEqual(p.strategy_id, "G")
        work.open_strategy(self.s, "P")  # the user switches before pressing Save
        work.select(self.s, "P")
        self.assertTrue(sp.apply_proposal(self.s, p.id)["ok"])
        self.assertEqual(len(self.research("G")), 1)
        self.assertEqual(self.research("P"), [])


class Isolation(_Store):
    def test_another_account_never_sees_this_conversation(self) -> None:
        self.ask("Let's look at Francisco Lindor.")
        self.assertTrue(load_conversation(self.s).discussed)
        self.s["_suite_auth_user_id"] = "uid-B"
        self.account = "B"
        r = self.ask("How has his batting average changed?")
        self.assertNotIn("Francisco Lindor", r.answer)
        self.assertNotIn("Francisco Lindor", load_conversation(self.s).discussed)

    def test_new_conversation_keeps_saved_research(self) -> None:
        self.ask("Compare Aaron Judge and Mookie Betts")
        self.ask("Save that finding.")
        sp.apply_proposal(self.s, sp.pending(self.s).id)
        clear_temporary_context(self.s)
        self.assertEqual(load_conversation(self.s).discussed, [])
        self.assertEqual(len(self.research("G")), 1)


class References(unittest.TestCase):
    def conv(self, **kw) -> ConversationState:
        c = ConversationState()
        for k, v in kw.items():
            setattr(c, k, v)
        return c

    def test_ambiguous_him_after_a_comparison_asks(self) -> None:
        c = self.conv(discussed=["Francisco Lindor", "Elly De La Cruz"], pair=["Francisco Lindor", "Elly De La Cruz"])
        rw = resolve_references("Move him higher", c, DS)
        self.assertIn("Do you mean", rw.clarification)

    def test_first_two_of_last_list(self) -> None:
        c = self.conv(candidates=["Aaron Judge", "Juan Soto", "Mookie Betts"], discussed=["Aaron Judge"])
        rw = resolve_references("Compare the first two", c, DS)
        self.assertEqual(rw.text, "Compare Aaron Judge and Juan Soto")

    def test_lowercase_first_name_in_focus(self) -> None:  # speech-to-text often lower-cases names
        c = self.conv(discussed=["Elly De La Cruz", "Francisco Lindor"])
        rw = resolve_references("how does francisco compare", c, DS)
        self.assertIn("Francisco Lindor", rw.text)

    def test_ordinary_capitalised_words_are_not_names(self) -> None:
        c = self.conv(discussed=["Juan Soto"])
        rw = resolve_references("Will he hit for power?", c, DS)
        self.assertEqual(rw.text, "Will Juan Soto hit for power?")

    def test_page_player_wins_right_after_navigating(self) -> None:
        c = self.conv(discussed=["Elly De La Cruz"], page="Draft Strategy Assistant")
        rw = resolve_references("How has his batting average changed?", c, DS, ("Francisco Lindor",), "Trend Value")
        self.assertIn("Francisco Lindor's", rw.text)


if __name__ == "__main__":
    unittest.main()


class EvaluationFindings(_Store):
    """Defects found by the 61-question evaluation (2026-12-07), each pinned here."""

    def test_page_selection_wins_over_older_conversation(self) -> None:
        self.ask("Compare Aaron Judge and Mookie Betts")  # focus built on Draft Strategy
        self.s["valuation_selected_player"] = "Elly De La Cruz"
        r = self.ask("Is she undervalued?", page="Valuation")
        self.assertIn("“she” as **Elly De La Cruz**", r.answer)

    def test_these_players_points_at_the_page_not_an_old_pair(self) -> None:
        self.ask("Compare Aaron Judge and Mookie Betts")
        r = self.ask("Which of these players has the most upside?", page="Fantasy Sleepers & Busts")
        self.assertNotIn("Aaron Judge", r.answer)
        self.assertEqual(r.intent, "sleepers")

    def test_pronoun_after_a_named_player_is_that_player(self) -> None:
        self.ask("Let's look at Francisco Lindor.")
        r = self.ask("Add a note to Elly De La Cruz that his strikeouts worry me")
        self.assertEqual(r.intent, "strategy_save")
        p = sp.pending(self.s)
        self.assertEqual((p.kind, p.player, p.strategy_id), (sp.NOTE, "Elly De La Cruz", "G"))
        self.assertIn("strikeouts worry me", p.text)
        self.assertNotIn("Lindor", p.text)

    def test_note_that_without_the_word_strategy(self) -> None:
        r = self.ask("Note that Juan Soto is a great value pick")
        p = sp.pending(self.s)
        self.assertEqual((r.intent, p.kind, p.player), ("strategy_save", sp.NOTE, "Juan Soto"))

    def test_strategy_questions_are_answered_from_the_strategy(self) -> None:
        for q, kind in (("Does Lindor fit my strategy?", "strategy_review"),
                        ("What weaknesses does my strategy have?", "strategy_review"),
                        ("Am I focusing too much on power?", "strategy_review"),
                        ("Who should I add next?", "strategy_review"),
                        ("Which player would help balance my lineup?", "strategy_review"),
                        ("Who should I move higher?", "strategy_review")):
            r = self.ask(q)
            self.assertEqual(r.intent, kind, q)
            self.assertIn("Good balanced lineup", r.answer, q)

    def test_candidates_leave_out_queued_players(self) -> None:
        r = self.ask("Who should I add next?")
        listed = load_conversation(self.s).candidates
        self.assertTrue(listed)
        for queued in ("Elly De La Cruz", "Francisco Lindor", "Juan Soto"):
            self.assertNotIn(queued, listed)

    def test_available_without_a_draft_says_so(self) -> None:
        r = self.ask("Which available players fit my strategy?", page="Draft Assistant Simulator")
        self.assertIn("can't tell who is still available", r.answer)

    def test_filters_on_a_page_without_filters(self) -> None:
        r = self.ask("What filters should I use?")
        self.assertEqual(r.intent, "page_settings")
        self.assertIn("no stat filters on Draft Strategy", r.answer)

    def test_best_values_right_now_on_valuation_is_the_page_list(self) -> None:
        r = self.ask("Who are the best values right now?", page="Valuation")
        self.assertNotEqual(r.intent, "external_current")

    def test_strategy_review_never_writes(self) -> None:
        for b in self.stores["A"].values():
            b.writes.clear()
        for q in ("Does Lindor fit my strategy?", "Who should I move higher?", "Who should I add next?"):
            self.ask(q)
        self.assertEqual([w for b in self.stores["A"].values() for w in b.writes], [])
        self.assertIsNone(sp.pending(self.s))


class EvaluationFindings2(_Store):
    def test_recent_comparison_uses_recent_seasons(self) -> None:
        self.s.update({"compare_players": ["Francisco Lindor", "Elly De La Cruz"]})
        r = self.ask("Compare their recent power production", page="Comparison Tool")
        self.assertEqual(r.intent, "compare")
        self.assertNotIn("full career", r.answer)

    def test_compare_page_years_are_used(self) -> None:
        self.s.update({"compare_players": ["Francisco Lindor", "Elly De La Cruz"], "compare_year_range": [2023, 2025]})
        r = self.ask("Compare Francisco Lindor and Elly De La Cruz", page="Comparison Tool")
        self.assertIn("2023", r.answer)
        self.assertNotIn("full career", r.answer)

    def test_plain_numbered_lists_are_the_last_list(self) -> None:
        # Leaderboard / value-board answers number players without bold ("1. Juan Soto — 40 SB"). (The
        # leaderboard tool itself needs the full season table, so the list text is checked directly here; the
        # real-data evaluation covers "Who led in stolen bases?" → "Compare the first two".)
        from ami_assistant.engine import _answer_list

        text = "\n".join(["**Top hitters by SB**", "1. Juan Soto — 40 SB", "2. Mookie Betts — 35 SB",
                          "3. **Aaron Judge** — 20 SB"])
        self.assertEqual(_answer_list(DS, text), ["Juan Soto", "Mookie Betts", "Aaron Judge"])

    def test_this_player_with_nobody_selected_asks(self) -> None:
        self.ask("Compare Aaron Judge and Mookie Betts")
        r = self.ask("Why did this player's numbers decline?", page="Historical Explorer")
        self.assertEqual(r.intent, "clarify")
        self.assertIn("Which player", r.answer)

    def test_a_saved_list_is_a_general_finding(self) -> None:
        self.ask("Let's look at Francisco Lindor.")
        self.ask("Who should I add next?")
        self.ask("Save that finding.")
        p = sp.pending(self.s)
        self.assertEqual((p.kind, p.player), (sp.FINDING, ""))


class EvaluationFindings3(_Store):
    def test_global_queue_moves_are_explained_not_made(self) -> None:
        before = list(self.s["draft_queue"])
        r = self.ask("Move Aaron Judge higher in my Global Queue")
        self.assertIn("AMI doesn't change your Global Queue", r.answer)
        self.assertEqual(self.s["draft_queue"], before)
        self.assertIsNone(sp.pending(self.s))

    def test_ranking_page_settings_are_concrete(self) -> None:
        self.s.update({"leaders_year_range_filter": [2019, 2025], "leaders_sort_stat_filter": "HR",
                       "leaders_top_n_filter": 25})
        r = self.ask("What settings would you recommend?", page="Leaderboards")
        self.assertIn("Recommended setup for Leaderboards", r.answer)
        self.assertIn("2023–2025", r.answer)
        self.assertIn("keep automatic", r.answer)


class ThinAnswers(_Store):
    """Evaluation 'correct but thin' answers, improved 2026-12-08."""

    def test_why_ranked_starts_with_the_users_own_ranking(self) -> None:
        r = self.ask("Why is Francisco Lindor ranked higher than Juan Soto?")
        self.assertIn("In Good balanced lineup you have Francisco Lindor #2 and Juan Soto #3", r.answer)
        self.assertRegex(r.answer, r"Recommendation: rank|Close call — lean")

    def test_decline_separates_playing_time_from_rates_and_admits_limits(self) -> None:
        r = self.ask("Why did Mookie Betts's numbers decline?", page="Historical Explorer")
        self.assertEqual(r.intent, "decline_explain")
        self.assertIn("| Season | G | AB |", r.answer)
        self.assertIn("can't see the cause", r.answer)
        self.assertNotIn("****", r.answer)

    def test_no_draft_open_adds_predraft_guidance(self) -> None:
        r = self.ask("Should I draft a catcher now or wait?", page="Draft Assistant Simulator")
        self.assertIn("no draft in progress", r.answer.lower())
        self.assertIn("Position depth", r.answer)
        r = self.ask("Who should I draft next?", page="Live Draft Room")
        self.assertIn("Before the draft", r.answer)

    def test_roster_drops_are_not_production_declines(self) -> None:
        from ami_assistant.research_explain import is_decline_question

        self.assertFalse(is_decline_question("Why did Judge count in week 1 even though I dropped him later?"))
        self.assertTrue(is_decline_question("Why did his power drop?"))


class LiveDraftContext(_Store):
    """Cloud QA 2026-12-08 (signed-in Live Draft): AMI read the Draft Room Simulator's cached board on the Live Draft
    Room page — "already drafted" players from another draft, and "no draft in progress" mid-draft."""

    def _live(self, picks, status="in_progress"):
        import pandas as pd

        pool = pd.DataFrame({"fullName": ["Aaron Judge", "Juan Soto", "Mookie Betts", "Francisco Lindor",
                                          "Elly De La Cruz"],
                             "Decision Score": [95, 90, 85, 80, 75], "Primary Position": ["OF", "OF", "OF", "SS", "SS"]})
        # As the app stores it: the user's team in the room's config (live_draft_canonical_snapshot).
        self.s["live_draft_room"] = {"status": status, "config": {"user_team": "Me"}, "teams": ["Me", "Bot 1", "Bot 2"],
                                     "draft_board": [{"team": t, "player": p} for t, p in picks], "pool": pool}
        self.s["active_page"] = "Live Draft Room"
        # A stale simulator snapshot that must be ignored on the Live Draft Room page.
        self.s["_ami_draft_snapshot"] = {"page": "Draft Assistant Simulator", "current_pick": 40,
                                         "drafted_players": ["Francisco Lindor", "Elly De La Cruz", "Juan Soto"]}

    def test_live_room_wins_over_the_simulator_cache(self) -> None:
        from ami_assistant.tools.draft import _snapshot

        self._live([("Me", "Aaron Judge"), ("Bot 1", "Juan Soto")])
        snap, _ = _snapshot(self.s)
        self.assertTrue(snap["live_source"])
        self.assertEqual(snap["current_pick"], 3)
        self.assertEqual(snap["user_roster"], ["Aaron Judge"])
        avail = [r["player"] for r in snap["available_players"]]
        self.assertIn("Francisco Lindor", avail, "only on the simulator board — available in the live draft")
        self.assertNotIn("Juan Soto", avail)
        self.assertEqual(snap["my_next_pick"], 6)  # snake: Me picks 1 and 6 in a 3-team draft

    def test_context_line_shows_the_live_pick(self) -> None:
        self._live([("Me", "Aaron Judge")])
        r = self.ask("Who should I draft next?", page="Live Draft Room")
        self.assertIn("draft pick 2", r.context_summary)
        self.assertNotIn("no draft in progress", r.answer.lower())

    def test_other_pages_keep_their_own_snapshot(self) -> None:
        from ami_assistant.tools.draft import _snapshot

        self._live([("Me", "Aaron Judge")])
        self.s["active_page"] = "Draft Assistant Simulator"
        snap, _ = _snapshot(self.s)
        self.assertEqual(snap.get("current_pick"), 40)

    def test_alternatives_without_a_name_use_the_top_recommendation(self) -> None:
        self._live([("Me", "Aaron Judge")])
        r = self.ask("Who are my best alternatives?", page="Live Draft Room")
        self.assertIn("alternatives to your top recommendation **Juan Soto**", r.answer)

    def test_concentration_during_a_draft_is_about_the_drafted_team(self) -> None:
        self._live([("Me", "Aaron Judge"), ("Bot 1", "Elly De La Cruz"), ("Bot 2", "Mookie Betts"),
                    ("Bot 2", "Juan Soto"), ("Bot 1", "Francisco Lindor"), ("Me", "Hitter Number3")])
        r = self.ask("Am I becoming too concentrated in one statistical category?", page="Live Draft Room")
        self.assertIn("drafted team", r.answer)

    def test_available_fit_in_a_live_draft_is_not_told_no_draft(self) -> None:
        self._live([("Me", "Aaron Judge"), ("Bot 1", "Juan Soto")])
        self.s.pop("_ami_draft_snapshot", None)  # only the live room
        r = self.ask("Which available players fit my strategy?", page="Live Draft Room")
        self.assertNotIn("No draft is open", r.answer)
