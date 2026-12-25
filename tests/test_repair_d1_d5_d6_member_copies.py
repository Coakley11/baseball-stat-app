"""D1, D5, D6 and O4 (manual acceptance 2026-12-24, QA Reserve R / QA League Two): a member's copy of a Shared
League must come from the shared league record.

D1  An invited member's copy had no starting positions: built from the member's own session draft settings.
D5  A copy made from the member's Live Draft (context type ``live_draft_result``) was not treated as a copy of the
    Shared League at all, so a member whose team was only reserved saw and used it with stale settings (5x5 Roto
    in a Points league) and it was never refreshed. Access must follow membership for every copy type.
D6  Accepting an invite while holding that Live Draft copy created a second Library entry and copy.
O4  The same league appeared under two names: the member's entry kept the draft's old name.
"""
from __future__ import annotations

import copy
from unittest import mock

import fantasy_shared_league_authz as authz
from draft_archive_state import list_draft_archives
from draft_archive_visibility import archive_hidden_from_display, list_library_cards_for_display
from fantasy_league_context import (
    CONTEXT_TYPE_LIVE_DRAFT_RESULT,
    ensure_fantasy_league_context_state,
    get_league_context,
    list_league_contexts,
    upsert_league_context,
)
from fantasy_league_identity import resolve_canonical_league_id
from fantasy_league_invites import create_league_invite, join_shared_league_from_invite
from fantasy_shared_league_store import load_shared_league, save_shared_league
import tests.test_fantasy_league_invites as _inv
from tests.test_fantasy_trade_proposals import _as_user

_REGISTRY = {"by_owner": {
    "user:donny": {"owner_user_id": "user:donny", "owner_external_id": "donny", "workspace_id": "daniel", "label": "Daniel"},
    "user:seal11": {"owner_user_id": "user:seal11", "owner_external_id": "seal11", "workspace_id": "ariel", "label": "Ariel"},
}}


def _copies_of(session, league_id):
    return [c for c in list_league_contexts(session) if resolve_canonical_league_id(c) == league_id]


def _entries_of(session, league_id):
    out = []
    for entry in list_draft_archives(session):
        ctx = get_league_context(session, str(entry.get("league_context_id") or ""))
        if ctx and resolve_canonical_league_id(ctx) == league_id:
            out.append(entry)
    return out


_seed_imported_league = _inv._seed_imported_league


class _Base(_inv.TestFantasyLeagueInvites):
    """The invite fixture (temporary shared store and workspaces) without re-running its own tests."""

    def setUp(self) -> None:
        super().setUp()
        self._write_registry(_REGISTRY)
        self.session_a: dict = {}
        self.context_a = _seed_imported_league(self.session_a, user_id="user:donny")
        self.league_id = resolve_canonical_league_id(self.context_a)
        shared = load_shared_league(self.league_id)
        self.shared_slots = dict(((shared or {}).get("roster_settings") or {}).get("roster_slots") or {})
        assert any(self.shared_slots.values()), "fixture: the shared league must have starting positions"

    def _invite(self):
        with _as_user("user:donny"):
            invite, err = create_league_invite(self.session_a, self.context_a, invitee_target="ariel")
        self.assertEqual(err, "")
        return invite

    def _accept(self, session_b, invite, team="Team 2"):
        with _as_user("user:seal11"), self._workspace("ariel"):
            return join_shared_league_from_invite(session_b, league_id=self.league_id,
                                                  invite_id=str(invite["invite_id"]), team_name=team)

    def _session_b_with_live_draft_copy(self):
        """Seal11 already holds the league as a copy of their own Live Draft (how Barry held QA League Two)."""
        session_b: dict = {"_suite_owned_workspace_id": "ariel", "draft_shared_settings": {}}
        for key in ("draft_archive_teams", "fantasy_league_context_state"):
            session_b[key] = copy.deepcopy(self.session_a.get(key))
        ctx = list_league_contexts(session_b)[0]
        ctx["context_type"] = CONTEXT_TYPE_LIVE_DRAFT_RESULT
        ctx["my_team_name"] = "Team 2"
        ctx["league_name"] = "Old Draft Name"
        ctx.setdefault("workflow", {})["add_targets"] = ["Kept Player"]       # user-specific data to preserve
        ctx["roster_settings"] = {"roster_slots": {}, "slot_instances": []}
        meta = dict(ctx.get("metadata") or {})
        meta.pop("commissioner_user_id", None)
        ctx["metadata"] = meta
        upsert_league_context(session_b, ctx)
        return session_b, str(list_draft_archives(session_b)[0]["draft_id"])


# The base class's own tests must not run again here.
for _name in [n for n in dir(_inv.TestFantasyLeagueInvites) if n.startswith("test_")]:
    setattr(_Base, _name, None)


