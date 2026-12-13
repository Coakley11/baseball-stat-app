"""Saved Draft Strategy requests by object and operation (owner personal testing 2026-12-08, Dev 1e0a064).

Reproduced on Dev before the fix: "What players do I have in the Good balanced lineup draft strategy?" answered with
Simulator recommendations at pick 6; "… queue right now?" answered "needs current MLB information"; "good balance
lineup" wasn't found; "Add a note … Say that I added him …" answered "I can't add a waiver player" and read "Say" as
the player Lou Say; "Who is ranked first?" asked which two players to compare."""

from __future__ import annotations

import json
import random
import unittest
from unittest import mock

import pandas as pd

import draft_strategy_v2 as v2
import draft_strategy_work as work
from ami_assistant import strategy_intent as si
from ami_assistant import strategy_proposals as sp
from ami_assistant.data import dataset_from_yearly
from ami_assistant.engine import ask
from tests.test_ami_my_strategy import ITEM_TYPES, _Backend, _strategy

PAGE = "Draft Strategy Assistant"


def _yearly() -> pd.DataFrame:
    rng = random.Random(11)
    rows = []
    names = ["Jose Ramirez", "Francisco Lindor", "Elly De La Cruz", "Aaron Judge", "Juan Soto", "Bobby Witt",
             "Lou Say", "Mookie Betts"] + [f"Hitter Number{i}" for i in range(40)]
    for i, name in enumerate(names):
        years = range(1880, 1885) if name == "Lou Say" else range(2019, 2026)
        for year in years:
            g = rng.randint(120, 160)
            ab = int(g * rng.uniform(3.4, 4.0))
            rows.append({"playerID": f"q{i:03d}", "fullName": name, "yearID": year, "G": g, "AB": ab,
                         "H": int(ab * rng.uniform(0.22, 0.31)), "HR": rng.randint(0, 40), "RBI": rng.randint(10, 110),
                         "R": rng.randint(10, 110), "SB": rng.randint(0, 40), "BB": rng.randint(5, 90), "HBP": 3,
                         "SF": 4, "2B": rng.randint(5, 40), "3B": rng.randint(0, 6), "careerPrimaryPos": "3B"})
    return pd.DataFrame(rows)


DS = dataset_from_yearly(_yearly(), source="test-intent")
SIM_BOARD = {"source": "Draft Assistant Simulator", "pick_number": 6, "current_pick": 6,
             "recommended_players": [{"player": "Aaron Judge", "position": "OF"}, {"player": "Juan Soto", "position": "OF"}]}


class _Store(unittest.TestCase):
    def setUp(self) -> None:
        self.stores = {t: _Backend() for t in ITEM_TYPES}
        for p in (mock.patch("draft_strategy_store._backend", side_effect=lambda t=v2.ITEM_TYPE: self.stores[t]),
                  mock.patch("suite_auth.is_auth_enabled", return_value=False)):
            p.start()
            self.addCleanup(p.stop)
        rows = self.stores[v2.ITEM_TYPE].rows
        rows["G"] = _strategy("G", "Good balanced lineup", [("José Ramírez", "3B", "")])
        rows["P"] = _strategy("P", "Power bats", [("Aaron Judge", "OF", "")])
        self.power_before = json.dumps(rows["P"], sort_keys=True, default=str)
        self.s: dict = {"draft_queue": ["Aaron Judge"], "draft_queue_plan": {"pins": [], "notes": {}, "moves": []},
                        "_suite_auth_user_id": "uid-A", "_ami_draft_snapshot": dict(SIM_BOARD)}
        work.open_strategy(self.s, "G")
        work.select(self.s, "G")  # selected explicitly (owner 2026-12-13: opening in the editor never selects)

    def ask(self, q: str, page: str = PAGE):
        return ask(q, session_state=self.s, active_page=page, dataset=DS)

    def stored(self, sid: str = "G") -> dict:
        return self.stores[v2.ITEM_TYPE].rows[sid]

    def queue(self, sid: str = "G") -> list[str]:
        return [e["name"] for e in self.stored(sid).get("queue") or []]

    def confirm(self) -> dict:
        p = sp.pending(self.s)
        self.assertIsNotNone(p, "a proposal is pending")
        return sp.apply_proposal(self.s, p.id)

    def assertUntouched(self) -> None:
        self.assertEqual(self.s["draft_queue"], ["Aaron Judge"], "Global Queue unchanged")
        self.assertEqual(json.dumps(self.stored("P"), sort_keys=True, default=str), self.power_before,
                         "other strategy unchanged")


