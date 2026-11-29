"""Waiver Wire planned moves: lists, league/team scope, handoff, revalidation, review + confirm."""

from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

import pandas as pd

from fantasy_league_context import save_simulator_league_context
from fantasy_waiver_wire import WAIVER_PLANNER_ADD_KEY, WAIVER_PLANNER_DROP_KEY, WAIVER_TX_FLASH_KEY, WAIVER_WIRE_PAGE
from player_trade_constants import WAIVER_ACTION_PLAN_ADD, WAIVER_ACTION_PLAN_DROP
from player_waiver_handoff import WAIVER_WIRE_HANDOFF_KEY, queue_player_action_waiver_handoff
from tests.test_player_action_trade_handoff import _seed_shared_league
from waiver_plan import (
    SIDE_ADD,
    SIDE_DROP,
    STATUS_OK,
    STATUS_STALE,
    WAIVER_PLAN_REVIEW_KEY,
    WAIVER_PLAN_SEED_WIDGETS_KEY,
    WAIVER_PLAN_STORE_KEY,
    add_pending_pair,
    add_planned,
    create_move_review,
    migrate_legacy_plan,
    pending_pairs,
    plan_scope_key,
    planned_adds,
    planned_drops,
    remove_executed_moves,
    remove_pending_pair,
    remove_planned,
    resolve_plan_scope,
    revalidate_plan,
    selection_signature,
    take_confirmed_review,
    validate_pairs_for_execution,
)

SCOPE_A = plan_scope_key("league-A", "Daniel")
SCOPE_A_OTHER_TEAM = plan_scope_key("league-A", "Team 2")
SCOPE_B = plan_scope_key("league-B", "Daniel")

OWNERS = {"Aaron Judge": "Team 2", "Mookie Betts": "Daniel", "Juan Soto": "Daniel"}


def _owner_of(name: str) -> str:
    return OWNERS.get(name, "")


class PlannedListTests(unittest.TestCase):
    def test_multiple_adds_and_drops(self) -> None:
        session: dict = {}
        for name in ("Mark Vientos", "Bo Naylor", "Nolan Jones"):
            self.assertEqual(add_planned(session, SCOPE_A, SIDE_ADD, name), (True, ""))
        self.assertTrue(add_planned(session, SCOPE_A, SIDE_DROP, "Mookie Betts")[0])
        self.assertTrue(add_planned(session, SCOPE_A, SIDE_DROP, "Juan Soto")[0])
        self.assertEqual(planned_adds(session, SCOPE_A), ["Mark Vientos", "Bo Naylor", "Nolan Jones"])
        self.assertEqual(planned_drops(session, SCOPE_A), ["Mookie Betts", "Juan Soto"])

    def test_duplicates_rejected_case_and_accent_insensitive(self) -> None:
        session: dict = {}
        self.assertTrue(add_planned(session, SCOPE_A, SIDE_ADD, "José Ramírez")[0])
        ok, reason = add_planned(session, SCOPE_A, SIDE_ADD, "jose ramirez")
        self.assertFalse(ok)
        self.assertIn("already in your planned adds", reason)
        ok, reason = add_planned(session, SCOPE_A, SIDE_DROP, "Jose Ramirez (CLE)")
        self.assertFalse(ok)
        self.assertIn("planned adds", reason)
        self.assertEqual(planned_adds(session, SCOPE_A), ["José Ramírez"])
        self.assertEqual(planned_drops(session, SCOPE_A), [])

    def test_individual_removal(self) -> None:
        session: dict = {}
        add_planned(session, SCOPE_A, SIDE_ADD, "Mark Vientos")
        add_planned(session, SCOPE_A, SIDE_ADD, "Bo Naylor")
        self.assertTrue(remove_planned(session, SCOPE_A, SIDE_ADD, "Mark Vientos"))
        self.assertFalse(remove_planned(session, SCOPE_A, SIDE_ADD, "Mark Vientos"))
        self.assertEqual(planned_adds(session, SCOPE_A), ["Bo Naylor"])

    def test_no_scope_explains_instead_of_planning(self) -> None:
        session: dict = {}
        ok, reason = add_planned(session, "", SIDE_ADD, "Mark Vientos")
        self.assertFalse(ok)
        self.assertIn("active league", reason)
        self.assertNotIn(WAIVER_PLAN_STORE_KEY, session)

    def test_pending_pairs_dedupe_and_leave_planned_lists(self) -> None:
        session: dict = {}
        add_planned(session, SCOPE_A, SIDE_ADD, "Mark Vientos")
        add_planned(session, SCOPE_A, SIDE_DROP, "Mookie Betts")
        self.assertTrue(add_pending_pair(session, SCOPE_A, add_player="Mark Vientos", drop_player="Mookie Betts")[0])
        self.assertEqual(planned_adds(session, SCOPE_A), [])
        self.assertEqual(planned_drops(session, SCOPE_A), [])
        ok, reason = add_pending_pair(session, SCOPE_A, add_player="Mark Vientos", drop_player="Juan Soto")
        self.assertFalse(ok)
        self.assertIn("already the add", reason)
        ok, reason = add_planned(session, SCOPE_A, SIDE_ADD, "Mark Vientos")
        self.assertFalse(ok)
        self.assertIn("pending", reason)
        self.assertEqual(len(pending_pairs(session, SCOPE_A)), 1)
        self.assertTrue(remove_pending_pair(session, SCOPE_A, 0))
        self.assertEqual(pending_pairs(session, SCOPE_A), [])


