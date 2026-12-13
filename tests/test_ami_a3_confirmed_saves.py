"""AMI A3 (owner, 2026-11-28): AMI proposes, the user confirms, and only then is anything saved.

* Typed requests ("Save this finding to my Power-Hitting strategy", "Note that…", "Prioritize HR and SB in my
  Speed strategy", "Target Witt in round 1…") and the Save to strategy button build ONE proposal; building and
  dismissing it make zero storage writes.
* Save writes through the editor's own functions (research log, working copy + save with the revision
  check) with source/actor ``ami_confirmed``; a strategy changed elsewhere is refused, never overwritten;
  unsaved editor changes are never saved on the user's behalf.
* Account isolation, the shared access/Pro gate, and a still read-only tool registry.
"""
from __future__ import annotations

import copy
import unittest
from unittest import mock

import draft_strategy_store as dss
import draft_strategy_v2 as v2
import draft_strategy_work as work
from ami_assistant import strategy_proposals as sp
from ami_assistant.tools.registry import REGISTRY
from ami_assistant.engine import ask
from tests.test_ami_my_strategy import PAGE as PAGE_FOR_NOTES
from tests.test_ami_my_strategy import _Base


class ParsingTests(unittest.TestCase):
    def test_save_requests_are_recognised(self) -> None:
        for q in ("Save this finding to my Power-Hitting strategy", "save that to my strategy",
                  "Add this to my Speed plan", "Note that Aaron Judge should go first in my Power strategy",
                  "Prioritize HR and SB in my Speed strategy", "Target Bobby Witt Jr. in round 1 for my Speed strategy",
                  "Can you save this to my Power-Hitting strategy?"):
            self.assertTrue(sp.is_save_request(q), q)

    def test_questions_about_strategies_are_not_save_requests(self) -> None:
        for q in ("What notes did I save about Bobby Witt Jr.?", "Is Aaron Judge in my Power-Hitting strategy?",
                  "Where did I rank Aaron Judge?", "Compare Aaron Judge and Juan Soto",
                  "How do I save my strategy?", "What is a good draft strategy?"):
            self.assertFalse(sp.is_save_request(q), q)

    def test_the_named_strategy_is_read_from_the_request(self) -> None:
        self.assertEqual(sp.strategy_hint("Save this finding to my Power-Hitting strategy"), "Power-Hitting")
        self.assertEqual(sp.strategy_hint("Add this to my “Speed” plan"), "Speed")
        self.assertEqual(sp.strategy_hint("save that to my strategy"), "")

    def test_kinds(self) -> None:
        self.assertEqual(sp._kind_for("Prioritize HR and SB in my Speed strategy"), sp.CATEGORIES)
        self.assertEqual(sp._kind_for("Target Bobby Witt Jr. in round 1 for my Speed strategy"), sp.ROUND_TARGET)
        self.assertEqual(sp._kind_for("Save to my Power strategy that I prefer to draft catchers late"), sp.POSITIONS)
        self.assertEqual(sp._kind_for("Note that Judge is elite in my Power strategy"), sp.NOTE)
        self.assertEqual(sp._kind_for("Save this finding to my Power strategy"), sp.FINDING)
        self.assertEqual(sp._kind_for("Use a value approach in my Power strategy, save it"), sp.APPROACH)

    def test_summaries_are_short_and_plain(self) -> None:
        text = sp.summarize_answer("**Aaron Judge** is **#1** in Power.\n\n- 58 HR in 2024. " + "x " * 400)
        self.assertLessEqual(len(text), sp.TEXT_MAX + 1)
        self.assertNotIn("**", text)


