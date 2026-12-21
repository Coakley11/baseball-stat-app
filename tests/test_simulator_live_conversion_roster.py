"""Simulator -> Live Draft conversion (Phase B): roster choice, prefill source, per-team compatibility,
slots-vs-rounds confirmation, preview, and Cancel."""

from __future__ import annotations

import copy
import unittest
import unittest.mock

import pandas as pd

import simulator_live_conversion as slc
from tests.test_simulator_live_conversion import FIRST_EIGHT, _board, _convert, _pool, _sim_snapshot

TEAMS = ["Daniel", "Team 2", "Team 3"]
LEAGUE_ID = "lg-1"


def _league_store(roster_slots: dict | None, *, name: str = "Robbins League") -> dict:
    ctx = {
        "league_context_id": LEAGUE_ID,
        "league_name": name,
        "display_name": name,
        "roster_settings": {"roster_slots": dict(roster_slots or {}), "slot_instances": []},
        "league_rosters": {},
    }
    return {"contexts": {LEAGUE_ID: ctx}, "active_league_context_id": LEAGUE_ID}


def _saved_prefs(slots: dict[str, int]) -> dict:
    settings = {slc.LIVE_SLOT_KEYS[pos]: n for pos, n in slots.items()}
    settings["live_draft_timer"] = "60 seconds"
    return {"_user_page_preferences": {"live_draft_setup": {"user_id": "", "workspace_id": "", "settings": settings}}}


def _base_session(players: list[str] | None = None, **extra) -> dict:
    """A Simulator session with no roster choice yet (the panel has not been used)."""
    session = {
        "draft_room_table": _board(FIRST_EIGHT if players is None else players),
        "room_your_team": "Daniel",
        "draft_queue": ["Aaron Judge"],
        "_simulator_board_epoch": 3,
    }
    session.update(extra)
    return session


def _choose(session: dict, mode: str, slots: dict[str, int] | None = None, *, confirm_mismatch: bool = False) -> dict:
    """What the user does in the panel: seed, pick a mode, set slots, press Start (confirm)."""
    slc.seed_panel_roster(session)
    session[slc.PANEL_MODE_KEY] = mode
    for pos, n in (slots or {}).items():
        session[slc.PANEL_SLOT_KEYS[pos]] = n
    if confirm_mismatch:
        session[slc.PANEL_MISMATCH_OK_KEY] = True
    return slc.confirm_panel_roster(session)


SIX = {"C": 1, "1B": 1, "2B": 1, "3B": 0, "SS": 1, "OF": 1, "DH": 1, "P": 0, "BN": 0}


class _Base(unittest.TestCase):
    def setUp(self) -> None:
        slc.reset_registry_for_tests()


