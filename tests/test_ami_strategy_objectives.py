"""Saved Draft Strategy research objectives (owner 2026-12-08): requirements, preferences, team targets."""

from __future__ import annotations

import unittest

import draft_strategy_v2 as v2
import draft_strategy_work as work
from ami_assistant import strategy_objectives as so
from ami_assistant import strategy_proposals as sp
from tests.test_ami_strategy_intent import DS, _Store

OWNER = ("I want my Good balanced lineup strategy to prioritize HR and RBI, maintain reasonable speed and only "
         "consider players with a batting average of at least .260.")


class Parsing(unittest.TestCase):
    def test_owner_sentence(self) -> None:
        o = so.parse(OWNER)
        self.assertEqual(o.requirements, {"AVG": 0.26})
        self.assertEqual(o.prioritize, ["HR", "RBI"])
        self.assertEqual(o.keep, ["SB"])
        self.assertTrue(so.is_objectives_request(OWNER))

    def test_kinds_are_distinct(self) -> None:
        self.assertEqual(so.parse("Target a team batting average of .270.").team_targets, {"AVG": 0.27})
        self.assertEqual(so.parse("Target a team batting average of .270.").requirements, {})
        self.assertEqual(so.parse("Minimum individual batting average of .260 and at least 120 games").requirements,
                         {"AVG": 0.26, "G": 120.0})
        self.assertEqual(so.parse("Prefer players with improving batting averages.").improving, ["AVG"])
        self.assertTrue(so.parse("Prefer established players with reliable playing time.").reliable)
        self.assertTrue(so.parse("Avoid excessive concentration in one statistical category.").balance)
        self.assertTrue(so.parse("Maintain balanced production across scoring categories for the team.").team_balance)

    def test_a_research_question_is_not_a_save_request(self) -> None:
        self.assertFalse(so.is_objectives_request("Find players with a minimum .260 batting average."))

    def test_storage_round_trip_and_clearing(self) -> None:
        o = so.Objectives({"AVG": 0.26, "G": 120}, ["HR"], ["SB"], ["AVG"], True, False, {"AVG": 0.27}, True)
        self.assertEqual(so.Objectives.from_prefs(o.to_prefs()).to_prefs(), o.to_prefs())
        self.assertIsNone(so.Objectives().to_prefs()["obj_require"])  # an edit that clears removes the key


class TeamTargets(unittest.TestCase):
    def test_team_average_is_total_hits_over_total_at_bats_and_excludes_nobody(self) -> None:
        queue = [{"BA": 0.300, "AB": 600}, {"BA": 0.200, "AB": 200}]  # team = (180+40)/800 = .275, not .250
        rows = [{"player_id": "a", "name": "A", "BA": 0.250, "AB": 500, "fit": 50.0, "type": "Established"},
                {"player_id": "b", "name": "B", "BA": 0.320, "AB": 550, "fit": 50.0, "type": "Established"}]
        o = so.Objectives(team_targets={"AVG": 0.290})
        out, notes = so.adjust(rows, o, queue_rows=queue)
        self.assertIn(".275", notes[0])
        self.assertEqual({r["player_id"] for r in out}, {"a", "b"})  # the .250 hitter is still a candidate
        self.assertEqual(out[0]["player_id"], "b")                   # the one who raises team AVG ranks first
        self.assertAlmostEqual(out[0]["team_after"], (180 + 40 + 0.32 * 550) / (800 + 550))