class D1InvitedMemberGetsLeaguePositions(_Base):
    def test_accepted_copy_has_the_shared_starting_positions(self):
        session_b: dict = {"_suite_owned_workspace_id": "ariel", "draft_shared_settings": {"slots": {}}}
        _entry, ctx, err = self._accept(session_b, self._invite())
        self.assertEqual(err, "")
        slots = {k: v for k, v in ((ctx.get("roster_settings") or {}).get("roster_slots") or {}).items() if v}
        self.assertEqual(slots, {k: v for k, v in self.shared_slots.items() if v})

    def test_an_existing_copy_without_positions_heals_from_the_shared_record(self):
        from fantasy_shared_league_store import merge_shared_into_context

        ctx = copy.deepcopy(self.context_a)
        ctx["roster_settings"] = {"roster_slots": {}, "slot_instances": []}
        merged = merge_shared_into_context(ctx, load_shared_league(self.league_id))
        slots = {k: v for k, v in ((merged.get("roster_settings") or {}).get("roster_slots") or {}).items() if v}
        self.assertEqual(slots, {k: v for k, v in self.shared_slots.items() if v})


class D6OneLeagueOneEntry(_Base):
    """One visible Library card per league after accepting; the older copy is never rewritten or deleted (the
    2026-11-05 rule: a copy recovered from the Shared Draft room is left untouched by accepting)."""

    def _cards_for_league(self, session_b):
        out = []
        for e in list_library_cards_for_display(session_b):
            ctx = get_league_context(session_b, str(e.get("league_context_id") or ""))
            if ctx and resolve_canonical_league_id(ctx) == self.league_id:
                out.append(e)
        return out

    def test_accepting_with_an_existing_live_draft_copy_shows_one_card(self):
        session_b, old_id = self._session_b_with_live_draft_copy()
        from draft_archive_state import get_draft_archive

        old_ctx_id = str(list_draft_archives(session_b)[0]["league_context_id"])
        old_entry_before = copy.deepcopy(get_draft_archive(session_b, old_id))
        entry, ctx, err = self._accept(session_b, self._invite())
        self.assertEqual(err, "")
        with mock.patch("draft_archive_visibility.archive_hidden_from_display", return_value=False):
            cards = self._cards_for_league(session_b)
        self.assertEqual(len(cards), 1)
        self.assertEqual(str(cards[0].get("draft_id")), str(entry.get("draft_id")))      # the accepted, current copy
        self.assertEqual(get_draft_archive(session_b, old_id), old_entry_before)          # entry untouched, not deleted
        old_after = get_league_context(session_b, old_ctx_id)
        self.assertIsNotNone(old_after)                                                  # copy kept
        self.assertEqual((old_after.get("workflow") or {}).get("add_targets"), ["Kept Player"])   # its own data kept
        slots = {k: v for k, v in ((ctx.get("roster_settings") or {}).get("roster_slots") or {}).items() if v}
        self.assertEqual(slots, {k: v for k, v in self.shared_slots.items() if v})        # D1 on the accepted copy

    def test_repeated_acceptance_and_sync_still_one(self):
        from fantasy_shared_league_library_sync import sync_uploaded_league_contexts_on_library_render

        session_b, _old_id = self._session_b_with_live_draft_copy()
        self._accept(session_b, self._invite())
        stored_after_first = len(_entries_of(session_b, self.league_id))
        shared = load_shared_league(self.league_id)
        for inv in shared.get("league_invites") or []:
            inv["status"] = "pending"
        save_shared_league(shared)
        self._accept(session_b, (shared.get("league_invites") or [])[0])
        with _as_user("user:seal11"), self._workspace("ariel"):
            for _ in range(3):
                sync_uploaded_league_contexts_on_library_render(session_b)
        with mock.patch("draft_archive_visibility.archive_hidden_from_display", return_value=False):
            self.assertEqual(len(self._cards_for_league(session_b)), 1)
        self.assertEqual(len(_entries_of(session_b, self.league_id)), stored_after_first)   # no growth
        teams = sorted((load_shared_league(self.league_id) or {}).get("league_rosters") or {})
        self.assertEqual(len(teams), len(set(teams)))

    def test_reaccepting_keeps_the_accepted_copys_own_data(self):
        session_b: dict = {"_suite_owned_workspace_id": "ariel", "draft_shared_settings": {}}
        _entry, ctx, err = self._accept(session_b, self._invite())
        self.assertEqual(err, "")
        ctx.setdefault("workflow", {})["add_targets"] = ["Mine"]
        upsert_league_context(session_b, ctx)
        shared = load_shared_league(self.league_id)
        for inv in shared.get("league_invites") or []:
            inv["status"] = "pending"
        save_shared_league(shared)
        _e2, ctx2, err2 = self._accept(session_b, (shared.get("league_invites") or [])[0])
        self.assertEqual(err2, "")
        self.assertEqual((ctx2.get("workflow") or {}).get("add_targets"), ["Mine"])

    def test_two_existing_entries_show_as_one_card(self):
        """Accounts that already have the duplicate (Barry, 2026-12-24): one card, nothing deleted."""
        session_b, old_id = self._session_b_with_live_draft_copy()
        dup = copy.deepcopy(list_draft_archives(session_b)[0])
        dup["draft_id"] = "league-dup"
        dup["league_context_id"] = "archive:league-dup"
        session_b["draft_archive_teams"] = list(session_b["draft_archive_teams"]) + [dup]
        ctx = copy.deepcopy(list_league_contexts(session_b)[0])
        ctx["league_context_id"] = "archive:league-dup"
        ensure_fantasy_league_context_state(session_b)["contexts"]["archive:league-dup"] = ctx
        with mock.patch("draft_archive_visibility.archive_hidden_from_display", return_value=False):
            cards = [e for e in list_library_cards_for_display(session_b)
                     if (get_league_context(session_b, str(e.get("league_context_id") or "")) or {})
                     and resolve_canonical_league_id(get_league_context(session_b, str(e.get("league_context_id")))) == self.league_id]
        self.assertEqual(len(cards), 1)
        self.assertEqual(len(_entries_of(session_b, self.league_id)), 2)     # stored data kept