class TestRosterModes(_Base):
    def test_flexible_roster_size_equals_rounds_and_any_player_fits(self) -> None:
        # Daniel drafts three catchers and a pitcher: impossible in most position rosters, fine in Flexible.
        players = ["Adley Rutschman", "Freddie Freeman", "Marcus Semien", "Bobby Witt Jr.", "Aaron Judge",
                   "Cal Raleigh", "William Contreras", "Matt Olson", "Pete Alonso", "Gerrit Cole"]
        session = _base_session(players)
        _choose(session, slc.ROSTER_MODE_FLEXIBLE)
        out = _convert(session)
        self.assertEqual(out["status"], "created", out["gate"]["problems"])
        plan, room = out["plan"], out["room"]
        self.assertEqual(plan["roster_mode"], slc.ROSTER_MODE_FLEXIBLE)
        self.assertEqual(sum(plan["slots"].values()), plan["rounds"])
        self.assertEqual(plan["slots"]["BN"], 6)
        self.assertEqual(plan["slots_source"], slc.FLEXIBLE_SLOTS_SOURCE)
        self.assertEqual({t["status"] for t in plan["team_status"]}, {slc.TEAM_COMPATIBLE})
        self.assertEqual(room["config"]["roster_mode"], slc.ROSTER_MODE_FLEXIBLE)
        self.assertEqual(room["config"][slc.ROSTER_SCOPE_CONFIG_KEY], slc.ROSTER_SCOPE_THIS_DRAFT)
        self.assertEqual(sum(room["config"]["slots"].values()), 6)
        self.assertEqual([r["Pick"] for r in room["draft_board"]], list(range(1, 11)))

    def test_position_based_plan_uses_the_panel_slots(self) -> None:
        session = _base_session()
        _choose(session, slc.ROSTER_MODE_POSITIONS, SIX)
        out = _convert(session)
        self.assertEqual(out["status"], "created", out["gate"]["problems"])
        self.assertEqual(out["plan"]["roster_mode"], slc.ROSTER_MODE_POSITIONS)
        self.assertEqual(out["room"]["config"]["slots"]["C"], 1)
        self.assertEqual(sum(out["room"]["config"]["slots"].values()), 6)
        self.assertEqual(out["plan"]["slots_source"], "Entered in this panel for this draft")

    def test_no_roster_choice_blocks_without_a_default(self) -> None:
        session = _base_session()
        plan = slc.plan_from_session(session, pool=_pool())
        self.assertFalse(plan["ok"])
        self.assertTrue(any("Choose the roster" in p for p in plan["problems"]))
        self.assertEqual(_convert(session)["status"], "blocked")
        self.assertNotIn("live_draft_room", session)

    def test_position_based_with_missing_slots_blocks(self) -> None:
        session = _base_session()
        _choose(session, slc.ROSTER_MODE_POSITIONS, {"C": 1, "1B": 1})  # the rest never entered
        out = _convert(session)
        self.assertEqual(out["status"], "blocked")
        self.assertTrue(any("Enter the Position-based roster slots" in p for p in out["gate"]["problems"]))


