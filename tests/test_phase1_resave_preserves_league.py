"""Phase 1.1 (Owner QA B3): saving the same board again never erases what the saved league has gained."""

from __future__ import annotations

import unittest

import pandas as pd

from fantasy_league_context import (
    ensure_fantasy_league_context_state,
    merge_resaved_league_context,
    save_simulator_league_context,
)


def _board(picks: int = 12, rename: str = "") -> pd.DataFrame:
    return pd.DataFrame([
        {"Pick": i + 1, "Team": "Joe" if i % 2 == 0 else "Sam", "Player": (rename if (rename and i == 0) else f"Player {i + 1}"),
         "Position": "OF"}
        for i in range(picks)
    ])


def _session() -> dict:
    return {"room_your_team": "Joe", "draft_shared_settings": {"projection_window": 3, "projection_style": "Balanced"}}


def _stored(session: dict, ctx_id: str) -> dict:
    return (ensure_fantasy_league_context_state(session).get("contexts") or {}).get(ctx_id) or {}


class ResaveTests(unittest.TestCase):
    def _save(self, session, board=None, save_only=False):
        _entry, ctx = save_simulator_league_context(
            session, board if board is not None else _board(), my_team_name="Joe", draft_name="Converted Simulator",
            save_only=save_only, reuse_session_draft_id=True,
        )
        return ctx

    def _enrich(self, session, ctx_id):
        ctx = _stored(session, ctx_id)
        ctx["official_settings"] = {"version": 2, "projection_window": 5, "projection_style": "Conservative"}
        ctx["official_settings_history"] = [{"version": 2, "by": "owner"}]
        ctx.setdefault("roster_settings", {})["lineup_format"] = {"slots": {"C": 1, "OF": 3}}
        ctx.setdefault("scoring_settings", {}).update({"projection_window": 5, "projection_style": "Conservative"})
        ctx.setdefault("workflow", {})["weekly_lineups"] = {"2026-W14": {"Joe": ["Player 1"]}}
        ctx["team_ownership"] = {"Joe": {"user_id": "owner-1"}}
        ctx.setdefault("metadata", {})["commissioner_user_id"] = "owner-1"
        return ctx

    def test_resaving_the_same_board_keeps_settings_lineups_and_ownership(self) -> None:
        for save_only in (False, True):
            with self.subTest(save_only=save_only):
                session = _session()
                ctx_id = self._save(session)["league_context_id"]
                self._enrich(session, ctx_id)
                again = self._save(session, save_only=save_only)
                if save_only:
                    # "Save as Mock Draft" on the active league's own board keeps a separate copy and never changes the
                    # active league (league identity, not matching picks, decides).
                    self.assertNotEqual(again["league_context_id"], ctx_id)
                else:
                    self.assertEqual(again["league_context_id"], ctx_id, "the same league, not a copy")
                stored = _stored(session, ctx_id)
                self.assertEqual(stored["official_settings"]["version"], 2)
                self.assertEqual(stored["official_settings_history"], [{"version": 2, "by": "owner"}])
                self.assertEqual(stored["roster_settings"]["lineup_format"], {"slots": {"C": 1, "OF": 3}})
                self.assertEqual(stored["scoring_settings"]["projection_window"], 5)
                self.assertEqual(stored["scoring_settings"]["projection_style"], "Conservative")
                self.assertIn("2026-W14", stored["workflow"]["weekly_lineups"])
                self.assertEqual(stored["team_ownership"]["Joe"]["user_id"], "owner-1")
                self.assertEqual(stored["metadata"]["commissioner_user_id"], "owner-1")

    def test_rosters_changed_after_the_draft_are_kept_when_the_picks_are_the_same(self) -> None:
        stored = {"league_rosters": {"Joe": {"players": ["Traded In"]}}, "metadata": {"draft_fingerprint": "fp-1"}}
        fresh = {"league_rosters": {"Joe": {"players": ["Player 1"]}}, "metadata": {}}
        self.assertEqual(merge_resaved_league_context(stored, fresh, fingerprint="fp-1")["league_rosters"],
                         {"Joe": {"players": ["Traded In"]}})

    def test_an_edited_draft_updates_the_rosters_but_nothing_else(self) -> None:
        stored = {"league_rosters": {"Joe": {"players": ["Old"]}}, "metadata": {"draft_fingerprint": "fp-1"},
                  "official_settings": {"version": 3}, "roster_settings": {"lineup_format": {"x": 1}}}
        fresh = {"league_rosters": {"Joe": {"players": ["New"]}}, "metadata": {}, "roster_settings": {"roster_slots": {}}}
        out = merge_resaved_league_context(stored, fresh, fingerprint="fp-2")
        self.assertEqual(out["league_rosters"], {"Joe": {"players": ["New"]}})
        self.assertEqual(out["official_settings"], {"version": 3})
        self.assertEqual(out["roster_settings"]["lineup_format"], {"x": 1})
        self.assertEqual(out["metadata"]["draft_fingerprint"], "fp-2")

    def test_missing_values_are_filled_from_the_new_save(self) -> None:
        stored = {"scoring_settings": {"projection_window": None}, "roster_settings": {}, "metadata": {}}
        fresh = {"scoring_settings": {"projection_window": 4}, "roster_settings": {"roster_slots": {"OF": 3}},
                 "metadata": {}, "league_rosters": {"Joe": {}}}
        out = merge_resaved_league_context(stored, fresh)
        self.assertEqual(out["scoring_settings"]["projection_window"], 4)
        self.assertEqual(out["roster_settings"]["roster_slots"], {"OF": 3})

    def test_a_first_save_is_unchanged(self) -> None:
        fresh = {"league_context_id": "x", "metadata": {}}
        self.assertIs(merge_resaved_league_context(None, fresh), fresh)


