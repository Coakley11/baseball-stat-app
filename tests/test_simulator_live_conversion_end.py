"""Ending or deleting an UNFINISHED converted Live Draft (owner rule 2026-12-13).

6 Simulator picks -> convert -> some Live picks -> End or Delete: the Simulator returns automatically to the
board it was converted from (the Live picks are gone; teams, names, count, rounds, its team, format and lists
are as before), through refresh and sign-in, and the converted draft's team count and picks per team never
reach the Live Draft setup. A completed converted draft stays the current board; an ordinary Live Draft's
End/Delete is unchanged.
"""

from __future__ import annotations

import copy
import unittest
from types import SimpleNamespace
from unittest import mock

import pandas as pd

import simulator_board_history as h
import simulator_live_conversion as slc
from draft_room_state import (
    DRAFT_ROOM_TABLE_KEY,
    apply_programmatic_board_update,
    coerce_board_table,
    ensure_live_draft_synced_to_canonical_board,
    prepare_draft_room_state,
)
from live_draft_pick_engine import live_draft_make_pick
from live_draft_state import write_canonical_live_draft_state
from live_draft_termination import (
    is_live_draft_permanently_retired,
    permanently_delete_live_draft,
    permanently_end_live_draft,
    reset_live_runtime_for_new_live_draft,
)
from tests.test_simulator_live_conversion import _init_room, _pool

TEAMS = ["Daniel", "Team 2", "Team 3", "Team 4"]  # 4 teams x 3 rounds = 12 picks
# Daniel 1 · Team 2: 2 · Team 3: 3, 6 · Team 4: 4, 5 (each fits C / 1B / OF).
SIM_PICKS = ["Adley Rutschman", "Freddie Freeman", "Aaron Judge", "Cal Raleigh", "Matt Olson", "William Contreras"]
LIVE_PICKS = ["Juan Soto", "Pete Alonso", "Ronald Acuna Jr."]  # picks 7-9 (Team 2, Daniel, Daniel)
REST_PICKS = ["Kyle Schwarber", "Yordan Alvarez", "Shohei Ohtani"]  # picks 10-12: the draft completes
QUEUE = ["Juan Soto", "Bobby Witt Jr."]
FAVORITES = ["Bobby Witt Jr."]
FOCUS = ["Pete Alonso"]
LIVE_SETUP = {"live_draft_num_teams": 10, "live_draft_team_count": 10, "live_draft_picks_per_team": 15}
UNRELATED_KEPT = {"entry_id": "unrelated", "user_id": "", "workspace_id": "", "signature": "x", "pick_count": 2,
                  "records": [{"Round": 1, "Pick": 1, "Team": "A", "Player": "Mookie Betts"}]}


def _board(players: list[str]) -> pd.DataFrame:
    rows = []
    for pick in range(1, len(TEAMS) * 3 + 1):
        rnd, team = slc.snake_team_for_pick(TEAMS, pick)
        rows.append({"Round": rnd, "Pick": pick, "Team": team,
                     "Player": players[pick - 1] if pick <= len(players) else ""})
    return pd.DataFrame(rows)


def _players_by_pick(session: dict) -> dict[int, str]:
    table = coerce_board_table(session.get(DRAFT_ROOM_TABLE_KEY))
    return {int(p): str(n).strip() for p, n in zip(table["Pick"], table["Player"]) if str(n or "").strip()}