class TestPrefillSource(_Base):
    def test_active_league_prefills_with_its_name_and_general_p(self) -> None:
        league = _league_store({"C": 1, "1B": 1, "2B": 1, "SS": 1, "OF": 3, "UTIL": 1, "SP": 2, "RP": 1,
                                "BN": 3, "IL": 2, "CI": 1})
        session = _base_session(fantasy_league_context_state=league,
                                page_filter_state=_saved_prefs({"C": 2, "BN": 4}))
        pre = slc.prefill_position_slots(session)
        self.assertEqual(pre["source"], slc.SOURCE_LEAGUE)
        self.assertEqual(pre["label"], "From your active league Robbins League")
        self.assertEqual(pre["slots"]["P"], 3)  # SP + RP -> general P; no separate SP/RP slots
        self.assertEqual(pre["slots"]["DH"], 1)  # UTIL
        self.assertNotIn("SP", pre["slots"])
        notes = " ".join(pre["notes"])
        self.assertIn("SP 2, RP 1 counted as general P", notes)
        self.assertIn("IL 2 left out", notes)
        self.assertIn("CI 1 left out", notes)

    def test_saved_draft_settings_prefill_when_no_league(self) -> None:
        session = _base_session(page_filter_state=_saved_prefs(SIX))
        pre = slc.prefill_position_slots(session)
        self.assertEqual((pre["source"], pre["label"]), (slc.SOURCE_SAVED, "From the saved draft settings"))
        self.assertEqual(pre["slots"], SIX)

    def test_league_without_roster_slots_falls_back_to_saved_settings(self) -> None:
        session = _base_session(fantasy_league_context_state=_league_store({}),
                                page_filter_state=_saved_prefs(SIX))
        self.assertEqual(slc.prefill_position_slots(session)["source"], slc.SOURCE_SAVED)

    def test_no_source_leaves_slots_empty_and_never_uses_assistant_or_strategy(self) -> None:
        session = _base_session(
            draft_assistant_position_needs={"C": 1, "SS": 1},
            strategy_open_slots={"OF": 3},
            live_slot_c=1, live_slot_bench=5,  # unsaved Live setup widgets are not "saved settings"
        )
        pre = slc.prefill_position_slots(session)
        self.assertEqual(pre["source"], slc.SOURCE_NONE)
        self.assertIsNone(pre["slots"])
        slc.seed_panel_roster(session)
        session[slc.PANEL_MODE_KEY] = slc.ROSTER_MODE_POSITIONS
        self.assertTrue(all(session.get(k) is None for k in slc.PANEL_SLOT_KEYS.values()))
        choice = slc.panel_roster_choice(session)
        self.assertIsNone(choice["position_slots"])
        self.assertEqual(len(choice["missing"]), 9)

    def test_reading_the_sources_writes_nothing(self) -> None:
        session = _base_session()
        before = set(session)
        slc.prefill_position_slots(session)
        self.assertEqual(set(session), before)  # no league store or preference block created

    def test_editing_in_the_panel_changes_neither_league_nor_saved_settings(self) -> None:
        league = _league_store(SIX)
        prefs = _saved_prefs({**SIX, "BN": 2})
        session = _base_session(fantasy_league_context_state=league, page_filter_state=prefs,
                                live_slot_c=1, live_slot_bench=0)
        league_before, prefs_before = copy.deepcopy(league), copy.deepcopy(prefs)
        slc.seed_panel_roster(session)
        self.assertEqual(session[slc.PANEL_SLOT_KEYS["C"]], 1)  # prefilled from the league
        edited = {**SIX, "C": 2, "DH": 0}
        choice = _choose(session, slc.ROSTER_MODE_POSITIONS, edited)
        self.assertEqual(choice["source_label"], "From your active league Robbins League, changed in this panel "
                                                 "for this draft only")
        out = _convert(session)
        self.assertEqual(out["status"], "created", out["gate"]["problems"])
        self.assertEqual(out["room"]["config"]["slots"]["C"], 2)
        self.assertEqual(session["fantasy_league_context_state"], league_before)
        # The saved draft settings (the Live Draft room itself is also kept in page_filter_state).
        self.assertEqual(session["page_filter_state"]["_user_page_preferences"],
                         prefs_before["_user_page_preferences"])
        self.assertEqual((session["live_slot_c"], session["live_slot_bench"]), (1, 0))

    def test_converted_draft_slots_are_not_mirrored_into_live_setup(self) -> None:
        from live_draft_roster_slots import sync_live_slot_widgets_from_config

        session = _base_session(live_slot_c=1, live_slot_bench=5)
        _choose(session, slc.ROSTER_MODE_FLEXIBLE)
        room = _convert(session)["room"]
        sync_live_slot_widgets_from_config(session, room["config"])
        self.assertEqual((session["live_slot_c"], session["live_slot_bench"]), (1, 5))
        # An ordinary Live Draft still mirrors its slots into the setup widgets.
        sync_live_slot_widgets_from_config(session, {"slots": {"C": 2, "BN": 3}})
        self.assertEqual((session["live_slot_c"], session["live_slot_bench"]), (2, 3))

    def test_blocked_start_reopens_with_the_confirmed_choice(self) -> None:
        session = _base_session(page_filter_state=_saved_prefs(SIX))
        _choose(session, slc.ROSTER_MODE_POSITIONS, {**SIX, "BN": 3})
        # Streamlit drops the panel's widget keys while the panel is hidden for Start.
        for key in (slc.PANEL_MODE_KEY, *slc.PANEL_SLOT_KEYS.values()):
            session.pop(key, None)
        slc.seed_panel_roster(session)
        self.assertEqual(session[slc.PANEL_MODE_KEY], slc.ROSTER_MODE_POSITIONS)
        self.assertEqual(session[slc.PANEL_SLOT_KEYS["BN"]], 3)

    def test_opening_the_panel_prefills_again(self) -> None:
        import streamlit as st

        from draft_ui import on_open_simulator_convert_panel

        session = _base_session(page_filter_state=_saved_prefs(SIX))
        _choose(session, slc.ROSTER_MODE_FLEXIBLE)
        with unittest.mock.patch.object(st, "session_state", session), \
                unittest.mock.patch("draft_ui.record_start_live_draft_diagnostics"), \
                unittest.mock.patch("draft_ui.seed_sim_convert_settings_from_canonical"):
            on_open_simulator_convert_panel()
        self.assertNotIn(slc.CONFIRMED_ROSTER_KEY, session)
        self.assertNotIn(slc.PANEL_MODE_KEY, session)
        slc.seed_panel_roster(session)
        self.assertEqual(session[slc.PANEL_SLOT_KEYS["OF"]], 1)


