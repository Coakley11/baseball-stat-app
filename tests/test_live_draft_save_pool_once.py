"""Signed-in QA 2026-11-29: every Live Draft save carried the player pool three times (~10 MB) and Supabase saves
timed out (client ReadTimeout 15 s / Postgres "canceling statement due to statement timeout"), so no pick reached the
cloud. The pool is now saved once (canonical ``live_draft_state``); the two mirror copies carry none, and the
page-filter restore takes the pool from the canonical blob of the same draft.
"""
from __future__ import annotations

import json
import unittest
from unittest import mock

import pandas as pd

import live_draft_state as lds


def runtime_room(n_players: int = 400) -> dict:
    pool = pd.DataFrame({"Player": [f"Player {i}" for i in range(n_players)], "Pos": ["OF"] * n_players,
                         "Value": [float(i) for i in range(n_players)], "Notes": ["x" * 200] * n_players})
    return {"draft_room_id": "POOL0001", "status": "in_progress", "config": {"draft_setup_mode": "solo",
            "picks_per_team": 2}, "teams": ["Team A", "Team B"], "pick_order": ["Team A", "Team B"] * 2,
            "draft_board": [{"pick": 1, "team": "Team A", "player": "Player 0"}], "current_pick_index": 1,
            "pool": pool}


class SavePayloadTests(unittest.TestCase):
    def _payload(self) -> dict:
        session = {"live_draft_room": runtime_room()}
        lds.write_canonical_live_draft_state(session, session["live_draft_room"], reason="test", local_edit=True)
        out, diag = lds.enrich_save_payload_with_live_draft(session, {})
        return out

    def test_the_pool_is_saved_once(self) -> None:
        out = self._payload()
        self.assertTrue(out["live_draft_state"]["pool_records"])
        self.assertEqual(out["live_draft_room"].get("pool_records"), [])
        self.assertEqual(out["page_filter_state"]["Live Draft Room"]["live_draft_room"].get("pool_records"), [])
        # picks and order are still in every copy
        for copy_ in (out["live_draft_room"], out["page_filter_state"]["Live Draft Room"]["live_draft_room"]):
            self.assertEqual(len(copy_["draft_board"]), 1)

    def test_the_save_is_about_a_third_of_the_old_size(self) -> None:
        out = self._payload()
        size = len(json.dumps(out, default=str))
        pool = len(json.dumps(out["live_draft_state"]["pool_records"], default=str))
        self.assertLess(size, pool * 1.5)  # was ~3x the pool


class RestoreTests(unittest.TestCase):
    def test_page_filter_restore_takes_the_pool_from_the_canonical_blob(self) -> None:
        session = {"live_draft_room": runtime_room()}
        lds.write_canonical_live_draft_state(session, session["live_draft_room"], reason="test", local_edit=True)
        saved, _ = lds.enrich_save_payload_with_live_draft(session, {})
        fresh = {"live_draft_state": json.loads(json.dumps(saved["live_draft_state"], default=str))}
        store = json.loads(json.dumps(saved["page_filter_state"], default=str))
        # The sign-in gate is not under test here (a bare test session is signed out): allow, as for the owner.
        with mock.patch.object(lds, "live_draft_restore_allowed", return_value=(True, "")):
            lds.restore_live_draft_page_filters(fresh, store)
        room = fresh.get("live_draft_room")
        self.assertIsInstance(room, dict)
        pool = room.get("pool")
        self.assertIsNotNone(pool)
        self.assertEqual(len(pool), 400)
        self.assertEqual(len(room.get("draft_board") or []), 1)

    def test_a_page_copy_of_another_draft_is_not_given_this_pool(self) -> None:
        canon = {"draft_room_id": "OTHER", "pool_records": [{"Player": "x"}]}
        blob = {"draft_room_id": "POOL0001", "pool_records": [], "pool_columns": []}
        self.assertIs(lds._page_room_with_canonical_pool({"live_draft_state": canon}, blob), blob)


if __name__ == "__main__":
    unittest.main()
