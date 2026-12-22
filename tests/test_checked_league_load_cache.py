"""The Live Draft's league visibility pass shares one read of each stored league for a short time (QA 2026-12-22)."""

from __future__ import annotations

import copy
import unittest
from unittest import mock

import fantasy_shared_league_authz as authz
import fantasy_shared_league_supabase_store as lss


class FakeStore(lss.SupabaseSharedLeagueStore):
    def __init__(self) -> None:
        self.docs = {"L1": {"league_id": "L1", "commissioner_user_id": "u1", "revision": 1}}
        self.reads = 0

    def load_checked(self, league_id: str, *, fresh: bool = False):
        self.reads += 1
        doc = self.docs.get(league_id)
        return ("found", copy.deepcopy(doc)) if doc else ("missing", None)


class CheckedLoadCacheTests(unittest.TestCase):
    def setUp(self) -> None:
        authz.clear_checked_load_cache()
        self.addCleanup(authz.clear_checked_load_cache)
        self.store = FakeStore()
        p = mock.patch("fantasy_shared_league_store.get_shared_league_store", return_value=self.store)
        p.start()
        self.addCleanup(p.stop)

    def test_repeated_loads_share_one_read_and_never_share_an_object(self) -> None:
        docs = [authz.checked_load("L1")[1] for _ in range(6)]
        self.assertEqual(self.store.reads, 1)
        docs[0]["commissioner_user_id"] = "someone-else"
        self.assertEqual(authz.checked_load("L1")[1]["commissioner_user_id"], "u1")

    def test_missing_is_shared_too(self) -> None:
        self.assertEqual(authz.checked_load("NOPE"), ("missing", None))
        self.assertEqual(authz.checked_load("NOPE"), ("missing", None))
        self.assertEqual(self.store.reads, 1)

    def test_errors_are_never_kept(self) -> None:
        with mock.patch.object(self.store, "load_checked", side_effect=RuntimeError("down")):
            self.assertEqual(authz.checked_load("L1"), ("error", None))
        self.assertEqual(authz.checked_load("L1")[0], "found")

    def test_fresh_and_explicit_stores_always_read(self) -> None:
        authz.checked_load("L1")
        authz.checked_load("L1", fresh=True)
        authz.checked_load("L1", self.store)
        self.assertEqual(self.store.reads, 3)

    def test_a_write_or_invalidation_is_seen_at_once(self) -> None:
        authz.checked_load("L1")
        self.store.docs["L1"]["commissioner_user_id"] = "u2"
        with mock.patch("suite_storage_supabase._request", return_value=[]):
            lss._request("PATCH", lss._TABLE, json_body={})
        self.assertEqual(authz.checked_load("L1")[1]["commissioner_user_id"], "u2")
        self.store.docs["L1"]["commissioner_user_id"] = "u3"
        authz.clear_league_copy_decisions()
        self.assertEqual(authz.checked_load("L1")[1]["commissioner_user_id"], "u3")
        self.store.docs["L1"]["commissioner_user_id"] = "u4"
        authz.clear_stored_commissioner_cache("L1")
        self.assertEqual(authz.checked_load("L1")[1]["commissioner_user_id"], "u4")

    def test_a_write_during_a_read_is_not_cached_over(self) -> None:
        original = self.store.load_checked

        def with_a_write(league_id, *, fresh=False):
            out = original(league_id, fresh=fresh)
            authz.clear_checked_load_cache()  # a write lands while the read is under way
            return out

        with mock.patch.object(self.store, "load_checked", side_effect=with_a_write):
            authz.checked_load("L1")
        authz.checked_load("L1")
        self.assertEqual(self.store.reads, 2)

    def test_the_cache_expires(self) -> None:
        authz.checked_load("L1")
        with mock.patch("fantasy_shared_league_authz.time.monotonic", return_value=1e9):
            authz.checked_load("L1")
        self.assertEqual(self.store.reads, 2)

    def test_other_stores_are_never_shared(self) -> None:
        class Local:
            def __init__(self) -> None:
                self.reads = 0

            def load(self, league_id):
                self.reads += 1
                return {"league_id": league_id}

        local = Local()
        with mock.patch("fantasy_shared_league_store.get_shared_league_store", return_value=local):
            authz.checked_load("L1")
            authz.checked_load("L1")
        self.assertEqual(local.reads, 2)


if __name__ == "__main__":
    unittest.main()