def _rows(entries: list[tuple[str, str, list[str]]]) -> tuple[list[dict], list[dict]]:
    picks, resolved = [], []
    for i, (team, name, positions) in enumerate(entries, start=1):
        picks.append({"pick": i, "team": team, "player": name})
        resolved.append({"fullName": name, "Primary Position": "/".join(positions)})
    return picks, resolved


class TestTeamCompatibility(_Base):
    SLOTS = {"C": 1, "1B": 1, "2B": 0, "3B": 0, "SS": 1, "OF": 1, "DH": 1, "P": 0, "BN": 1}  # 6

    def _status(self, entries, slots=None, rounds=6, teams=None) -> dict[str, dict]:
        picks, resolved = _rows(entries)
        teams = teams or list(dict.fromkeys(e[0] for e in entries))
        out = slc.team_compatibility(teams, picks, resolved, slots or self.SLOTS, rounds)
        return {t["team"]: t for t in out}

    def test_compatible_when_every_required_position_is_covered(self) -> None:
        st = self._status([("Full", "A", ["C"]), ("Full", "B", ["1B"]), ("Full", "C", ["SS"]),
                           ("Full", "D", ["OF"]), ("Full", "E", ["DH"])])
        self.assertEqual(st["Full"]["status"], slc.TEAM_COMPATIBLE)
        self.assertEqual((st["Full"]["picks_left"], st["Full"]["open_bench"]), (1, 1))

    def test_multi_position_player_is_placed_where_needed(self) -> None:
        # Betts (2B/SS/OF) takes SS so Soto keeps OF; C, 1B and UTIL are still open with 4 picks left.
        st = self._status([("Multi", "Mookie Betts", ["2B", "SS", "OF"]), ("Multi", "Juan Soto", ["OF"])])
        self.assertEqual(st["Multi"]["status"], slc.TEAM_INCOMPLETE)
        self.assertEqual(sorted(st["Multi"]["open_required"]), ["1B", "C", "UTIL"])

    def test_util_and_bench_take_the_extra_players(self) -> None:
        # Three catchers: C, UTIL and BN. 1B, SS and OF are open with exactly 3 picks left.
        st = self._status([("Catchers", n, ["C"]) for n in ("A", "B", "C")])
        self.assertEqual(st["Catchers"]["status"], slc.TEAM_INCOMPLETE)
        self.assertEqual(sorted(st["Catchers"]["open_required"]), ["1B", "OF", "SS"])
        self.assertEqual(st["Catchers"]["open_bench"], 0)

    def test_existing_player_without_a_spot_is_impossible(self) -> None:
        st = self._status([("Catchers", n, ["C"]) for n in ("A", "B", "C", "D")])
        self.assertEqual(st["Catchers"]["status"], slc.TEAM_IMPOSSIBLE)
        self.assertIn("only 3 of its 4 picks fit", st["Catchers"]["reason"])

    def test_required_positions_beyond_the_picks_left_are_impossible(self) -> None:
        # 7 slots for 6 rounds (confirmed): two pitchers on the bench leave 5 required spots, 4 picks.
        slots = {"C": 1, "1B": 1, "SS": 1, "OF": 1, "DH": 1, "P": 0, "BN": 2}
        st = self._status([("Arms", "Gerrit Cole", ["SP"]), ("Arms", "Will Smith", ["RP"])], slots=slots)
        self.assertEqual(st["Arms"]["status"], slc.TEAM_IMPOSSIBLE)
        self.assertIn("still needs 5 required spot(s)", st["Arms"]["reason"])
        self.assertIn("only 4 pick(s) left", st["Arms"]["reason"])

    def test_team_without_picks_is_classified_too(self) -> None:
        st = self._status([("A", "Adley Rutschman", ["C"])], teams=["A", "Empty"])
        self.assertEqual(st["Empty"]["status"], slc.TEAM_INCOMPLETE)
        self.assertEqual(st["Empty"]["picks_left"], 6)

    def test_impossible_team_blocks_start_and_nothing_is_created(self) -> None:
        players = ["Adley Rutschman", "Freddie Freeman", "Marcus Semien", "Bobby Witt Jr.", "Aaron Judge",
                   "Cal Raleigh", "William Contreras"]  # Daniel: three catchers, SIX has one C + UTIL, no BN
        session = _base_session(players)
        _choose(session, slc.ROSTER_MODE_POSITIONS, SIX)
        before = _sim_snapshot(session)
        out = _convert(session)
        self.assertEqual(out["status"], "blocked")
        statuses = {t["team"]: t["status"] for t in out["plan"]["team_status"]}
        self.assertEqual(statuses["Daniel"], slc.TEAM_IMPOSSIBLE)
        self.assertEqual(statuses["Team 2"], slc.TEAM_INCOMPLETE)
        self.assertNotIn("live_draft_room", session)
        self.assertEqual(_sim_snapshot(session), before)

    def test_every_team_is_reported_in_the_plan(self) -> None:
        session = _base_session()
        _choose(session, slc.ROSTER_MODE_POSITIONS, SIX)
        plan = slc.plan_from_session(session, pool=_pool())
        self.assertTrue(plan["ok"], plan["problems"])
        self.assertEqual([t["team"] for t in plan["team_status"]], TEAMS)
        rows = slc.team_status_rows(plan)
        self.assertEqual(rows[0]["Team"], "Daniel (you)")
        self.assertEqual((rows[0]["Picks made"], rows[0]["Picks left"]), (3, 3))


