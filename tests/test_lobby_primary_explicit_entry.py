"""Shared-room membership alone never switches the sidebar from the Simulator to the Live Draft lobby: the lobby
becomes the primary card only after the user creates or joins that room themselves (owner requirement 2026-12-19)."""
from __future__ import annotations

import unittest
from unittest import mock

from draft_room_context import LOBBY_ENTERED_KEY
from live_draft_navigation import (
    get_draft_return_context,
    get_live_draft_lobby_return_context,
    stamp_simulator_board_ownership,
)
from tests.test_simulator_resume_account_isolation import _coakley_session, _sim_board


def _session_with_membership_only() -> dict:
    session = _coakley_session()
    session["draft_room_table"] = _sim_board(team="Team B", picks=20)
    session["room_your_team"] = "Team B"
    stamp_simulator_board_ownership(session, origin="programmatic_pick")
    session["live_draft_setup_mode"] = "shared_multiplayer"
    session["active_shared_draft_room_code"] = "TEAM02"
    session["draft_room_participant_team"] = "Team 2"
    session["draft_room_participant_membership"] = {
        "TEAM02": {"user:coakley11": {"participant_id": "user:coakley11", "assigned_team": "Team 2"}}
    }
    return session


def _contexts(session: dict):
    with mock.patch("draft_room_participant_state.resolve_participant_id", return_value="user:coakley11"):
        with mock.patch("live_draft_navigation._try_hydrate_shared_room", return_value=None):
            return get_draft_return_context(session), get_live_draft_lobby_return_context(session)


class LobbyPrimaryRequiresExplicitEntryTests(unittest.TestCase):
    def test_membership_alone_keeps_the_simulator_primary_and_the_lobby_reachable(self) -> None:
        primary, lobby = _contexts(_session_with_membership_only())
        self.assertEqual((primary or {}).get("kind"), "simulator")
        self.assertEqual((lobby or {}).get("kind"), "live_lobby")

    def test_the_users_own_create_or_join_makes_the_lobby_primary(self) -> None:
        session = _session_with_membership_only()
        session[LOBBY_ENTERED_KEY] = "TEAM02"
        primary, _lobby = _contexts(session)
        self.assertEqual((primary or {}).get("kind"), "live_lobby")

    def test_an_entry_into_a_different_room_does_not_count(self) -> None:
        session = _session_with_membership_only()
        session[LOBBY_ENTERED_KEY] = "OTHER1"
        primary, _lobby = _contexts(session)
        self.assertEqual((primary or {}).get("kind"), "simulator")


if __name__ == "__main__":
    unittest.main()