def _simulator_session() -> dict:
    session: dict = {
        "room_team_names": "\n".join(TEAMS), "room_team_count": 4, "room_rounds": 3, "room_format": "Roto",
        "room_your_team": "Team 3",
        "draft_queue": list(QUEUE), "workflow_favorite_targets": list(FAVORITES),
        "draft_assistant_focus_players": list(FOCUS),
        h.PREVIOUS_BOARDS_KEY: [copy.deepcopy(UNRELATED_KEPT)],
        # Live Draft setup (Roster Settings total the Simulator's 3 rounds; team count / picks are the user's own).
        "live_slot_c": 1, "live_slot_1b": 1, "live_slot_2b": 0, "live_slot_3b": 0, "live_slot_ss": 0,
        "live_slot_of": 1, "live_slot_dh": 0, "live_slot_p": 0, "live_slot_bench": 0,
        **LIVE_SETUP,
        # Phase B: the roster confirmed in the convert panel (Flexible: this draft's own slots).
        slc.CONFIRMED_ROSTER_KEY: {"mode": slc.ROSTER_MODE_FLEXIBLE},
    }
    apply_programmatic_board_update(session, _board(SIM_PICKS), reason="draft_room_pick")
    return session


SIM_SETUP_KEYS = ("room_team_names", "room_team_count", "room_rounds", "room_format", "room_your_team")


def _convert(session: dict) -> dict:
    """The Start handler's conversion sequence (streamlit_app), then the clock starts."""
    pool = _pool()
    plan = slc.plan_from_session(session, pool=pool)
    gate = slc.gate_conversion(session, plan)
    assert gate["ok"], gate
    entry = h.snapshot_conversion_source(session, conversion_key=plan["conversion_key"])
    _status, room = slc.claim_conversion(
        "", plan["conversion_key"],
        lambda: slc.build_converted_room(plan, {"timer_seconds": 60, "scoring_type": "H2H Categories"}, pool,
                                         init_room_fn=_init_room),
    )
    room["status"] = "in_progress"
    write_canonical_live_draft_state(session, room, reason="start_draft", local_edit=True)
    session["room_your_team"] = plan["your_team"]
    reset_live_runtime_for_new_live_draft(session)
    h.pin_conversion_source(session, entry, draft_room_id=str(room.get("draft_room_id") or ""))
    return room


def _live_picks(session: dict, room: dict, names: list[str]) -> None:
    pool = room["pool"]
    for name in names:
        row = pool[pool["fullName"] == name].iloc[0].to_dict()
        ok, msg = live_draft_make_pick(room, row, "Manual pick", enrich_pick_context=False)
        assert ok, msg
        write_canonical_live_draft_state(session, room, reason="live_pick", local_edit=True)
        ensure_live_draft_synced_to_canonical_board(session, reason="live_pick")


def _built_state(session: dict) -> dict:
    from baseball_persistent_state import build_baseball_disk_state

    st = mock.MagicMock()
    st.session_state = session
    return copy.deepcopy(build_baseball_disk_state(st))


def _apply_to_fresh_session(state: dict) -> dict:
    from baseball_persistent_state import apply_baseball_disk_state

    st = mock.MagicMock()
    st.session_state = {"active_page": "Draft Room Simulator", "main_sidebar_page": "Draft Room Simulator"}
    apply_baseball_disk_state(st, copy.deepcopy(state))
    fresh = st.session_state
    prepare_draft_room_state(fresh)
    for _ in range(3):  # the reruns after a page load
        ensure_live_draft_synced_to_canonical_board(fresh, reason="page_render")
    return fresh


class _Base(unittest.TestCase):
    def setUp(self) -> None:
        slc.reset_registry_for_tests()

    def _terminate(self, fn, session: dict) -> tuple[dict, list[str], list[dict]]:
        saves: list[str] = []
        setup_writes: list[dict] = []

        def _save_prefs(_uid, _wid, _page, payload, **_kw):
            setup_writes.append(dict(payload))
            return True

        with mock.patch("baseball_persistent_state.force_save_baseball_state",
                        side_effect=lambda _st, reason="": saves.append(reason) or True), \
                mock.patch("user_page_preferences.save_user_page_preferences", side_effect=_save_prefs):
            result = fn(session, st=None)
        return result, saves, setup_writes


