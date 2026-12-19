"""A verified, signed-in manager keeps their team after a refresh; a session that is not verified never inherits an
account's team or identity (owner requirement 2026-12-19)."""
from __future__ import annotations

import copy
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from draft_room_context import (
    create_and_host_shared_room,
    join_shared_draft_room,
    prepare_global_draft_context,
)
from draft_room_participant_state import ACTIVE_PARTICIPANT_TEAM_KEY
from draft_room_shared_state import LIVE_DRAFT_ROOM_KEY, LocalFileSharedRoomStore, shared_document_room_blob
from draft_source_validation import ALLOW_FREE_POOL_KEY
from live_draft_setup_mode import SETUP_MODE_SHARED, set_live_draft_setup_mode
from suite_auth import AUTH_SESSION_KEY, AUTH_TOKENS_KEY, AUTH_USER_ID_KEY
from tests.test_live_draft_two_account_phase_closure import _two_team_room


class TeamIdentityAfterRefreshTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.store = LocalFileSharedRoomStore(root=Path(self._tmp.name))
        self._patches = [
            mock.patch("draft_room_shared_state.get_shared_room_store", return_value=self.store),
            mock.patch("draft_room_membership.shared_room_requires_auth", return_value=False),
        ]
        for p in self._patches:
            p.start()
        host = {AUTH_USER_ID_KEY: "user:daniel", "draft_room_participant_id": "user:daniel",
                "room_your_team": "Donny", ALLOW_FREE_POOL_KEY: True}
        guest = {AUTH_USER_ID_KEY: "user:coakley11", "draft_room_participant_id": "user:coakley11",
                 ALLOW_FREE_POOL_KEY: True}
        set_live_draft_setup_mode(host, SETUP_MODE_SHARED)
        self.code, _ = create_and_host_shared_room(host, _two_team_room(status="in_progress"), store=self.store)
        ok, msg, _ = join_shared_draft_room(guest, self.code, requested_team="Team B", store=self.store)
        self.assertTrue(ok, msg)
        self.assertEqual(guest.get(ACTIVE_PARTICIPANT_TEAM_KEY), "Team B")

    def tearDown(self) -> None:
        for p in reversed(self._patches):
            p.stop()
        self._tmp.cleanup()

    def _refreshed(self, **extra) -> dict:
        """A new server session after a browser refresh: no participant id or team, only what the sign-in restores."""
        blob = shared_document_room_blob(self.store.load(self.code))
        assert isinstance(blob, dict)
        session = {ALLOW_FREE_POOL_KEY: True, LIVE_DRAFT_ROOM_KEY: copy.deepcopy(blob),
                   "active_shared_draft_room_code": self.code}
        session.update(extra)
        return session

    def test_verified_manager_keeps_their_team_after_refresh(self) -> None:
        session = self._refreshed(**{
            AUTH_USER_ID_KEY: "user:coakley11", AUTH_SESSION_KEY: True,
            AUTH_TOKENS_KEY: {"access_token": "a", "refresh_token": "r"},
        })
        with mock.patch("suite_auth.is_auth_enabled", return_value=True):
            prepare_global_draft_context(session)
        self.assertEqual(session.get(ACTIVE_PARTICIPANT_TEAM_KEY), "Team B")

    def test_partial_sign_in_never_inherits_the_account_team(self) -> None:
        # A sign-in flag with a user id but no tokens is not a sign-in. The page runs the account boundary
        # first (it clears the partial sign-in); only then is the draft context prepared.
        from account_session_boundary import enforce_account_session_boundary

        session = self._refreshed(**{AUTH_USER_ID_KEY: "user:coakley11", AUTH_SESSION_KEY: True})
        with mock.patch("suite_auth.is_auth_enabled", return_value=True):
            enforce_account_session_boundary(session)
            prepare_global_draft_context(session)
        self.assertNotEqual(session.get(ACTIVE_PARTICIPANT_TEAM_KEY), "Team B")
        self.assertFalse(session.get(AUTH_USER_ID_KEY))

    def test_anonymous_session_never_inherits_the_account_team(self) -> None:
        session = self._refreshed()
        with mock.patch("suite_auth.is_auth_enabled", return_value=True):
            prepare_global_draft_context(session)
        self.assertNotEqual(session.get(ACTIVE_PARTICIPANT_TEAM_KEY), "Team B")


if __name__ == "__main__":
    unittest.main()
