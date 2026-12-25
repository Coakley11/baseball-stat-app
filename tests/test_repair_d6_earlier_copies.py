"""D6 follow-up (owner, 2026-12-25): an account holding two copies of one Shared League sees one card (D6). The other
copy's personal work must stay reachable: an "Earlier copies" section under the card shows the earlier copy's draft
board read-only and lets the account explicitly recover its personal work into the current copy.

Recovered: waiver add targets, drop candidates, trade-away and acquire targets, and unsaved lineup drafts for the
account's own team in open weeks (not ended, not finalized, no saved lineup; an existing different draft is reported as a
conflict and kept). Draft queues and watchlist favorites are account-wide (never stored in a Library copy), so hiding a
copy cannot take them away; recovery leaves them as they are.

Never changed: the earlier copy, official rosters, commissioner settings, saved or locked lineups, the season ledger and
finalized results, other teams' data, the shared league record. An earlier copy cannot be set active from the section.
Security: the section and recovery follow the account's current league authorization (commissioner, claimed member:
yes; reserved-only, unrelated, withdrawn, unverifiable: nothing shown, recovery refused)."""
from __future__ import annotations

import copy
from datetime import timedelta
from unittest import mock

import fantasy_shared_league_authz as authz
from draft_archive_state import ACTIVE_DRAFT_ARCHIVE_KEY, get_draft_archive, list_draft_archives
from fantasy_league_context import get_league_context, list_league_contexts, upsert_league_context
from fantasy_league_identity import resolve_canonical_league_id
from fantasy_season_ledger import configure_season_calendar, league_today
from fantasy_shared_league_store import load_shared_league
from tests.test_repair_d1_d5_d6_member_copies import _Base

import shared_league_earlier_copies as ec


def _t(name, owner=""):
    return {"player_name": name, "player_key": name.lower().replace(" ", ""), "owner_team": owner, "added_at": "x"}


def _draft(week, slot_player):
    return {"week": week, "my_team_name": "Team 2", "status": "draft", "assignments": {"C": slot_player}}


class _TwoCopies(_Base):
    def _setup_two_copies(self):
        session_b, old_id = self._session_b_with_live_draft_copy()
        old_ctx = get_league_context(session_b, str(get_draft_archive(session_b, old_id)["league_context_id"]))
        wf = old_ctx.setdefault("workflow", {})
        wf["add_targets"] = [_t("Kept Player"), _t("Both Player")]
        wf["drop_candidates"] = [_t("Drop Me")]
        wf["trade_candidates"] = [_t("Trade Away")]
        wf["acquire_targets"] = [_t("Get Him", "Team 3")]
        wf["weekly_lineup_drafts"] = {
            "Team 2|week_1": _draft(1, "Ended Week Player"),     # week ended: not eligible
            "Team 2|week_2": _draft(2, "Open Week Player"),      # open, nothing in the current copy: recovered
            "Team 2|week_3": _draft(3, "Old Draft Player"),      # current copy has a different draft: conflict
            "Team 2|week_4": _draft(4, "Old Saved Week Player"),  # current copy has a saved lineup: not eligible
            "Team 3|week_2": {**_draft(2, "Other Team Player"), "my_team_name": "Team 3"},  # another team: never
        }
        upsert_league_context(session_b, old_ctx)
        entry, ctx, err = self._accept(session_b, self._invite())
        self.assertEqual(err, "")
        wf = ctx.setdefault("workflow", {})
        wf["add_targets"] = [_t("Both Player"), _t("Current Only")]
        wf["weekly_lineup_drafts"] = {"Team 2|week_3": _draft(3, "Current Draft Player")}
        wf["weekly_lineups"] = {"Team 2|week_4": {"week": 4, "my_team_name": "Team 2", "status": "locked",
                                                  "assignments": {"C": "Saved Player"}}}
        ok, why = configure_season_calendar(ctx, first_day=league_today() - timedelta(days=10), period_count=4,
                                            allow_past_start=True)
        self.assertTrue(ok, why)
        upsert_league_context(session_b, ctx)
        session_b[ACTIVE_DRAFT_ARCHIVE_KEY] = str(entry["draft_id"])
        session_b.setdefault("fantasy_league_context_state", {})["active_league_context_id"] = str(ctx["league_context_id"])
        session_b["draft_queue"] = ["Queue Player"]
        session_b["watchlist_favorites"] = ["Fav Player"]
        self.session_b, self.old_id, self.cur_id = session_b, old_id, str(entry["draft_id"])

    def _old_ctx(self):
        return get_league_context(self.session_b, str(get_draft_archive(self.session_b, self.old_id)["league_context_id"]))

    def _cur_ctx(self):
        return get_league_context(self.session_b, str(get_draft_archive(self.session_b, self.cur_id)["league_context_id"]))


