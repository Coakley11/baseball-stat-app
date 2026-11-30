"""Owner request 2026-11-29: show whether Live Draft progress is saved to the account, saving, or failed (+ Retry)."""
from __future__ import annotations

import time
import unittest

from live_draft_save_status import (
    FAILED_KEY,
    SAVED_KEY,
    friendly_reason,
    record_cloud_failed,
    record_cloud_saved,
    save_status,
)


def room(n: int, status: str = "in_progress") -> dict:
    return {"draft_room_id": "D1", "status": status, "draft_board": [{"playerID": f"p{i}"} for i in range(n)]}


def st(**kw) -> dict:
    return save_status(kw.pop("session"), kw.pop("room"), cloud_enabled=kw.pop("cloud", True),
                       signed_in=kw.pop("signed_in", True))


class StatusTests(unittest.TestCase):
    def test_saved_when_the_account_holds_every_pick(self) -> None:
        ss: dict = {}
        record_cloud_saved(ss, {"live_draft_state": room(12)})
        self.assertEqual(st(session=ss, room=room(12))["state"], "saved")

    def test_saving_while_newer_picks_wait_for_the_next_save(self) -> None:
        ss: dict = {}
        record_cloud_saved(ss, {"live_draft_state": room(12)})
        self.assertEqual(st(session=ss, room=room(13))["state"], "saving")

    def test_failed_when_the_latest_save_failed(self) -> None:
        ss: dict = {}
        record_cloud_saved(ss, {"live_draft_state": room(12)})
        time.sleep(0.01)
        record_cloud_failed(ss, "stale_or_unhydrated_cloud_revision:stale")
        out = st(session=ss, room=room(13))
        self.assertEqual(out["state"], "failed")
        self.assertIn("Another tab or device", out["detail"])

    def test_a_later_success_clears_the_failure(self) -> None:
        ss: dict = {}
        record_cloud_failed(ss, "ReadTimeout: read timeout=15")
        record_cloud_saved(ss, {"live_draft_state": room(13)})
        self.assertNotIn(FAILED_KEY, ss)
        self.assertEqual(st(session=ss, room=room(13))["state"], "saved")

    def test_throttling_is_not_a_failure(self) -> None:
        ss: dict = {}
        record_cloud_failed(ss, "autosave_throttled")
        self.assertNotIn(FAILED_KEY, ss)

    def test_completed_draft_label(self) -> None:
        ss: dict = {}
        record_cloud_saved(ss, {"live_draft_state": room(28, "complete")})
        self.assertIn("Completed draft saved", st(session=ss, room=room(28, "complete"))["message"])

    def test_another_draft_saved_earlier_is_not_this_draft(self) -> None:
        ss: dict = {SAVED_KEY: {"draft_room_id": "OTHER", "picks": 99, "at": time.time()}}
        self.assertEqual(st(session=ss, room=room(3))["state"], "saving")

    def test_local_and_signed_out(self) -> None:
        self.assertEqual(st(session={}, room=room(3), cloud=False)["state"], "device")
        self.assertIn("Sign in", st(session={}, room=room(3), signed_in=False)["message"])

    def test_friendly_reasons(self) -> None:
        self.assertIn("too long", friendly_reason('RuntimeError: Supabase PATCH failed (500): canceling statement due to statement timeout'))
        self.assertIn("too long", friendly_reason("ReadTimeout: Read timed out. (read timeout=15)"))
        self.assertIn("could not be reached", friendly_reason("cloud_read_failed"))


if __name__ == "__main__":
    unittest.main()
