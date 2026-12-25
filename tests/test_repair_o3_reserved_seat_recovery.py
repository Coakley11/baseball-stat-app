"""O3 (manual acceptance 2026-12-24): leagues created before 2026-12-11 can hold a participant whose team is only
reserved (never claimed). Since D5 such a participant's saved copy is hidden and refused, and the recovery is the
normal invitation: the commissioner invites them, they accept while signed in to the account the seat was reserved
for, and the seat becomes a firm claim. These tests cover that path and its permissions:

- the reserved participant: refused before, allowed after accepting (and the claim is stored on the shared record);
- another account with an invite: never offered the reserved seat, and its claim is refused;
- an old saved copy that names a non-member as owner or commissioner grants nothing (copy refused, write refused);
- the recovered member cannot change commissioner-controlled settings from an old copy (they stay as stored)."""
from __future__ import annotations

import copy
from unittest import mock

import fantasy_shared_league_authz as authz
from fantasy_league_invites import create_league_invite, join_shared_league_from_invite, unclaimed_teams_for_invite
from fantasy_league_team_ownership import ownership_is_firm_claim
from fantasy_shared_league_store import load_shared_league, save_shared_league
from tests.test_fantasy_trade_proposals import _as_user
from tests.test_repair_d1_d5_d6_member_copies import _REGISTRY, _Base

_RESERVED = {"user_id": "", "claim_status": "reserved_live_draft",
             "reserved_for_user_id": "user:seal11", "reserved_for_external_id": "seal11"}
_REGISTRY_WITH_CAROL = {"by_owner": {**_REGISTRY["by_owner"], "user:carol": {
    "owner_user_id": "user:carol", "owner_external_id": "carol", "workspace_id": "carol", "label": "Carol"}}}


def _signed_in(session: dict, uid: str, ext: str, ws: str) -> dict:
    session.update({"_suite_auth_session": True, "_suite_auth_user_id": f"jwt-{ext}", "_suite_cloud_user_id": uid,
                    "_suite_auth_external_id": ext, "_suite_auth_user_email": f"{ext}@example.com",
                    "_suite_active_workspace_id": ws})
    return session