class LeagueIdentityDecidesTests(unittest.TestCase):
    def test_two_separate_drafts_with_identical_picks_stay_two_leagues(self) -> None:
        from fantasy_league_context import SIMULATOR_SESSION_LIBRARY_DRAFT_KEY

        session = _session()
        _e1, c1 = save_simulator_league_context(session, _board(), my_team_name="Joe", draft_name="League One")
        session.pop(SIMULATOR_SESSION_LIBRARY_DRAFT_KEY, None)  # a new board (Reset / start a new draft)
        _e2, c2 = save_simulator_league_context(session, _board(), my_team_name="Joe", draft_name="League Two")
        self.assertNotEqual(c1["league_context_id"], c2["league_context_id"])
        self.assertEqual(_stored(session, c1["league_context_id"])["league_name"], "League One")
        self.assertEqual(_stored(session, c2["league_context_id"])["league_name"], "League Two")

    def test_a_new_board_saved_with_set_active_does_not_overwrite_the_active_league(self) -> None:
        from draft_archive_state import ACTIVE_DRAFT_ARCHIVE_KEY
        from fantasy_league_context import SIMULATOR_SESSION_LIBRARY_DRAFT_KEY

        session = _session()
        e1, c1 = save_simulator_league_context(session, _board(), my_team_name="Joe", draft_name="Active One")
        session[ACTIVE_DRAFT_ARCHIVE_KEY] = e1["draft_id"]
        session.pop(SIMULATOR_SESSION_LIBRARY_DRAFT_KEY, None)
        _e2, c2 = save_simulator_league_context(session, _board(rename="Someone Else"), my_team_name="Joe",
                                                draft_name="Another One")
        self.assertNotEqual(c1["league_context_id"], c2["league_context_id"])
        self.assertEqual(_stored(session, c1["league_context_id"])["league_name"], "Active One")


class ResetStartsANewDraftTests(unittest.TestCase):
    def test_a_reset_board_saves_as_a_new_league_and_a_restored_board_updates_its_own(self) -> None:
        from draft_room_state import DRAFT_ROOM_TABLE_KEY, reset_simulator_board_only
        from fantasy_league_context import SIMULATOR_SESSION_LIBRARY_DRAFT_KEY
        from simulator_board_history import list_previous_boards, restore_previous_board

        session = _session()
        board = _board().assign(Round=lambda d: (d["Pick"] - 1) // 2 + 1)
        session[DRAFT_ROOM_TABLE_KEY] = board
        _e1, c1 = save_simulator_league_context(session, board, my_team_name="Joe", draft_name="First League")
        first_id = session.get(SIMULATOR_SESSION_LIBRARY_DRAFT_KEY)
        reset_simulator_board_only(session)
        self.assertFalse(session.get(SIMULATOR_SESSION_LIBRARY_DRAFT_KEY), "Reset starts a new draft")
        _e2, c2 = save_simulator_league_context(session, board, my_team_name="Joe", draft_name="Second League")
        self.assertNotEqual(c1["league_context_id"], c2["league_context_id"])
        self.assertEqual(_stored(session, c1["league_context_id"])["league_name"], "First League")
        kept = [e for e in list_previous_boards(session) if e.get("library_draft_id") == first_id]
        self.assertTrue(kept, "the reset board keeps its identity in Previous Boards")
        restore_previous_board(session, kept[0]["entry_id"])
        self.assertEqual(session.get(SIMULATOR_SESSION_LIBRARY_DRAFT_KEY), first_id)


if __name__ == "__main__":
    unittest.main()
