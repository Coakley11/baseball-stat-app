"""Simulator -> Live Draft conversion: intentional extension, team renaming, stable identity, roster suggestions."""

from __future__ import annotations

import copy
import unittest

import pandas as pd

import simulator_live_conversion as slc
from tests.test_simulator_live_conversion import _board, _init_room, _pool

TEAMS = ["Team A", "Team B"]
SIX = ["Aaron Judge", "Juan Soto", "Ronald Acuna Jr.", "Freddie Freeman", "Matt Olson", "Bobby Witt Jr."]
FLEX = {"roster_mode": slc.ROSTER_MODE_FLEXIBLE, "slots": {}, "slots_source": "", "mismatch_confirmed": False}


def _plan(players=SIX, *, rounds=3, your_team="Team A", total_rounds=None, team_names=None, pool=True,
          manage_team=None, **kw):
    board = _board(players, teams=TEAMS, rounds=rounds)
    return slc.plan_conversion(board, your_team=your_team, pool=_pool() if pool else None,
                               total_rounds=total_rounds, team_names=team_names, manage_team=manage_team,
                               **{**FLEX, **kw})


class ExtensionTests(unittest.TestCase):
    def test_complete_simulator_is_blocked_until_the_user_extends(self) -> None:
        plan = _plan()
        self.assertFalse(plan["ok"])
        self.assertTrue(plan["complete"])
        self.assertIn("Extend and Continue as Live Draft", " ".join(plan["problems"]))
        self.assertEqual((plan["rounds"], plan["original_rounds"], plan["extended"]), (3, 3, False))

    def test_extension_is_never_automatic(self) -> None:
        self.assertEqual(_plan(total_rounds=None)["rounds"], 3)
        self.assertEqual(_plan(total_rounds=3)["rounds"], 3)
        self.assertEqual(_plan(total_rounds=3)["extended"], False)

    def test_exact_scenario_two_teams_three_rounds_to_six_joe_and_sam(self) -> None:
        plan = _plan(total_rounds=6, team_names={"Team A": "Joe", "Team B": "Sam"})
        self.assertTrue(plan["ok"], plan["problems"])
        self.assertEqual(plan["teams"], ["Joe", "Sam"])
        self.assertEqual(plan["your_team"], "Joe")
        self.assertEqual((plan["original_rounds"], plan["rounds"], plan["completed_rounds"], plan["remaining_rounds"]),
                         (3, 6, 3, 3))
        self.assertEqual((plan["completed_picks"], plan["total_picks"], plan["remaining_picks"]), (6, 12, 6))
        self.assertEqual((plan["next_pick"], plan["next_round"], plan["next_team"]), (7, 4, "Sam"))
        self.assertEqual([r for r in plan["team_renames"]], [{"from": "Team A", "to": "Joe"}, {"from": "Team B", "to": "Sam"}])
        self.assertEqual([(p["pick"], p["team"]) for p in plan["picks"]],
                         [(1, "Joe"), (2, "Sam"), (3, "Sam"), (4, "Joe"), (5, "Joe"), (6, "Sam")])
        slots = plan["slots"]
        self.assertEqual(sum(slots.values()), 6)  # Flexible: one spot per (new total) round

    def test_built_room_keeps_the_six_picks_and_continues_at_pick_7(self) -> None:
        plan = _plan(total_rounds=6, team_names={"Team A": "Joe", "Team B": "Sam"})
        room = slc.build_converted_room(plan, {"timer_seconds": 60}, _pool(), init_room_fn=_init_room)
        self.assertEqual(room["teams"], ["Joe", "Sam"])
        self.assertEqual(len(room["pick_order"]), 12)
        self.assertEqual(room["current_pick_index"], 6)
        self.assertEqual([(r["Pick"], r["Team"], r["fullName"]) for r in room["draft_board"]],
                         [(1, "Joe", "Aaron Judge"), (2, "Sam", "Juan Soto"), (3, "Sam", "Ronald Acuna Jr."),
                          (4, "Joe", "Freddie Freeman"), (5, "Joe", "Matt Olson"), (6, "Sam", "Bobby Witt Jr.")])
        self.assertEqual(room["pick_order"][6]["Team"], "Sam")  # Pick 7 starts round 4 (snake: Sam first)
        self.assertEqual(room["config"]["picks_per_team"], 6)
        meta = room[slc.CONVERSION_META_KEY]
        self.assertEqual((meta["original_rounds"], meta["rounds"], meta["extended"]), (3, 6, True))

    def test_the_simulator_board_and_saved_copies_are_not_changed(self) -> None:
        board = _board(SIX, teams=TEAMS, rounds=3)
        before = board.copy(deep=True)
        slc.plan_conversion(board, your_team="Team A", pool=_pool(), total_rounds=6,
                            team_names={"Team A": "Joe", "Team B": "Sam"}, **FLEX)
        pd.testing.assert_frame_equal(board, before)

    def test_rounds_cannot_be_lowered_or_garbled(self) -> None:
        low = _plan(total_rounds=2)
        self.assertFalse(low["ok"])
        self.assertIn("cannot be lower", " ".join(low["problems"]))
        self.assertEqual(low["rounds"], 3)
        self.assertFalse(_plan(total_rounds="x")["ok"])

    def test_an_unfinished_board_can_also_be_extended(self) -> None:
        plan = _plan(SIX[:4], total_rounds=5)
        self.assertTrue(plan["ok"], plan["problems"])
        self.assertEqual((plan["next_pick"], plan["total_picks"], plan["remaining_picks"]), (5, 10, 6))

    def test_roster_slots_are_validated_against_the_new_total(self) -> None:
        slots = {"C": 0, "1B": 1, "2B": 0, "3B": 0, "SS": 1, "OF": 3, "DH": 0, "P": 0, "BN": 1}  # 6
        ok = _plan(total_rounds=6, roster_mode=slc.ROSTER_MODE_POSITIONS, slots=slots)
        self.assertEqual(ok["slot_difference"], 0)
        self.assertTrue(ok["ok"], ok["problems"])
        stale = _plan(total_rounds=None, roster_mode=slc.ROSTER_MODE_POSITIONS, slots=slots)
        self.assertNotEqual(stale["slot_difference"], 0)  # against the original 3 rounds it would not fit


