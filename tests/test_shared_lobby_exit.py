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

    def test_an_unreadable_room_changes_nothing(self) -> None:
        with mock.patch.object(lobby, "_load", side_effect=RuntimeError("down")):
            self.assertFalse(lobby.cancel_waiting_shared_room(self.host)["ok"])
            self.assertFalse(lobby.leave_waiting_shared_room(self.guest)["ok"])
        self.assertEqual(self.host["active_shared_draft_room_code"], self.code)
        self.assertEqual(self.guest["active_shared_draft_room_code"], self.code)


class LobbyPageTests(unittest.TestCase):
    def test_the_waiting_lobby_draws_the_exit_controls(self) -> None:
        src = (Path(__file__).resolve().parents[1] / "streamlit_app.py").read_text(encoding="utf-8")
        start = src.index("if is_shared_lobby(st.session_state, room=room):")
        self.assertIn("render_waiting_lobby_exit(st, st.session_state)", src[start:src.index("elif _incomplete_shared:", start)])
        self.assertIn("confirm_destructive_action", inspect.getsource(lobby.render_waiting_lobby_exit))


if __name__ == "__main__":
    unittest.main()