class SavedStrategyRetrieval(_Store):
    """Scenario A: every phrasing reads the actual saved strategy, even with a Simulator board at pick 6."""

    def test_owner_phrasings_read_the_saved_queue(self) -> None:
        for q in ("What players do I have in my strategy?",
                  "What players do I have in the Good balanced lineup draft strategy?",
                  "What players do I have in the good balanced lineup draft strategy queue right now?",
                  "What players are in the queue right now?",
                  "Who do I currently have?",
                  "Show my good balance lineup.",
                  "what players do i have in my good balance line up strategy"):
            r = self.ask(q)
            self.assertEqual(r.intent, "my_strategy", q)
            self.assertIn("Good balanced lineup", r.answer, q)
            self.assertIn("Ramírez", r.answer, q)
            self.assertNotIn("pick 6", r.answer, q)
            self.assertNotIn("current MLB information", r.answer, q)
            self.assertNotIn("Juan Soto", r.answer, q)

    def test_fuzzy_name_is_named_in_the_answer(self) -> None:
        r = self.ask("What players do I have in my good balance lineup strategy?")
        self.assertIn("“good balance lineup” as your strategy **Good balanced lineup**", r.answer)

    def test_who_is_ranked_first(self) -> None:
        r = self.ask("Who is ranked first?")
        self.assertEqual(r.intent, "my_strategy")
        self.assertIn("Ranked **#1** in **Good balanced lineup**: **José Ramírez**", r.answer)

    def test_empty_queue(self) -> None:
        self.stores[v2.ITEM_TYPE].rows["G"] = _strategy("G", "Good balanced lineup", [])
        self.s.pop(work.WORK_KEY, None)
        work.open_strategy(self.s, "G")
        r = self.ask("What players are in my strategy?")
        self.assertIn("no players yet", r.answer)
        r = self.ask("Who is ranked first?")
        self.assertIn("nobody is ranked first", r.answer)

    def test_recently_modified_queue_is_read_fresh(self) -> None:
        self.ask("Put Francisco Lindor first in my strategy")
        self.assertTrue(self.confirm()["ok"])
        r = self.ask("Show my queue now")
        self.assertLess(r.answer.index("Francisco Lindor"), r.answer.index("José Ramírez"))

    def test_other_objects_are_not_the_strategy(self) -> None:
        self.assertNotEqual(self.ask("Which players are on my team?").intent, "my_strategy")
        self.assertNotEqual(self.ask("Who is injured right now?").intent, "my_strategy")
        self.assertEqual(self.ask("Who is injured right now?").intent, "external_current")

    def test_two_close_names_ask_which(self) -> None:
        self.stores[v2.ITEM_TYPE].rows["H"] = _strategy("H", "Good balanced lineups", [])
        r = self.ask("Show my good balance lineup strategy")
        self.assertEqual(r.intent, "clarify")
        self.assertIn("Which strategy", r.answer)