class UnfinishedConvertedDraftReturnsTheSimulator(_Base):
    def _converted_with_live_picks(self) -> tuple[dict, dict, dict, dict]:
        session = _simulator_session()
        before = {k: session.get(k) for k in SIM_SETUP_KEYS}
        room = _convert(session)
        self.assertEqual(room["config"].get(slc.ROSTER_SCOPE_CONFIG_KEY), slc.ROSTER_SCOPE_THIS_DRAFT)
        _live_picks(session, room, LIVE_PICKS)
        self.assertEqual(len(_players_by_pick(session)), 9)  # the Live picks are mirrored onto the board
        self.assertEqual(session["room_format"], "H2H Categories")  # the mirror took over the board's format
        return session, room, before, _built_state(session)

    def _assert_original(self, session: dict, before: dict) -> None:
        self.assertEqual(_players_by_pick(session), {i + 1: n for i, n in enumerate(SIM_PICKS)})
        table = coerce_board_table(session.get(DRAFT_ROOM_TABLE_KEY))
        self.assertEqual(len(table), 12)
        self.assertEqual(list(table["Team"])[:4], TEAMS)

    def _check(self, fn, operation: str) -> None:
        session, room, before, cloud_before = self._converted_with_live_picks()
        result, saves, setup_writes = self._terminate(fn, session)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result.get("operation"), operation)
        self.assertTrue((result.get("simulator_restored") or {}).get("ok"), result)

        # The board is the original 6 picks; the 3 Live picks are gone.
        self._assert_original(session, before)
        self.assertEqual({k: session.get(k) for k in SIM_SETUP_KEYS}, before)
        self.assertEqual(session["draft_queue"], QUEUE)
        self.assertEqual(session["workflow_favorite_targets"], FAVORITES)
        self.assertEqual(session["draft_assistant_focus_players"], FOCUS)
        # The ended draft is gone and retired; reruns never bring its picks back.
        self.assertNotIsInstance(session.get("live_draft_room"), dict)
        self.assertTrue(is_live_draft_permanently_retired(session, draft_id=room["draft_room_id"]))
        for _ in range(3):
            ensure_live_draft_synced_to_canonical_board(session, reason="page_render")
        self._assert_original(session, before)
        # The original board is the working board now (not listed twice); the unrelated kept board stays.
        kept = h.list_previous_boards(session)
        self.assertEqual([e["entry_id"] for e in kept], ["unrelated"])
        self.assertEqual(kept[0]["records"], UNRELATED_KEPT["records"])
        self.assertIn("original board", session["_live_draft_session_ended_notice"]["message"])

        # The Live Draft setup keeps the user's team count and picks per team.
        for write in setup_writes:
            for key, value in LIVE_SETUP.items():
                if key in write:
                    self.assertEqual(write[key], value, (key, write))
        for key, value in LIVE_SETUP.items():
            self.assertEqual(session.get(key), value, key)
        # Nor does the Flexible draft's roster (one slot per round) reach the setup Roster Settings.
        slots = {k: v for k, v in _simulator_session().items() if k.startswith("live_slot_")}
        for write in setup_writes:
            self.assertEqual({k: v for k, v in write.items() if k.startswith("live_slot_")}, slots)
        self.assertEqual({k: session.get(k) for k in slots}, slots)

        # The save is a board restore, so the account copy's richer Live board is not copied back over it.
        self.assertEqual(saves, ["restore_previous_board"])

        # Refresh: the saved copy reloads the original board; the ended draft does not mirror again.
        saved = _built_state(session)
        fresh = _apply_to_fresh_session(saved)
        self._assert_original(fresh, before)
        self.assertNotEqual((fresh.get("live_draft_room") or {}).get("status"), "in_progress")
        for key in ("room_rounds", "room_team_count"):
            self.assertEqual(fresh.get(key), before[key], key)

        # Sign-in: the account copy written by this save over the stored copy from before End (9-pick board,
        # in-progress Live Draft), as the storage layer merges it.
        import suite_storage_supabase as sss
        from suite_cloud_state import CLOUD_READ_OK
        from workspace_cloud_guard import note_cloud_revision_seen, prepare_cloud_full_session_write

        note_cloud_revision_seen(session, "2026-12-13T10:00:00")
        plan = prepare_cloud_full_session_write(saved, session=session, read_status=CLOUD_READ_OK,
                                                cloud_state=cloud_before, cloud_updated_at="2026-12-13T10:00:00",
                                                save_reason=saves[-1])
        self.assertTrue(plan.allowed, plan.reason)
        account_copy = sss._merge_full_session_preserve_richer_draft(cloud_before, plan.state)
        signed_in = _apply_to_fresh_session(account_copy)
        self._assert_original(signed_in, before)
        self.assertNotEqual((signed_in.get("live_draft_room") or {}).get("status"), "in_progress")

    def test_end_from_a_tab_older_than_the_account_copy_is_refused_not_merged(self) -> None:
        """QA 2026-12-21 (conversion I1): another session saved after this tab loaded, so this tab's End save is
        refused as stale and the account keeps the Live board. A refreshed tab's End save is accepted."""
        from suite_cloud_state import CLOUD_READ_OK
        from workspace_cloud_guard import note_cloud_revision_seen, prepare_cloud_full_session_write

        session, _room, _before, cloud_before = self._converted_with_live_picks()
        self._terminate(permanently_end_live_draft, session)
        saved = _built_state(session)

        def plan(seen: str):
            note_cloud_revision_seen(session, seen)
            return prepare_cloud_full_session_write(
                saved, session=session, read_status=CLOUD_READ_OK, cloud_state=cloud_before,
                cloud_updated_at="2026-12-13T10:05:00", save_reason="restore_previous_board")

        stale = plan("2026-12-13T10:00:00")  # the account copy is newer than the tab last loaded
        self.assertFalse(stale.allowed)
        self.assertEqual(stale.reason, "stale_or_unhydrated_cloud_revision")
        self.assertTrue(plan("2026-12-13T10:05:00").allowed)  # after a refresh the tab has the latest copy

    def test_end_after_extension_and_renames_returns_the_original_unrenamed_board(self) -> None:
        """Extended to 5 rounds with every team renamed: the Live Draft is renamed, the Simulator's original is not."""
        session = _simulator_session()
        session[slc.CONFIRMED_ROSTER_KEY] = {
            "mode": slc.ROSTER_MODE_FLEXIBLE, "total_rounds": 5, "manage_team": "Team 3",
            "team_names": {"Daniel": "Joe", "Team 2": "Sam", "Team 3": "Ann", "Team 4": "Bo"},
        }
        before = {k: session.get(k) for k in SIM_SETUP_KEYS}
        room = _convert(session)
        self.assertEqual(room["teams"], ["Joe", "Sam", "Ann", "Bo"])
        self.assertEqual(len(room["pick_order"]), 20)
        self.assertEqual(room["config"]["your_team"], "Ann")
        self.assertEqual(len(room["draft_board"]), 6)
        self.assertEqual(room["draft_board"][0]["Team"], "Joe")  # original Daniel pick 1
        self.assertEqual(room["draft_board"][2]["Team"], "Ann")  # original Team 3 pick 3
        kept = h.list_previous_boards(session)
        pinned = next(e for e in kept if e.get("pinned"))
        self.assertEqual({r["Team"] for r in pinned["records"] if r.get("Player")}, {"Daniel", "Team 2", "Team 3", "Team 4"})
        _live_picks(session, room, LIVE_PICKS)
        result, _saves, _writes = self._terminate(permanently_end_live_draft, session)
        self.assertTrue(result["ok"], result)
        self.assertTrue((result.get("simulator_restored") or {}).get("ok"), result)
        self.assertEqual(_players_by_pick(session), {i + 1: n for i, n in enumerate(SIM_PICKS)})
        table = coerce_board_table(session.get(DRAFT_ROOM_TABLE_KEY))
        self.assertEqual((len(table), list(table["Team"])[:4]), (12, TEAMS))
        self.assertEqual({k: session.get(k) for k in SIM_SETUP_KEYS}, before)
        self.assertEqual(session["room_rounds"], 3)

    def test_end_returns_the_original_simulator_board(self) -> None:
        self._check(permanently_end_live_draft, "discard")

    def test_delete_returns_the_original_simulator_board(self) -> None:
        self._check(permanently_delete_live_draft, "delete")

    def test_without_the_kept_original_end_behaves_as_before(self) -> None:
        session, _room, _before, _cloud = self._converted_with_live_picks()
        session[h.PREVIOUS_BOARDS_KEY] = [copy.deepcopy(UNRELATED_KEPT)]  # the pinned original is gone
        result, saves, _ = self._terminate(permanently_end_live_draft, session)
        self.assertTrue(result["ok"], result)
        self.assertFalse((result.get("simulator_restored") or {}).get("ok"))
        self.assertEqual(_players_by_pick(session), {})  # today's End: a fresh board
        self.assertEqual(saves, ["permanently_end_live_draft"])
        self.assertEqual([e["entry_id"] for e in h.list_previous_boards(session)], ["unrelated"])