class Conversation(_Store):
    def test_statement_becomes_a_preview_and_nothing_is_saved_before_confirmation(self) -> None:
        r = self.ask(OWNER)
        p = sp.pending(self.s)
        self.assertEqual((r.intent, p.kind, p.strategy_id), ("strategy_save", sp.OBJECTIVES, "G"))
        self.assertIn("**Requirement**", r.answer)
        self.assertIn("**Preference**", r.answer)
        self.assertIn("historical", r.answer)
        stored = (v2.get_strategy_v2(self.s, "G") or {}).get("preferences") or {}
        self.assertFalse(any(k.startswith("obj_") for k in stored))

    def test_confirmed_objectives_are_saved_verified_and_used(self) -> None:
        self.ask(OWNER)
        p = sp.pending(self.s)
        out = sp.apply_proposal(self.s, p.id)
        self.assertTrue(out["ok"], out)
        self.assertIn("checked", out["message"])
        again = sp.apply_proposal(self.s, p.id)
        self.assertIn("not applied a second time", again["message"])
        saved = so.Objectives.from_prefs((v2.get_strategy_v2(self.s, "G") or {}).get("preferences"))
        self.assertEqual((saved.requirements, saved.prioritize, saved.keep), ({"AVG": 0.26}, ["HR", "RBI"], ["SB"]))
        r = self.ask("Who should I research next?")
        self.assertIn("ranked by Good balanced lineup's objectives", r.answer)
        self.assertNotIn("players below it aren't recommended", r.answer)  # the full definitions stay out of every answer
        for line in r.answer.splitlines():
            if line.startswith(tuple(f"{i}. **" for i in range(1, 7))):
                avg = float("0" + line.split(" AVG")[0].split("· ")[-1])
                self.assertGreaterEqual(avg, 0.26, line)  # the requirement is applied
        r = self.ask("Does José Ramírez fit my strategy?")
        self.assertRegex(r.answer, r"^\*\*(?:Yes|Mostly|Partly|No) — Jos[eé] Ram[ií]rez")  # a direct verdict
        saved_high = so.Objectives(requirements={"AVG": 0.4})
        work.edit(self.s, "G", v2.set_preferences, {"obj_require": saved_high.to_prefs()["obj_require"]})
        work.save(self.s, "G")
        r = self.ask("Does José Ramírez fit my strategy?")
        self.assertIn("does not meet a requirement", r.answer)
        self.assertIn("you require .400", r.answer)

    def test_other_strategy_is_unaffected(self) -> None:
        self.ask(OWNER)
        sp.apply_proposal(self.s, sp.pending(self.s).id)
        self.s.pop(work.WORK_KEY, None)
        work.open_strategy(self.s, "P")
        work.select(self.s, "P")
        self.assertTrue(so.saved_for(self.s).empty())
        r = self.ask("Who should I research next?")
        self.assertNotIn("saved objectives", r.answer)

    def test_unsaved_edits_are_not_saved_objectives(self) -> None:
        work.edit(self.s, "G", v2.set_preferences, so.Objectives(requirements={"AVG": 0.3}).to_prefs())
        self.assertTrue(so.saved_for(self.s, "G").empty())

    def test_additional_candidates_are_the_next_ones_and_the_count_is_respected(self) -> None:
        first = self.ask("Who should I research next?").answer
        more = self.ask("Find five additional candidates.").answer
        names = lambda a: [ln.split("**")[1] for ln in a.splitlines() if ln[:1].isdigit() and "**" in ln]
        self.assertFalse(set(names(first)) & set(names(more)), (names(first), names(more)))
        self.assertLessEqual(len(names(more)), 5)


class QueueIsNotARoster(unittest.TestCase):
    """Owner 2026-12-09: a ranked queue lists possible targets, not one team; during a draft use the drafted roster."""

    def test_queue_figure_is_labelled_hypothetical(self) -> None:
        rows = [{"player_id": "a", "name": "A", "BA": 0.3, "AB": 500, "fit": 50.0, "type": "Established"}]
        _out, notes = so.adjust(rows, so.Objectives(team_targets={"AVG": 0.29}), queue_rows=[{"BA": 0.25, "AB": 500}])
        self.assertIn("targets, not a roster", notes[0])
        _out, notes = so.adjust(rows, so.Objectives(team_targets={"AVG": 0.29}), queue_rows=[{"BA": 0.25, "AB": 500}],
                                team_label=so.TEAM_DRAFTED)
        self.assertIn("your drafted team", notes[0])

    def test_live_draft_uses_the_drafted_roster(self) -> None:
        from unittest import mock

        from ami_assistant import strategy_review as sr

        snap = {"user_roster": ["Aaron Judge", "Juan Soto"], "live_source": True}
        with mock.patch("ami_assistant.tools.draft._snapshot", return_value=(snap, None)):
            players, label = sr.team_basis({})
        self.assertEqual((players, label), (["Aaron Judge", "Juan Soto"], so.TEAM_DRAFTED))
        with mock.patch("ami_assistant.tools.draft._snapshot", return_value=({}, None)):
            self.assertEqual(sr.team_basis({})[1], so.TEAM_QUEUE)


class OwnerSentenceTests(unittest.TestCase):
    """2026-12-10: lists after one verb, "home runs" without "runs", balanced team production, positions."""

    def got(self, text: str) -> dict:
        return {k: v for k, v in so.parse(text).to_prefs().items() if v is not None}

    def test_the_whole_set_in_one_sentence(self) -> None:
        self.assertEqual(self.got(
            "I want my strategy to only consider players with a batting average of at least .250 and at least 120 games per season, "
            "prioritize AVG and RBI, keep HR, R, SB and OPS at a reasonable level, prefer players whose home runs are improving, and "
            "target a team batting average of .275 with balanced team production."),
            {"obj_require": ["G>=120", "AVG>=0.25"], "obj_prioritize": ["RBI", "AVG"], "obj_keep": ["HR", "R", "SB", "OPS"],
             "obj_improving": ["HR"], "obj_team": ["AVG>=0.275", "balance"]})

    def test_lists(self) -> None:
        self.assertEqual(set(self.got("my strategy should prioritize HR, RBI, steals")["obj_prioritize"]), {"HR", "RBI", "SB"})
        self.assertEqual(self.got("prefer players whose RBI are improving"), {"obj_improving": ["RBI"]})

    def test_positions_allowed_and_wanted(self) -> None:
        self.assertEqual(self.got("my strategy should prioritize shortstops and first basemen"), {"obj_positions": ["1B", "SS"]})
        self.assertEqual(self.got("my strategy should only consider first base, second base, shortstop, third base and outfield"),
                         {"obj_eligible": ["1B", "2B", "3B", "SS", "OF"]})
        self.assertEqual(self.got("my strategy should prioritize catchers and RBI"), {"obj_positions": ["C"], "obj_prioritize": ["RBI"]})


if __name__ == "__main__":
    unittest.main()
