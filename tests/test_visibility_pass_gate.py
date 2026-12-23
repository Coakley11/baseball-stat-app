"""The visibility/identity pass runs only when the state it reads changes; league reads are batched.

Account isolation and revocation must behave exactly as before: a removed member or switched account is noticed on the
next run after the (12 s) access decision refreshes, never later than the full pass would have noticed it.
"""

from __future__ import annotations

import unittest
from unittest import mock

import draft_archive_visibility as dav
import fantasy_shared_league_authz as authz
from tests.test_unauthorized_copy_hidden_not_deleted import _Base


class GateTests(_Base):
    def _run(self, session):
        with mock.patch.object(dav, "prune_invisible_shared_league_state", wraps=dav.prune_invisible_shared_league_state) as prune:
            out = dav.sanitize_workflow_library_for_account(session)
        return out, prune.call_count

    def test_second_run_with_nothing_changed_skips_the_pass(self) -> None:
        _, first = self._run(self.owner)
        out, second = self._run(self.owner)
        self.assertEqual(first, 1)
        self.assertEqual(second, 0)
        self.assertEqual(out.get("skipped"), "unchanged")

    def test_revocation_is_noticed_on_the_next_run(self) -> None:
        self._run(self.other)
        self._run(self.other)
        # The stored league no longer names this account: the decision refreshes and the pass runs again.
        self.shared["league_invites"] = []
        self.shared["team_ownership"] = {}
        authz.clear_league_copy_decisions()
        out, calls = self._run(self.other)
        self.assertEqual(calls, 1)
        self.assertNotEqual(out.get("skipped"), "unchanged")

    def test_account_switch_runs_the_pass(self) -> None:
        self._run(self.owner)
        self.owner["_suite_auth_user_id"] = "user:someone-else"
        self.owner["_suite_cloud_user_id"] = "user:someone-else"
        _, calls = self._run(self.owner)
        self.assertEqual(calls, 1)

    def test_membership_marks_changing_runs_the_pass(self) -> None:
        self._run(self.owner)
        from fantasy_league_context import ensure_fantasy_league_context_state

        ctx = next(iter((ensure_fantasy_league_context_state(self.owner).get("contexts") or {}).values()))
        meta = dict(ctx.get("metadata") or {})
        meta["commissioner_user_id"] = "user:other"
        ctx["metadata"] = meta
        _, calls = self._run(self.owner)
        self.assertEqual(calls, 1)

    def test_a_pass_that_changed_something_is_not_remembered(self) -> None:
        with mock.patch.object(dav, "prune_invisible_shared_league_state", return_value={"archives_removed": 1, "contexts_removed": 0}):
            dav.sanitize_workflow_library_for_account(self.owner)
        self.assertIsNone(self.owner.get(dav.LIBRARY_SANITIZE_GATE_KEY))


class PrefetchTests(unittest.TestCase):
    def setUp(self) -> None:
        authz.clear_checked_load_cache()
        self.store = mock.MagicMock(spec=["load_checked_many"])
        from fantasy_shared_league_supabase_store import SupabaseSharedLeagueStore

        self.store = mock.MagicMock(spec=SupabaseSharedLeagueStore)
        self.store.load_checked_many.return_value = {"a": {"league_id": "a", "revision": 2}, "b": None, "c": {"league_id": "c"}}
        self.p1 = mock.patch("fantasy_shared_league_store.get_shared_league_store", return_value=self.store)
        self.p1.start()
        self.addCleanup(self.p1.stop)
        self.addCleanup(authz.clear_checked_load_cache)

    def test_one_request_fills_every_expired_league(self) -> None:
        self.assertEqual(authz.prefetch_checked_loads(["a", "b", "c"]), 3)
        self.assertEqual(self.store.load_checked_many.call_count, 1)
        self.assertEqual(authz.checked_load("a")[0], authz.LOAD_FOUND)
        self.assertEqual(authz.checked_load("b")[0], authz.LOAD_MISSING)
        self.store.load_checked.assert_not_called()

    def test_fresh_entries_are_not_requested_again(self) -> None:
        authz.prefetch_checked_loads(["a", "b", "c"])
        self.assertEqual(authz.prefetch_checked_loads(["a", "b", "c"]), 0)
        self.assertEqual(self.store.load_checked_many.call_count, 1)

    def test_a_failed_batch_falls_back_to_single_reads(self) -> None:
        self.store.load_checked_many.return_value = None
        self.assertEqual(authz.prefetch_checked_loads(["a", "b"]), 0)
        self.assertIsNone(authz.checked_cache_stamp("a"))

    def test_a_write_during_the_read_discards_it(self) -> None:
        def write_midway(ids):
            authz.clear_checked_load_cache()
            return {"a": {"league_id": "a"}, "b": {"league_id": "b"}}

        self.store.load_checked_many.side_effect = write_midway
        self.assertEqual(authz.prefetch_checked_loads(["a", "b"]), 0)
        self.assertIsNone(authz.checked_cache_stamp("a"))

    def test_ttl_is_not_longer_than_the_access_decision_age(self) -> None:
        self.assertLessEqual(authz._CHECKED_TTL_S, authz._COPY_DECISION_TTL_S)


if __name__ == "__main__":
    unittest.main()
