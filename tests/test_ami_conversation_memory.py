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
