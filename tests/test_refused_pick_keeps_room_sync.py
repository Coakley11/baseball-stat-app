"""A refused manual pick must not stop the manager's board from following the shared room.

draft_player sets _live_draft_manual_pick_in_flight while a pick is under way, and sync_shared_draft_room skips every
poll while it is set. Five refusal returns in _draft_live left it set, so after (for example) a Draft click just as the
clock moved, that manager's board froze at the old pick (found 2026-12-23 by the practice-draft two-seat test).
"""

from __future__ import annotations

import contextlib
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pandas as pd

import draft_room_shared_state as rooms
import fantasy_shared_league_authz as authz
from draft_room_participant_state import ACTIVE_PARTICIPANT_ID_KEY
from draft_source_validation import ALLOW_FREE_POOL_KEY
from live_draft_state import LIVE_DRAFT_ROOM_KEY
from suite_auth import AUTH_SESSION_KEY, AUTH_USER_ID_KEY

FLAG = "_live_draft_manual_pick_in_flight"
HOST_ID = "11111111-2222-3333-4444-555555555555"
GUEST_ID = "66666666-7777-8888-9999-000000000000"


def _live_room(rounds: int = 2) -> dict:
    names = ["Aaron Judge", "Juan Soto", "Bobby Witt Jr.", "Shohei Ohtani"]
    pool = pd.DataFrame([
        {"playerID": f"p{i}", "fullName": n, "Primary Position": "OF", "Team": "MLB", "Model Rank": i + 1,
         "ADP": float(i + 1), "Expected Fantasy Value": 100.0 - i}
        for i, n in enumerate(names)
    ])
    teams = ["Team 1", "Team 2"]
    order, pick = [], 1
    for rnd in range(1, rounds + 1):
        for team in (teams if rnd % 2 else list(reversed(teams))):
            order.append({"Pick": pick, "Round": rnd, "Team": team})
            pick += 1
    return {
        "draft_room_id": "GUARD1", "status": "in_progress", "current_pick_index": 0,
        "config": {"num_teams": 2, "your_team": "Team 1", ALLOW_FREE_POOL_KEY: True, "draft_type": "snake",
                   "slots": {"C": 0, "1B": 0, "2B": 0, "3B": 0, "SS": 0, "OF": 2, "DH": 0, "P": 0, "BN": 0},
                   "rounds": rounds},
        "teams": teams, "pick_order": order, "draft_board": [], "rosters": {t: [] for t in teams},
        "drafted_player_ids": [], "pool": pool,
    }


def _signed_in(uid: str) -> dict:
    return {AUTH_SESSION_KEY: {"access_token": "test"}, AUTH_USER_ID_KEY: uid, ACTIVE_PARTICIPANT_ID_KEY: uid,
            ALLOW_FREE_POOL_KEY: True}


class RefusedPickKeepsSyncTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.store = rooms.LocalFileSharedRoomStore(root=Path(self._tmp.name) / "rooms")
        self._stack = contextlib.ExitStack()
        env = {k: v for k, v in os.environ.items() if not k.startswith(("SUITE_SUPABASE", "SUPABASE"))}
        env["SUITE_AUTH_ENABLED"] = "1"
        self._stack.enter_context(patch.dict(os.environ, env, clear=True))
        self._stack.enter_context(patch("draft_room_shared_state.get_shared_room_store", return_value=self.store))
        self._stack.enter_context(patch("shared_draft_local_pool._guest_pools_dir", return_value=Path(self._tmp.name) / "pools"))
        rooms.reset_shared_room_store_for_tests(self.store)
        rooms.forget_process_room_documents()

    def tearDown(self) -> None:
        self._stack.close()
        rooms.reset_shared_room_store_for_tests(None)
        self._tmp.cleanup()

    @contextlib.contextmanager
    def request(self, session: dict):
        with patch.object(authz, "current_session", return_value=session):
            yield

    def _start(self):
        from draft_room_context import create_and_host_shared_room, join_shared_draft_room, prepare_global_draft_context

        host, guest = _signed_in(HOST_ID), _signed_in(GUEST_ID)
        with self.request(host):
            code, _doc = create_and_host_shared_room(host, _live_room(), store=self.store)
        self.assertTrue(code, host.get("_draft_room_last_error"))
        with self.request(guest):
            ok, msg, _ = join_shared_draft_room(guest, code, store=self.store)
        self.assertTrue(ok, msg)
        for s in (host, guest):
            with self.request(s):
                prepare_global_draft_context(s)
        return code, host, guest

    def _sync(self, session: dict) -> None:
        from draft_room_context import sync_shared_draft_room

        with self.request(session):
            sync_shared_draft_room(session, force=True, store=self.store)

    def _index(self, session: dict) -> int:
        return int((session.get(LIVE_DRAFT_ROOM_KEY) or {}).get("current_pick_index") or 0)

    def test_an_off_turn_pick_is_refused_and_the_board_keeps_following_the_room(self) -> None:
        from draft_actions import draft_player

        code, host, guest = self._start()
        self._sync(host); self._sync(guest)
        with self.request(guest):
            refused = draft_player(guest, "Aaron Judge", source="live_queue")  # pick 1 belongs to Team 1
        self.assertFalse(refused["ok"])
        self.assertNotIn(FLAG, guest, "a refused pick leaves no pick-in-progress marker")
        self.assertEqual(len(self.store.load(code)["room"].get("draft_board") or []), 0)

        with self.request(host):
            made = draft_player(host, "Aaron Judge", source="live_queue")
        self.assertTrue(made["ok"], made.get("message"))
        self.assertNotIn(FLAG, host, "a successful pick clears the marker as before")

        self._sync(guest)
        self.assertEqual(self._index(guest), 1, "the refused manager's board followed the host's pick")
        with self.request(guest):
            second = draft_player(guest, "Juan Soto", source="live_queue")
        self.assertTrue(second["ok"], second.get("message"))
        board = self.store.load(code)["room"].get("draft_board") or []
        self.assertEqual([r.get("fullName") for r in board], ["Aaron Judge", "Juan Soto"])

    def test_a_taken_player_is_refused_once_and_never_stored_twice(self) -> None:
        from draft_actions import draft_player

        code, host, guest = self._start()
        self._sync(host); self._sync(guest)
        with self.request(host):
            self.assertTrue(draft_player(host, "Aaron Judge", source="live_queue")["ok"])
        self._sync(guest)
        with self.request(guest):
            again = draft_player(guest, "Aaron Judge", source="live_queue")  # already drafted
        self.assertFalse(again["ok"])
        self.assertNotIn(FLAG, guest)
        names = [r.get("fullName") for r in self.store.load(code)["room"].get("draft_board") or []]
        self.assertEqual(names.count("Aaron Judge"), 1)

    def test_another_account_cannot_pick_for_a_seat(self) -> None:
        from draft_actions import draft_player

        code, host, _guest = self._start()
        stranger = _signed_in("99999999-0000-0000-0000-000000000000")
        stranger[LIVE_DRAFT_ROOM_KEY] = dict(host.get(LIVE_DRAFT_ROOM_KEY) or {})
        stranger[rooms.ACTIVE_SHARED_ROOM_CODE_KEY] = code
        with self.request(stranger):
            out = draft_player(stranger, "Aaron Judge", source="live_queue")
        self.assertFalse(out["ok"])
        self.assertNotIn(FLAG, stranger)
        self.assertEqual(len(self.store.load(code)["room"].get("draft_board") or []), 0)


if __name__ == "__main__":
    unittest.main()
