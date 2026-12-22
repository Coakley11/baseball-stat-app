"""Tabs of one draft share short-lived reads of the room (QA 2026-12-22: ~1,700 room reads in a few minutes made a
Pause click wait 20 s). Writes, forced reads and revision compares always see the stored copy."""

from __future__ import annotations

import copy
import time
import unittest
from unittest import mock

import draft_room_shared_state as shared
import draft_room_supabase_store as srs


class SharedRoomReadTests(unittest.TestCase):
    def setUp(self) -> None:
        srs.forget_waiting_rooms()
        self.addCleanup(srs.forget_waiting_rooms)
        self.row = {"room_code": "AB12CD", "host_user_id": "u1", "revision": 3, "status": "in_progress", "updated_at": "t",
                    "shared_room_json": {"room": {"status": "in_progress", "current_pick_index": 4}, "participants": {}},
                    "write_id": "w1", "room_status": "in_progress", "chat_revision": 2}
        self.gets = 0

        def request(method, path, **kw):
            if method != "GET":
                return [copy.deepcopy(self.row)]
            self.gets += 1
            return [copy.deepcopy(self.row)]

        for target, value in (("suite_storage_supabase._request", request),):
            p = mock.patch(target, side_effect=value)
            p.start()
            self.addCleanup(p.stop)
        self.store = srs.SupabaseSharedRoomStore()
        for target, value in (("draft_room_shared_state.shared_room_backend_name", lambda: "supabase"),
                              ("draft_room_shared_state.get_shared_room_store", lambda: self.store)):
            p = mock.patch(target, side_effect=value)
            p.start()
            self.addCleanup(p.stop)

    def test_sessions_of_one_server_share_the_room_document_and_never_share_an_object(self) -> None:
        sessions = [{} for _ in range(4)]
        docs = [shared.load_shared_room_document(s, "AB12CD") for s in sessions]
        self.assertEqual(self.gets, 1)
        docs[0]["participants"]["x"] = {}
        self.assertNotIn("x", shared.load_shared_room_document({}, "AB12CD")["participants"])

    def test_a_write_forced_read_or_invalidation_sees_the_stored_copy(self) -> None:
        shared.load_shared_room_document({}, "AB12CD")
        srs._request("PATCH", srs._TABLE, json_body={})  # any write on this server
        shared.load_shared_room_document({}, "AB12CD")
        self.assertEqual(self.gets, 2)
        shared.load_shared_room_document({}, "AB12CD", force=True)
        self.assertEqual(self.gets, 3)
        shared.invalidate_shared_room_document_cache({}, "AB12CD")
        shared.load_shared_room_document({}, "AB12CD")
        self.assertEqual(self.gets, 4)

    def test_a_reader_that_wants_a_fresher_copy_gets_one(self) -> None:
        shared.load_shared_room_document({}, "AB12CD")
        time.sleep(0.4)
        shared.load_shared_room_document({}, "AB12CD", max_age_sec=0.35)  # the expiry window's age limit
        self.assertEqual(self.gets, 2)

    def test_a_write_during_a_read_is_not_cached_over(self) -> None:
        original = self.store.load

        def load_with_a_write(code):
            doc = original(code)
            srs._request("PATCH", srs._TABLE, json_body={})  # a write lands while this read is under way
            return doc

        with mock.patch.object(self.store, "load", side_effect=load_with_a_write):
            shared.load_shared_room_document({}, "AB12CD")
        shared.load_shared_room_document({}, "AB12CD")
        self.assertEqual(self.gets, 2)

    def test_a_non_supabase_store_is_never_shared(self) -> None:
        with mock.patch("draft_room_shared_state.shared_room_backend_name", return_value="local_file"):
            shared.load_shared_room_document({}, "AB12CD")
            shared.load_shared_room_document({}, "AB12CD")
        self.assertEqual(self.gets, 2)  # each session's own cache is empty here: both go to the store

    def test_the_head_poll_is_shared_but_the_exact_head_never_is(self) -> None:
        for _ in range(6):
            self.store.load_head_recent("AB12CD")
        self.assertEqual(self.gets, 1)
        self.store.load_head("AB12CD")
        self.store.load_head("AB12CD")
        self.assertEqual(self.gets, 3)  # a revision compare reads the database each time
        srs._request("PATCH", srs._TABLE, json_body={})
        self.row["revision"] = 4
        self.assertEqual(self.store.load_head_recent("AB12CD")["revision"], 4)  # a write is seen at once
        time.sleep(0.6)
        self.row["revision"] = 5
        self.assertEqual(self.store.load_head_recent("AB12CD")["revision"], 5)  # another server's write within 0.5 s


if __name__ == "__main__":
    unittest.main()