class D6EarlierCopiesLibrary(_TwoCopies):
    def setUp(self):
        super().setUp()
        self._setup_two_copies()
        self._open = mock.patch("draft_archive_visibility.archive_hidden_from_display", return_value=False)
        self._open.start()

    def tearDown(self):
        self._open.stop()
        super().tearDown()

    def test_one_card_with_its_earlier_copy(self):
        cards = [(e, earlier) for e, earlier in ec.library_cards_with_earlier_copies(self.session_b)
                 if resolve_canonical_league_id(get_league_context(self.session_b, str(e.get("league_context_id")))
                                                or {}) == self.league_id]
        self.assertEqual(len(cards), 1)
        card, earlier = cards[0]
        self.assertEqual(str(card["draft_id"]), self.cur_id)
        self.assertEqual([str(e["draft_id"]) for e in earlier], [self.old_id])

    def test_no_section_without_earlier_copies(self):
        from fantasy_shared_league_store import save_shared_league

        shared = load_shared_league(self.league_id)
        for inv in shared.get("league_invites") or []:
            inv["status"] = "pending"
        save_shared_league(shared)
        session: dict = {"_suite_owned_workspace_id": "ariel", "draft_shared_settings": {}}
        _e, _c, err = self._accept(session, (shared.get("league_invites") or [])[0])
        self.assertEqual(err, "")
        self.assertTrue(all(not earlier for _e, earlier in ec.library_cards_with_earlier_copies(session)))

    def test_summary_lists_the_personal_work(self):
        summary = ec.earlier_copy_summary(self.session_b, get_draft_archive(self.session_b, self.old_id))
        self.assertEqual(summary["counts"]["waiver_targets"], 2)
        self.assertEqual(summary["counts"]["drop_candidates"], 1)
        self.assertEqual(summary["counts"]["trade_targets"], 1)
        self.assertEqual(summary["counts"]["acquire_targets"], 1)
        self.assertGreater(summary["board_picks"], 0)

    def test_draft_board_is_the_stored_pick_order_and_read_only(self):
        old_entry = get_draft_archive(self.session_b, self.old_id)
        board = ec.earlier_copy_board(self.session_b, old_entry)
        stored = [str(r.get("Player")) for r in (old_entry.get("draft_board") or [])]
        self.assertTrue(stored, "fixture: the Live Draft copy has a stored board")
        self.assertEqual(list(board["Player"].astype(str)), stored)
        board.loc[:, "Player"] = "changed"
        self.assertEqual([str(r.get("Player")) for r in (get_draft_archive(self.session_b, self.old_id)
                                                          .get("draft_board") or [])], stored)

    def test_section_shows_history_without_management_actions(self):
        from shared_league_earlier_copies import render_earlier_copies_section

        st = mock.MagicMock()
        st.button.return_value = False
        st.toggle.return_value = True
        render_earlier_copies_section(st, self.session_b, get_draft_archive(self.session_b, self.cur_id),
                                      [get_draft_archive(self.session_b, self.old_id)])
        self.assertIn("Earlier copies of this league (1)", str(st.expander.call_args))
        labels = " ".join(str(c.args[0]) for c in st.button.call_args_list)
        self.assertIn("Recover my personal work", labels)
        for forbidden in ("Set Active", "Rename", "Delete", "Active League"):
            self.assertNotIn(forbidden, labels)
        st.dataframe.assert_called()          # the board, read-only
        st.data_editor.assert_not_called()

    def test_recover_adds_targets_once_and_keeps_current_work(self):
        res = ec.recover_personal_work(self.session_b, current_draft_id=self.cur_id, earlier_draft_id=self.old_id)
        self.assertTrue(res["ok"], res)
        wf = self._cur_ctx()["workflow"]
        names = [t["player_name"] for t in wf["add_targets"]]
        self.assertEqual(names, ["Both Player", "Current Only", "Kept Player"])     # current kept first, no duplicate
        self.assertEqual([t["player_name"] for t in wf["drop_candidates"]], ["Drop Me"])
        self.assertEqual([t["player_name"] for t in wf["trade_candidates"]], ["Trade Away"])
        self.assertEqual([t["player_name"] for t in wf["acquire_targets"]], ["Get Him"])
        again = ec.recover_personal_work(self.session_b, current_draft_id=self.cur_id, earlier_draft_id=self.old_id)
        self.assertTrue(again["ok"])
        self.assertEqual(sum(again["added"].values()), 0)
        self.assertEqual([t["player_name"] for t in self._cur_ctx()["workflow"]["add_targets"]],
                         ["Both Player", "Current Only", "Kept Player"])

    def test_lineup_drafts_only_for_open_weeks_and_never_over_current_work(self):
        res = ec.recover_personal_work(self.session_b, current_draft_id=self.cur_id, earlier_draft_id=self.old_id)
        drafts = self._cur_ctx()["workflow"]["weekly_lineup_drafts"]
        self.assertEqual(drafts["Team 2|week_2"]["assignments"], {"C": "Open Week Player"})       # open week
        self.assertEqual(drafts["Team 2|week_3"]["assignments"], {"C": "Current Draft Player"})   # not overwritten
        self.assertNotIn("Team 2|week_1", drafts)                                                 # ended week
        self.assertNotIn("Team 2|week_4", drafts)                                                 # saved lineup
        self.assertNotIn("Team 3|week_2", drafts)                                                 # another team
        self.assertEqual(res["added"]["lineup_drafts"], 1)
        self.assertTrue(any("Week 3" in c for c in res["conflicts"]), res["conflicts"])
        self.assertEqual(self._cur_ctx()["workflow"]["weekly_lineups"]["Team 2|week_4"]["assignments"],
                         {"C": "Saved Player"})

    def test_a_finalized_week_never_gets_a_draft(self):
        ctx = self._cur_ctx()
        periods = ctx["workflow"]["season_ledger"]["periods"]
        periods["P2"]["finalized_at"] = "2026-12-20T00:00:00+00:00"
        periods["P2"]["result"] = {"teams": {}}
        upsert_league_context(self.session_b, ctx)
        ec.recover_personal_work(self.session_b, current_draft_id=self.cur_id, earlier_draft_id=self.old_id)
        self.assertNotIn("Team 2|week_2", self._cur_ctx()["workflow"]["weekly_lineup_drafts"])

    def test_protected_data_is_unchanged(self):
        old_before = copy.deepcopy(self._old_ctx())
        old_entry_before = copy.deepcopy(get_draft_archive(self.session_b, self.old_id))
        cur_before = copy.deepcopy(self._cur_ctx())
        shared_before = copy.deepcopy(load_shared_league(self.league_id))
        ec.recover_personal_work(self.session_b, current_draft_id=self.cur_id, earlier_draft_id=self.old_id)
        self.assertEqual(self._old_ctx(), old_before)                                 # earlier copy unchanged
        self.assertEqual(get_draft_archive(self.session_b, self.old_id), old_entry_before)
        self.assertEqual(load_shared_league(self.league_id), shared_before)            # shared record unchanged
        cur = self._cur_ctx()
        for key in ("league_rosters", "roster_settings", "scoring_settings", "fantasy_format", "league_name",
                    "my_team_name", "team_ownership", "official_settings"):
            self.assertEqual(cur.get(key), cur_before.get(key), key)
        bookkeeping = ("record_revision", "updated_at")  # the copy's own save counter and time
        self.assertEqual({k: v for k, v in (cur.get("metadata") or {}).items() if k not in bookkeeping},
                         {k: v for k, v in (cur_before.get("metadata") or {}).items() if k not in bookkeeping})
        for key in ("weekly_lineups", "season_ledger", "trade_proposals", "league_invites", "league_activity"):
            self.assertEqual(cur["workflow"].get(key), cur_before["workflow"].get(key), key)
        self.assertEqual(self.session_b["draft_queue"], ["Queue Player"])            # account-wide, untouched
        self.assertEqual(self.session_b["watchlist_favorites"], ["Fav Player"])

    def test_recovery_and_sync_never_add_entries(self):
        from fantasy_shared_league_library_sync import sync_uploaded_league_contexts_on_library_render
        from tests.test_fantasy_trade_proposals import _as_user

        before = len(list_draft_archives(self.session_b)), len(list_league_contexts(self.session_b))
        for _ in range(2):
            ec.recover_personal_work(self.session_b, current_draft_id=self.cur_id, earlier_draft_id=self.old_id)
        with _as_user("user:seal11"), self._workspace("ariel"):
            sync_uploaded_league_contexts_on_library_render(self.session_b)
        self.assertEqual((len(list_draft_archives(self.session_b)), len(list_league_contexts(self.session_b))), before)
        cards = [e for e, _ in ec.library_cards_with_earlier_copies(self.session_b)
                 if resolve_canonical_league_id(get_league_context(self.session_b, str(e.get("league_context_id")))
                                                or {}) == self.league_id]
        self.assertEqual(len(cards), 1)

    def test_recovery_refuses_wrong_pairs(self):
        bad = ec.recover_personal_work(self.session_b, current_draft_id=self.old_id, earlier_draft_id=self.old_id)
        self.assertFalse(bad["ok"])
        bad = ec.recover_personal_work(self.session_b, current_draft_id=self.cur_id, earlier_draft_id="not-mine")
        self.assertFalse(bad["ok"])
        bad = ec.recover_personal_work(self.session_b, current_draft_id=self.old_id, earlier_draft_id=self.cur_id)
        self.assertFalse(bad["ok"], "the earlier copy is never the target")


