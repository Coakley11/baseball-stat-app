"""A running Live Draft keeps the mode it was created with.

QA 2026-12-14: an account whose saved Draft Mode preference was Shared converted its Simulator board to a Solo
Live Draft. After a visit to another page the preference sync re-stamped the running room as Shared, the Solo clock
was no longer mounted, and the first computer pick after the return never happened (the deadline passed and the
draft stalled). The preference is for the *next* draft only.
"""

from __future__ import annotations

import unittest
from unittest import mock

from live_draft_setup_mode import (
    DRAFT_SETUP_MODE_CONFIG_KEY,
    SETUP_MODE_SHARED,
    SETUP_MODE_SOLO,
    is_solo_draft_mode,
    persist_live_draft_setup_mode_preference,
    request_live_draft_setup_mode,
)


def _session(status: str, mode: str | None) -> dict:
    cfg = {} if mode is None else {DRAFT_SETUP_MODE_CONFIG_KEY: mode}
    return {"live_draft_room": {"status": status, "config": cfg, "draft_board": [], "current_pick_index": 9}}


def _mode(session: dict) -> str | None:
    return (session["live_draft_room"].get("config") or {}).get(DRAFT_SETUP_MODE_CONFIG_KEY)


class RunningRoomModeLockTests(unittest.TestCase):
    def test_shared_preference_does_not_relabel_a_running_solo_draft(self) -> None:
        for status in ("in_progress", "paused"):
            s = _session(status, SETUP_MODE_SOLO)
            persist_live_draft_setup_mode_preference(s, SETUP_MODE_SHARED)
            self.assertEqual(_mode(s), SETUP_MODE_SOLO, status)
            self.assertTrue(is_solo_draft_mode(s, room=s["live_draft_room"]), status)

    def test_requested_shared_mode_does_not_relabel_a_running_solo_draft(self) -> None:
        s = _session("in_progress", SETUP_MODE_SOLO)
        request_live_draft_setup_mode(s, SETUP_MODE_SHARED, persist=False, st=None)
        self.assertEqual(_mode(s), SETUP_MODE_SOLO)
        self.assertTrue(is_solo_draft_mode(s, room=s["live_draft_room"]))

    def test_solo_preference_does_not_relabel_a_running_shared_draft(self) -> None:
        s = _session("in_progress", SETUP_MODE_SHARED)
        persist_live_draft_setup_mode_preference(s, SETUP_MODE_SOLO)
        self.assertEqual(_mode(s), SETUP_MODE_SHARED)

    def test_the_preference_is_still_kept_for_the_next_draft(self) -> None:
        s = _session("in_progress", SETUP_MODE_SOLO)
        persist_live_draft_setup_mode_preference(s, SETUP_MODE_SHARED)
        self.assertEqual(s.get("preferred_next_draft_mode"), SETUP_MODE_SHARED)

    def test_a_draft_not_started_yet_still_follows_the_chosen_mode(self) -> None:
        for status in ("", "not_started"):
            s = _session(status, SETUP_MODE_SOLO)
            persist_live_draft_setup_mode_preference(s, SETUP_MODE_SHARED)
            self.assertEqual(_mode(s), SETUP_MODE_SHARED, status)

    def test_a_running_room_without_a_mode_is_still_stamped(self) -> None:
        s = _session("in_progress", None)
        persist_live_draft_setup_mode_preference(s, SETUP_MODE_SOLO)
        self.assertEqual(_mode(s), SETUP_MODE_SOLO)

    def test_page_preference_load_keeps_a_running_solo_draft_solo(self) -> None:
        """The QA path: the Draft Mode radio's key is absent (not drawn this run) and the saved preference is Shared."""
        import user_page_preferences as upp

        s = _session("in_progress", SETUP_MODE_SOLO)
        saved = {"live_draft_setup_mode": SETUP_MODE_SHARED, "preferred_next_draft_mode": SETUP_MODE_SHARED}
        with mock.patch.object(upp, "get_user_page_preferences", return_value=saved):
            upp.ensure_live_draft_setup_preferences_loaded(s)
        self.assertEqual(_mode(s), SETUP_MODE_SOLO)
        self.assertTrue(is_solo_draft_mode(s, room=s["live_draft_room"]))


if __name__ == "__main__":
    unittest.main()