class RenameTests(unittest.TestCase):
    def test_names_must_be_unique_and_present(self) -> None:
        dup = _plan(total_rounds=6, team_names={"Team A": "Joe", "Team B": "joe"})
        self.assertFalse(dup["ok"])
        self.assertEqual(dup["teams"], TEAMS)
        blank = _plan(total_rounds=6, team_names={"Team A": " ", "Team B": "Sam"})
        self.assertFalse(blank["ok"])

    def test_swapping_names_keeps_each_teams_picks(self) -> None:
        plan = _plan(total_rounds=6, team_names={"Team A": "Team B", "Team B": "Team A"})
        self.assertTrue(plan["ok"], plan["problems"])
        self.assertEqual(plan["your_team"], "Team B")
        self.assertEqual(plan["picks"][0]["team"], "Team B")  # pick 1 stays with the same (renamed) team

    def test_user_manages_joe_and_every_original_team_b_pick_belongs_to_joe(self) -> None:
        plan = _plan(total_rounds=6, team_names={"Team A": "Sam", "Team B": "Joe"}, manage_team="Team B")
        self.assertTrue(plan["ok"], plan["problems"])
        self.assertEqual(plan["your_team"], "Joe")
        self.assertEqual([p["pick"] for p in plan["picks"] if p["team"] == "Joe"], [2, 3, 6])  # original Team B
        self.assertEqual([p["pick"] for p in plan["picks"] if p["team"] == "Sam"], [1, 4, 5])  # original Team A
        self.assertEqual(plan["teams"], ["Sam", "Joe"])
        self.assertEqual(plan["next_team"], "Joe")  # Pick 7 starts round 4 (snake): the original Team B
        self.assertTrue(plan["your_team_changed"])
        other = _plan(total_rounds=6, team_names={"Team A": "Sam", "Team B": "Joe"}, manage_team="Team A")
        self.assertNotEqual(plan["conversion_key"], other["conversion_key"])
        self.assertEqual(plan["source_key"], other["source_key"])
        bad = _plan(manage_team="Nobody")
        self.assertFalse(bad["ok"])

    def test_team_count_is_locked(self) -> None:
        plan = _plan(total_rounds=6)
        self.assertEqual((plan["team_count"], len(plan["teams"])), (2, 2))

    def test_renaming_alone_works_without_extension(self) -> None:
        plan = _plan(SIX[:4], team_names={"Team A": "Joe"})
        self.assertTrue(plan["ok"], plan["problems"])
        self.assertEqual(plan["teams"], ["Joe", "Team B"])