class O4LeagueNameFollowsTheSharedRecord(_Base):
    def test_merge_takes_the_shared_league_name(self):
        from fantasy_shared_league_store import merge_shared_into_context

        ctx = copy.deepcopy(self.context_a)
        ctx["league_name"] = "Old Draft Name"
        shared = load_shared_league(self.league_id)
        merged = merge_shared_into_context(ctx, shared)
        self.assertEqual(merged.get("league_name"), shared.get("league_name"))


class D5AccessFollowsMembershipForEveryCopyType(_Base):
    """Security: reserved, claimed, invited, commissioner and unrelated accounts, for a Live Draft copy."""

    def _decision(self, ownership_record, invites=(), commissioner="user:donny"):
        doc = copy.deepcopy(load_shared_league(self.league_id))
        doc["commissioner_user_id"] = commissioner
        doc["team_ownership"] = {**(doc.get("team_ownership") or {}), "Team 2": ownership_record}
        doc["league_invites"] = list(invites)
        session_b, _ = self._session_b_with_live_draft_copy()
        session_b.update({"_suite_auth_session": True, "_suite_auth_user_id": "jwt-seal11",
                          "_suite_cloud_user_id": "user:seal11", "_suite_auth_external_id": "seal11",
                          "_suite_auth_user_email": "seal11@example.com", "_suite_active_workspace_id": "ariel"})
        ctx = list_league_contexts(session_b)[0]
        entry = list_draft_archives(session_b)[0]
        authz.clear_league_copy_decisions()
        with mock.patch.object(authz, "sign_in_enabled", return_value=True), \
             mock.patch.object(authz, "current_session", return_value=session_b), \
             mock.patch.object(authz, "checked_load", return_value=(authz.LOAD_FOUND, doc)):
            return authz.league_copy_access(session_b, ctx), archive_hidden_from_display(session_b, entry)

    def test_reserved_team_is_not_membership(self):
        access, hidden = self._decision({"user_id": "", "claim_status": "reserved_live_draft",
                                         "reserved_for_user_id": "user:seal11", "reserved_for_external_id": "seal11"})
        self.assertEqual(access, authz.COPY_REFUSED)
        self.assertTrue(hidden)

    def test_claimed_team_is_membership(self):
        access, hidden = self._decision({"user_id": "user:seal11", "claim_status": "claimed"})
        self.assertEqual(access, authz.COPY_ALLOWED)
        self.assertFalse(hidden)

    def test_pending_invite_may_see_it(self):
        access, _ = self._decision({"user_id": "", "claim_status": "reserved_live_draft"},
                                   invites=[{"invite_id": "i1", "status": "pending", "invitee_user_id": "user:seal11",
                                             "invitee_external_id": "seal11", "invitee_workspace_id": "ariel"}])
        self.assertEqual(access, authz.COPY_ALLOWED)

    def test_commissioner_may_see_it(self):
        access, _ = self._decision({"user_id": "user:other", "claim_status": "claimed"}, commissioner="user:seal11")
        self.assertEqual(access, authz.COPY_ALLOWED)

    def test_unrelated_account_may_not(self):
        access, hidden = self._decision({"user_id": "user:other", "claim_status": "claimed"})
        self.assertEqual(access, authz.COPY_REFUSED)
        self.assertTrue(hidden)
