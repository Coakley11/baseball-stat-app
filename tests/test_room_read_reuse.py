"""A running room's document is shared for a second between the many readers of one page run; writes and conflicts never see it."""

from __future__ import annotations

import unittest
from unittest import mock

import draft_room_supabase_store as cloud
from tests.test_shared_room_concurrent_writes import CODE, FakeTable, _doc


class RunningRoomReuseTests(unittest.TestCase):
    def setUp(self) -> None:
        cloud.forget_waiting_rooms()
        self.table = FakeTable()
        p = mock.patch.object(cloud, "_request", side_effect=self.table.request)
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(cloud.forget_waiting_rooms)
        self.store = cloud.SupabaseSharedRoomStore()
        self.store.save(_doc())
        self.table.row["status"] = "in_progress"

    def test_repeat_reads_in_one_run_cost_one_download(self) -> None:
        before = self.table.full_loads
        for _ in range(6):
            self.assertIsNotNone(self.store.load(CODE))
        self.assertEqual(self.table.full_loads - before, 1)

    def test_a_write_drops_the_shared_copy(self) -> None:
        self.store.load(CODE)
        d = self.store.load(CODE)
        d["room"]["current_pick_index"] = 1
        self.store.save(d)
        self.table.row["status"] = "in_progress"
        self.assertEqual(self.store.load(CODE)["room"]["current_pick_index"], 1)

    def test_an_old_copy_is_not_served(self) -> None:
        self.store.load(CODE)
        with mock.patch.object(cloud.time, "monotonic", return_value=cloud.time.monotonic() + cloud.WAITING_REUSE_SEC + 1):
            before = self.table.full_loads
            self.store.load(CODE)
        self.assertEqual(self.table.full_loads - before, 1)

    def test_load_fresh_and_conflict_handling_read_the_row(self) -> None:
        self.store.load(CODE)
        # another server process wrote: the shared copy is old, the row is not
        self.table.row["shared_room_json"]["room"]["current_pick_index"] = 5
        self.assertEqual(self.store.load(CODE)["room"]["current_pick_index"], 0)
        self.assertEqual(self.store.load_fresh(CODE)["room"]["current_pick_index"], 5)

    def test_a_finished_or_terminated_room_is_not_kept(self) -> None:
        self.table.row["shared_room_json"]["termination"] = {"reason": "ended"}
        before = self.table.full_loads
        self.store.load(CODE)
        self.store.load(CODE)
        self.assertEqual(self.table.full_loads - before, 2)


if __name__ == "__main__":
    unittest.main()
