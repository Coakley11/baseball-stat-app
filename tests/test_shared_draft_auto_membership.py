"""A Shared Live Draft's managers become members of its league automatically (owner, 2026-12-11).

Only a seat with a verified account is claimed, only for that participant's own identity, never twice and never away
from someone who already holds the team. Seats without a verified account stay reserved for a manual invite.
"""

from __future__ import annotations

import unittest
from unittest import mock

import fantasy_league_team_ownership as own
from live_draft_shared_league import _participant_owner_fields


def _context() -> dict:
    return {"league_id": "league:room-test", "metadata": {"league_name": "QA"}, "context_type": "real_league"}


class AssignParticipantTeamOwner(unittest.TestCase):
    def setUp(self) -> None:
        # The signed-in account (the commissioner) must never be used for someone else's team.
        for target, value in (("_resolve_user_id", "commissioner-id"), ("_resolve_user_email", "boss@example.com")):
            p = mock.patch.object(own, target, return_value=value, create=True)
            p.start()
            self.addCleanup(p.stop)

    def test_claimed_with_the_participants_own_identity(self) -> None:
        ctx = own.assign_participant_team_owner(_context(), "Team B", user_id="uid-barry", email="qa.barry@example.com",
                                                display_name="qa.barry")
        rec = own.get_team_ownership(ctx)["Team B"]
        self.assertEqual((rec["user_id"], rec["email"], rec["external_id"]), ("uid-barry", "qa.barry@example.com", "qa.barry"))
        self.assertEqual((rec["claim_status"], rec["provisional"]), ("claimed", False))

    def test_idempotent(self) -> None:
        ctx = own.assign_participant_team_owner(_context(), "Team B", user_id="uid-barry", email="qa.barry@example.com")
        first = dict(own.get_team_ownership(ctx)["Team B"])
        ctx = own.assign_participant_team_owner(ctx, "Team B", user_id="uid-barry", email="qa.barry@example.com")
        self.assertEqual(own.get_team_ownership(ctx)["Team B"], first)
        self.assertEqual(len(own.get_team_ownership(ctx)), 1)

    def test_a_team_held_by_someone_else_is_never_transferred(self) -> None:
        ctx = own.assign_participant_team_owner(_context(), "Team B", user_id="uid-barry", email="qa.barry@example.com")
        ctx = own.assign_participant_team_owner(ctx, "Team B", user_id="uid-intruder", email="x@example.com")
        self.assertEqual(own.get_team_ownership(ctx)["Team B"]["user_id"], "uid-barry")

    def test_a_reservation_becomes_the_claim(self) -> None:
        ctx = own.reserve_team_for_invite_claim(_context(), "Team C", user_id="uid-other", email="qa.other@example.com")
        ctx = own.assign_participant_team_owner(ctx, "Team C", user_id="uid-other", email="qa.other@example.com")
        self.assertEqual(own.get_team_ownership(ctx)["Team C"]["claim_status"], "claimed")

    def test_nothing_without_an_account_id(self) -> None:
        ctx = own.assign_participant_team_owner(_context(), "Team B", user_id="", email="qa.barry@example.com")
        self.assertNotIn("Team B", own.get_team_ownership(ctx))


class VerifiedSeats(unittest.TestCase):
    def test_a_seat_with_an_account_id_is_verified(self) -> None:
        f = _participant_owner_fields({"account_user_id": "uid-barry", "email": "qa.barry@example.com"}, participant_id="p1")
        self.assertEqual((f["user_id"], f["verified_account"]), ("uid-barry", "1"))

    def test_fallback_ids_are_not_verified(self) -> None:
        f = _participant_owner_fields({"email": "guest@example.com"}, participant_id="p2")
        self.assertEqual(f["verified_account"], "")
        f = _participant_owner_fields({}, participant_id="p3")
        self.assertEqual((f["user_id"], f["verified_account"]), ("p3", ""))


if __name__ == "__main__":
    unittest.main()