class TestSlotsVersusRounds(_Base):
    SEVEN = {**SIX, "BN": 1}

    def test_more_slots_than_rounds_needs_explicit_confirmation(self) -> None:
        session = _base_session()
        _choose(session, slc.ROSTER_MODE_POSITIONS, self.SEVEN)
        out = _convert(session)
        self.assertEqual(out["status"], "blocked")
        self.assertTrue(any("7 slots" in p and "6 rounds" in p and "confirm" in p for p in out["gate"]["problems"]))
        self.assertNotIn("live_draft_room", session)

        _choose(session, slc.ROSTER_MODE_POSITIONS, self.SEVEN, confirm_mismatch=True)
        ok = _convert(session)
        self.assertEqual(ok["status"], "created", ok["gate"]["problems"])
        self.assertEqual(ok["room"]["config"]["slots"]["BN"], 1)  # exactly what was confirmed, nothing added
        self.assertEqual(sum(ok["room"]["config"]["slots"].values()), 7)

    def test_fewer_slots_than_rounds_blocks_even_when_confirmed(self) -> None:
        session = _base_session()
        _choose(session, slc.ROSTER_MODE_POSITIONS, {**SIX, "DH": 0}, confirm_mismatch=True)
        out = _convert(session)
        self.assertEqual(out["status"], "blocked")
        self.assertTrue(any("5 slots" in p and "no roster spot" in p for p in out["gate"]["problems"]))

    def test_required_slots_beyond_rounds_cannot_be_confirmed(self) -> None:
        session = _base_session()
        _choose(session, slc.ROSTER_MODE_POSITIONS, {**SIX, "3B": 1}, confirm_mismatch=True)  # 7 required
        out = _convert(session)
        self.assertEqual(out["status"], "blocked")
        self.assertTrue(any("required (non-bench)" in p for p in out["gate"]["problems"]))

    def test_adjust_sets_the_bench_so_slots_equal_rounds(self) -> None:
        session = _base_session()
        _choose(session, slc.ROSTER_MODE_POSITIONS, {**SIX, "BN": 3}, confirm_mismatch=True)
        self.assertTrue(slc.adjust_bench_to_rounds(session, 6))
        self.assertEqual(session[slc.PANEL_SLOT_KEYS["BN"]], 0)
        self.assertNotIn(slc.PANEL_MISMATCH_OK_KEY, session)
        plan = slc.plan_from_session(session, pool=_pool(), roster=slc.panel_roster_choice(session))
        self.assertTrue(plan["ok"], plan["problems"])
        self.assertEqual(plan["slot_difference"], 0)