class ScopeIsolationTests(unittest.TestCase):
    def test_leagues_and_teams_never_mix(self) -> None:
        session: dict = {}
        add_planned(session, SCOPE_A, SIDE_ADD, "Mark Vientos")
        add_planned(session, SCOPE_B, SIDE_ADD, "Bo Naylor")
        add_planned(session, SCOPE_A_OTHER_TEAM, SIDE_DROP, "Aaron Judge")
        self.assertEqual(planned_adds(session, SCOPE_A), ["Mark Vientos"])
        self.assertEqual(planned_adds(session, SCOPE_B), ["Bo Naylor"])
        self.assertEqual(planned_adds(session, SCOPE_A_OTHER_TEAM), [])
        self.assertEqual(planned_drops(session, SCOPE_A_OTHER_TEAM), ["Aaron Judge"])
        # The same player may be planned independently in another league.
        self.assertTrue(add_planned(session, SCOPE_B, SIDE_ADD, "Mark Vientos")[0])

    def test_resolved_scope_differs_per_league_and_team(self) -> None:
        board = pd.DataFrame([{"Team": "Daniel", "Player": "Aaron Judge", "Pick": 1}])
        s1: dict = {}
        save_simulator_league_context(s1, board, my_team_name="Daniel")
        board2 = pd.DataFrame([{"Team": "Daniel", "Player": "Juan Soto", "Pick": 1}])
        s2: dict = {}
        save_simulator_league_context(s2, board2, my_team_name="Daniel")
        scope1, scope2 = resolve_plan_scope(s1), resolve_plan_scope(s2)
        self.assertTrue(scope1 and scope2)
        self.assertNotEqual(scope1, scope2)
        self.assertNotEqual(resolve_plan_scope(s1, None, "Rivals"), scope1)

    def test_legacy_single_pick_migrates_once_into_first_scope(self) -> None:
        session: dict = {
            WAIVER_PLANNER_ADD_KEY: "Mark Vientos",
            WAIVER_PLANNER_DROP_KEY: "Mookie Betts",
            "_waiver_pending_move_pairs": [{"add_player": "Bo Naylor", "drop_player": "Juan Soto"}],
        }
        migrate_legacy_plan(session, SCOPE_A)
        migrate_legacy_plan(session, SCOPE_B)
        self.assertEqual(planned_adds(session, SCOPE_A), ["Mark Vientos"])
        self.assertEqual(planned_drops(session, SCOPE_A), ["Mookie Betts"])
        self.assertEqual(len(pending_pairs(session, SCOPE_A)), 1)
        self.assertEqual(planned_adds(session, SCOPE_B), [])
        self.assertNotIn(WAIVER_PLANNER_ADD_KEY, session)

    def test_executed_moves_leave_only_this_scope(self) -> None:
        session: dict = {}
        add_planned(session, SCOPE_A, SIDE_ADD, "Mark Vientos")
        add_planned(session, SCOPE_A, SIDE_ADD, "Bo Naylor")
        add_planned(session, SCOPE_B, SIDE_ADD, "Mark Vientos")
        remove_executed_moves(session, SCOPE_A, [{"add_player": "Mark Vientos", "drop_player": ""}])
        self.assertEqual(planned_adds(session, SCOPE_A), ["Bo Naylor"])
        self.assertEqual(planned_adds(session, SCOPE_B), ["Mark Vientos"])