class IdentityTests(unittest.TestCase):
    def test_source_key_ignores_rounds_and_names_but_the_conversion_key_does_not(self) -> None:
        base = _plan(SIX[:4])
        ext = _plan(SIX[:4], total_rounds=5)
        named = _plan(SIX[:4], total_rounds=5, team_names={"Team A": "Joe"})
        self.assertEqual(base["source_key"], ext["source_key"])
        self.assertEqual(base["source_key"], named["source_key"])
        self.assertEqual(base["conversion_key"], base["source_key"])
        self.assertEqual(len({base["conversion_key"], ext["conversion_key"], named["conversion_key"]}), 3)
        self.assertEqual(ext["conversion_key"], _plan(SIX[:4], total_rounds=5)["conversion_key"])

    def test_simultaneous_starts_with_different_choices_still_make_one_live_draft(self) -> None:
        owner = "user:u1|ws:w1"
        plan_a = _plan(SIX[:4], total_rounds=5, team_names={"Team A": "Joe"})
        plan_b = _plan(SIX[:4], total_rounds=6)
        self.assertNotEqual(plan_a["conversion_key"], plan_b["conversion_key"])
        ids = []
        for plan in (plan_a, plan_b):
            slc.reset_registry_for_tests()  # separate server processes
            _s, room = slc.claim_conversion(
                owner, plan["conversion_key"],
                lambda plan=plan: slc.build_converted_room(plan, {}, _pool(), init_room_fn=_init_room),
                id_key=plan["source_key"])
            ids.append(room["draft_room_id"])
        self.assertEqual(ids[0], ids[1])
        self.assertEqual(ids[0], slc.stable_room_id(owner, plan_a["source_key"]))

    def test_conflicting_choices_in_one_process_first_start_wins_and_is_communicated(self) -> None:
        owner = "user:u1|ws:w1"
        first = _plan(SIX[:4], total_rounds=6, team_names={"Team A": "Joe", "Team B": "Sam"})
        second = _plan(SIX[:4], total_rounds=5, team_names={"Team A": "Ann", "Team B": "Bo"})
        slc.reset_registry_for_tests()
        out = []
        for plan in (first, second, first):
            out.append(slc.claim_conversion(
                owner, plan["conversion_key"],
                lambda plan=plan: slc.build_converted_room(plan, {}, _pool(), init_room_fn=_init_room),
                id_key=plan["source_key"]))
        self.assertEqual([o[0] for o in out], ["created", "attached_other", "attached"])
        self.assertEqual(len({o[1]["draft_room_id"] for o in out}), 1)
        self.assertEqual(out[1][1]["teams"], ["Joe", "Sam"])  # the first configuration was kept
        view = slc.accepted_configuration_view(second, out[1][1])
        self.assertEqual((view["rounds"], view["teams"], view["your_team"]), (6, ["Joe", "Sam"], "Joe"))
        note = slc.accepted_configuration_note(view, second)
        self.assertIn("first", note)
        self.assertIn("6 total rounds", note)
        self.assertIn("were not applied", note)
        self.assertIn(note, slc.success_message(view, attached=True, draft_room_id="X", accepted_note=note))

    def test_a_new_draft_after_ending_gets_a_new_id(self) -> None:
        owner = "user:u1|ws:w1"
        plan = _plan(SIX[:4], total_rounds=5)
        first = slc.stable_room_id(owner, plan["source_key"])
        self.assertNotEqual(first, slc.stable_room_id(owner, plan["source_key"], {first}))


class RosterSuggestionTests(unittest.TestCase):
    def test_players_without_a_spot_are_named_and_a_swap_is_suggested(self) -> None:
        # Three OF picks for Team A, but only one OF slot.
        players = ["Aaron Judge", "Matt Olson", "Freddie Freeman", "Ronald Acuna Jr.", "Juan Soto", "Bobby Witt Jr."]
        slots = {"C": 3, "1B": 1, "2B": 0, "3B": 0, "SS": 1, "OF": 1, "DH": 0, "P": 0, "BN": 0}
        plan = _plan(players, total_rounds=6, roster_mode=slc.ROSTER_MODE_POSITIONS, slots=slots,
                     your_team="Team A")
        stat = {t["team"]: t for t in plan["team_status"]}
        self.assertTrue(any(t.get("fit_failed") for t in stat.values()), stat)
        bad = next(t for t in stat.values() if t.get("fit_failed"))
        self.assertTrue(bad["unplaced"])
        sug = plan.get("roster_suggestion") or {}
        self.assertTrue(sug.get("resolves"), sug)
        self.assertEqual(sum(sug["slots"].values()), sum(slots.values()))  # no bench slot is added
        self.assertEqual(sug["slots"]["BN"], 0)
        self.assertGreater(sug["slots"]["OF"], slots["OF"])
        fixed = slc.team_compatibility(plan["teams"], plan["picks"], plan["resolved"], sug["slots"], plan["rounds"])
        self.assertFalse(any(t.get("fit_failed") for t in fixed))
        self.assertNotEqual(slots, sug["slots"])
        self.assertEqual(slots["C"], 3)  # the user's own slots are untouched


class PanelChoiceTests(unittest.TestCase):
    def test_panel_keys_round_trip_into_the_plan_inputs(self) -> None:
        session = {slc.PANEL_MANAGE_TEAM_KEY: "Team B", slc.PANEL_MODE_KEY: slc.ROSTER_MODE_FLEXIBLE, slc.PANEL_ROUNDS_KEY: 6,
                   slc.PANEL_TEAM_PREFIX + "Team A": "Joe", slc.PANEL_TEAM_PREFIX + "Team B": "Sam"}
        choice = slc.confirm_panel_roster(session)
        inputs = slc.roster_inputs(choice)
        self.assertEqual((inputs["total_rounds"], inputs["team_names"]), (6, {"Team A": "Joe", "Team B": "Sam"}))
        self.assertEqual(inputs["manage_team"], "Team B")
        slc.clear_panel_roster(session)
        self.assertEqual([k for k in session if str(k).startswith("sim_convert")], [])


if __name__ == "__main__":
    unittest.main()