class NotesRankingsPins(_Store):
    """Scenario B: notes, ranking, pins and compound requests — one confirmation, verified after saving."""

    def test_owner_note_request_is_a_note_not_a_waiver(self) -> None:
        r = self.ask("Add a note to the good balance lineup draft queue for the player José Ramírez. "
                     "Say that I added him because he is overall a well-balanced player.")
        self.assertEqual(r.intent, "strategy_save")
        self.assertNotIn("can't add a waiver", r.answer.lower())
        self.assertNotIn("Lou Say", r.answer)
        self.assertIn("**Strategy:** Good balanced lineup", r.answer)
        self.assertIn("I added him because he is overall a well-balanced player.", r.answer)
        self.assertEqual(self.queue(), ["José Ramírez"], "nothing written before confirmation")
        res = self.confirm()
        self.assertTrue(res["ok"], res)
        self.assertIn("checked", res["message"])
        self.assertEqual(v2.note_for(self.stored(), "José Ramírez")["text"],
                         "I added him because he is overall a well-balanced player.")
        self.assertEqual(self.queue(), ["José Ramírez"], "a note never changes the queue")
        self.assertUntouched()

    def test_note_on_unqueued_player_does_not_queue_him(self) -> None:
        self.ask("Add a note to Bobby Witt saying elite speed, watch his walk rate.")
        self.assertTrue(self.confirm()["ok"])
        self.assertEqual(self.queue(), ["José Ramírez"])
        self.assertEqual(v2.note_for(self.stored(), "Bobby Witt")["text"].rstrip("."), "Elite speed, watch his walk rate")

    def test_compound_request_one_preview_all_saved(self) -> None:
        self.stores[v2.ITEM_TYPE].rows["G"] = _strategy("G", "Good balanced lineup",
                                                        [("Juan Soto", "OF", ""), ("José Ramírez", "3B", "")])
        self.s.pop(work.WORK_KEY, None)  # the editor reloads the stored strategy
        work.open_strategy(self.s, "G")
        r = self.ask("Put José Ramírez first in my Good balanced lineup strategy, pin him and write a note explaining "
                     "that I chose him because he's a well-balanced player.")
        self.assertEqual(r.intent, "strategy_save")
        for line in ("Move **José Ramírez** to rank **#1**", "Pin **José Ramírez**",
                     "“I chose him because he's a well-balanced player.”"):
            self.assertIn(line, r.answer)
        p = sp.pending(self.s)
        self.assertEqual([op["op"] for op in p.ops], ["move", "pin", "note"])
        res = sp.apply_proposal(self.s, p.id)
        self.assertTrue(res["ok"], res)
        self.assertEqual(self.queue(), ["José Ramírez", "Juan Soto"])
        self.assertIn("josé ramírez", self.stored()["pins"])
        self.assertEqual(v2.note_for(self.stored(), "José Ramírez")["text"],
                         "I chose him because he's a well-balanced player.")
        again = sp.apply_proposal(self.s, p.id)
        self.assertIn("not applied a second time", again["message"])
        self.assertEqual(self.queue(), ["José Ramírez", "Juan Soto"], "no duplicate entries")
        self.assertUntouched()

    def test_put_first_and_pin_uses_conversation_player(self) -> None:
        self.ask("Let's look at Francisco Lindor.")
        r = self.ask("Put him first and pin him.")
        self.assertIn("Francisco Lindor", r.answer)
        self.assertTrue(self.confirm()["ok"])
        self.assertEqual(self.queue()[0], "Francisco Lindor")
        self.assertIn("francisco lindor", self.stored()["pins"])
        self.assertEqual(self.queue().count("Francisco Lindor"), 1)

    def test_him_after_an_add_is_the_added_player(self) -> None:
        # Cloud QA 2026-12-08: "Add Francisco Lindor …" then "Put him first and pin him" moved José Ramírez.
        self.ask("Add a note to José Ramírez saying I chose him because he's balanced.")
        self.confirm()
        self.ask("Add Francisco Lindor to my strategy.")
        self.confirm()
        r = self.ask("Put him first and pin him.")
        self.assertIn("Francisco Lindor", r.answer)
        self.confirm()
        self.assertEqual(self.queue()[0], "Francisco Lindor")
        self.assertIn("francisco lindor", self.stored()["pins"])

    def test_pronoun_after_an_accented_name_is_that_player(self) -> None:
        # Cloud QA 2026-12-08 (ami-intent-3): with Lindor under discussion, "Move José Ramírez to the top, pin him and
        # write a note …" pinned Lindor and put the note on him.
        self.ask("Add Francisco Lindor to my strategy.")
        self.confirm()
        r = self.ask("Move José Ramírez to the top, pin him and write a note explaining that I chose him because "
                     "he's a well-balanced player.")
        self.assertIn("Pin **José Ramírez**", r.answer)
        self.assertNotIn("Pin **Francisco Lindor**", r.answer)
        self.confirm()
        self.assertEqual(self.queue()[0], "José Ramírez")
        self.assertEqual(self.stored()["pins"], ["josé ramírez"])
        self.assertIsNone(v2.note_for(self.stored(), "Francisco Lindor"))

    def test_notes_question_without_the_strategy_name_after_reload(self) -> None:
        # Cloud QA 2026-12-08: after a reload (fresh conversation) this answered with a career profile.
        self.ask("Add a note to José Ramírez saying I chose him because he's balanced.")
        self.confirm()
        from ami_assistant.conversation import SESSION_KEY

        self.s.pop(SESSION_KEY, None)
        r = self.ask("What notes do I have about Jose Ramirez?")
        self.assertIn("I chose him because he's balanced", r.answer)

    def test_already_present_not_duplicated(self) -> None:
        r = self.ask("Add Jose Ramirez to my strategy.")
        self.assertIn("already in this strategy", r.answer)
        self.assertIsNone(sp.pending(self.s))

    def test_note_without_reason_asks_instead_of_inventing(self) -> None:
        r = self.ask("Write a note on José Ramírez explaining why I picked him.")
        self.assertIn("What should the note on **José Ramírez** say?", r.answer)
        self.assertIsNone(sp.pending(self.s))

    def test_stated_reason_is_remembered_for_a_later_note(self) -> None:
        self.ask("Add a note to José Ramírez saying I picked him because he's balanced.")
        sp.dismiss_proposal(self.s)
        r = self.ask("Move José Ramírez to the top, pin him and write a note explaining why I picked him.")
        self.assertIn("“I picked him because he's balanced.”", r.answer)

    def test_never_a_fantasy_transaction(self) -> None:
        self.ask("Put José Ramírez first in my strategy and pin him")
        self.confirm()
        self.assertNotIn("live_draft_room", self.s)
        self.assertEqual(self.s["draft_queue"], ["Aaron Judge"])


