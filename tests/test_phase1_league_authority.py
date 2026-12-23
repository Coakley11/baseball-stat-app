"""Phase 1.6 (Owner QA C3): one commissioner rule; league kind from ownership and membership, not name or origin."""

from __future__ import annotations

import unittest
from unittest import mock

import league_authority as la

OWNER = "11111111-1111-1111-1111-111111111111"
OTHER = "22222222-2222-2222-2222-222222222222"


def _private(owner: str = OWNER) -> dict:
    return {"league_context_id": "ctx", "context_type": "mock_draft_simulation", "league_name": "Converted Simulator",
            "my_team_name": "Joe", "metadata": {"commissioner_user_id": owner} if owner else {},
            "team_ownership": {"Joe": {"user_id": owner}} if owner else {}}


def _no_shared_doc():
    return mock.patch.object(la, "_stored_shared_document", return_value=("missing", None))


class KindTests(unittest.TestCase):
    def test_a_saved_mock_with_one_owner_is_a_private_practice_league(self) -> None:
        with _no_shared_doc():
            self.assertEqual(la.league_kind(_private()), la.KIND_PRIVATE)

    def test_kind_comes_from_membership_not_the_draft_origin_or_name(self) -> None:
        ctx = _private()
        ctx["team_ownership"]["Sam"] = {"user_id": OTHER}  # another account owns Sam
        with _no_shared_doc():
            self.assertEqual(la.league_kind(ctx), la.KIND_SHARED)
        real_named = dict(_private(), context_type="real_league", league_name="Shared League!")
        with _no_shared_doc():
            self.assertEqual(la.league_kind(real_named), la.KIND_PRIVATE, "no other member: still private")

    def test_a_shared_league_document_makes_it_shared(self) -> None:
        with mock.patch.object(la, "_stored_shared_document", return_value=("found", {"commissioner_user_id": OWNER})):
            self.assertEqual(la.league_kind(_private()), la.KIND_SHARED)


class AuthorityTests(unittest.TestCase):
    def test_the_private_owner_is_commissioner_and_nobody_else(self) -> None:
        with _no_shared_doc():
            self.assertTrue(la.league_authority({"_suite_auth_user_id": OWNER}, _private())["can_change_rules"])
            other = la.league_authority({"_suite_auth_user_id": OTHER}, _private())
        self.assertFalse(other["can_change_rules"])
        self.assertTrue(other["can_set_own_lineup"])

    def test_a_shared_league_uses_the_stored_commissioner(self) -> None:
        doc = {"commissioner_user_id": OTHER}
        with mock.patch.object(la, "_stored_shared_document", return_value=("found", doc)), \
                mock.patch("fantasy_shared_league_authz.is_league_commissioner", side_effect=lambda s, d: s.get("_suite_auth_user_id") == d["commissioner_user_id"]):
            self.assertFalse(la.league_authority({"_suite_auth_user_id": OWNER}, _private())["is_commissioner"],
                             "this account's own copy naming it commissioner does not count")
            self.assertTrue(la.league_authority({"_suite_auth_user_id": OTHER}, _private())["is_commissioner"])

    def test_an_unreadable_shared_league_refuses(self) -> None:
        ctx = _private()
        ctx["team_ownership"]["Sam"] = {"user_id": OTHER}
        with mock.patch.object(la, "_stored_shared_document", return_value=("error", None)):
            out = la.league_authority({"_suite_auth_user_id": OWNER}, ctx)
        self.assertFalse(out["can_change_rules"])

    def test_every_rules_page_uses_the_same_answer(self) -> None:
        import fantasy_league_lineup_format as lf
        import league_official_settings as los

        with _no_shared_doc():
            for uid, allowed in ((OWNER, True), (OTHER, False)):
                session = {"_suite_auth_user_id": uid}
                self.assertEqual(los.can_edit(session, _private())[0], allowed)
                self.assertEqual(lf.is_lineup_format_commissioner(session, _private()), allowed)


class SaveStampsTheOwnerTests(unittest.TestCase):
    def test_a_simulator_save_records_its_owner_as_commissioner(self) -> None:
        import pandas as pd

        from fantasy_league_context import ensure_fantasy_league_context_state, save_simulator_league_context

        session = {"_suite_auth_user_id": OWNER, "room_your_team": "Joe", "draft_shared_settings": {}}
        board = pd.DataFrame([{"Pick": 1, "Team": "Joe", "Player": "P1"}, {"Pick": 2, "Team": "Sam", "Player": "P2"}])
        _e, ctx = save_simulator_league_context(session, board, my_team_name="Joe", draft_name="Converted Simulator")
        stored = ensure_fantasy_league_context_state(session)["contexts"][ctx["league_context_id"]]
        self.assertEqual(stored["metadata"]["commissioner_user_id"], OWNER)


if __name__ == "__main__":
    unittest.main()
