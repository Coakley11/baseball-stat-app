"""The Draft Mode radio re-commits its value on every run of the setup page: an unchanged mode must not write."""

from __future__ import annotations

import unittest
from unittest import mock

import live_draft_setup_mode as m
from live_draft_setup_persist import LIVE_DRAFT_SETUP_DIRTY_KEY


class SetupModeCommitTests(unittest.TestCase):
    def test_unchanged_mode_with_st_writes_nothing_and_does_not_mark_dirty(self) -> None:
        session = {m.LAST_PERSISTED_SETUP_MODE_KEY: m.SETUP_MODE_SOLO}
        with mock.patch("user_page_preferences.save_user_page_preferences") as save:
            out = m.persist_live_draft_setup_mode_preference(session, m.SETUP_MODE_SOLO, st=object())
        self.assertEqual(out, m.SETUP_MODE_SOLO)
        save.assert_not_called()
        self.assertFalse(session.get(LIVE_DRAFT_SETUP_DIRTY_KEY))

    def test_a_changed_mode_is_saved_once_and_then_stays_quiet(self) -> None:
        session = {m.LAST_PERSISTED_SETUP_MODE_KEY: m.SETUP_MODE_SOLO}
        with mock.patch("user_page_preferences.save_user_page_preferences") as save:
            m.persist_live_draft_setup_mode_preference(session, m.SETUP_MODE_SHARED, st=object())
            self.assertEqual(save.call_count, 1)
            self.assertTrue(session.get(LIVE_DRAFT_SETUP_DIRTY_KEY))
            session.pop(LIVE_DRAFT_SETUP_DIRTY_KEY)
            m.persist_live_draft_setup_mode_preference(session, m.SETUP_MODE_SHARED, st=object())
            self.assertEqual(save.call_count, 1)
        self.assertFalse(session.get(LIVE_DRAFT_SETUP_DIRTY_KEY))


if __name__ == "__main__":
    unittest.main()