class ConversationContinuity(_Store):
    """Scenario C: the owner's script without repeating the strategy or the player."""

    def test_owner_script(self) -> None:
        r = self.ask("Let's work on my Good balanced lineup strategy.")
        self.assertIn("Good balanced lineup", r.answer)
        r = self.ask("Who do I currently have?")
        self.assertIn("José Ramírez", r.answer)
        r = self.ask("Let's look at Francisco Lindor.")
        self.assertNotEqual(r.intent, "my_strategy")
        self.ask("Put him first.")
        self.assertTrue(self.confirm()["ok"])
        self.ask("Pin him too.")
        self.assertTrue(self.confirm()["ok"])
        self.ask("Add a note saying I picked him because he's balanced.")
        self.assertTrue(self.confirm()["ok"])
        r = self.ask("Show my queue now.")
        self.assertIn("1. **Francisco Lindor**", r.answer)
        self.assertIn("I picked him because he's balanced.", r.answer)
        self.assertEqual(self.queue(), ["Francisco Lindor", "José Ramírez"])
        self.assertIn("francisco lindor", self.stored()["pins"])
        self.assertUntouched()

    def test_did_you_mean_then_yes(self) -> None:
        self.stores[v2.ITEM_TYPE].rows["S"] = _strategy("S", "Speed demons", [("Bobby Witt", "SS", "")])
        r = self.ask("Show my speed demon queue")
        if r.intent == "clarify":  # a near miss is confirmed before it's used
            self.assertIn("Speed demons", r.answer)
            r = self.ask("yes")
        self.assertIn("Bobby Witt", r.answer)

    def test_switching_the_selected_strategy_drops_the_conversation_one(self) -> None:
        self.ask("Show my Power bats strategy")
        work.open_strategy(self.s, "G")  # unchanged selection: Power bats stays the conversation's strategy
        r = self.ask("Who is ranked first?")
        self.assertIn("Power bats", r.answer)
        work.select(self.s, "P")
        work.select(self.s, "G")
        from ami_assistant.conversation import SESSION_KEY

        # The selection changed since "Power bats" was named: the selection wins again.
        self.s[SESSION_KEY] = {**self.s.get(SESSION_KEY, {}), "working_for": "P"}
        r = self.ask("Who is ranked first?")
        self.assertIn("Good balanced lineup", r.answer)



