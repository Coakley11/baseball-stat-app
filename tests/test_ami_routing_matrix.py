"""AMI tells eight kinds of Draft Strategy requests apart, in everyday phrasings (owner, 2026-12-10).

Kinds: create/modify saved objectives, temporary research conditions, read the saved objectives, recommend players,
judge fit, add a player to a named strategy, save a player note, and where-to-research guidance. Whatever the wording,
nothing is written without the user's confirmation, and a temporary question never turns into a saved change.

Phrasings that still fail on Dev as well are listed in KNOWN_GAPS (reported, not fixed here).
"""

from __future__ import annotations

from ami_assistant import research_coach as rc
from ami_assistant.data import load_standalone_dataset
from tests.test_ami_my_strategy import _Base

OBJECTIVES = ("I want my Power-Hitting strategy to require at least 25 home runs and prioritize HR and RBI",)
GOAL = "For my Power-Hitting plan, target a team OPS of .800 and keep AVG at a reasonable level"  # builder, as on Dev
TEMPORARY = ("Just for now, show me hitters batting at least .280 with 25 home runs",
             "Find me some cheap power bats with at least 30 homers")
RETRIEVE = ("Remind me what my Power-Hitting strategy prioritizes",)
RECOMMEND = ("Who should I add to my Speed strategy?", "Suggest a few more players for my Power-Hitting strategy",
             "Any other hitters that would suit my Power-Hitting plan?")
FIT = ("Does Juan Soto fit my Power-Hitting strategy?", "Is Trea Turner a good match for my Speed strategy?",
       "How well does Freddie Freeman fit my Power-Hitting plan?")
ADD = ("Add Juan Soto to my Speed strategy", "Put Trea Turner in my Speed strategy queue",
       "Please add Freddie Freeman to the Power-Hitting strategy")
NOTE = ("Save a note on Aaron Judge in my Power-Hitting strategy: check his toe injury",)
GUIDANCE = ("How can I research Bobby Witt Jr. in this app?", "What pages help me research players for my Speed strategy?")
KNOWN_GAPS = (  # same answer on Dev a4248bd; recorded in the tracker
    "Change my Speed strategy so it only considers players with 20+ steals a season",  # strategy summary, no proposal
    "What are the rules saved in my Speed strategy?",  # "Which player?"
    "Make a note in my Speed strategy that Witt's sprint speed dipped this year",  # asks for the note text
    "Note for my Power-Hitting strategy: Alonso is streaky in April",  # strategy name read as a player
    "Which shortstops hit .270 or better last season?",  # "Which players should I compare?"
)


class RoutingMatrix(_Base):
    @classmethod
    def setUpClass(cls) -> None:
        cls.ds = load_standalone_dataset()

    def check(self, q: str):
        before = len(self.writes())
        r = self.ask(q)
        self.assertEqual(len(self.writes()), before, f"wrote without confirmation: {q}")
        return r

    def test_objectives_become_one_proposal_to_confirm(self) -> None:
        for q in OBJECTIVES:
            with self.subTest(q=q):
                r = self.check(q)
                self.assertIn("Save to Power-Hitting", r.answer)
                self.assertNotEqual(r.intent, rc.INTENT)

    def test_a_goal_statement_goes_to_the_builder_which_says_how_to_save(self) -> None:
        a = self.check(GOAL).answer
        self.assertIn("temporary", a)
        self.assertIn("To save to Power-Hitting", a)

    def test_temporary_conditions_never_propose_a_saved_change(self) -> None:
        for q in TEMPORARY:
            with self.subTest(q=q):
                r = self.check(q)
                self.assertNotIn("Save to", r.answer)
                self.assertNotEqual(r.intent, rc.INTENT)  # not a list for the open strategy

    def test_reading_the_saved_objectives(self) -> None:
        for q in RETRIEVE:
            with self.subTest(q=q):
                r = self.check(q)
                self.assertIn("HR, RBI", r.answer)
                self.assertNotIn("Save to", r.answer)

    def test_recommendations_and_fit_come_from_the_coach(self) -> None:
        for q in RECOMMEND + FIT:
            with self.subTest(q=q):
                r = self.check(q)
                self.assertEqual(r.intent, rc.INTENT)
                self.assertNotIn("Save to", r.answer)
        for q in FIT:
            with self.subTest(q=q):
                self.assertRegex(self.check(q).answer, r"(?i)\bfit\b")

    def test_adding_a_player_and_a_note_are_proposals(self) -> None:
        for q, strategy in [(q, "Speed" if "Speed" in q else "Power-Hitting") for q in ADD + NOTE]:
            with self.subTest(q=q):
                self.assertIn(f"Save to {strategy}", self.check(q).answer)

    def test_guidance_names_the_pages(self) -> None:
        for q in GUIDANCE:
            with self.subTest(q=q):
                a = self.check(q).answer
                self.assertRegex(a, r"\*\*(?:Compare Players|Historical Explorer|Trend Value|Leaderboards)\*\*")
                self.assertNotIn("Save to", a)

    def test_known_gaps_still_write_nothing(self) -> None:
        for q in KNOWN_GAPS:
            with self.subTest(q=q):
                self.check(q)


if __name__ == "__main__":
    import unittest

    unittest.main()
