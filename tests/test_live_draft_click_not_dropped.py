"""A pending Pause/Resume click is never thrown away by a background poll refresh (QA 2026-12-22)."""

from __future__ import annotations

import unittest

import live_draft_safe_mode as sm


class PendingClickTests(unittest.TestCase):
    def test_background_poll_reruns_wait_while_a_control_click_is_pending(self) -> None:
        for key in sm.USER_ACTION_TRIGGER_KEYS:
            session = {key: True}
            for source in ("poll_apply", "poll_remote_revision", "poll_fragment", "poll_shared_draft"):
                self.assertEqual(sm.is_rerun_allowed(session, source), (False, "user_action_pending"), (key, source))

    def test_without_a_pending_click_polls_are_unchanged(self) -> None:
        for session in ({}, {"live_draft_pause": False}, {"live_draft_pause": None}):
            self.assertNotEqual(sm.is_rerun_allowed(session, "poll_remote_revision")[1], "user_action_pending")
        self.assertEqual(sm.is_rerun_allowed({"_live_draft_poll_apply_pending": True}, "poll_apply"), (True, ""))

    def test_timer_and_pick_reruns_are_not_held_back_by_a_click(self) -> None:
        session = {"live_draft_pause": True}
        for source in ("timer_fragment_zero", "page_autopick", "pause_draft", "resume_draft"):
            self.assertNotEqual(sm.is_rerun_allowed(session, source)[1], "user_action_pending", source)

    def test_poll_apply_request_is_skipped_for_a_pending_click(self) -> None:
        calls = []

        class St:
            def rerun(self) -> None:
                calls.append(1)

        session = {"live_draft_pause": True}
        self.assertFalse(sm.request_poll_apply_rerun(St(), session, room={"status": "in_progress"}))
        self.assertEqual(calls, [])
        self.assertNotIn("_live_draft_poll_apply_pending", session)
        session = {}
        self.assertTrue(sm.request_poll_apply_rerun(St(), session, room={"status": "in_progress"}))
        self.assertEqual(calls, [1])


if __name__ == "__main__":
    unittest.main()