class O3ReservedSeatRecoveredByInvitation(_Base):
    def setUp(self) -> None:
        super().setUp()
        self._write_registry(_REGISTRY_WITH_CAROL)
        shared = load_shared_league(self.league_id)
        shared["team_ownership"] = {**(shared.get("team_ownership") or {}), "Team 2": dict(_RESERVED)}
        save_shared_league(shared)

    def _access(self, session, ctx):
        authz.clear_league_copy_decisions()
        with mock.patch.object(authz, "sign_in_enabled", return_value=True), \
                mock.patch.object(authz, "current_session", return_value=session), \
                mock.patch.object(authz, "checked_load",
                                  return_value=(authz.LOAD_FOUND, copy.deepcopy(load_shared_league(self.league_id)))):
            return authz.league_copy_access(session, ctx)

    def _write(self, session, incoming):
        with mock.patch.object(authz, "sign_in_enabled", return_value=True), \
                mock.patch.object(authz, "current_session", return_value=session):
            return authz.authorize_league_write(session, incoming, copy.deepcopy(load_shared_league(self.league_id)))

    def test_the_reserved_participant_recovers_through_the_invitation(self):
        from fantasy_league_context import list_league_contexts

        session_b, _old = self._session_b_with_live_draft_copy()
        _signed_in(session_b, "user:seal11", "seal11", "ariel")
        self.assertEqual(self._access(session_b, list_league_contexts(session_b)[0]), authz.COPY_REFUSED)  # before

        invite = self._invite()
        with _as_user("user:seal11"), self._workspace("ariel"):
            offered = unclaimed_teams_for_invite(load_shared_league(self.league_id), session=session_b)
        self.assertIn("Team 2", offered)
        _entry, ctx, err = self._accept(session_b, invite, team="Team 2")
        self.assertEqual(err, "")
        record = (load_shared_league(self.league_id).get("team_ownership") or {}).get("Team 2") or {}
        self.assertEqual(record.get("user_id"), "user:seal11")
        self.assertTrue(ownership_is_firm_claim(record))
        self.assertEqual(self._access(session_b, ctx), authz.COPY_ALLOWED)                                # after

    def test_another_account_is_not_offered_the_reserved_seat_and_cannot_claim_it(self):
        session_c = _signed_in({"_suite_owned_workspace_id": "carol", "draft_shared_settings": {}},
                               "user:carol", "carol", "carol")
        with _as_user("user:donny"):
            invite, err = create_league_invite(self.session_a, self.context_a, invitee_target="carol")
        self.assertEqual(err, "")
        # As in the hosted app: a signed-in user request, so the shared league's write check applies to the claim.
        with _as_user("user:carol"), self._workspace("carol"), \
                mock.patch.object(authz, "sign_in_enabled", return_value=True), \
                mock.patch.object(authz, "current_session", return_value=session_c):
            offered = unclaimed_teams_for_invite(load_shared_league(self.league_id), session=session_c)
            self.assertNotIn("Team 2", offered)
            _e, _ctx, err = join_shared_league_from_invite(session_c, league_id=self.league_id,
                                                          invite_id=str(invite["invite_id"]), team_name="Team 2")
            self.assertTrue(err, "claiming a seat reserved for someone else must be refused")
            record = (load_shared_league(self.league_id).get("team_ownership") or {}).get("Team 2") or {}
            self.assertEqual(record.get("reserved_for_user_id"), "user:seal11")
            self.assertFalse(record.get("user_id"))
            # Control: the same account, invite and setup can claim an open team, so the refusal above is the
            # reservation rule and not a setup failure.
            open_team = next(t for t in offered if t != "Team 2")
            _e, _ctx, err = join_shared_league_from_invite(session_c, league_id=self.league_id,
                                                          invite_id=str(invite["invite_id"]), team_name=open_team)
        self.assertEqual(err, "")
        owned = (load_shared_league(self.league_id).get("team_ownership") or {}).get(open_team) or {}
        self.assertEqual(owned.get("user_id"), "user:carol")

    def test_an_old_copy_naming_a_non_member_as_owner_grants_nothing(self):
        from fantasy_league_context import list_league_contexts, upsert_league_context

        session_c, _old = self._session_b_with_live_draft_copy()
        _signed_in(session_c, "user:carol", "carol", "carol")
        ctx = list_league_contexts(session_c)[0]
        ctx["metadata"] = {**(ctx.get("metadata") or {}), "commissioner_user_id": "user:carol"}
        ctx["team_ownership"] = {"Team 2": {"user_id": "user:carol", "claim_status": "claimed"}}
        upsert_league_context(session_c, ctx)
        self.assertEqual(self._access(session_c, ctx), authz.COPY_REFUSED)
        incoming = copy.deepcopy(load_shared_league(self.league_id))
        incoming["commissioner_user_id"] = "user:carol"
        incoming["team_ownership"] = {**incoming.get("team_ownership", {}),
                                      "Team 2": {"user_id": "user:carol", "claim_status": "claimed"}}
        with self.assertRaises(authz.SharedLeagueWriteRefused):
            self._write(session_c, incoming)

    def test_the_recovered_member_cannot_change_commissioner_settings_from_an_old_copy(self):
        session_b, _old = self._session_b_with_live_draft_copy()
        _signed_in(session_b, "user:seal11", "seal11", "ariel")
        self._accept(session_b, self._invite(), team="Team 2")
        stored = load_shared_league(self.league_id)
        incoming = copy.deepcopy(stored)
        incoming["commissioner_user_id"] = "user:seal11"
        incoming["league_name"] = "Renamed from an old copy"
        incoming["scoring_settings"] = {"scoring_type": "Roto (5x5)", "hitter_categories": ["R", "HR"]}
        out = self._write(session_b, incoming)
        self.assertEqual(out.get("commissioner_user_id"), stored.get("commissioner_user_id"))
        self.assertEqual(out.get("league_name"), stored.get("league_name"))
        self.assertEqual(out.get("scoring_settings"), stored.get("scoring_settings"))
