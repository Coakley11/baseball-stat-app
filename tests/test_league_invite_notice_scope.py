"""Invite accept/decline notices reach only the league's stored commissioner.

The notices are listed from every stored Shared League, so the commissioner check decides who sees
them. A league that never recorded a commissioner (stored before 2026-11-05) shows them to nobody,
unless it was made from a Shared Draft room: then the stored room's host is its commissioner.
Synthetic ids only; the league list and the stored room are patched (no network).
"""

from __future__ import annotations

import os
import unittest
from unittest import mock

import fantasy_league_invites as inv

COMMISSIONER = {"auth": "auth-comm-0001", "suite": "suite-comm-0001"}
OWNER = {"auth": "auth-owner-0002", "suite": "suite-owner-0002"}
STRANGER = {"auth": "auth-stranger-0003", "suite": "suite-stranger-0003"}


def _signed_in(account: dict) -> dict:
    return {
        "_suite_auth_session": True,
        "_suite_auth_user_id": account["auth"],
        "_suite_cloud_user_id": account["suite"],
    }


def _league(league_id: str, commissioner_user_id: str, *, activity_id: str = "invite_accepted_inv_1") -> dict:
    return {
        "league_id": league_id,
        "league_name": "Notice League",
        "commissioner_user_id": commissioner_user_id,
        "team_ownership": {
            "Owner Team": {"team_name": "Owner Team", "user_id": OWNER["suite"]},
        },
        "league_invites": [{"invite_id": "inv_1", "invitee_user_id": OWNER["suite"],
                            "invitee_external_id": "owner_name"}],
        "league_activity": [{
            "activity_id": activity_id, "kind": "invite_accepted",
            "message": "owner_name accepted your invitation and claimed Owner Team",
            "invite_id": "inv_1", "league_id": league_id, "audience": "commissioner",
            "created_at": "2026-11-01T00:00:00+00:00",
        }],
    }


class InviteNoticeScopeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.leagues: list[dict] = []
        self.rooms: dict[str, dict] = {}
        patches = [
            mock.patch.dict(os.environ, {"SUITE_AUTH_ENABLED": "1"}),
            mock.patch.object(inv, "list_shared_league_documents", side_effect=lambda: list(self.leagues)),
            mock.patch("draft_room_shared_state.load_shared_room",
                       side_effect=lambda code: self.rooms.get(str(code).upper())),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def notes(self, account: dict | None) -> list[dict]:
        session = _signed_in(account) if account else {}
        # The app resolves the suite account id from the live session; tests have none.
        with mock.patch.object(inv, "_resolve_user_id", return_value=account["suite"] if account else ""):
            return inv.list_commissioner_invite_response_notifications(session)

    def test_a_league_without_a_recorded_commissioner_shows_notices_to_nobody(self) -> None:
        self.leagues = [_league("league:imported-abc", "")]
        self.assertEqual(self.notes(STRANGER), [])
        self.assertEqual(self.notes(OWNER), [])  # a team owner is not the commissioner
        self.assertEqual(self.notes(None), [])

    def test_notices_of_another_league_are_not_shown(self) -> None:
        self.leagues = [_league("league:imported-def", COMMISSIONER["suite"])]
        self.assertEqual(self.notes(STRANGER), [])
        self.assertEqual(self.notes(OWNER), [])

    def test_the_stored_commissioner_gets_the_notice(self) -> None:
        self.leagues = [_league("league:imported-def", COMMISSIONER["suite"])]
        notes = self.notes(COMMISSIONER)
        self.assertEqual([n["alert_key"] for n in notes], ["invite_accepted_inv_1"])
        self.assertIn("owner_name accepted", notes[0]["message"])

    def test_room_league_without_a_recorded_commissioner_goes_to_the_room_host(self) -> None:
        self.leagues = [_league("league:room-abc123", "")]
        self.rooms["ABC123"] = {
            "room_code": "ABC123",
            "host_participant_id": COMMISSIONER["auth"],
            "host_user_id": COMMISSIONER["suite"],
            "participants": {COMMISSIONER["auth"]: {"assigned_team": "Host Team"},
                             OWNER["auth"]: {"assigned_team": "Owner Team", "user_id": OWNER["suite"]}},
        }
        self.assertEqual([n["alert_key"] for n in self.notes(COMMISSIONER)], ["invite_accepted_inv_1"])
        self.assertEqual(self.notes(OWNER), [])  # seated in the room, not its host
        self.assertEqual(self.notes(STRANGER), [])

    def test_room_league_whose_room_is_gone_shows_notices_to_nobody(self) -> None:
        self.leagues = [_league("league:room-zzz999", "")]
        self.assertEqual(self.notes(COMMISSIONER), [])
        self.assertEqual(self.notes(STRANGER), [])

    def test_only_own_leagues_are_listed_among_many(self) -> None:
        self.leagues = [
            _league("league:imported-a", "", activity_id="invite_accepted_a"),
            _league("league:imported-b", STRANGER["suite"], activity_id="invite_accepted_b"),
            _league("league:imported-c", COMMISSIONER["suite"], activity_id="invite_accepted_c"),
        ]
        self.assertEqual([n["alert_key"] for n in self.notes(COMMISSIONER)], ["invite_accepted_c"])
        self.assertEqual([n["alert_key"] for n in self.notes(STRANGER)], ["invite_accepted_b"])

    def test_proof_scenario_stranger_gets_nothing(self) -> None:
        """The review's scenario, with the stranger's account id resolved as the app does."""
        league = _league("league:room-abc123", "")
        league["league_activity"][0]["message"] = (
            "barry.private@example.org accepted your invitation and claimed Team Barry")
        self.leagues = [league]
        with mock.patch.object(inv, "_resolve_user_id", return_value=STRANGER["suite"]):
            self.assertEqual(inv.list_commissioner_invite_response_notifications({}), [])
            self.assertEqual(self.notes(STRANGER), [])


if __name__ == "__main__":
    unittest.main()