class CompletedConvertedDraftStaysTheBoard(_Base):
    def test_completed_converted_draft_stays_current_after_refresh(self) -> None:
        session = _simulator_session()
        room = _convert(session)
        _live_picks(session, room, LIVE_PICKS + REST_PICKS)
        self.assertEqual(room["status"], "complete")
        expected = {i + 1: n for i, n in enumerate(SIM_PICKS + LIVE_PICKS + REST_PICKS)}
        self.assertEqual(_players_by_pick(session), expected)
        for _ in range(3):
            ensure_live_draft_synced_to_canonical_board(session, reason="page_render")
        self.assertEqual(_players_by_pick(session), expected)
        fresh = _apply_to_fresh_session(_built_state(session))
        self.assertEqual(_players_by_pick(fresh), expected)


class OrdinaryLiveDraftEndIsUnchanged(_Base):
    def _ordinary(self) -> tuple[dict, dict]:
        pool = _pool()
        session = _simulator_session()
        cfg = {"num_teams": 2, "picks_per_team": 3, "teams": ["Ann", "Ben"], "your_team": "Ann",
               "timer_seconds": 60}
        room = _init_room(cfg, pool)
        room["status"] = "in_progress"
        write_canonical_live_draft_state(session, room, reason="start_draft", local_edit=True)
        _live_picks(session, room, ["Juan Soto", "Pete Alonso"])
        return session, room

    def test_end_writes_the_rooms_setup_and_resets_the_board(self) -> None:
        session, _room = self._ordinary()
        result, saves, setup_writes = self._terminate(permanently_end_live_draft, session)
        self.assertTrue(result["ok"], result)
        self.assertIsNone(result.get("simulator_restored"))
        self.assertEqual(_players_by_pick(session), {})
        self.assertTrue(setup_writes)
        self.assertEqual(setup_writes[-1]["live_draft_num_teams"], 2)
        self.assertEqual(setup_writes[-1]["live_draft_picks_per_team"], 3)
        self.assertEqual(saves, ["permanently_end_live_draft"])
        # The Simulator mock that the Live Draft displaced stays restorable (unchanged behaviour).
        self.assertIn(6, [e["pick_count"] for e in h.list_previous_boards(session)])


class EndedDraftIdsSurviveAReloadOnTheLiveDraftPage(unittest.TestCase):
    def test_tombstones_are_not_a_live_draft_page_widget(self) -> None:
        from page_state import _collect_keys_for_page

        session = {"live_draft_termination_tombstones": {"draft_ids": ["R1"]}, "live_draft_league_name": "x"}
        keys = _collect_keys_for_page(session, "Live Draft Room")
        self.assertNotIn("live_draft_termination_tombstones", keys)
        self.assertIn("live_draft_league_name", keys)


if __name__ == "__main__":
    unittest.main()
