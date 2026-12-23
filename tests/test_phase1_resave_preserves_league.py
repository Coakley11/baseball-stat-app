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


if __name__ == "__main__":
    unittest.main()
