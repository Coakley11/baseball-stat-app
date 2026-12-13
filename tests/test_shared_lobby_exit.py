"""A waiting Shared lobby can be cancelled by its commissioner and left by a guest (QA room DUU1M5, 2026-12-10)."""

from __future__ import annotations

import copy
import inspect
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import shared_lobby_exit as lobby
from draft_room_context import create_and_host_shared_room, join_shared_draft_room
from draft_room_shared_state import LocalFileSharedRoomStore, load_shared_room
from live_draft_completion import LIFECYCLE_SETUP, SESSION_ENDED_NOTICE_KEY, resolve_live_draft_lifecycle
from live_draft_termination import GUEST_ENDED_NOTICE_KEY, handle_shared_document_terminal


def _room(draft_id: str = "LOBBYEXIT1") -> dict:
    return {
        "draft_room_id": draft_id, "status": "not_started", "teams": ["Team A", "Team B"],
        "config": {"num_teams": 2, "picks_per_team": 1, "timer_seconds": 60, "draft_setup_mode": "shared"},
        "pick_order": [{"Pick": 1, "Team": "Team A"}, {"Pick": 2, "Team": "Team B"}],
        "draft_board": [], "current_pick_index": 0, "pool": [],
    }


class LobbyExitTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = LocalFileSharedRoomStore(root=Path(tmp.name))
        for target, value in (
            ("draft_room_shared_state.get_shared_room_store", self.store),
            ("draft_room_context.get_shared_room_store", self.store),  # imported by name there
            ("draft_room_membership.shared_room_requires_auth", False),
            ("draft_room_membership.ensure_authenticated_for_shared_room", (True, "")),
            ("baseball_persistent_state.force_save_baseball_state", True),
        ):
            p = mock.patch(target, return_value=value)
            p.start()
            self.addCleanup(p.stop)
        self.archives = [{"draft_id": "done1", "draft_name": "Finished draft"}]
        self.host = self._session("host")
        self.guest = self._session("guest")
        self.code, _ = create_and_host_shared_room(self.host, _room(), host_team="Team A", store=self.store)
        join_shared_draft_room(self.guest, self.code, store=self.store)
        for s, q in ((self.host, ["Aaron Judge", "Juan Soto"]), (self.guest, ["Bobby Witt"])):
            s["active_shared_draft_room_code"] = self.code
            s["draft_queue"] = list(q)

    def _session(self, who: str) -> dict:
        return {"draft_room_participant_id": f"{who}-pid", "auth_user_id": f"{who}-auth",
                "draft_archive_teams": copy.deepcopy(self.archives)}

    def _start_draft(self) -> None:
        doc = load_shared_room(self.code)
        doc["status"] = doc["room"]["status"] = "in_progress"
        doc["revision"] = int(doc["revision"]) + 1
        self.store.save(doc)

    def test_commissioner_cancel_closes_the_room_and_frees_the_account(self) -> None:
        self.assertTrue(lobby.cancel_waiting_shared_room(self.host)["ok"])
        doc = load_shared_room(self.code)
        self.assertEqual((doc["status"], doc["termination"]), ("deleted", lobby.CANCELLED_BEFORE_START))
        self.assertFalse(doc.get("participants"))
        self.assertIsNone(self.host.get("live_draft_room"))
        self.assertFalse(self.host.get("active_shared_draft_room_code"))
        self.assertEqual(resolve_live_draft_lifecycle(self.host), LIFECYCLE_SETUP)
        self.assertEqual(self.host["draft_queue"], ["Aaron Judge", "Juan Soto"])
        self.assertEqual(self.host["draft_archive_teams"], self.archives)
        self.assertIn(self.code, self.host[SESSION_ENDED_NOTICE_KEY]["message"])

    def test_a_new_room_can_be_created_after_cancelling(self) -> None:
        lobby.cancel_waiting_shared_room(self.host)
        code2, _ = create_and_host_shared_room(self.host, _room("LOBBYEXIT2"), host_team="Team A", store=self.store)
        self.assertTrue(code2)
        self.assertNotEqual(code2, self.code)
        self.assertEqual(load_shared_room(code2)["status"], "not_started")

    def test_guest_is_released_when_the_commissioner_cancels(self) -> None:
        lobby.cancel_waiting_shared_room(self.host)
        self.assertTrue(handle_shared_document_terminal(self.guest, load_shared_room(self.code)))
        self.assertIsNone(self.guest.get("live_draft_room"))
        self.assertEqual(self.guest["draft_queue"], ["Bobby Witt"])
        self.assertIn("cancelled", self.guest[GUEST_ENDED_NOTICE_KEY]["message"])

    def test_a_guest_cannot_cancel(self) -> None:
        self.assertFalse(lobby.cancel_waiting_shared_room(self.guest)["ok"])
        self.assertEqual(load_shared_room(self.code)["status"], "not_started")
        self.assertEqual(self.guest["active_shared_draft_room_code"], self.code)

    def test_guest_leave_gives_up_only_that_seat_and_can_rejoin(self) -> None:
        self.assertTrue(lobby.leave_waiting_shared_room(self.guest)["ok"])
        doc = load_shared_room(self.code)
        self.assertEqual(doc["status"], "not_started")
        self.assertEqual(list(doc["participants"]), ["host-pid"])
        self.assertFalse(self.guest.get("active_shared_draft_room_code"))
        self.assertEqual(self.guest["draft_queue"], ["Bobby Witt"])
        self.assertEqual(self.guest["draft_archive_teams"], self.archives)
        back = self._session("guest")
        join_shared_draft_room(back, self.code, store=self.store)
        self.assertIn("guest-pid", load_shared_room(self.code)["participants"])

    def test_the_commissioner_cancels_rather_than_leaves(self) -> None:
        self.assertFalse(lobby.leave_waiting_shared_room(self.host)["ok"])
        self.assertIn("host-pid", load_shared_room(self.code)["participants"])

    def test_a_started_draft_is_never_cancelled(self) -> None:
        self._start_draft()
        before = load_shared_room(self.code)
        self.assertIn("already started", lobby.cancel_waiting_shared_room(self.host)["message"])
        self.assertEqual(load_shared_room(self.code), before)

    def test_a_start_that_lands_during_the_cancel_wins(self) -> None:
        real, calls = self.store.save_if_revision, []

        def racing(document, *, expected_revision):
            if not calls:
                calls.append(1)
                self._start_draft()
            return real(document, expected_revision=expected_revision)

        with mock.patch.object(self.store, "save_if_revision", side_effect=racing):
            self.assertFalse(lobby.cancel_waiting_shared_room(self.host)["ok"])
        self.assertEqual(load_shared_room(self.code)["status"], "in_progress")
        self.assertEqual(self.host["active_shared_draft_room_code"], self.code)

    def test_a_write_that_reports_success_but_stored_nothing_is_not_a_cancel(self) -> None:
        with mock.patch.object(self.store, "save_if_revision", side_effect=lambda d, *, expected_revision: (True, d)):
            self.assertFalse(lobby.cancel_waiting_shared_room(self.host)["ok"])
        self.assertEqual(load_shared_room(self.code)["status"], "not_started")
        self.assertEqual(self.host["active_shared_draft_room_code"], self.code)

    def test_a_cancelled_room_cannot_be_started_from_another_tab(self) -> None:
        from draft_room_context import commit_shared_room_state

        other_tab = copy.deepcopy(self.host)
        lobby.cancel_waiting_shared_room(self.host)
        before = load_shared_room(self.code)
        started = {**_room(), "status": "in_progress"}
        for revision in (None, int(before["revision"])):  # its own copy, and even knowing the newest revision
            ok, message, _ = commit_shared_room_state(other_tab, copy.deepcopy(started), expected_revision=revision,
                                                      store=self.store)
            self.assertFalse(ok)
        self.assertEqual(load_shared_room(self.code), before)

    def test_an_unreadable_room_changes_nothing(self) -> None:
        with mock.patch.object(lobby, "_load", side_effect=RuntimeError("down")):
            self.assertFalse(lobby.cancel_waiting_shared_room(self.host)["ok"])
            self.assertFalse(lobby.leave_waiting_shared_room(self.guest)["ok"])
        self.assertEqual(self.host["active_shared_draft_room_code"], self.code)
        self.assertEqual(self.guest["active_shared_draft_room_code"], self.code)


    def test_the_save_after_leaving_says_there_is_no_room(self) -> None:
        """Built by the real save, merged by the real cloud merge: a missing key would keep the old room."""
        from baseball_persistent_state import build_baseball_disk_state
        from suite_storage_supabase import _merge_full_session_preserve_richer_draft as merge

        stored = {"active_shared_draft_room_code": self.code, "draft_archive_teams": self.archives,
                  "live_draft_state": {**_room(), "room_code": self.code}, "live_draft_room": _room()}
        for who, action in ((self.guest, lobby.leave_waiting_shared_room), (self.host, lobby.cancel_waiting_shared_room)):
            saved: list[dict] = []

            def save(st, *, reason=""):
                saved.append(build_baseball_disk_state(st))
                return True

            with mock.patch("baseball_persistent_state.force_save_baseball_state", side_effect=save):
                self.assertTrue(action(who)["ok"])
            after = merge(stored, saved[-1])
            self.assertEqual((after["active_shared_draft_room_code"], after["live_draft_state"], after["live_draft_room"]),
                             ("", {}, {}))
            self.assertEqual(after["draft_archive_teams"], self.archives)
            self.assertNotIn("_shared_lobby_exit_save", who)

    def test_a_guest_released_by_the_cancel_saves_no_room_either(self) -> None:
        from baseball_persistent_state import build_baseball_disk_state
        from suite_storage_supabase import _merge_full_session_preserve_richer_draft as merge

        stored = {"active_shared_draft_room_code": self.code, "live_draft_state": {**_room(), "room_code": self.code}}
        lobby.cancel_waiting_shared_room(self.host)
        saved: list[dict] = []
        with mock.patch("baseball_persistent_state.force_save_baseball_state",
                        side_effect=lambda st, *, reason="": saved.append(build_baseball_disk_state(st))):
            handle_shared_document_terminal(self.guest, load_shared_room(self.code))
        self.assertEqual(len(saved), 1)
        after = merge(stored, saved[0])
        self.assertEqual((after["active_shared_draft_room_code"], after["live_draft_state"]), ("", {}))
        self.assertEqual(self.guest["draft_queue"], ["Bobby Witt"])

    def test_an_account_left_pointing_at_a_closed_room_is_released(self) -> None:
        stale = copy.deepcopy(self.guest)
        lobby.cancel_waiting_shared_room(self.host)
        self.assertTrue(lobby.release_unusable_room(stale))
        self.assertFalse(stale.get("active_shared_draft_room_code") or stale.get("live_draft_room"))
        self.assertEqual(stale["draft_queue"], ["Bobby Witt"])

    def test_an_account_without_a_seat_is_released_but_can_rejoin(self) -> None:
        stale = copy.deepcopy(self.guest)
        lobby.leave_waiting_shared_room(self.guest)
        self.assertTrue(lobby.release_unusable_room(stale))
        join_shared_draft_room(stale, self.code, store=self.store)
        seats = load_shared_room(self.code)["participants"].values()
        self.assertEqual(sorted(p["assigned_team"] for p in seats), ["Team A", "Team B"])

    def test_a_usable_started_or_unreadable_room_is_never_released(self) -> None:
        self.assertFalse(lobby.release_unusable_room(copy.deepcopy(self.host)))
        self.assertFalse(lobby.release_unusable_room(copy.deepcopy(self.guest)))
        stranger = {**self._session("stranger"), "active_shared_draft_room_code": self.code}
        with mock.patch.object(lobby, "_load", side_effect=RuntimeError("down")):
            self.assertFalse(lobby.release_unusable_room(stranger))
        self._start_draft()
        self.assertFalse(lobby.release_unusable_room(stranger))
        self.assertEqual(stranger["active_shared_draft_room_code"], self.code)


