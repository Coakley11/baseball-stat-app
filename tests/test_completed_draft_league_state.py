"""A completed Shared draft whose league already exists never offers "Create Shared League" again, with or without the
League Discussion Room enabled (browser QA 2026-12-19, F16: a second tab and a refreshed tab still showed the button)."""
from __future__ import annotations

import unittest
from unittest import mock

import draft_archive_ui as ui


class CompletedDraftLeagueStateTests(unittest.TestCase):
    def test_existing_league_is_reported_when_the_room_is_disabled(self) -> None:
        with mock.patch("league_discussion_ui.room_league_stored", return_value=True), \
                mock.patch("league_discussion_ui.completed_draft_room_league", return_value="LG1") as room_lookup:
            league, stored = ui._completed_draft_league_state({}, {}, room_enabled=False)
        self.assertEqual((league, stored), ("", True))
        room_lookup.assert_not_called()  # the room's own lookup stays behind its gate

    def test_no_league_yet_still_offers_create(self) -> None:
        with mock.patch("league_discussion_ui.room_league_stored", return_value=False):
            self.assertEqual(ui._completed_draft_league_state({}, {}, room_enabled=False), ("", False))

    def test_room_enabled_reports_the_room_league(self) -> None:
        with mock.patch("league_discussion_ui.completed_draft_room_league", return_value="LG1"):
            self.assertEqual(ui._completed_draft_league_state({}, {}, room_enabled=True), ("LG1", True))

    def test_a_failed_lookup_falls_back_to_offering_create(self) -> None:
        with mock.patch("league_discussion_ui.room_league_stored", side_effect=RuntimeError("down")):
            self.assertEqual(ui._completed_draft_league_state({}, {}, room_enabled=False), ("", False))


if __name__ == "__main__":
    unittest.main()