class TestPreviewAndCancel(_Base):
    def test_preview_lists_everything_start_will_apply(self) -> None:
        session = _base_session(
            fantasy_league_context_state=_league_store(SIX),
            live_draft_scoring="Points",
            sim_convert_live_draft_timer="90 seconds",
            sim_convert_live_draft_proj_window=4,
            sim_convert_live_draft_proj_style="Aggressive",
            sim_convert_live_draft_auto_rule="Best Available",
        )
        slc.seed_panel_roster(session)
        session[slc.PANEL_MODE_KEY] = slc.ROSTER_MODE_POSITIONS
        plan = slc.plan_from_session(session, pool=_pool(), roster=slc.panel_roster_choice(session))
        rows = dict(slc.conversion_preview(plan, session))
        self.assertEqual(rows["Teams"], "3 — 1. Daniel, 2. Team 2, 3. Team 3")
        self.assertEqual(rows["Your team"], "Daniel")
        self.assertEqual((rows["Rounds"], rows["Total picks"]), ("6", "18"))
        self.assertTrue(rows["Completed picks"].startswith("8"))
        self.assertEqual(rows["Next pick"], "Pick 9 (round 3) — Team 3")
        self.assertEqual(rows["Roster"], "Position-based")
        self.assertEqual(rows["Roster slots"], "C 1, 1B 1, 2B 1, SS 1, OF 1, UTIL 1 = 6")
        self.assertEqual(rows["Slots source"], "From your active league Robbins League")
        self.assertEqual(rows["Scoring"], "Points (Live Draft setup)")
        self.assertEqual(rows["Stat window"], "4 years · Aggressive projections")
        self.assertEqual((rows["Timer per pick"], rows["Auto-pick"]), ("90 seconds", "Best Available"))
        self.assertEqual(rows["Draft type"], "Snake")

    def test_cancel_changes_no_draft_league_saved_settings_or_board(self) -> None:
        import streamlit as st

        from draft_ui import on_cancel_simulator_convert_panel

        league = _league_store(SIX)
        prefs = _saved_prefs({**SIX, "BN": 2})
        session = _base_session(fantasy_league_context_state=league, page_filter_state=prefs,
                                live_slot_c=1, _simulator_to_live_show_confirm=True)
        before = {k: (v.to_dict("records") if isinstance(v, pd.DataFrame) else copy.deepcopy(v))
                  for k, v in session.items()}
        # The user opens the panel, edits the roster, then cancels.
        slc.seed_panel_roster(session)
        session[slc.PANEL_MODE_KEY] = slc.ROSTER_MODE_POSITIONS
        session[slc.PANEL_SLOT_KEYS["C"]] = 3
        slc.plan_from_session(session, pool=_pool(), roster=slc.panel_roster_choice(session))
        with unittest.mock.patch.object(st, "session_state", session):
            on_cancel_simulator_convert_panel()
        self.assertNotIn("_simulator_to_live_show_confirm", session)
        self.assertNotIn("live_draft_room", session)
        self.assertNotIn("live_draft_state", session)
        self.assertNotIn(slc.CONFIRMED_ROSTER_KEY, session)
        panel_only = {slc.PANEL_MODE_KEY, slc.PANEL_PREFILL_KEY, *slc.PANEL_SLOT_KEYS.values()}
        after = {k: (v.to_dict("records") if isinstance(v, pd.DataFrame) else v)
                 for k, v in session.items() if k not in panel_only}
        before.pop("_simulator_to_live_show_confirm")
        self.assertEqual(after, before)


# The user's own Live Draft setup Roster Settings (C/1B/2B/3B/SS 1, OF 3, UTIL 1, BN 5 = 14).
USER_SETUP = {
    "live_slot_c": 1, "live_slot_1b": 1, "live_slot_2b": 1, "live_slot_3b": 1, "live_slot_ss": 1,
    "live_slot_of": 3, "live_slot_dh": 1, "live_slot_p": 0, "live_slot_bench": 5,
}
FOUR_TEAMS = ["Daniel", "Team 2", "Team 3", "Team 4"]


