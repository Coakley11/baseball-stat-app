"""Owner (2026-11-28): after Live Draft setup, pressing Start Draft returned to the setup page.

Causes fixed here (see docs/BASEBALL_TRACKER_20261128.md):
* Solo Start changed only the runtime room: the canonical live draft stayed "not_started" and the
  durable save it scheduled (``_solo_start_persist_pending``) was never performed, so a lost session or a
  workspace/cloud sync brought back the pre-Start copy (or nothing) → Setup.
* A failed Start silently fell back to the setup page's create handler.
"""
from __future__ import annotations

import inspect
import unittest
from unittest import mock

import pandas as pd

import live_draft_setup_mode as sm
import live_draft_setup_ui as su
from live_draft_state import peek_canonical_live_draft


def _ready_room() -> dict:
    teams = ["My Team", "Team 2"]
    order = [{"Team": teams[i % 2], "Round": i // 2 + 1, "Pick": i + 1} for i in range(4)]
    pool = pd.DataFrame({"Player": ["Matt Olson", "Salvador Perez", "Royce Lewis", "Pete Alonso"],
                         "Primary Position": ["1B", "C", "3B", "1B"], "Score": [9.0, 8.0, 7.0, 6.0]})
    return {"draft_room_id": "solo-test-1", "status": "not_started", "teams": teams, "pick_order": order,
            "current_pick_index": 0, "draft_board": [], "drafted_player_ids": [], "rosters": {t: [] for t in teams},
            "pool": pool, "config": {"draft_setup_mode": sm.SETUP_MODE_SOLO, "your_team": "My Team",
                                     "picks_per_team": 2, "num_teams": 2}}


class SoloStartTests(unittest.TestCase):
    def setUp(self) -> None:
        self.session: dict = {"live_draft_room": _ready_room(), sm.LIVE_DRAFT_SETUP_MODE_KEY: sm.SETUP_MODE_SOLO}
        for p in (mock.patch.object(sm, "is_solo_lobby", return_value=True),
                  mock.patch("live_draft_ready_contract.solo_ready_contract",
                             return_value={"can_start": True, "ok": True, "reasons": []})):
            p.start()
            self.addCleanup(p.stop)

    def test_start_makes_the_started_room_the_canonical_live_draft(self) -> None:
        out = sm.start_prepared_solo_room(self.session, None)
        self.assertTrue(out.get("handled"), out)
        self.assertEqual(self.session["live_draft_room"]["status"], "in_progress")
        blob = peek_canonical_live_draft(self.session) or {}
        self.assertEqual(blob.get("status"), "in_progress", "canonical copy must not stay not_started")
        self.assertEqual(blob.get("draft_room_id"), "solo-test-1")
        self.assertTrue(self.session.get(sm.SOLO_START_PERSIST_KEY), "a durable save is scheduled")

    def test_the_scheduled_save_runs_through_the_live_draft_commit(self) -> None:
        sm.start_prepared_solo_room(self.session, None)
        calls = []

        def commit(st, session, room, *, reason):
            calls.append((reason, room["status"]))
            return {"saved": True, "last_live_draft_save_success": True}

        out = sm.flush_solo_start_persist(None, self.session, commit_fn=commit)
        self.assertEqual(calls, [("solo_start", "in_progress")])
        self.assertTrue(out["ok"])
        self.assertNotIn(sm.SOLO_START_PERSIST_KEY, self.session)
        self.assertNotIn(sm.SOLO_START_PERSIST_WARNING_KEY, self.session)
        self.assertEqual(sm.flush_solo_start_persist(None, self.session, commit_fn=commit)["ran"], False)

    def test_a_failed_save_is_reported_and_retried_never_silent(self) -> None:
        sm.start_prepared_solo_room(self.session, None)

        def failing(st, session, room, *, reason):
            return {"saved": False, "error": "cloud_write_failed"}

        for attempt in range(1, sm.SOLO_START_PERSIST_MAX_ATTEMPTS + 1):
            out = sm.flush_solo_start_persist(None, self.session, commit_fn=failing)
            self.assertFalse(out["ok"])
            self.assertIn("couldn't be saved", self.session[sm.SOLO_START_PERSIST_WARNING_KEY])
            self.assertEqual(bool(self.session.get(sm.SOLO_START_PERSIST_KEY)),
                             attempt < sm.SOLO_START_PERSIST_MAX_ATTEMPTS)
        self.assertEqual(self.session["live_draft_room"]["status"], "in_progress", "the draft keeps running")

    def test_an_exception_in_the_save_is_reported_not_raised(self) -> None:
        sm.start_prepared_solo_room(self.session, None)

        def boom(st, session, room, *, reason):
            raise RuntimeError("supabase down")

        out = sm.flush_solo_start_persist(None, self.session, commit_fn=boom)
        self.assertFalse(out["ok"])
        self.assertIn("supabase down", self.session[sm.SOLO_START_PERSIST_WARNING_KEY])

    def test_nothing_is_saved_for_a_room_that_is_not_in_progress(self) -> None:
        self.session[sm.SOLO_START_PERSIST_KEY] = True  # stale flag, room never started
        commit = mock.Mock()
        out = sm.flush_solo_start_persist(None, self.session, commit_fn=commit)
        commit.assert_not_called()
        self.assertFalse(out["ran"])
        self.assertNotIn(sm.SOLO_START_PERSIST_KEY, self.session)


class StartFailureTests(unittest.TestCase):
    def test_failed_start_messages_are_plain_and_keep_the_setup(self) -> None:
        msg = su.start_failure_message({"error": "ready_contract:pick1_snapshot_pending"})
        self.assertIn("didn't start", msg)
        self.assertIn("Pick 1 recommendations", msg)
        self.assertIn("setup is kept", msg)
        self.assertIn("isn't ready", su.start_failure_message({"error": "not_solo_ready_lobby"}))
        self.assertIn("press Start Draft again", su.start_failure_message({"error": "something odd"}))

    def test_a_failed_start_never_falls_back_to_the_setup_create_handler(self) -> None:
        src = inspect.getsource(su.render_solo_draft_ready_card)
        self.assertNotIn("on_start()", src)
        self.assertIn("_solo_start_draft_error", src)


if __name__ == "__main__":
    unittest.main()


class LocalModeSaveTests(SoloStartTests):
    def test_a_disk_save_is_success_when_no_cloud_storage_is_configured(self) -> None:
        sm.start_prepared_solo_room(self.session, None)

        def disk_only(st, session, room, *, reason):
            return {"saved": True, "disk": True, "cloud": False, "error": "cloud_write_failed",
                    "last_live_draft_save_success": False}

        with mock.patch.object(sm, "_cloud_storage_configured", return_value=False):
            out = sm.flush_solo_start_persist(None, self.session, commit_fn=disk_only)
        self.assertTrue(out["ok"])
        self.assertNotIn(sm.SOLO_START_PERSIST_WARNING_KEY, self.session)

    def test_with_cloud_storage_a_failed_cloud_write_still_warns(self) -> None:
        sm.start_prepared_solo_room(self.session, None)

        def disk_only(st, session, room, *, reason):
            return {"saved": True, "cloud": False, "error": "cloud_write_failed"}

        with mock.patch.object(sm, "_cloud_storage_configured", return_value=True):
            out = sm.flush_solo_start_persist(None, self.session, commit_fn=disk_only)
        self.assertFalse(out["ok"])
        self.assertIn("cloud_write_failed", self.session[sm.SOLO_START_PERSIST_WARNING_KEY])
