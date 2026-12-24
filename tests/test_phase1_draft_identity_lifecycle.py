"""Owner QA 2026-12-23: the whole saved-draft identity lifecycle, checked locally before any browser run.

Reset Board, Save New Board, Save Changes, Identical Picks, Restore Previous Mock Draft, Rename and Set Active — and
the saved-state round trip (the cloud copy is the previous copy with the new values laid over it, so a cleared
identity must be written as cleared, or the old one comes back)."""

from __future__ import annotations

import unittest
from unittest import mock

import pandas as pd

import baseball_persistent_state as bps
from draft_archive_state import get_draft_archive
from draft_room_state import DRAFT_ROOM_TABLE_KEY, reset_simulator_board_only
from fantasy_league_context import SIMULATOR_SESSION_LIBRARY_DRAFT_KEY as BOARD_ID
from fantasy_league_context import ensure_fantasy_league_context_state, save_simulator_league_context
from simulator_board_history import list_previous_boards, restore_previous_board


def _board(n: int = 6, first: str = "P1") -> pd.DataFrame:
    return pd.DataFrame([{"Pick": i + 1, "Round": i // 2 + 1, "Team": "Joe" if i % 2 == 0 else "Sam",
                          "Player": first if i == 0 else f"P{i + 1}"} for i in range(n)])


def _session() -> dict:
    return {"room_your_team": "Joe", "draft_shared_settings": {"projection_window": 5}, DRAFT_ROOM_TABLE_KEY: _board(),
            "room_team_names": ["Joe", "Sam"], "room_team_count": 2, "room_rounds": 3}


def _ctx(session: dict, cid: str) -> dict:
    return (ensure_fantasy_league_context_state(session).get("contexts") or {}).get(cid) or {}


def _save(session: dict, name: str, board=None):
    return save_simulator_league_context(session, board if board is not None else session[DRAFT_ROOM_TABLE_KEY],
                                         my_team_name="Joe", draft_name=name)


class LifecycleTests(unittest.TestCase):
    def test_reset_board_keeps_no_link_and_the_saved_state_says_so(self) -> None:
        s = _session()
        _save(s, "First")
        old = s[BOARD_ID]
        reset_simulator_board_only(s)
        self.assertFalse(s.get(BOARD_ID))
        built = bps.build_baseball_disk_state(mock.MagicMock(session_state=s))
        self.assertIn(BOARD_ID, built, "the cleared identity is written, not left out")
        from suite_storage_supabase import _merge_full_session_preserve_richer_draft

        merged = _merge_full_session_preserve_richer_draft(
            {BOARD_ID: old, "saved_mock_edit_draft_id": old, "saved_mock_board_draft_id": old}, built)
        for key in (BOARD_ID, "saved_mock_edit_draft_id", "saved_mock_board_draft_id"):
            self.assertFalse(merged.get(key), f"the previous saved copy cannot bring {key} back")

    def test_save_new_board_creates_a_new_draft_and_league_and_leaves_the_old_one_alone(self) -> None:
        s = _session()
        _e1, c1 = _save(s, "First")
        before = dict(_ctx(s, c1["league_context_id"]))
        reset_simulator_board_only(s)
        s[DRAFT_ROOM_TABLE_KEY] = _board(first="Different")
        _e2, c2 = _save(s, "Second")
        self.assertNotEqual(c1["league_context_id"], c2["league_context_id"])
        after = _ctx(s, c1["league_context_id"])
        self.assertEqual((after.get("league_name"), after.get("league_rosters")), (before.get("league_name"), before.get("league_rosters")))

    def test_save_changes_updates_the_same_league_and_keeps_its_settings(self) -> None:
        s = _session()
        _e1, c1 = _save(s, "First")
        _ctx(s, c1["league_context_id"])["official_settings"] = {"version": 2}
        s[DRAFT_ROOM_TABLE_KEY] = _board(first="Edited")
        _e2, c2 = _save(s, "First")
        self.assertEqual(c1["league_context_id"], c2["league_context_id"])
        stored = _ctx(s, c1["league_context_id"])
        self.assertEqual(stored["official_settings"], {"version": 2})
        joe = [str(p.get("Player") or p.get("fullName") or p.get("name") or p) for p in (stored["league_rosters"]["Joe"].get("players") or [])]
        self.assertTrue(any("Edited" in x for x in joe), joe)

    def test_identical_picks_on_independent_boards_are_two_leagues(self) -> None:
        s = _session()
        _e1, c1 = _save(s, "One")
        reset_simulator_board_only(s)
        s[DRAFT_ROOM_TABLE_KEY] = _board()
        _e2, c2 = _save(s, "Two")
        self.assertNotEqual(c1["league_context_id"], c2["league_context_id"])

    def test_restore_previous_board_brings_back_its_own_identity(self) -> None:
        s = _session()
        _save(s, "First")
        first = s[BOARD_ID]
        reset_simulator_board_only(s)
        kept = [e for e in list_previous_boards(s) if e.get("library_draft_id") == first]
        self.assertTrue(kept)
        restore_previous_board(s, kept[0]["entry_id"])
        self.assertEqual(s.get(BOARD_ID), first)

    def test_rename_updates_the_library_name_and_the_league_name(self) -> None:
        import draft_archive_ui as ui

        s = _session()
        e1, c1 = _save(s, "First")
        with mock.patch.object(ui, "_persist_archive", return_value=None):
            self.assertTrue(ui._rename_archive_entry(mock.MagicMock(), s, e1["draft_id"], "Renamed League"))
        self.assertEqual(get_draft_archive(s, e1["draft_id"])["draft_name"], "Renamed League")
        self.assertEqual(_ctx(s, c1["league_context_id"])["league_name"], "Renamed League")

    def test_set_active_does_not_touch_the_current_simulator_board(self) -> None:
        from fantasy_league_context import activate_league_context

        s = _session()
        _e1, c1 = _save(s, "First")
        s[DRAFT_ROOM_TABLE_KEY] = _board(first="Working Board Pick")
        board_before = s[DRAFT_ROOM_TABLE_KEY].copy()
        activate_league_context(s, c1["league_context_id"])
        self.assertTrue(s[DRAFT_ROOM_TABLE_KEY].equals(board_before))
        self.assertEqual(ensure_fantasy_league_context_state(s).get("active_league_context_id"), c1["league_context_id"])


if __name__ == "__main__":
    unittest.main()