class TestConvertedRosterNeverReachesLiveSetup(_Base):
    """QA 2026-12-13: after a Flexible 4x3 conversion the setup showed BN 3. The panel's roster is for
    that draft only — start, play to completion, refresh and sign-in all keep the user's setup."""

    def _setup(self, session: dict) -> dict:
        return {k: session.get(k) for k in USER_SETUP}

    def _run(self, mode: str, slots: dict[str, int] | None = None) -> None:
        from unittest.mock import MagicMock

        from baseball_persistent_state import apply_baseball_disk_state, build_baseball_disk_state
        from live_draft_pick_engine import live_draft_make_pick
        from live_draft_state import (
            LIVE_DRAFT_ROOM_KEY,
            LIVE_DRAFT_STATE_KEY,
            apply_cloud_live_draft_state_if_allowed,
            prepare_live_draft_state,
            room_to_persist_dict,
            write_canonical_live_draft_state,
        )

        session = _base_session(**USER_SETUP)
        session["draft_room_table"] = _board(FIRST_EIGHT[:6], teams=FOUR_TEAMS, rounds=3)
        choice = _choose(session, mode, slots)
        self.assertFalse(choice.get("missing") and mode == slc.ROSTER_MODE_POSITIONS, choice)
        out = _convert(session)
        self.assertEqual(out["status"], "created", out.get("gate"))
        self.assertEqual(sum(out["room"]["config"]["slots"].values()), 3)
        session["active_page"] = "Live Draft Room"
        session.setdefault("page_filter_state", {})

        room = prepare_live_draft_state(session)  # the live room renders
        self.assertEqual(self._setup(session), USER_SETUP)

        pool = room["pool"]
        taken = set(room.get("drafted_player_ids") or [])
        for _, row in pool.iterrows():  # play it to completion (12 picks)
            if len(room["draft_board"]) >= len(room["pick_order"]):
                break
            if row["playerID"] in taken or row["Primary Position"] in ("SP", "RP"):
                continue
            ok, msg = live_draft_make_pick(room, row.to_dict(), enrich_pick_context=False)
            self.assertTrue(ok, msg)
            taken.add(row["playerID"])
        room["status"] = "completed"
        write_canonical_live_draft_state(session, room, reason="test_complete", local_edit=True)
        prepare_live_draft_state(session)
        self.assertEqual(len(session[LIVE_DRAFT_ROOM_KEY]["draft_board"]), 12)
        self.assertEqual(self._setup(session), USER_SETUP)

        # Refresh: the saved workspace comes back into a session holding the user's setup.
        st = MagicMock()
        st.session_state = session
        blob = build_baseball_disk_state(st)
        st2 = MagicMock()
        st2.session_state = {"page_filter_state": {}, **USER_SETUP}
        apply_baseball_disk_state(st2, blob)
        restored = prepare_live_draft_state(st2.session_state)
        self.assertEqual((restored or {}).get("config", {}).get(slc.ROSTER_SCOPE_CONFIG_KEY), slc.ROSTER_SCOPE_THIS_DRAFT)
        self.assertEqual(self._setup(st2.session_state), USER_SETUP)

        # Sign-in: the cloud copy of the draft is applied.
        cloud_blob = room_to_persist_dict(session[LIVE_DRAFT_ROOM_KEY])
        cloud = {LIVE_DRAFT_STATE_KEY: cloud_blob,
                 "page_filter_state": {"Live Draft Room": {LIVE_DRAFT_ROOM_KEY: cloud_blob}}}
        signed_in: dict = dict(USER_SETUP)
        self.assertTrue(apply_cloud_live_draft_state_if_allowed(signed_in, cloud))
        prepare_live_draft_state(signed_in)
        self.assertEqual(self._setup(signed_in), USER_SETUP)

    def test_flexible_three_rounds(self) -> None:
        self._run(slc.ROSTER_MODE_FLEXIBLE)

    def test_position_based_three_slots(self) -> None:
        self._run(slc.ROSTER_MODE_POSITIONS,
                  {"C": 0, "1B": 0, "2B": 0, "3B": 0, "SS": 0, "OF": 0, "DH": 1, "P": 0, "BN": 2})


if __name__ == "__main__":
    unittest.main()