class D6EarlierCopiesSecurity(_TwoCopies):
    """Current league authorization decides, for display and for recovery. Real decisions, no display patch."""

    def setUp(self):
        super().setUp()
        self._setup_two_copies()
        self.session_b.update({"_suite_auth_session": True, "_suite_auth_user_id": "jwt-seal11",
                               "_suite_cloud_user_id": "user:seal11", "_suite_auth_external_id": "seal11",
                               "_suite_auth_user_email": "seal11@example.com", "_suite_active_workspace_id": "ariel"})

    def _as_league(self, team2_record, *, commissioner="user:donny", invites=(), load_status=None):
        doc = copy.deepcopy(load_shared_league(self.league_id))
        doc["commissioner_user_id"] = commissioner
        doc["team_ownership"] = {**(doc.get("team_ownership") or {}), "Team 2": team2_record}
        doc["league_invites"] = list(invites)
        authz.clear_league_copy_decisions()
        status = load_status or authz.LOAD_FOUND
        return [mock.patch.object(authz, "sign_in_enabled", return_value=True),
                mock.patch.object(authz, "current_session", return_value=self.session_b),
                mock.patch.object(authz, "checked_load", return_value=(status, doc if status == authz.LOAD_FOUND else None))]

    def _run(self, patches):
        for p in patches:
            p.start()
        try:
            cards = [(e, earlier) for e, earlier in ec.library_cards_with_earlier_copies(self.session_b)
                     if resolve_canonical_league_id(get_league_context(self.session_b, str(e.get("league_context_id")))
                                                    or {}) == self.league_id]
            res = ec.recover_personal_work(self.session_b, current_draft_id=self.cur_id, earlier_draft_id=self.old_id)
            return cards, res
        finally:
            for p in patches:
                p.stop()
            authz.clear_league_copy_decisions()

    def _assert_allowed(self, patches):
        cards, res = self._run(patches)
        self.assertEqual(len(cards), 1)
        self.assertEqual(len(cards[0][1]), 1)
        self.assertTrue(res["ok"], res)

    def _assert_refused(self, patches):
        cur_before = copy.deepcopy(self._cur_ctx())
        cards, res = self._run(patches)
        self.assertEqual(cards, [], "neither the card nor its earlier copies may show")
        self.assertFalse(res["ok"])
        self.assertEqual(self._cur_ctx(), cur_before)

    def test_claimed_member(self):
        self._assert_allowed(self._as_league({"user_id": "user:seal11", "claim_status": "claimed"}))

    def test_commissioner(self):
        self._assert_allowed(self._as_league({"user_id": "user:other", "claim_status": "claimed"},
                                             commissioner="user:seal11"))

    def test_reserved_but_unclaimed_participant(self):
        self._assert_refused(self._as_league({"user_id": "", "claim_status": "reserved_live_draft",
                                              "reserved_for_user_id": "user:seal11",
                                              "reserved_for_external_id": "seal11"}))

    def test_unrelated_account(self):
        self._assert_refused(self._as_league({"user_id": "user:other", "claim_status": "claimed"}))

    def test_withdrawn_member(self):
        # The account had claimed Team 2; the claim is gone and no invite is pending.
        self._assert_refused(self._as_league({}))

    def test_unverifiable_league(self):
        self._assert_refused(self._as_league({"user_id": "user:seal11", "claim_status": "claimed"},
                                             load_status=authz.LOAD_ERROR))

    def test_an_archived_copy_grants_no_access_or_commissioner_rights(self):
        old = self._old_ctx()
        old["metadata"] = {**(old.get("metadata") or {}), "commissioner_user_id": "user:seal11"}
        old["team_ownership"] = {"Team 2": {"user_id": "user:seal11", "claim_status": "claimed"}}
        upsert_league_context(self.session_b, old)
        patches = self._as_league({"user_id": "user:other", "claim_status": "claimed"})
        self._assert_refused(patches)
        patches = self._as_league({"user_id": "user:seal11", "claim_status": "claimed"})
        for p in patches:
            p.start()
        try:
            res = ec.recover_personal_work(self.session_b, current_draft_id=self.cur_id, earlier_draft_id=self.old_id)
            self.assertTrue(res["ok"])
            self.assertFalse(authz.is_league_commissioner(self.session_b, load_shared_league(self.league_id)))
            self.assertNotEqual((self._cur_ctx().get("metadata") or {}).get("commissioner_user_id"), "user:seal11")
        finally:
            for p in patches:
                p.stop()
            authz.clear_league_copy_decisions()
