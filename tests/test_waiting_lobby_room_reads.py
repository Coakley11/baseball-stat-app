"""One page run of a waiting lobby reads the room once; running drafts and writes always see the stored copy."""

from __future__ import annotations

import copy
import unittest
from unittest import mock

import draft_room_supabase_store as srs


class WaitingLobbyReadTests(unittest.TestCase):
    def setUp(self) -> None:
        srs.forget_waiting_rooms()
        self.addCleanup(srs.forget_waiting_rooms)
        self.row = {"room_code": "AB12CD", "host_user_id": "u1", "revision": 3, "status": "not_started", "updated_at": "t",
                    "shared_room_json": {"room": {"status": "not_started"}, "participants": {"a": {"assigned_team": "Team A"}}}}
        self.gets = 0
        self.during = None

        def request(method, path, **kw):
            if method != "GET":
                return [copy.deepcopy(self.row)]
            self.gets += 1
            out = copy.deepcopy(self.row)
            if self.during:
                self.during()
            return [out]

        p = mock.patch("suite_storage_supabase._request", side_effect=request)
        p.start()
        self.addCleanup(p.stop)
        self.store = srs.SupabaseSharedRoomStore()

    def test_ten_reads_of_a_waiting_lobby_are_one_request_and_never_share_an_object(self) -> None:
        docs = [self.store.load("AB12CD") for _ in range(10)]
        self.assertEqual(self.gets, 1)
        docs[0]["participants"]["b"] = {"assigned_team": "Team B"}
        self.assertEqual(set(self.store.load("AB12CD")["participants"]), {"a"})

    def test_a_running_draft_is_always_read(self) -> None:
        for change in ({"status": "in_progress"}, {"status": "not_started", "shared_room_json": {"room": {"status": "in_progress"}}},
                       {"shared_room_json": {"room": {"status": "not_started"}, "start_countdown": {"starts_at": 1}}},
                       {"shared_room_json": {"room": {"status": "not_started"}, "termination": {"reason": "x"}}}):
            srs.forget_waiting_rooms()
            self.row.update(change)
            before = self.gets
            self.store.load("AB12CD"), self.store.load("AB12CD")
            self.assertEqual(self.gets - before, 2, change)

    def test_a_write_or_an_invalidation_is_followed_by_a_fresh_read(self) -> None:
        from draft_room_shared_state import invalidate_shared_room_document_cache

        self.store.load("AB12CD")
        srs._request("PATCH", srs._TABLE, json_body={})
        self.store.load("AB12CD")
        self.assertEqual(self.gets, 2)
        invalidate_shared_room_document_cache(object(), "AB12CD")  # Streamlit's session is not a dict
        self.store.load("AB12CD")
        self.assertEqual(self.gets, 3)

    def test_redrawing_the_lobby_reads_once_and_still_sees_another_managers_write(self) -> None:
        from draft_room_context import refresh_shared_lobby_authority
        from draft_room_shared_state import ACTIVE_SHARED_ROOM_CODE_KEY

        session = {ACTIVE_SHARED_ROOM_CODE_KEY: "AB12CD"}
        for _ in range(3):
            refresh_shared_lobby_authority(session, store=self.store, force_poll=False)
        self.assertEqual(self.gets, 1)
        self.row["revision"] = 4
        self.row["shared_room_json"]["participants"]["b"] = {"assigned_team": "Team B"}
        srs._request("PATCH", srs._TABLE, json_body={})  # another manager on this server claims a team
        doc = refresh_shared_lobby_authority(session, store=self.store, force_poll=False)
        self.assertEqual((self.gets, set(doc["participants"])), (2, {"a", "b"}))

    def test_a_read_that_a_write_overtook_is_not_kept(self) -> None:
        self.during = srs.forget_waiting_rooms
        self.store.load("AB12CD")
        self.during = None
        self.store.load("AB12CD")
        self.assertEqual(self.gets, 2)

    def test_the_copy_expires(self) -> None:
        self.store.load("AB12CD")
        with mock.patch.object(srs.time, "monotonic", return_value=srs.time.monotonic() + srs.WAITING_REUSE_SEC + 0.1):
            self.store.load("AB12CD")
        self.assertEqual(self.gets, 2)

    def test_the_caller_is_still_named_in_the_traffic_diagnostics(self) -> None:
        import suite_egress_trace as tr

        tr.note_egress_kind("full_room")
        self.assertIn("test_waiting_lobby_room_reads.py:", tr._CALLER.get())


if __name__ == "__main__":
    unittest.main()
