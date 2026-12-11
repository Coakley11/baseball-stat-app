"""Shared pre-draft countdown (Part 8): authoritative, cancelable, refresh-safe, duplicate-Start-safe."""

from __future__ import annotations

import unittest
from unittest import mock

import shared_draft_start_countdown as cd


def _session(status: str = "not_started") -> dict:
    return {"live_draft_room": {"status": status, "teams": ["A", "B"]}}


class CountdownTests(unittest.TestCase):
    def setUp(self) -> None:
        self.commits: list[dict] = []
        self.p = [
            mock.patch.object(cd, "_is_commissioner", return_value=(True, "")),
            mock.patch.object(cd, "_commit", side_effect=lambda s, room: (self.commits.append(dict(room)) or (True, ""))),
        ]
        for p in self.p:
            p.start()

    def tearDown(self) -> None:
        for p in reversed(self.p):
            p.stop()

    def test_schedule_stores_one_authoritative_start_time(self) -> None:
        s = _session()
        ok, msg = cd.schedule_start_countdown(s, 10, now=1000.0)
        self.assertTrue(ok, msg)
        stored = s["live_draft_room"][cd.COUNTDOWN_KEY]
        self.assertEqual(stored["starts_at"], 1010.0)
        self.assertEqual(len(self.commits), 1)  # persisted for every manager
        state = cd.countdown_state(s["live_draft_room"], now=1004.0)
        self.assertAlmostEqual(state["remaining"], 6.0)
        self.assertFalse(state["expired"])

    def test_only_allowed_delays(self) -> None:
        for bad in (0, 3, 15, 120):
            self.assertFalse(cd.schedule_start_countdown(_session(), bad)[0], bad)
        for good in (5, 10, 30, 60):
            self.assertTrue(cd.schedule_start_countdown(_session(), good)[0], good)

    def test_duplicate_start_while_counting_changes_nothing(self) -> None:
        s = _session()
        cd.schedule_start_countdown(s, 30, now=1000.0)
        first = dict(s["live_draft_room"][cd.COUNTDOWN_KEY])
        ok, msg = cd.schedule_start_countdown(s, 5, now=1002.0)
        self.assertTrue(ok)
        self.assertEqual(msg, "already_scheduled")
        self.assertEqual(s["live_draft_room"][cd.COUNTDOWN_KEY], first)
        self.assertEqual(len(self.commits), 1)

    def test_non_commissioner_cannot_schedule_or_cancel(self) -> None:
        with mock.patch.object(cd, "_is_commissioner", return_value=(False, "Only the commissioner can start this shared draft.")):
            s = _session()
            ok, msg = cd.schedule_start_countdown(s, 10)
            self.assertFalse(ok)
            self.assertNotIn(cd.COUNTDOWN_KEY, s["live_draft_room"])
            s["live_draft_room"][cd.COUNTDOWN_KEY] = {"id": "x", "starts_at": 9e12, "seconds": 10}
            self.assertFalse(cd.cancel_start_countdown(s)[0])
            self.assertIn(cd.COUNTDOWN_KEY, s["live_draft_room"])
        self.assertEqual(self.commits, [])

    def test_cancel_clears_it_for_everyone(self) -> None:
        s = _session()
        cd.schedule_start_countdown(s, 60, now=1000.0)
        ok, _ = cd.cancel_start_countdown(s)
        self.assertTrue(ok)
        self.assertNotIn(cd.COUNTDOWN_KEY, s["live_draft_room"])
        self.assertNotIn(cd.COUNTDOWN_KEY, self.commits[-1])

    def test_failed_save_leaves_no_local_countdown(self) -> None:
        with mock.patch.object(cd, "_commit", return_value=(False, "Room changed — try again.")):
            s = _session()
            ok, msg = cd.schedule_start_countdown(s, 10)
        self.assertFalse(ok)
        self.assertNotIn(cd.COUNTDOWN_KEY, s["live_draft_room"])

    def test_started_room_shows_no_countdown_and_refuses_scheduling(self) -> None:
        s = _session("in_progress")
        s["live_draft_room"][cd.COUNTDOWN_KEY] = {"id": "x", "starts_at": 1.0, "seconds": 5}
        self.assertIsNone(cd.countdown_state(s["live_draft_room"], now=0.5))
        self.assertFalse(cd.schedule_start_countdown(s, 5)[0])

    def test_start_fires_once_and_only_for_the_commissioner(self) -> None:
        room = {"status": "not_started", cd.COUNTDOWN_KEY: {"id": "c1", "starts_at": 100.0, "seconds": 5}}
        host, guest = {}, {}
        self.assertFalse(cd.should_fire_start(host, room, is_host=True, now=99.0))   # not yet
        self.assertFalse(cd.should_fire_start(guest, room, is_host=False, now=101.0))  # guests never start it
        self.assertTrue(cd.should_fire_start(host, room, is_host=True, now=101.0))
        self.assertFalse(cd.should_fire_start(host, room, is_host=True, now=102.0))  # once per countdown

    def test_a_start_that_lost_a_race_is_tried_again_a_few_times_then_given_up(self) -> None:
        room = {"status": "not_started", cd.COUNTDOWN_KEY: {"id": "c1", "starts_at": 100.0, "seconds": 5}}
        host: dict = {}
        fired = [t for t in range(100, 140) if cd.should_fire_start(host, room, is_host=True, now=float(t))]
        self.assertEqual(fired, [100, 106, 112])
        self.assertFalse(cd.start_gave_up(host, room, now=113.0))
        self.assertTrue(cd.start_gave_up(host, room, now=118.0))
        started = {**room, "status": "in_progress"}
        self.assertFalse(cd.should_fire_start({}, started, is_host=True, now=120.0))  # never a second start
        self.assertFalse(cd.start_gave_up(host, started, now=120.0))

    def test_at_zero_the_draft_does_not_start_when_a_manager_has_left(self) -> None:
        from unittest import mock

        import live_draft_setup_ui as ui

        class Rerun(Exception):
            pass

        room = {"status": "not_started", cd.COUNTDOWN_KEY: {"id": "c1", "starts_at": 1.0, "seconds": 5}}
        room[cd.COUNTDOWN_KEY]["starts_at"] = __import__("time").time() - 1
        st, start, session = mock.Mock(), mock.Mock(), {}
        st.rerun.side_effect = Rerun
        with mock.patch.object(ui, "start_button_disabled", return_value=(True, "Waiting for Team C.")), \
                mock.patch.object(cd, "cancel_start_countdown", return_value=(True, "")) as cancel, \
                self.assertRaises(Rerun):
            ui._render_start_countdown(st, session, room, is_host=True, on_start=start)
        start.assert_not_called()
        cancel.assert_called_once()
        self.assertIn("Waiting for Team C.", session["_shared_start_countdown_error"])

    def test_refresh_resumes_the_same_countdown(self) -> None:
        room = {"status": "not_started", cd.COUNTDOWN_KEY: {"id": "c1", "starts_at": 100.0, "seconds": 30}}
        # A new session (after refresh) reads the stored room and fires at zero.
        self.assertEqual(cd.countdown_state(room, now=80.0)["remaining"], 20.0)
        self.assertTrue(cd.should_fire_start({}, room, is_host=True, now=100.5))

    def test_abandoned_countdown_stops_showing(self) -> None:
        room = {"status": "not_started", cd.COUNTDOWN_KEY: {"id": "c1", "starts_at": 100.0, "seconds": 5}}
        self.assertIsNone(cd.countdown_state(room, now=100.0 + cd.STALE_AFTER_SEC + 1))

    def test_real_start_clears_the_countdown(self) -> None:
        room = {"status": "in_progress", cd.COUNTDOWN_KEY: {"id": "c1"}}
        cd.clear_countdown_on_start(room)
        self.assertNotIn(cd.COUNTDOWN_KEY, room)

    def test_start_path_clears_it_in_the_same_write(self) -> None:
        from pathlib import Path

        src = Path(cd.__file__).with_name("live_draft_setup_mode.py").read_text(encoding="utf-8")
        body = src[src.index("def start_prepared_shared_room"):src.index("def setup_is_read_only")]
        self.assertLess(body.index('room["status"] = "in_progress"'), body.index("clear_countdown_on_start(room)"))
        self.assertLess(body.index("clear_countdown_on_start(room)"), body.index("commit_shared_room_state(session, room)"))

    def test_browser_display_counts_from_server_remaining_seconds(self) -> None:
        html = cd.countdown_html(12.4)
        self.assertIn("Date.now() + 12400", html)


if __name__ == "__main__":
    unittest.main()


class CountdownCheckInterval(unittest.TestCase):
    """The lobby checks once, at zero, instead of every second (lost clicks during a countdown, QA 2026-12-11)."""

    def test_once_at_zero(self) -> None:
        from live_draft_setup_ui import countdown_check_interval

        self.assertAlmostEqual(countdown_check_interval(1060.0, now=1000.0), 60.2)
        self.assertAlmostEqual(countdown_check_interval(1000.3, now=1000.0), 0.5)
        self.assertEqual(countdown_check_interval(1000.0, now=1001.0), 1.0)  # after zero: until the start takes over
        self.assertEqual(countdown_check_interval(0, now=1000.0), 1.0)