class PersistenceTests(unittest.TestCase):
    def test_plan_in_account_workspace_roundtrip_and_cleared_on_account_change(self) -> None:
        from baseball_persistent_state import (
            apply_baseball_disk_state,
            build_baseball_disk_state,
            clear_baseball_account_workspace,
        )

        session: dict = {
            "active_page": WAIVER_WIRE_PAGE,
            "main_sidebar_page": WAIVER_WIRE_PAGE,
            "page_filter_state": {},
        }
        add_planned(session, SCOPE_A, SIDE_ADD, "Mark Vientos")
        add_planned(session, SCOPE_A, SIDE_DROP, "Mookie Betts")
        st = MagicMock()
        st.session_state = session
        blob = build_baseball_disk_state(st)
        self.assertIn(WAIVER_PLAN_STORE_KEY, blob)

        st2 = MagicMock()
        st2.session_state = {"active_page": WAIVER_WIRE_PAGE, "main_sidebar_page": WAIVER_WIRE_PAGE, "page_filter_state": {}}
        apply_baseball_disk_state(st2, blob)
        self.assertEqual(planned_adds(st2.session_state, SCOPE_A), ["Mark Vientos"])
        self.assertEqual(planned_drops(st2.session_state, SCOPE_A), ["Mookie Betts"])

        clear_baseball_account_workspace(st2.session_state)  # another account signs in
        self.assertEqual(planned_adds(st2.session_state, SCOPE_A), [])