class ReviewFindings(_Store):
    """Independent review of the branch (2026-12-08): each finding reproduced, then fixed."""

    def test_unknown_name_never_becomes_the_discussed_player(self) -> None:
        self.ask("Let's look at Francisco Lindor.")
        for q in ("Add Zqxv Plorkington to my strategy.", "Put Zqxv Plorkington first in my strategy"):
            r = self.ask(q)
            p = sp.pending(self.s)
            self.assertFalse(p and any(op.get("name") == "Francisco Lindor" for op in p.ops), (q, r.answer))
        r = self.ask("Pin him.")  # a pronoun still means the player under discussion
        self.assertIn("Francisco Lindor", r.answer)

    def test_stale_did_you_mean_does_not_take_over_a_later_question(self) -> None:
        self.stores[v2.ITEM_TYPE].rows["S"] = _strategy("S", "Speed demons", [("Bobby Witt", "SS", "")])
        r = self.ask("Add Juan Soto to my spd dmns strategy")
        self.assertIn("Did you mean", r.answer)
        self.ask("Who led MLB in home runs in 2024?")
        r = self.ask("OK, how many home runs did Aaron Judge hit in 2024?")
        self.assertIsNone(sp.pending(self.s), r.answer)

    def test_yes_to_did_you_mean_with_punctuation_continues(self) -> None:
        self.stores[v2.ITEM_TYPE].rows["S"] = _strategy("S", "Speed demons", [("Bobby Witt", "SS", "")])
        r = self.ask("Add Juan Soto to my spd-dmns strategy")
        self.assertIn("Did you mean", r.answer)
        r = self.ask("yes")
        self.assertNotIn("Did you mean", r.answer)
        p = sp.pending(self.s)
        self.assertTrue(p is not None and p.strategy_id == "S", r.answer)

    def test_replace_typed_keeps_other_text(self) -> None:
        self.assertEqual(si.replace_typed("Add Soto to my spd-dmns strategy", "spd dmns", "Speed demons"),
                         "Add Soto to my Speed demons strategy")
        self.assertEqual(si.replace_typed("Add Soto to my x strategy", "nothing here", "N"), "Add Soto to my x strategy")
        self.assertEqual(si.replace_typed("my al-nl mix strategy", "al nl mix", r"AL\NL Mix"), r"my AL\NL Mix strategy")

    def test_conversation_strategy_is_the_target_however_worded(self) -> None:
        self.ask("What players are in my Power bats strategy?")
        self.ask("Add Juan Soto to my queue")
        p1 = sp.pending(self.s)
        self.s.pop(sp.PROPOSAL_KEY, None)
        self.ask("Put Juan Soto first")
        p2 = sp.pending(self.s)
        self.assertTrue(p1 and p2, "both requests should produce a proposal")
        self.assertEqual((p1.strategy_id, p2.strategy_id), ("P", "P"))

    def test_real_world_news_is_still_external(self) -> None:
        from ami_assistant.engine import ask as engine_ask

        for q in ("What are the latest injury notes on Aaron Judge?", "Any news on the top picks today?",
                  "Who are the best picks right now?"):
            r = engine_ask(q, session_state={}, active_page="Home", dataset=DS)
            self.assertEqual(r.intent, "external_current", q)
        r = self.ask("What players are in my queue right now?")
        self.assertNotEqual(r.intent, "external_current")


class SentenceStartWords(unittest.TestCase):
    def test_say_at_sentence_start_is_not_a_player(self) -> None:
        from ami_assistant.players import find_player_mentions

        names = [m.text for m in find_player_mentions(DS, "Add a note for José Ramírez. Say that I added him.")]
        self.assertNotIn("Say", names)

    def test_fold(self) -> None:
        self.assertEqual(si.fold("José Ramírez"), "jose ramirez")
        self.assertEqual(si.fold("Good-Balanced  Lineup!"), "good balanced lineup")


if __name__ == "__main__":
    unittest.main()