class ConfirmedSaveTests(_Base):
    def research_then(self, request: str):
        self.ask("Where did I rank Aaron Judge?")
        for b in self.stores["A"].values():
            b.writes.clear()
        return self.ask(request)

    def research(self, sid: str) -> list[dict]:
        return (self.stores["A"][v2.RESEARCH_ITEM_TYPE].rows.get(sid) or {}).get("entries") or []

    def test_a_finding_is_proposed_without_writing_and_saved_on_confirm(self) -> None:
        resp = self.research_then("Save this finding to my Power-Hitting strategy")
        self.assertEqual(resp.intent, "strategy_save")
        p = sp.pending(self.s)
        self.assertIsNotNone(p)
        self.assertEqual((p.kind, p.strategy_id, p.player), (sp.FINDING, "P", "Aaron Judge"))
        self.assertIn("Judge", p.text)
        self.assertEqual(self.writes(), [], "building a proposal must not write")
        out = sp.apply_proposal(self.s, p.id)
        self.assertTrue(out["ok"], out)
        entry = self.research("P")[-1]
        self.assertEqual((entry["kind"], entry["source"], entry["player_key"]), ("finding", "ami_confirmed", "aaron judge"))
        self.assertEqual(self.writes(), [("put", "P")])
        self.assertIsNone(sp.pending(self.s))

    def test_a_note_on_a_player_who_is_not_queued_is_kept_without_queuing_him(self) -> None:
        """Part 2-C (2026-11-30): notes for any player, queued or not; the queue is never changed."""
        queue_before = [e.get("name") for e in self.stores["A"][v2.ITEM_TYPE].rows["P"].get("queue") or []]
        self.ask("Note that Juan Soto is my fallback if the power bats go early in my Power-Hitting strategy")
        p = sp.pending(self.s)
        self.assertIsNotNone(p)
        self.assertEqual((p.kind, p.player), (sp.NOTE, "Juan Soto"))
        self.assertNotIn("Juan Soto", queue_before)
        out = sp.apply_proposal(self.s, p.id)
        self.assertTrue(out["ok"], out)
        row = self.stores["A"][v2.ITEM_TYPE].rows["P"]
        self.assertIn("fallback", row["notes"]["juan soto"]["text"])
        self.assertEqual(row["notes"]["juan soto"]["source"], "ami_confirmed")
        self.assertEqual([e.get("name") for e in row.get("queue") or []], queue_before)  # not queued

    def test_player_notes_persist_on_the_right_strategy_and_player_and_never_move_the_queue(self) -> None:
        """Owner 2026-11-30: notes persist, stay with the right player and strategy, and leave the ranked
        queue (order, pins) exactly as it was — for a queued and an unqueued player."""
        rows = self.stores["A"][v2.ITEM_TYPE].rows
        queue_before = [(e.get("name"), bool(e.get("pinned"))) for e in rows["P"]["queue"]]
        speed_before = copy.deepcopy(rows["S"])
        global_before = copy.deepcopy(self.s["draft_queue_plan"])
        for request in ("Note that Juan Soto is my fallback if the power bats go early in my Power-Hitting strategy",
                        "Note that Kyle Schwarber is streaky but worth the risk in my Power-Hitting strategy"):
            self.ask(request)
            p = sp.pending(self.s)
            self.assertEqual(p.kind, sp.NOTE, request)
            self.assertTrue(sp.apply_proposal(self.s, p.id)["ok"], request)
        stored = rows["P"]
        self.assertIn("fallback", stored["notes"]["juan soto"]["text"])
        self.assertIn("streaky", stored["notes"]["kyle schwarber"]["text"])
        self.assertEqual(stored["notes"]["aaron judge"]["text"], "elite power")  # other players' notes untouched
        self.assertEqual([(e.get("name"), bool(e.get("pinned"))) for e in stored["queue"]], queue_before)
        self.assertEqual(rows["S"], speed_before)                       # the other strategy is untouched
        self.assertEqual(self.s["draft_queue_plan"], global_before)     # so is the Global Queue's own notes
        # Persisted: a brand-new session (another device / after a reload) reads them back from storage.
        fresh: dict = {work.SELECTED_KEY: "P"}  # the selection is restored with the account
        work.open_strategy(fresh, "P")
        reloaded = v2.get_strategy_v2(fresh, "P")
        self.assertIn("fallback", (v2.note_for(reloaded, "Juan Soto") or {}).get("text", ""))
        self.assertEqual([e.get("name") for e in reloaded["queue"]], [n for n, _ in queue_before])
        answer = ask("What notes did I save about Juan Soto?", session_state=fresh, active_page=PAGE_FOR_NOTES,
                     dataset=self.ds).answer
        self.assertIn("fallback", answer)
        self.assertNotIn("isn't in", answer.split("\n")[0])  # read back as a note, not "no note there"

    def test_the_user_can_edit_the_text_before_saving(self) -> None:
        self.research_then("Save this finding to my Power-Hitting strategy")
        p = sp.pending(self.s)
        sp.apply_proposal(self.s, p.id, text="Judge: elite power, my first pick")
        self.assertEqual(self.research("P")[-1]["text"], "Judge: elite power, my first pick")

    def test_dismiss_writes_nothing(self) -> None:
        self.research_then("Save this finding to my Power-Hitting strategy")
        sp.dismiss_proposal(self.s, sp.pending(self.s).id)
        self.assertIsNone(sp.pending(self.s))
        self.assertEqual(self.writes(), [])

    def test_a_stale_click_saves_nothing(self) -> None:
        self.research_then("Save this finding to my Power-Hitting strategy")
        out = sp.apply_proposal(self.s, "not-the-current-id")
        self.assertFalse(out["ok"])
        self.assertEqual(self.writes(), [])

    def test_a_note_joins_the_earlier_one_and_saves_through_the_working_copy(self) -> None:
        self.ask("Where did I rank Aaron Judge?")
        resp = self.ask("Note that Aaron Judge should be my first pick in my Power-Hitting strategy")
        p = sp.pending(self.s)
        self.assertEqual((p.kind, p.player, p.replaces), (sp.NOTE, "Aaron Judge", "elite power"))
        self.assertIn("earlier notes on this player stay", resp.answer)
        before = self.stores["A"][v2.ITEM_TYPE].rows["P"]["revision"]
        out = sp.apply_proposal(self.s, p.id)
        self.assertTrue(out["ok"], out)
        row = self.stores["A"][v2.ITEM_TYPE].rows["P"]
        self.assertEqual(row["notes"]["aaron judge"]["source"], "ami_confirmed")
        first, second = v2.notes_of(row, "Aaron Judge")
        self.assertEqual(first["text"], "elite power")
        self.assertIn("first pick", second["text"])
        self.assertEqual(row["edits"][-1]["actor"], "ami_confirmed")
        self.assertGreater(row["revision"], before)

    def test_category_priorities_for_a_named_strategy(self) -> None:
        self.ask("Prioritize HR and SB in my Speed strategy")
        p = sp.pending(self.s)
        self.assertEqual((p.kind, p.strategy_id, p.categories), (sp.CATEGORIES, "S", ["HR", "SB"]))
        self.assertEqual(self.writes(), [])
        self.assertTrue(sp.apply_proposal(self.s, p.id)["ok"])
        self.assertEqual(self.stores["A"][v2.ITEM_TYPE].rows["S"]["preferences"]["category_priorities"], ["HR", "SB"])
        self.assertEqual(self.s.get(work.OPEN_KEY), "P", "the editor's open strategy is unchanged")
        self.assertNotIn("S", self.s.get(work.WORK_KEY) or {}, "no working copy left behind")

    def test_round_targets_and_positional_preferences_go_to_the_research_log(self) -> None:
        self.ask("Target Bobby Witt Jr. in round 1 for my Speed strategy")
        p = sp.pending(self.s)
        self.assertEqual(p.kind, sp.ROUND_TARGET)
        self.assertTrue(sp.apply_proposal(self.s, p.id)["ok"])
        entry = self.research("S")[-1]
        self.assertEqual(entry["kind"], "round_target")
        self.assertTrue(entry["text"].startswith("Round target:"), entry["text"])
        self.assertIn("round 1", entry["text"].lower())
        self.ask("Save to my Power-Hitting strategy that I prefer to draft catchers late")
        p = sp.pending(self.s)
        self.assertEqual(p.kind, sp.POSITIONS)
        self.assertTrue(sp.apply_proposal(self.s, p.id)["ok"])
        self.assertEqual(self.research("P")[-1]["kind"], "position_preference")

    def test_a_strategy_changed_elsewhere_is_refused_not_overwritten(self) -> None:
        self.ask("Where did I rank Aaron Judge?")
        self.ask("Note that Aaron Judge should be my first pick in my Power-Hitting strategy")
        p = sp.pending(self.s)
        row = self.stores["A"][v2.ITEM_TYPE].rows["P"]
        row["revision"] += 1  # saved in another tab or device
        snapshot = dict(row)
        for b in self.stores["A"].values():
            b.writes.clear()
        out = sp.apply_proposal(self.s, p.id)
        self.assertFalse(out["ok"])
        self.assertIn("changed since", out["message"])
        self.assertEqual(self.writes(), [])
        self.assertEqual(self.stores["A"][v2.ITEM_TYPE].rows["P"], snapshot)

    def test_unsaved_editor_changes_are_never_saved_on_the_users_behalf(self) -> None:
        work.edit(self.s, "P", v2.pin, "Kyle Schwarber")  # the user's own unsaved edit
        self.ask("Where did I rank Aaron Judge?")
        self.ask("Note that Aaron Judge should be my first pick in my Power-Hitting strategy")
        for b in self.stores["A"].values():
            b.writes.clear()
        out = sp.apply_proposal(self.s, sp.pending(self.s).id)
        self.assertTrue(out["ok"] and out.get("unsaved"), out)
        self.assertEqual(self.writes(), [])
        copy_ = self.s[work.WORK_KEY]["P"]["strategy"]
        self.assertIn("first pick", copy_["notes"]["aaron judge"]["text"])
        self.assertIn("kyle schwarber", [str(x).lower() for x in copy_["pins"]])

    def test_signed_out_or_not_entitled_gets_a_clear_answer_and_no_proposal(self) -> None:
        for msg in ("Sign in to save and load draft strategies.", "Saved Draft Strategies are a Pro feature."):
            with mock.patch("draft_strategy_store._require_access", side_effect=dss.StrategyError(msg)):
                resp = self.ask("Save this finding to my Power-Hitting strategy")
                self.assertIn(msg.split()[0], resp.answer)
                self.assertIsNone(sp.pending(self.s))
                # Ordinary research keeps working for the same visitor.
                self.assertNotEqual(self.ask("Compare Aaron Judge and Juan Soto").intent, "strategy_save")
        self.assertEqual(self.writes(), [])

    def test_another_account_can_never_save_a_proposal_into_this_one(self) -> None:
        self.research_then("Save this finding to my Power-Hitting strategy")
        p = sp.pending(self.s)
        self.account = "B"  # the same browser session now belongs to account B
        out = sp.apply_proposal(self.s, p.id)
        self.assertFalse(out["ok"])
        self.assertEqual(self.writes(), [])
        self.assertNotIn("P", self.stores["B"][v2.RESEARCH_ITEM_TYPE].rows)

    def test_unknown_or_ambiguous_strategy_names_ask_instead_of_guessing(self) -> None:
        resp = self.research_then("Save this finding to my Pitching strategy")
        self.assertIsNone(sp.pending(self.s))
        self.assertIn("Power-Hitting", resp.answer)

    def test_a_pending_proposal_can_be_moved_to_another_strategy(self) -> None:
        self.research_then("Save this finding to my Power-Hitting strategy")
        p = sp.pending(self.s)
        self.assertIn("S", [c["id"] for c in p.candidates])
        sp.retarget(self.s, p.id, "S")
        q = sp.pending(self.s)
        self.assertEqual((q.strategy_id, q.text), ("S", p.text))
        self.assertEqual(self.writes(), [])

    def test_the_save_to_strategy_button_proposes_the_last_answer(self) -> None:
        self.ask("Where did I rank Aaron Judge?")
        for b in self.stores["A"].values():
            b.writes.clear()
        sp.propose_from_last_answer(self.s)
        p = sp.pending(self.s)
        self.assertEqual((p.kind, p.strategy_id), (sp.FINDING, "P"))
        self.assertEqual(self.writes(), [])

    def test_the_tool_registry_is_still_read_only(self) -> None:
        self.assertFalse([s.name for s in REGISTRY._tools.values() if getattr(s, "mutates", False)])


if __name__ == "__main__":
    unittest.main()


class FindingTextTests(unittest.TestCase):
    def test_tables_and_footnotes_never_become_finding_text(self) -> None:
        answer = ("**A vs B** — each player's full career\n\n**A** leads in OPS (.773 vs .693).\n\n| | A | B |\n|---|---|---|\n"
                  "| G | 420 | 448 |\n\n_Rates are recomputed from the summed totals._")
        text = sp.summarize_answer(answer)
        self.assertEqual(text, "A vs B — each player's full career. A leads in OPS (.773 vs .693).")

    def test_categories_are_read_from_codes_and_words(self) -> None:
        self.assertEqual(sp._categories_from("Prioritize HR, RBI and R in my Power strategy"), ["HR", "RBI", "R"])
        self.assertEqual(sp._categories_from("Prioritize SB, R and AVG"), ["SB", "R", "AVG"])
        self.assertEqual(sp._categories_from("focus on steals and runs"), ["SB", "R"])
