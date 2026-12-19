"""League Discussion Room (Part 9): server-side membership, private visibility in the store query,
commissioner-only announcements and removal, incremental reads, presence, isolation from Live Draft.

Three accounts: commissioner (owns Aces), member B (owns Bats), C (owns Cards); X is a stranger and
P holds only a pending invite.
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

import league_discussion as ld
from league_discussion_store import LocalFileLeagueDiscussionStore, SupabaseLeagueDiscussionStore, visible_to

LEAGUE = "league:room-ABC123"
DOC = {
    "league_id": LEAGUE,
    "commissioner_user_id": "suite:comm",
    "metadata": {"league_name": "Test League"},
    "team_ownership": {
        "Aces": {"user_id": "suite:comm", "display_name": "comm@example.com"},
        "Bats": {"user_id": "suite:bbb", "display_name": "bob@example.com"},
        "Cards": {"user_id": "suite:ccc", "display_name": "cara@example.com"},
        "Dogs": {"claim_status": "reserved_for_invite", "reserved_for_user_id": "suite:ppp"},
    },
    "league_invites": [{"status": "pending", "invitee_user_id": "suite:ppp"}],
}


class _Base(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.store = LocalFileLeagueDiscussionStore(Path(self._tmp.name))
        self.who = "suite:comm"
        self.patches = [
            mock.patch("fantasy_shared_league_authz.verified_account_ids", side_effect=lambda s: [self.who] if self.who else []),
            mock.patch("fantasy_shared_league_store.load_shared_league",
                       side_effect=lambda lid: DOC if lid == LEAGUE else None),
            mock.patch("fantasy_shared_league_authz.commissioner_ids", return_value=["suite:comm"]),
        ]
        for p in self.patches:
            p.start()
            # Cleanups, not tearDown: a subclass that patches the same name again (addCleanup) must be undone first,
            # or the base patch is left installed for every later test file (order-dependent failures, 2026-12-11).
            self.addCleanup(p.stop)
        self.addCleanup(self._tmp.cleanup)

    def as_(self, who: str) -> ld.RoomAccess:
        self.who = who
        return ld.resolve_room({}, LEAGUE)


class MembershipTests(_Base):
    def test_commissioner_and_team_owners_enter(self) -> None:
        a = self.as_("suite:comm")
        self.assertTrue(a.ok)
        self.assertTrue(a.is_commissioner)
        b = self.as_("suite:bbb")
        self.assertTrue(b.ok)
        self.assertFalse(b.is_commissioner)
        self.assertEqual(b.team, "Bats")
        self.assertEqual(b.league_name, "Test League")

    def test_strangers_invitees_and_signed_out_are_refused(self) -> None:
        self.assertFalse(self.as_("suite:xxx").ok)
        self.assertFalse(self.as_("suite:ppp").ok)  # pending invite / reservation only
        self.assertFalse(self.as_("").ok)
        with mock.patch("fantasy_shared_league_store.load_shared_league", return_value=None):
            self.who = "suite:bbb"
            self.assertFalse(ld.resolve_room({}, LEAGUE).ok)  # the store refused the read

    def test_member_list_has_no_emails_or_reservations(self) -> None:
        members = self.as_("suite:bbb").members
        self.assertEqual({m["member_id"] for m in members}, {"suite:comm", "suite:bbb", "suite:ccc"})
        self.assertFalse(any("@" in m["name"] for m in members))


class MessagingTests(_Base):
    def test_public_and_private_visibility_for_three_accounts(self) -> None:
        ok, err, _ = ld.post({}, "Welcome to the league!", access=self.as_("suite:comm"), store=self.store)
        self.assertTrue(ok, err)
        ok, err, _ = ld.post({}, "Want Soto for Alonso?", recipient_id="suite:ccc", access=self.as_("suite:bbb"),
                             store=self.store)
        self.assertTrue(ok, err)
        seen = {}
        for who in ("suite:comm", "suite:bbb", "suite:ccc"):
            ok, _, rows = ld.fetch_new({}, access=self.as_(who), store=self.store)
            seen[who] = [r["body"] for r in rows]
        self.assertEqual(seen["suite:bbb"], ["Welcome to the league!", "Want Soto for Alonso?"])
        self.assertEqual(seen["suite:ccc"], ["Welcome to the league!", "Want Soto for Alonso?"])
        self.assertEqual(seen["suite:comm"], ["Welcome to the league!"])  # not even the commissioner

    def test_non_members_cannot_post_or_read(self) -> None:
        access = self.as_("suite:xxx")
        self.assertFalse(ld.post({}, "hi", access=access, store=self.store)[0])
        self.assertFalse(ld.fetch_new({}, access=access, store=self.store)[0])

    def test_private_recipient_must_be_a_member_and_not_self(self) -> None:
        b = self.as_("suite:bbb")
        self.assertFalse(ld.post({}, "x", recipient_id="suite:bbb", access=b, store=self.store)[0])
        self.assertFalse(ld.post({}, "x", recipient_id="suite:xxx", access=b, store=self.store)[0])
        self.assertFalse(ld.post({}, "x", recipient_id="suite:ppp", access=b, store=self.store)[0])

    def test_only_the_commissioner_announces_and_removes(self) -> None:
        self.assertFalse(ld.post({}, "Rules!", announcement=True, access=self.as_("suite:bbb"), store=self.store)[0])
        ok, _, row = ld.post({}, "Trade deadline is Friday.", announcement=True, access=self.as_("suite:comm"),
                             store=self.store)
        self.assertTrue(ok)
        self.assertEqual(row["kind"], "announcement")
        self.assertFalse(ld.delete({}, row["message_id"], access=self.as_("suite:bbb"), store=self.store)[0])
        self.assertTrue(ld.delete({}, row["message_id"], access=self.as_("suite:comm"), store=self.store)[0])
        self.assertEqual(ld.fetch_new({}, access=self.as_("suite:ccc"), store=self.store)[2], [])

    def test_reads_are_incremental_and_retries_post_once(self) -> None:
        session: dict = {}
        c = self.as_("suite:comm")
        ld.post({}, "one", access=c, store=self.store, client_message_id="k1")
        ld.post({}, "one", access=c, store=self.store, client_message_id="k1")  # retried send
        ld.fetch_new(session, access=c, store=self.store)
        ld.post({}, "two", access=c, store=self.store)
        with mock.patch.object(self.store, "fetch", wraps=self.store.fetch) as fetch:
            _, _, rows = ld.fetch_new(session, access=c, store=self.store)
        self.assertEqual(fetch.call_args.kwargs["after_seq"], 1)
        self.assertEqual([r["body"] for r in rows], ["one", "two"])

    def test_presence_is_throttled_and_marks_online(self) -> None:
        session: dict = {}
        c = self.as_("suite:comm")
        ld.heartbeat(session, access=c, store=self.store, now=100.0)
        with mock.patch.object(self.store, "touch_presence") as touch:
            ld.heartbeat(session, access=c, store=self.store, now=105.0)
        touch.assert_not_called()
        online = ld.online_member_ids(self.store.presence(LEAGUE))
        self.assertIn("suite:comm", online)


class StoreQueryTests(unittest.TestCase):
    def test_supabase_fetch_filters_private_messages_in_the_query(self) -> None:
        store = SupabaseLeagueDiscussionStore()
        with mock.patch.object(store, "_request", return_value=[]) as req:
            store.fetch(LEAGUE, ["suite:bbb"], after_seq=7)
        params = req.call_args.kwargs["params"]
        self.assertEqual(params["seq"], "gt.7")
        self.assertEqual(params["deleted_at"], "is.null")
        self.assertEqual(params["or"], '(visibility.eq.public,sender_id.eq."suite:bbb",recipient_id.eq."suite:bbb")')

    def test_visible_to(self) -> None:
        private = {"visibility": "private", "sender_id": "a", "recipient_id": "b"}
        self.assertTrue(visible_to(private, ["b"]))
        self.assertFalse(visible_to(private, ["c"]))
        self.assertFalse(visible_to({"visibility": "public", "deleted_at": "x"}, ["a"]))


class IsolationTests(unittest.TestCase):
    def test_discussion_room_never_touches_live_draft_state(self) -> None:
        import ast
        from pathlib import Path as P

        for name in ("league_discussion.py", "league_discussion_store.py"):
            tree = ast.parse(P(ld.__file__).with_name(name).read_text(encoding="utf-8"))
            mods = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
            for bad in ("live_draft_chat", "live_draft_state", "draft_room_context", "live_draft_timer_logic"):
                self.assertNotIn(bad, mods, name)


if __name__ == "__main__":
    unittest.main()


class StandingsTests(unittest.TestCase):
    def test_room_standings_match_league_standings_for_the_stored_document(self) -> None:
        from fantasy_season_results import finalize_period, official_standings
        from league_discussion_ui import standings_summary
        from tests import test_season_results as sr

        ctx = sr._league()
        sr._lineup(ctx, 1, "A", {"C": "Cal Raleigh", "OF": "Aaron Judge"}, ["Aaron Judge", "Cal Raleigh", "Bench Guy"])
        sr._lineup(ctx, 1, "B", {"C": "Adley Rutschman", "OF": "Juan Soto"}, ["Juan Soto", "Adley Rutschman"])
        ok, err, _ = finalize_period(ctx, 1, stats_df=sr.WEEK1, actor=sr.COMM, is_commissioner=True, now=sr.AFTER_SEASON)
        self.assertTrue(ok, err)
        expected, weeks = official_standings(ctx)
        # The shared league document keeps the ledger at the top level (not under workflow).
        stored = {k: v for k, v in ctx.items() if k != "workflow"}
        stored["season_ledger"] = ctx["workflow"]["season_ledger"]
        table, stored_weeks = standings_summary(stored)
        self.assertEqual(stored_weeks, weeks)
        self.assertEqual(table.to_dict("records"), expected.to_dict("records"))

    def test_no_finalized_weeks_means_no_table(self) -> None:
        from league_discussion_ui import standings_summary

        table, weeks = standings_summary({"league_rosters": {"A": {}, "B": {}}})
        self.assertTrue(table.empty)
        self.assertEqual(weeks, [])


class TradeSummaryTests(_Base):
    def _doc_with_trades(self):
        doc = dict(DOC)
        doc["trade_proposals"] = [
            {"proposal_id": "t1", "status": "accepted", "proposer_team": "Cards", "recipient_team": "Aces",
             "proposer_gives": [{"player_name": "Pete Alonso"}], "proposer_receives": [{"player_name": "Juan Soto"}],
             "accepted_at": "2026-11-30T20:00:00+00:00"},
            {"proposal_id": "t2", "status": "pending", "proposer_team": "Bats", "recipient_team": "Cards",
             "proposer_gives": [{"player_name": "Cal Raleigh"}], "proposer_receives": [{"player_name": "Ben Rice"}],
             "created_at": "2026-11-30T21:00:00+00:00"},
            {"proposal_id": "t3", "status": "declined", "proposer_team": "Aces", "recipient_team": "Bats",
             "proposer_gives": [], "proposer_receives": []},
        ]
        return doc

    def test_completed_trades_are_public_and_pending_offers_private(self) -> None:
        doc = self._doc_with_trades()
        with mock.patch("fantasy_shared_league_store.load_shared_league", side_effect=lambda lid: doc):
            b = self.as_("suite:bbb")
            comm = self.as_("suite:comm")
        sb, sc = ld.trade_summary(b), ld.trade_summary(comm)
        self.assertEqual([r["proposal_id"] for r in sb["completed"]], ["t1"])
        self.assertEqual([r["proposal_id"] for r in sc["completed"]], ["t1"])
        self.assertEqual([(r["proposal_id"], r["direction"]) for r in sb["pending"]], [("t2", "sent")])
        self.assertEqual(sc["pending"], [])  # the commissioner isn't shown other managers' open offers
        self.assertEqual(sb["completed"][0]["a_gives"], ["Pete Alonso"])


class RuleWorkflowTests(_Base):
    def _rules(self):
        import league_rules as lr

        return lr.rule_states(self.store.fetch(LEAGUE, ["suite:bbb"], after_seq=0, limit=200))

    def test_commissioner_moves_a_rule_through_the_workflow_with_history(self) -> None:
        import league_rules as lr

        comm = self.as_("suite:comm")
        ok, err, rid = lr.record({}, status=lr.PROPOSED, title="Trade deadline",
                                 text="No trades after Aug 15.", store=self.store, access=comm)
        self.assertTrue(ok, err)
        for status in (lr.DISCUSSION, lr.CONFIRMED):
            ok, err, _ = lr.record({}, status=status, rule_id=rid, store=self.store, access=comm)
            self.assertTrue(ok, err)
        rules = self._rules()
        self.assertEqual(len(rules), 1)
        self.assertEqual(rules[0]["status"], lr.CONFIRMED)
        self.assertEqual([h["status"] for h in rules[0]["history"]], [lr.PROPOSED, lr.DISCUSSION, lr.CONFIRMED])
        # Confirmation is announced to everyone (pinned) and members can read the rule.
        _, _, rows = ld.fetch_new({}, access=self.as_("suite:ccc"), store=self.store)
        self.assertTrue(any(r["kind"] == "announcement" and "Trade deadline" in r["body"] for r in rows))

    def test_members_cannot_change_rules_and_steps_cannot_be_skipped(self) -> None:
        import league_rules as lr

        ok, err, _ = lr.record({}, status=lr.PROPOSED, title="x", text="y", store=self.store, access=self.as_("suite:bbb"))
        self.assertFalse(ok)
        self.assertIn("Only the commissioner", err)
        comm = self.as_("suite:comm")
        ok, err, _ = lr.record({}, status=lr.CONFIRMED, title="Skip", text="straight to confirmed", store=self.store,
                               access=comm)
        self.assertFalse(ok)  # a new rule must be announced or proposed first
        _, _, rid = lr.record({}, status=lr.ANNOUNCED, title="Keepers", text="Two keepers per team.",
                              store=self.store, access=comm)
        self.assertFalse(lr.record({}, status=lr.CONFIRMED, rule_id=rid, store=self.store, access=comm)[0])
        self.assertEqual(self._rules()[0]["status"], lr.ANNOUNCED)

    def test_forged_out_of_order_events_are_ignored_when_folding(self) -> None:
        import json

        import league_rules as lr

        rows = [{"seq": 1, "kind": "rule", "body": json.dumps({"rule_id": "r1", "status": "confirmed", "title": "t",
                                                               "text": "x"})}]
        self.assertEqual(lr.rule_states(rows), [])

    def test_rule_events_never_show_as_chat_messages(self) -> None:
        import league_rules as lr
        from league_discussion_ui import transcript_html

        comm = self.as_("suite:comm")
        lr.record({}, status=lr.PROPOSED, title="Innings cap", text="1400 IP max.", store=self.store, access=comm)
        _, _, rows = ld.fetch_new({}, access=comm, store=self.store)
        self.assertNotIn("rule_id", transcript_html(comm, rows))


class LineupRuleTests(_Base):
    SLOTS = ["C", "1B", "2B", "3B", "SS", "OF", "OF", "UTIL"]

    def _propose(self, comm):
        import league_rules as lr

        ok, err, rid = lr.record({}, status=lr.PROPOSED, kind=lr.LINEUP_SLOTS,
                                 config={"lineup_slots": self.SLOTS, "roster_capacity": 23}, store=self.store, access=comm)
        self.assertTrue(ok, err)
        return rid

    def test_confirming_applies_through_league_settings_and_verifies_the_stored_league(self) -> None:
        import league_rules as lr

        comm = self.as_("suite:comm")
        rid = self._propose(comm)
        calls = {}
        with mock.patch("fantasy_league_context.get_active_league_context", return_value={"league_id": LEAGUE}), \
                mock.patch("fantasy_league_identity.resolve_canonical_league_id", return_value=LEAGUE), \
                mock.patch("fantasy_league_lineup_format.configuration_source_for_context", return_value="live_draft"), \
                mock.patch("fantasy_league_lineup_format.save_league_lineup_format",
                           side_effect=lambda s, **kw: calls.setdefault("save", kw) and {"ok": True}), \
                mock.patch("fantasy_league_lineup_format.clear_saved_lineup_assignments_for_format_change",
                           side_effect=lambda s: calls.setdefault("cleared", True)), \
                mock.patch.object(lr, "stored_lineup", return_value={"lineup_slots": self.SLOTS, "roster_capacity": 23}):
            ok, err, _ = lr.record({}, status=lr.CONFIRMED, rule_id=rid, store=self.store, access=comm)
        self.assertTrue(ok, err)
        self.assertEqual(calls["save"]["lineup_slots"], self.SLOTS)
        self.assertEqual(calls["save"]["roster_capacity"], 23)
        self.assertTrue(calls["cleared"])  # future weeks' saved lineups reset, as League settings does
        rule = lr.rule_states(self.store.fetch(LEAGUE, ["suite:comm"]))[0]
        self.assertEqual(rule["status"], lr.CONFIRMED)
        self.assertTrue(rule["history"][-1]["applied"]["verified"])

    def test_a_silently_failed_push_leaves_the_rule_unconfirmed(self) -> None:
        import league_rules as lr

        comm = self.as_("suite:comm")
        rid = self._propose(comm)
        with mock.patch("fantasy_league_context.get_active_league_context", return_value={}), \
                mock.patch("fantasy_league_identity.resolve_canonical_league_id", return_value=LEAGUE), \
                mock.patch("fantasy_league_lineup_format.configuration_source_for_context", return_value=""), \
                mock.patch("fantasy_league_lineup_format.save_league_lineup_format", return_value={"ok": True}), \
                mock.patch("fantasy_league_lineup_format.clear_saved_lineup_assignments_for_format_change"), \
                mock.patch.object(lr, "stored_lineup", return_value={"lineup_slots": ["C"], "roster_capacity": 23}):
            ok, err, _ = lr.record({}, status=lr.CONFIRMED, rule_id=rid, store=self.store, access=comm)
        self.assertFalse(ok)
        self.assertIn("NOT confirmed", err)
        self.assertEqual(lr.rule_states(self.store.fetch(LEAGUE, ["suite:comm"]))[0]["status"], lr.PROPOSED)

    def test_refused_when_another_league_is_active_or_settings_refuse(self) -> None:
        import league_rules as lr

        comm = self.as_("suite:comm")
        rid = self._propose(comm)
        with mock.patch("fantasy_league_context.get_active_league_context", return_value={}), \
                mock.patch("fantasy_league_identity.resolve_canonical_league_id", return_value="league:other"):
            ok, err, _ = lr.record({}, status=lr.CONFIRMED, rule_id=rid, store=self.store, access=comm)
        self.assertFalse(ok)
        self.assertIn("active league", err)
        with mock.patch("fantasy_league_context.get_active_league_context", return_value={}), \
                mock.patch("fantasy_league_identity.resolve_canonical_league_id", return_value=LEAGUE), \
                mock.patch("fantasy_league_lineup_format.configuration_source_for_context", return_value=""), \
                mock.patch("fantasy_league_lineup_format.save_league_lineup_format",
                           return_value={"ok": False, "errors": ["Only the league commissioner can set the lineup format."]}):
            ok, err, _ = lr.record({}, status=lr.CONFIRMED, rule_id=rid, store=self.store, access=comm)
        self.assertFalse(ok)
        self.assertIn("Only the league commissioner", err)

    def test_invalid_lineups_are_refused_at_proposal(self) -> None:
        import league_rules as lr

        comm = self.as_("suite:comm")
        for cfg in ({"lineup_slots": ["C", "XX"], "roster_capacity": 23}, {"lineup_slots": ["C"] * 30, "roster_capacity": 23},
                    {"lineup_slots": [], "roster_capacity": 23}):
            self.assertFalse(lr.record({}, status=lr.PROPOSED, kind=lr.LINEUP_SLOTS, config=cfg, store=self.store,
                                       access=comm)[0], cfg)

    def test_members_cannot_confirm_a_settings_change(self) -> None:
        import league_rules as lr

        rid = self._propose(self.as_("suite:comm"))
        with mock.patch("fantasy_league_lineup_format.save_league_lineup_format") as save:
            ok, _, _ = lr.record({}, status=lr.CONFIRMED, rule_id=rid, store=self.store, access=self.as_("suite:bbb"))
        self.assertFalse(ok)
        save.assert_not_called()


class RoomTradeTests(_Base):
    ROSTERS = {"Aces": {"players": [{"player_name": "Aaron Judge"}, {"player_name": "Cal Raleigh"}]},
               "Bats": {"players": [{"player_name": "Juan Soto"}, {"player_name": "Ben Rice"}]},
               "Cards": {"players": [{"player_name": "Pete Alonso"}]}}

    def setUp(self) -> None:
        super().setUp()
        doc = dict(DOC, league_rosters=self.ROSTERS)
        self.doc = doc
        p = mock.patch("fantasy_shared_league_store.load_shared_league", side_effect=lambda lid: doc)
        p.start()
        self.addCleanup(p.stop)
        for target in ("fantasy_league_context.get_active_league_context",):
            q = mock.patch(target, return_value={})
            q.start()
            self.addCleanup(q.stop)
        q = mock.patch("fantasy_league_identity.resolve_canonical_league_id", return_value=LEAGUE)
        q.start()
        self.addCleanup(q.stop)

    def test_propose_checks_players_against_the_stored_rosters_then_uses_the_trade_center(self) -> None:
        import league_trades as lt

        b = self.as_("suite:bbb")
        self.assertFalse(lt.propose({}, b, partner="Aces", give=["Aaron Judge"], receive=["Cal Raleigh"])[0])  # not mine
        self.assertFalse(lt.propose({}, b, partner="Aces", give=["Juan Soto"], receive=["Pete Alonso"])[0])  # not theirs
        self.assertFalse(lt.propose({}, b, partner="Bats", give=["Juan Soto"], receive=["Ben Rice"])[0])     # self
        with mock.patch("fantasy_trade_proposals.create_trade_proposal",
                        return_value=({"proposal_id": "tp:1"}, "")) as create:
            ok, err, _ = lt.propose({}, b, partner="Aces", give=["Juan Soto"], receive=["Cal Raleigh"])
        self.assertTrue(ok, err)
        kw = create.call_args.kwargs
        self.assertEqual((kw["proposer_team"], kw["recipient_team"], kw["proposer_gives"], kw["proposer_receives"]),
                         ("Bats", "Aces", ["Juan Soto"], ["Cal Raleigh"]))

    def test_only_with_this_league_active_and_a_team(self) -> None:
        import league_trades as lt

        with mock.patch("fantasy_league_identity.resolve_canonical_league_id", return_value="league:other"):
            ok, err, _ = lt.propose({}, self.as_("suite:bbb"), partner="Aces", give=["Juan Soto"], receive=["Cal Raleigh"])
        self.assertFalse(ok)
        self.assertIn("active league", err)
        access = self.as_("suite:bbb")
        access.teams = []
        self.assertFalse(lt.propose({}, access, partner="Aces", give=["Juan Soto"], receive=["Cal Raleigh"])[0])

    def test_accept_is_announced_only_after_the_stored_rosters_show_it(self) -> None:
        import league_trades as lt

        proposal = {"proposal_id": "tp:1", "proposer_team": "Bats", "recipient_team": "Aces",
                    "proposer_gives": [{"player_name": "Juan Soto"}], "proposer_receives": [{"player_name": "Cal Raleigh"}]}
        swapped = {"league_rosters": {"Aces": {"players": [{"player_name": "Aaron Judge"}, {"player_name": "Juan Soto"}]},
                                      "Bats": {"players": [{"player_name": "Cal Raleigh"}, {"player_name": "Ben Rice"}]}}}
        a = self.as_("suite:comm")  # owns Aces (the recipient)
        with mock.patch("fantasy_trade_proposals.accept_trade_proposal", return_value=(proposal, "")), \
                mock.patch.object(lt, "_fresh_document", return_value={"league_rosters": self.ROSTERS}):
            ok, err, _ = lt.respond({}, a, "tp:1", "accept")
        self.assertFalse(ok)
        self.assertIn("official rosters don't show it", err)
        self.assertEqual(ld.fetch_new({}, access=a, store=self.store)[2], [])  # nothing announced
        with mock.patch("fantasy_trade_proposals.accept_trade_proposal", return_value=(proposal, "")), \
                mock.patch.object(lt, "_fresh_document", return_value=swapped), \
                mock.patch("league_discussion.get_league_discussion_store", return_value=self.store):
            ok, err, _ = lt.respond({}, a, "tp:1", "accept")
        self.assertTrue(ok, err)
        rows = ld.fetch_new({}, access=self.as_("suite:ccc"), store=self.store)[2]
        self.assertIn("Trade completed: Bats sends Juan Soto to Aces for Cal Raleigh.", [r["body"] for r in rows])

    def test_decline_cancel_and_counter_go_through_the_trade_center(self) -> None:
        import league_trades as lt

        a = self.as_("suite:comm")
        with mock.patch("fantasy_trade_proposals.decline_trade_proposal", return_value=({"proposal_id": "tp:1"}, "")) as d:
            self.assertTrue(lt.respond({}, a, "tp:1", "decline")[0])
        d.assert_called_once()
        with mock.patch("fantasy_trade_proposals.cancel_trade_proposal", return_value=(None, "Only the proposer can cancel.")):
            ok, err, _ = lt.respond({}, a, "tp:1", "cancel")
        self.assertFalse(ok)
        self.assertIn("Only the proposer", err)
        with mock.patch("fantasy_trade_proposals.counter_trade_proposal", return_value=({"proposal_id": "tp:2"}, "")) as c:
            ok, _, _ = lt.counter({}, a, "tp:1", give=["Cal Raleigh"], receive=["Ben Rice"])
        self.assertTrue(ok)
        self.assertEqual(c.call_args.kwargs["countered_by_team"], "Aces")
        self.assertFalse(lt.respond({}, a, "tp:1", "veto")[0])


class RoomLeagueTargetTests(_Base):
    def test_every_action_targets_the_league_the_room_was_opened_for(self) -> None:
        self.who = "suite:bbb"
        with mock.patch("fantasy_league_context.get_active_league_context", return_value={}), \
                mock.patch("fantasy_league_identity.resolve_canonical_league_id", return_value="league:another"):
            self.assertFalse(ld.resolve_room({}).ok)  # the active league isn't this one
            session = {ld.ROOM_LEAGUE_KEY: LEAGUE}
            access = ld.resolve_room(session)
        self.assertTrue(access.ok)
        self.assertEqual(access.league_id, LEAGUE)

    def test_draft_complete_offers_the_room_only_for_a_readable_league(self) -> None:
        from league_discussion_ui import completed_draft_room_league

        with mock.patch("shared_draft_identity.shared_room_code", return_value="ABC123"), \
                mock.patch("shared_draft_identity.league_for_room", return_value=LEAGUE):
            self.assertEqual(completed_draft_room_league({}, {}), LEAGUE)
            with mock.patch("fantasy_shared_league_store.load_shared_league", return_value=None):
                self.assertEqual(completed_draft_room_league({}, {}), "")
        with mock.patch("shared_draft_identity.shared_room_code", return_value=""):
            self.assertEqual(completed_draft_room_league({}, {}), "")


class LeaguePickerTests(unittest.TestCase):
    def test_lists_only_shared_leagues_from_the_accounts_library_once_each(self) -> None:
        from league_discussion_ui import league_choices

        ctxs = [
            {"context_type": "real_league", "league_context_id": "c1", "metadata": {"league_name": "Main League"}},
            {"context_type": "real_league", "league_context_id": "c1b", "metadata": {"league_name": "Main League copy"}},
            {"context_type": "mock_draft_simulation", "league_context_id": "c2"},
            {"context_type": "real_league", "league_context_id": "c3", "metadata": {"league_name": "Keeper"}},
        ]
        ids = {"c1": "league:room-AAA", "c1b": "league:room-AAA", "c3": "league:room-BBB"}
        with mock.patch("fantasy_league_context.list_league_contexts", return_value=ctxs), \
                mock.patch("fantasy_league_identity.resolve_canonical_league_id",
                           side_effect=lambda c: ids.get(c.get("league_context_id"), "")):
            self.assertEqual(league_choices({}), [("league:room-AAA", "Main League", "c1"),
                                                  ("league:room-BBB", "Keeper", "c3")])


class OwnerRequirementTests(unittest.TestCase):
    """2026-11-30 owner checks: default league, explicit draft-safe switch, presence-first rosters,
    visible storage errors, unchanged historical draft results."""

    def test_entering_from_setup_follows_the_active_league(self) -> None:
        import league_discussion_ui as ui

        session = {ui.LEAGUE_ID_KEY: "league:old", "lgd_league_pick": "c-old"}
        ui._open(session)
        self.assertTrue(session[ui.MODE_KEY])
        self.assertNotIn(ui.LEAGUE_ID_KEY, session)
        # The picker's widget key is never removed inside the callback (Streamlit iterates widget states then:
        # "dictionary changed size during iteration", cloud QA 2026-12-08); the next render clears it first.
        self.assertEqual(session["lgd_league_pick"], "c-old")
        self.assertTrue(session[ui._RESET_PICK])
        from unittest import mock

        with mock.patch.object(ui, "ensure_library_leagues", return_value=""), \
                mock.patch.object(ui, "restore_account_active_league", return_value=""), \
                mock.patch.object(ui, "_league_picker"), \
                mock.patch.object(ui.ld, "resolve_room", return_value=ui.ld.RoomAccess(False, "Sign in")):
            ui.render_league_discussion_room(mock.MagicMock(), session)
        self.assertNotIn("lgd_league_pick", session)
        self.assertNotIn(ui._RESET_PICK, session)

    def test_switching_league_is_explicit_and_never_touches_draft_progress(self) -> None:
        import pandas as pd

        board = pd.DataFrame([{"Round": 1, "Pick": 1, "Team": "Me", "Player": "Aaron Judge"}])
        live = {"status": "in_progress", "draft_board": [{"fullName": "Juan Soto", "team": "Me"}]}
        session = {"live_draft_room": live, "draft_room_table": board, "draft_queue": ["Cal Raleigh"],
                   "room_your_team": "Draft Team", "room_format": "Points", ld.ROOM_LEAGUE_KEY: "league:x"}
        snapshot = {k: (v.copy() if hasattr(v, "copy") else v) for k, v in session.items()}

        def activate(s, ctx_id):  # the real alias sync writes these
            s["room_your_team"], s["room_format"] = "League Team", "5x5 Roto"
            s["fantasy_league_context_state"] = {"active_league_context_id": ctx_id}
            return {"league_context_id": ctx_id, "metadata": {"league_name": "Keeper"}}

        with mock.patch("fantasy_league_context.activate_league_context", side_effect=activate):
            ok, name = ld.switch_active_league(session, "c-keeper")
        self.assertTrue(ok)
        self.assertEqual(name, "Keeper")
        self.assertEqual(session["fantasy_league_context_state"]["active_league_context_id"], "c-keeper")
        self.assertEqual((session["room_your_team"], session["room_format"]), ("Draft Team", "Points"))
        self.assertIs(session["live_draft_room"], live)
        self.assertEqual(session["live_draft_room"], snapshot["live_draft_room"])
        pd.testing.assert_frame_equal(session["draft_room_table"], snapshot["draft_room_table"])
        self.assertEqual(session["draft_queue"], ["Cal Raleigh"])
        self.assertNotIn(ld.ROOM_LEAGUE_KEY, session)  # the room now follows the (new) active league
        # Without a draft in progress the league's own team/format apply, exactly like Set active.
        quiet = {"room_your_team": "Old"}
        with mock.patch("fantasy_league_context.activate_league_context", side_effect=activate):
            ld.switch_active_league(quiet, "c-keeper")
        self.assertEqual(quiet["room_your_team"], "League Team")

    def test_present_managers_rosters_come_first_and_dict_rosters_are_read(self) -> None:
        from league_discussion_ui import roster_sections

        access = ld.RoomAccess(True, league_id="L", members=[
            {"member_id": "u1", "name": "danny", "team": "Danny"}, {"member_id": "u2", "name": "barry", "team": "Barry"}],
            document={"league_rosters": {"Danny": {"players": [{"player_name": "Aaron Judge"}, {"player_name": "Cal Raleigh"}]},
                                         "Barry": {"players": [{"player_name": "Juan Soto"}]}}})
        first, rest = roster_sections(access, {"u2"})
        self.assertEqual(first, [("Barry", ["Juan Soto"])])
        self.assertEqual(rest, [("Danny", ["Aaron Judge", "Cal Raleigh"])])  # was 0 players before the fix

    def test_cloud_configured_means_the_league_database_and_failures_are_visible(self) -> None:
        import os

        import league_discussion_store as lds

        with mock.patch.dict(os.environ, {"BASEBALL_LEAGUE_DISCUSSION_STORE": ""}), \
                mock.patch("suite_storage_config.cloud_storage_enabled", return_value=True):
            store = lds.get_league_discussion_store()
        self.assertIsInstance(store, lds.SupabaseLeagueDiscussionStore)
        self.assertEqual(lds.store_mode(store), "league database")
        access = ld.RoomAccess(True, league_id="L", member_id="u1", viewer_ids=["u1"], members=[])
        with mock.patch.object(store, "_request", side_effect=RuntimeError("Supabase POST failed (503)")):
            ok, err, row = ld.post({}, "hello", access=access, store=store)
            self.assertFalse(ok)
            self.assertIn("Message not sent", err)
            self.assertIsNone(row)
            ok, err, _ = ld.fetch_new({}, access=access, store=store)
            self.assertFalse(ok)
            self.assertIn("Couldn't load messages", err)
            session: dict = {}
            ld.heartbeat(session, access=access, store=store, now=0.0)
            self.assertIn("couldn't be saved", session[ld.PRESENCE_ERROR_KEY])
        with mock.patch.dict(os.environ, {"BASEBALL_LEAGUE_DISCUSSION_STORE": ""}), \
                mock.patch("suite_storage_config.cloud_storage_enabled", return_value=False):
            self.assertEqual(lds.store_mode(lds.get_league_discussion_store()), "this device only")

    def test_accepted_trades_update_rosters_but_never_the_historical_draft_board(self) -> None:
        import copy

        from draft_archive_state import DRAFT_ARCHIVE_KEY
        from fantasy_league_context import save_draft_archive_with_league_context
        from fantasy_trade_roster_sync import sync_all_archives_league_rosters

        board = [{"Round": 1, "Pick": 1, "Team": "Danny", "Player": "Aaron Judge"},
                 {"Round": 1, "Pick": 2, "Team": "Barry", "Player": "Juan Soto"}]
        entry = {"draft_id": "d1", "team_name": "Danny", "draft_board": copy.deepcopy(board),
                 "players": [{"player_name": "Aaron Judge"}], "league_context_id": "c1"}
        session = {DRAFT_ARCHIVE_KEY: [entry]}
        traded = {"Danny": {"players": [{"player_name": "Juan Soto"}]}, "Barry": {"players": [{"player_name": "Aaron Judge"}]}}
        save_draft_archive_with_league_context(session, draft_id="d1", league_rosters=traded, league_context_id="c1")
        sync_all_archives_league_rosters(session, {"league_context_id": "c1", "metadata": {"source_draft_id": "d1"},
                                                    "league_rosters": traded})
        saved = session[DRAFT_ARCHIVE_KEY][0]
        self.assertEqual(saved["draft_board"], board)                           # history unchanged
        self.assertEqual(saved["league_rosters"], traded)                       # official rosters updated
        self.assertEqual(saved["players"], [{"player_name": "Juan Soto"}])      # my current team


class SeasonLongRoomTests(unittest.TestCase):
    def test_room_opens_from_any_live_draft_screen_without_touching_the_draft(self) -> None:
        from pathlib import Path

        src = Path(ld.__file__).with_name("streamlit_app.py").read_text(encoding="utf-8")
        head = 'if st.session_state.get("_league_discussion_open") and _live_draft_lifecycle != LIFECYCLE_DELETING:'
        self.assertEqual(src.count(head), 1)
        body = src[src.index(head):src.index('elif st.session_state.get("_simulator_to_live_show_confirm"):')]
        self.assertIn("render_league_discussion_room(st, st.session_state)", body)
        for draft_key in ("live_draft_room", "draft_room_table", "commit_shared_room_state", "live_draft_state"):
            self.assertNotIn(draft_key, body)  # nothing of a draft is read or written to show the room
        # A way in from every non-setup screen (an unfinished draft used to hide the room).
        pre = src[src.index(head) - 600:src.index(head)]
        self.assertIn("render_room_entry_compact(st, st.session_state)", pre)
        self.assertNotIn('LIFECYCLE_SETUP and st.session_state.get("_league_discussion_open")', src)


class PresenceRefreshTests(unittest.TestCase):
    def test_presence_line_heartbeats_reads_online_and_shows_members(self) -> None:
        import league_discussion_ui as ui
        from datetime import datetime, timezone

        access = ld.RoomAccess(True, league_id="L", member_id="u1", members=[
            {"member_id": "u1", "name": "danny", "team": "Danny"}, {"member_id": "u2", "name": "barry", "team": "Barry"}])
        store = mock.Mock()
        store.presence.return_value = [{"member_id": "u2", "last_seen_at": datetime.now(timezone.utc).isoformat()}]
        st = mock.Mock()
        online = ui._presence_line(st, {}, access, store)
        self.assertEqual(online, {"u2"})
        store.touch_presence.assert_called_once()
        shown = st.caption.call_args.args[0]
        self.assertIn("🟢 barry — Barry", shown)
        self.assertIn("⚪ danny — Danny", shown)

    def test_presence_refreshes_in_its_own_fragment(self) -> None:
        from pathlib import Path

        src = Path(ld.__file__).with_name("league_discussion_ui.py").read_text(encoding="utf-8")
        self.assertIn("@st.fragment(run_every=PRESENCE_REFRESH_SEC)", src)


class RunSixFixTests(unittest.TestCase):
    def test_rules_list_refreshes_but_the_commissioner_form_does_not(self) -> None:
        from pathlib import Path

        src = Path(ld.__file__).with_name("league_discussion_ui.py").read_text(encoding="utf-8")
        render = src[src.index("def _render_rules("):src.index("def _draw_rules(")]
        self.assertIn("@st.fragment(run_every=RULES_REFRESH_SEC)", render)
        self.assertIn('st.expander("New rule (commissioner)")', render)      # form outside the fragment
        draw = src[src.index("def _draw_rules("):]
        draw = draw[:draw.find("\ndef ", 10)]
        self.assertNotIn("New rule (commissioner)", draw)

    def test_switching_league_in_the_room_saves_immediately(self) -> None:
        import league_discussion_ui as ui

        session = {"lgd_league_pick": "c-keeper"}
        with mock.patch.object(ld, "switch_active_league", return_value=(True, "Keeper")), \
                mock.patch("baseball_persistent_state.force_save_baseball_state", return_value=True) as save:
            ui._switch_league(session)
        save.assert_called_once()
        self.assertEqual(save.call_args.kwargs.get("reason"), "league_room_set_active")
        self.assertIn("Active league is now Keeper", session["_lgd_switch_flash"])


class LibraryLoadTests(unittest.TestCase):
    def test_room_loads_the_accounts_shared_leagues_once_per_visit(self) -> None:
        import league_discussion_ui as ui

        session: dict = {}
        with mock.patch("fantasy_shared_league_library_sync.materialize_owned_shared_leagues_for_session",
                        return_value={"errors": []}) as sync:
            self.assertEqual(ui.ensure_library_leagues(session), "")
            self.assertEqual(ui.ensure_library_leagues(session), "")
            self.assertEqual(sync.call_count, 1)  # once per visit
            ui._open(session)                      # a new visit loads again
            ui.ensure_library_leagues(session)
            self.assertEqual(sync.call_count, 2)

    def test_a_failed_load_is_shown(self) -> None:
        import league_discussion_ui as ui

        with mock.patch("fantasy_shared_league_library_sync.materialize_owned_shared_leagues_for_session",
                        side_effect=RuntimeError("Supabase GET failed")):
            self.assertIn("Couldn't load your Shared Leagues", ui.ensure_library_leagues({}))

    def test_a_mark_restored_from_saved_state_does_not_skip_loading(self) -> None:
        import league_discussion_ui as ui

        restored = {ui.LIBRARY_SYNC_KEY: True}  # what a reload restores from the saved session
        with mock.patch("fantasy_shared_league_library_sync.materialize_owned_shared_leagues_for_session",
                        return_value={"errors": []}) as sync:
            ui.ensure_library_leagues(restored)
            other_process = {ui.LIBRARY_SYNC_KEY: {"process": "another-server", "session": 1}}
            ui.ensure_library_leagues(other_process)
        self.assertEqual(sync.call_count, 2)

    def test_a_reload_is_a_new_browser_session_and_loads_again(self) -> None:
        import league_discussion_ui as ui

        session: dict = {}
        with mock.patch("fantasy_shared_league_library_sync.materialize_owned_shared_leagues_for_session",
                        return_value={"errors": []}) as sync, \
                mock.patch.object(ui, "_browser_session_id", side_effect=["conn-1", "conn-1", "conn-2"]):
            ui.ensure_library_leagues(session)   # first visit
            ui.ensure_library_leagues(session)   # same connection: skipped
            ui.ensure_library_leagues(session)   # after a reload (same saved state, new connection)
        self.assertEqual(sync.call_count, 2)


class SignInAfterReloadTests(unittest.TestCase):
    """QA run 9 (2026-12-01): after reload + sign-in the room showed "Choose a Shared League first"."""

    def test_signing_in_after_a_signed_out_render_loads_the_leagues(self) -> None:
        import league_discussion_ui as ui

        session: dict = {}
        with mock.patch("fantasy_shared_league_library_sync.materialize_owned_shared_leagues_for_session",
                        return_value={"errors": []}) as sync, \
                mock.patch.object(ui, "_browser_session_id", return_value="conn-1"):
            ui.ensure_library_leagues(session)          # the reload renders the room before sign-in
            session["_suite_auth_user_id"] = "uid-commissioner"
            ui.ensure_library_leagues(session)          # signed in on the same connection: load again
            ui.ensure_library_leagues(session)          # and only once for this account
        self.assertEqual(sync.call_count, 2)

    def test_switching_account_on_the_same_connection_reloads(self) -> None:
        import league_discussion_ui as ui

        session: dict = {"_suite_auth_user_id": "uid-a"}
        with mock.patch("fantasy_shared_league_library_sync.materialize_owned_shared_leagues_for_session",
                        return_value={"errors": []}) as sync, \
                mock.patch.object(ui, "_browser_session_id", return_value="conn-1"):
            ui.ensure_library_leagues(session)
            session["_suite_auth_user_id"] = "uid-b"
            ui.ensure_library_leagues(session)
        self.assertEqual(sync.call_count, 2)


class RecipientSafetyTests(_Base):
    """A private message never becomes public because the chosen recipient disappeared (owner 2026-12-12)."""

    def test_a_vanished_recipient_is_cleared_and_send_waits_for_a_new_choice(self) -> None:
        import league_discussion_ui as ui

        session = {ui.TO_KEY: "suite:ccc", ui.INPUT_KEY: "private trade idea"}
        self.assertTrue(ui.check_recipient(session, ["", "suite:bbb"]))
        self.assertEqual(session[ui.TO_KEY], "")
        with mock.patch.object(ui.ld, "post") as post:
            ui._send(session)
        post.assert_not_called()
        self.assertEqual(session[ui.INPUT_KEY], "private trade idea")  # the text stays; nothing was sent
        self.assertIn("Nothing was sent", session[ui.ERROR_KEY])

    def test_choosing_again_or_confirming_everyone_lifts_the_hold(self) -> None:
        import league_discussion_ui as ui

        session = {ui.TO_KEY: "suite:ccc"}
        ui.check_recipient(session, [""])
        ui._recipient_confirmed(session)
        self.assertFalse(ui.check_recipient(session, [""]))
        with mock.patch.object(ui.ld, "post", return_value=(True, "", {})) as post:
            session[ui.INPUT_KEY] = "hello all"
            ui._send(session)
        self.assertEqual(post.call_args.kwargs["recipient_id"], "")

    def test_a_recipient_still_offered_is_kept(self) -> None:
        import league_discussion_ui as ui

        session = {ui.TO_KEY: "suite:ccc"}
        self.assertFalse(ui.check_recipient(session, ["", "suite:bbb", "suite:ccc"]))
        self.assertEqual(session[ui.TO_KEY], "suite:ccc")

    def test_the_send_button_names_where_the_message_goes(self) -> None:
        import league_discussion_ui as ui

        access = self.as_("suite:bbb")
        self.assertEqual(ui.send_label(access, "", False), "Send to everyone")
        self.assertTrue(ui.send_label(access, "suite:ccc", False).startswith("Send privately to "))
        self.assertEqual(ui.send_label(access, "", True), "Post announcement to everyone")