class _Rerun(Exception):
    pass


class _FakeSt:
    """Just enough Streamlit for the lobby's countdown and exit buttons; clicks are replayed as Streamlit does, by calling
    the button's on_click before the next run."""

    def __init__(self, session: dict) -> None:
        self.session_state = session
        self.buttons: dict[str, tuple] = {}
        self.errors: list[str] = []

    def button(self, label, *, key=None, on_click=None, args=(), **_kw):
        self.buttons[key] = (on_click, tuple(args or ()))
        return False

    def click(self, key: str) -> None:
        on_click, args = self.buttons.pop(key)
        on_click(*args)

    def columns(self, n):
        return [self] * n

    def error(self, message, **_kw):
        self.errors.append(str(message))

    def warning(self, *_a, **_kw):
        pass

    info = caption = markdown = warning

    def fragment(self, **_kw):
        return lambda fn: fn

    def rerun(self):
        raise _Rerun()


class CountdownCancelRaceTests(unittest.TestCase):
    """Browser QA 2026-12-12 (60 s countdown): Cancel room confirmed 0.7 s before zero lost to the start; the draft
    auto-picked to the end. A cancel or leave confirmed before zero must win, in every tab."""

    _session = LobbyExitTests._session
    _start_draft = LobbyExitTests._start_draft

    def setUp(self) -> None:
        """The lobby fixture, plus a stored countdown that has just reached zero."""
        import ui_confirm

        LobbyExitTests.setUp(self)
        ui_confirm._PENDING.clear()
        self.addCleanup(ui_confirm._PENDING.clear)
        doc = load_shared_room(self.code)
        doc["room"]["start_countdown"] = {"id": "cd1", "starts_at": __import__("time").time() - 0.1, "seconds": 60}
        doc["revision"] = int(doc["revision"]) + 1
        self.store.save(doc)
        p = mock.patch("live_draft_setup_ui.start_button_disabled", return_value=(False, ""))
        p.start()
        self.addCleanup(p.stop)

    def _host_flag(self, session: dict, host: bool):
        return mock.patch("live_draft_setup_ui._is_room_host", side_effect=lambda s: host if s is session else False)

    def _confirm(self, st: _FakeSt, session: dict, key: str, *, host: bool) -> None:
        """Ask, then Confirm, each a real click on what the lobby drew."""
        with self._host_flag(session, host):
            lobby.render_waiting_lobby_exit(st, session)
            st.click(f"{key}__ask_btn")
            lobby.render_waiting_lobby_exit(st, session)
            st.click(f"{key}__yes_btn")

    def _full_run(self, st: _FakeSt, session: dict, on_start, *, host: bool) -> None:
        """One page run: the lobby card (countdown) is drawn before the exit buttons, as on the page."""
        from live_draft_setup_ui import _render_start_countdown

        if not session.get("active_shared_draft_room_code"):
            return  # the lobby is gone: setup is drawn instead
        with self._host_flag(session, host):
            try:
                _render_start_countdown(st, session, load_shared_room(self.code)["room"], is_host=host,
                                        on_start=on_start)
            except _Rerun:
                return
            lobby.render_waiting_lobby_exit(st, session)

    def test_a_cancel_confirmed_before_zero_wins_over_the_start(self) -> None:
        from live_draft_setup_mode import start_prepared_shared_room

        st = _FakeSt(self.host)
        start = mock.Mock(side_effect=lambda: start_prepared_shared_room(self.host, st))
        self._confirm(st, self.host, "shared_lobby_cancel", host=True)
        self._full_run(st, self.host, start, host=True)  # the run after Confirm: the countdown is at zero
        self._full_run(st, self.host, start, host=True)
        start.assert_not_called()
        doc = load_shared_room(self.code)
        self.assertEqual((doc["status"], doc["termination"]), ("deleted", lobby.CANCELLED_BEFORE_START))
        self.assertFalse(self.host.get("active_shared_draft_room_code"))
        self.assertTrue(handle_shared_document_terminal(self.guest, doc))  # the guest is released, not drafted

    def test_a_stale_commissioner_tab_cannot_start_the_cancelled_room(self) -> None:
        from live_draft_setup_mode import start_prepared_shared_room

        stale = copy.deepcopy(self.host)
        self.assertTrue(lobby.cancel_waiting_shared_room(self.host)["ok"])
        before = load_shared_room(self.code)
        st = _FakeSt(stale)
        result = start_prepared_shared_room(stale, st)
        self.assertFalse(result["ok"])
        self.assertIn("cancelled", result["error"])
        self.assertEqual(load_shared_room(self.code), before)
        # Refused before anything local changed: this tab did not start its own copy (and save it) either.
        self.assertEqual(stale["live_draft_room"]["status"], "not_started")
        self.assertNotEqual((stale.get("live_draft_state") or {}).get("status"), "in_progress")
        # Its own countdown at zero, from its stale copy of the room: the start is refused the same way.
        stale_room = copy.deepcopy(stale["live_draft_room"])
        stale_room["start_countdown"] = {"id": "cd1", "starts_at": __import__("time").time() - 0.1, "seconds": 60}
        from live_draft_setup_ui import _render_start_countdown

        with self.assertRaises(_Rerun):
            _render_start_countdown(st, stale, stale_room, is_host=True,
                                    on_start=lambda: start_prepared_shared_room(stale, st))
        self.assertEqual(load_shared_room(self.code), before)

    def test_a_cancel_after_the_start_is_refused_and_changes_nothing(self) -> None:
        st = _FakeSt(self.host)
        with self._host_flag(self.host, True):
            lobby.render_waiting_lobby_exit(st, self.host)
            st.click("shared_lobby_cancel__ask_btn")
            lobby.render_waiting_lobby_exit(st, self.host)
        self._start_draft()  # another tab started it first
        before = load_shared_room(self.code)
        st.click("shared_lobby_cancel__yes_btn")
        self.assertEqual(load_shared_room(self.code), before)
        self.assertEqual(self.host["active_shared_draft_room_code"], self.code)
        self.assertIn("already started", lobby.take_exit_error(self.host))

    def test_a_guest_leave_confirmed_before_zero_frees_the_seat_and_the_draft_does_not_start(self) -> None:
        self._confirm(_FakeSt(self.guest), self.guest, "shared_lobby_leave", host=False)
        # Released in the click itself, before any page run reaches zero.
        self.assertEqual(list(load_shared_room(self.code)["participants"]), ["host-pid"])
        self.assertFalse(self.guest.get("active_shared_draft_room_code"))
        st, start = _FakeSt(self.host), mock.Mock()
        with mock.patch("live_draft_setup_ui.start_button_disabled",
                        side_effect=lambda s: (len(load_shared_room(self.code)["participants"]) < 2, "Waiting for Team B.")), \
                mock.patch("shared_draft_start_countdown.cancel_start_countdown", return_value=(True, "")) as cancel:
            self._full_run(st, self.host, start, host=True)
        start.assert_not_called()
        cancel.assert_called_once()
        self.assertEqual(load_shared_room(self.code)["status"], "not_started")


class LobbyPageTests(unittest.TestCase):
    def test_the_waiting_lobby_draws_the_exit_controls(self) -> None:
        src = (Path(__file__).resolve().parents[1] / "streamlit_app.py").read_text(encoding="utf-8")
        start = src.index("if is_shared_lobby(st.session_state, room=room):")
        self.assertIn("render_waiting_lobby_exit(st, st.session_state)", src[start:src.index("elif _incomplete_shared:", start)])
        self.assertIn("confirm_destructive_action", inspect.getsource(lobby.render_waiting_lobby_exit))


if __name__ == "__main__":
    unittest.main()