class RevalidationTests(unittest.TestCase):
    def test_stale_items_flagged(self) -> None:
        plan = {
            "adds": [{"player": "Mark Vientos"}, {"player": "Aaron Judge"}, {"player": "Mookie Betts"}],
            "drops": [{"player": "Juan Soto"}, {"player": "Bo Naylor"}],
        }
        out = revalidate_plan(plan, owner_of=_owner_of, my_team="Daniel")
        self.assertEqual(out["adds"]["Mark Vientos"]["status"], STATUS_OK)
        self.assertEqual(out["adds"]["Aaron Judge"]["status"], STATUS_STALE)
        self.assertIn("rostered by Team 2", out["adds"]["Aaron Judge"]["reason"])
        self.assertIn("already on Daniel", out["adds"]["Mookie Betts"]["reason"])
        self.assertEqual(out["drops"]["Juan Soto"]["status"], STATUS_OK)
        self.assertIn("no longer on Daniel", out["drops"]["Bo Naylor"]["reason"])

    def test_execution_split_flags_stale_and_roster_rules(self) -> None:
        pairs = [
            {"add_player": "Mark Vientos", "drop_player": "Juan Soto"},
            {"add_player": "Aaron Judge", "drop_player": "Mookie Betts"},
            {"add_player": "Bo Naylor", "drop_player": ""},
        ]
        ok, flagged = validate_pairs_for_execution(
            pairs, owner_of=_owner_of, my_team="Daniel", tx_mode="add_drop", max_pairs=2
        )
        self.assertEqual(ok, [{"add_player": "Mark Vientos", "drop_player": "Juan Soto"}])
        reasons = " ".join(f["reason"] for f in flagged)
        self.assertIn("rostered by Team 2", reasons)
        self.assertIn("matching drop", reasons)

        ok, flagged = validate_pairs_for_execution(
            [{"add_player": "Mark Vientos", "drop_player": ""}],
            owner_of=_owner_of, my_team="Daniel", tx_mode="cleanup_required", max_pairs=2,
        )
        self.assertEqual(ok, [])
        self.assertIn("over capacity", flagged[0]["reason"])

        ok, flagged = validate_pairs_for_execution(
            [{"add_player": "A One", "drop_player": ""}, {"add_player": "B Two", "drop_player": ""},
             {"add_player": "C Three", "drop_player": ""}],
            owner_of=_owner_of, my_team="Daniel", tx_mode="add_only", max_pairs=2,
            pitcher_blocked=lambda name: name == "B Two",
        )
        self.assertEqual([p["add_player"] for p in ok], ["A One", "C Three"])
        self.assertIn("pitcher", flagged[0]["reason"])


class ReviewConfirmTests(unittest.TestCase):
    PAIRS = [{"add_player": "Mark Vientos", "drop_player": "Juan Soto"}]

    def _review(self, session: dict) -> dict:
        return create_move_review(
            session, SCOPE_A, source="pending", pairs=self.PAIRS, flagged=[],
            signature=selection_signature(self.PAIRS),
        )

    def test_confirm_requires_matching_one_time_token(self) -> None:
        session: dict = {}
        review = self._review(session)
        pairs, reason = take_confirmed_review(session, "wrong", scope=SCOPE_A, current_signature=review["signature"])
        self.assertIsNone(pairs)
        self.assertIn("no longer current", reason)
        self.assertNotIn(WAIVER_PLAN_REVIEW_KEY, session)  # a wrong press also voids the review

        review = self._review(session)
        pairs, _ = take_confirmed_review(session, review["token"], scope=SCOPE_A, current_signature=review["signature"])
        self.assertEqual(pairs, self.PAIRS)
        again, _ = take_confirmed_review(session, review["token"], scope=SCOPE_A, current_signature=review["signature"])
        self.assertIsNone(again)

    def test_confirm_rejected_when_selection_or_scope_changed(self) -> None:
        session: dict = {}
        review = self._review(session)
        pairs, reason = take_confirmed_review(session, review["token"], scope=SCOPE_A, current_signature="other")
        self.assertIsNone(pairs)
        self.assertIn("changed after the review", reason)
        review = self._review(session)
        pairs, reason = take_confirmed_review(session, review["token"], scope=SCOPE_B, current_signature=review["signature"])
        self.assertIsNone(pairs)
        self.assertIn("league or team changed", reason)

    def test_ui_confirm_without_review_executes_nothing(self) -> None:
        from fantasy_waiver_wire_ui import _on_confirm_reviewed_moves_click, _on_review_pending_waiver_moves_click

        session: dict = {"_fantasy_current_hitter_stats": pd.DataFrame([{"Player": "Mike Trout", "HR": 25}])}
        board = pd.DataFrame([
            {"Team": "Daniel", "Player": "Aaron Judge", "Pick": 1},
            {"Team": "Rivals", "Player": "Juan Soto", "Pick": 2},
        ])
        save_simulator_league_context(session, board, my_team_name="Daniel")
        scope = resolve_plan_scope(session)
        add_pending_pair(session, scope, add_player="Mike Trout", drop_player="Aaron Judge")
        add_pending_pair(session, scope, add_player="Juan Soto", drop_player="Daniel Bard")
        with patch("streamlit.session_state", session, create=True), patch(
            "fantasy_waiver_wire_ui.apply_waiver_move_pairs"
        ) as apply_mock, patch("fantasy_waiver_wire_ui.sync_waiver_roster_views"):
            _on_confirm_reviewed_moves_click("no-review")
            apply_mock.assert_not_called()
            _on_review_pending_waiver_moves_click()
            apply_mock.assert_not_called()
            review = session[WAIVER_PLAN_REVIEW_KEY]
            # Juan Soto is rostered by Rivals: flagged, never executed.
            self.assertEqual(review["pairs"], [{"add_player": "Mike Trout", "drop_player": "Aaron Judge"}])
            self.assertIn("Rivals", review["flagged"][0]["reason"])
            apply_mock.return_value = {"ok": True, "added_players": ["Mike Trout"], "dropped_players": ["Aaron Judge"]}
            _on_confirm_reviewed_moves_click(review["token"])
            apply_mock.assert_called_once()
            self.assertEqual(apply_mock.call_args.args[1], review["pairs"])


class FilterVisibilityTests(unittest.TestCase):
    def test_planned_add_stays_offered_when_filter_hides_him_and_seeds_widgets(self) -> None:
        from fantasy_waiver_wire_ui import _plan_option_lists, _sanitize_and_seed_plan_widgets

        waiver_pool = pd.DataFrame([
            {"Player": "Mark Vientos", "Primary Position": "3B"},
            {"Player": "Bo Naylor", "Primary Position": "C"},
        ])
        filtered = waiver_pool[waiver_pool["Primary Position"] == "C"]
        roster = pd.DataFrame([{"Player": "Mookie Betts"}])
        session: dict = {}
        add_planned(session, SCOPE_A, SIDE_ADD, "Mark Vientos")
        from waiver_plan import get_plan

        plan = get_plan(session, SCOPE_A)
        statuses = revalidate_plan(plan, owner_of=_owner_of, my_team="Daniel")
        add_opts, drop_opts = _plan_option_lists(
            plan, statuses, filtered_pool=filtered, waiver_pool=waiver_pool, my_roster=roster
        )
        self.assertEqual(add_opts, ["Mark Vientos", "Bo Naylor"])
        self.assertEqual(drop_opts, ["Mookie Betts"])
        session[WAIVER_PLAN_SEED_WIDGETS_KEY] = {"side": SIDE_ADD, "player": "Mark Vientos", "scope": SCOPE_A}
        _sanitize_and_seed_plan_widgets(session, SCOPE_A, add_options=add_opts, drop_options=drop_opts)
        self.assertEqual(session["waiver_manual_add_select"], "Mark Vientos")
        self.assertEqual(session["waiver_tx_add_players"], ["Mark Vientos"])
        self.assertNotIn(WAIVER_PLAN_SEED_WIDGETS_KEY, session)

    def test_seed_from_another_scope_is_ignored(self) -> None:
        from fantasy_waiver_wire_ui import _sanitize_and_seed_plan_widgets

        session: dict = {WAIVER_PLAN_SEED_WIDGETS_KEY: {"side": SIDE_ADD, "player": "Mark Vientos", "scope": SCOPE_B}}
        _sanitize_and_seed_plan_widgets(session, SCOPE_A, add_options=["Mark Vientos"], drop_options=[])
        self.assertNotIn("waiver_tx_add_players", session)


class PlayerActionHandoffPlanTests(unittest.TestCase):
    @patch("fantasy_league_team_ownership._resolve_user_id", return_value="user:daniel")
    def test_handoff_adds_to_plan_then_confirms(self, _uid: object) -> None:
        session: dict = {}
        _seed_shared_league(session)
        ok, msg = queue_player_action_waiver_handoff(session, player_name="Mark Vientos", mode=WAIVER_ACTION_PLAN_ADD)
        self.assertTrue(ok)
        self.assertIn("Mark Vientos added to your planned adds for Daniel", msg)
        ok, msg = queue_player_action_waiver_handoff(session, player_name="Mookie Betts", mode=WAIVER_ACTION_PLAN_DROP)
        self.assertTrue(ok)
        self.assertIn("planned drops", msg)
        scope = resolve_plan_scope(session)
        self.assertEqual(planned_adds(session, scope), ["Mark Vientos"])
        self.assertEqual(planned_drops(session, scope), ["Mookie Betts"])
        self.assertEqual(session["_navigate_to_page"], WAIVER_WIRE_PAGE)
        self.assertEqual(session[WAIVER_PLAN_SEED_WIDGETS_KEY]["player"], "Mookie Betts")
        self.assertNotIn(WAIVER_WIRE_HANDOFF_KEY, session)

    @patch("fantasy_league_team_ownership._resolve_user_id", return_value="user:daniel")
    def test_repeat_handoff_says_already_planned_not_added(self, _uid: object) -> None:
        session: dict = {}
        _seed_shared_league(session)
        queue_player_action_waiver_handoff(session, player_name="Mark Vientos", mode=WAIVER_ACTION_PLAN_ADD)
        ok, msg = queue_player_action_waiver_handoff(session, player_name="Mark Vientos", mode=WAIVER_ACTION_PLAN_ADD)
        self.assertTrue(ok)
        self.assertIn("already in your planned adds", msg)
        self.assertNotIn("added to your", msg)
        self.assertEqual(planned_adds(session, resolve_plan_scope(session)), ["Mark Vientos"])

    @patch("fantasy_league_team_ownership._resolve_user_id", return_value="user:daniel")
    def test_rostered_player_rejected_with_reason(self, _uid: object) -> None:
        session: dict = {}
        _seed_shared_league(session)
        session.pop("_navigate_to_page", None)
        ok, msg = queue_player_action_waiver_handoff(session, player_name="Aaron Judge", mode=WAIVER_ACTION_PLAN_ADD)
        self.assertFalse(ok)
        self.assertIn("rostered by Team 2", msg)
        self.assertEqual(planned_adds(session, resolve_plan_scope(session)), [])
        self.assertNotIn("_navigate_to_page", session)

    def test_no_active_league_rejected_with_reason(self) -> None:
        session: dict = {}
        ok, msg = queue_player_action_waiver_handoff(session, player_name="Mark Vientos", mode=WAIVER_ACTION_PLAN_ADD)
        self.assertFalse(ok)
        self.assertTrue(msg)
        self.assertNotIn("added", msg)
        self.assertNotIn("_navigate_to_page", session)
        self.assertNotIn(WAIVER_PLAN_STORE_KEY, session)

    @patch("fantasy_league_team_ownership._resolve_user_id", return_value="user:daniel")
    def test_rejected_at_validation_shows_no_fake_confirmation(self, _uid: object) -> None:
        """e.g. the Draft Simulator override made the context ephemeral: reason, no confirmation."""
        session: dict = {}
        _seed_shared_league(session)
        session.pop("_navigate_to_page", None)
        with patch(
            "player_waiver_handoff.validate_waiver_wire_handoff",
            return_value=(None, "Waiver actions require an active real shared league.", "stale"),
        ):
            ok, msg = queue_player_action_waiver_handoff(
                session, player_name="Mark Vientos", mode=WAIVER_ACTION_PLAN_ADD
            )
        self.assertFalse(ok)
        self.assertEqual(msg, "Waiver actions require an active real shared league.")
        self.assertEqual(planned_adds(session, resolve_plan_scope(session)), [])
        self.assertNotIn("_navigate_to_page", session)
        self.assertNotIn(WAIVER_WIRE_HANDOFF_KEY, session)
        self.assertNotIn(WAIVER_TX_FLASH_KEY, session)


if __name__ == "__main__":
    unittest.main()
