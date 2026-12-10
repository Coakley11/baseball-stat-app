"""Announcements and private messages sent while something else is saved in the same room (cloud store)."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import live_draft_chat as chat  # noqa: E402
import test_shared_room_concurrent_writes as base  # noqa: E402

CODE = base.CODE


class ChatRaceTests(base._RoomCase):
    def setUp(self) -> None:
        super().setUp()
        d = self.store.load(CODE)
        d["commissioner_participant_id"] = d["host_participant_id"] = "host"
        d["participants"] = {p: {"assigned_team": t, "display_name": p.title()} for p, t in
                             (("host", "A"), ("guest", "B"), ("third", "C"))}
        self.store.save(d)
        for target in ("draft_room_shared_state.get_shared_room_store",):
            p = mock.patch(target, return_value=self.store)
            p.start()
            self.addCleanup(p.stop)

    def _as(self, who, fn, *args, **kwargs):
        with mock.patch.object(chat, "_active_room_code", return_value=CODE), \
                mock.patch.object(chat, "_is_authenticated_league_session", return_value=True), \
                mock.patch.object(chat, "_resolve_author", return_value=(who, who.title(), "A")), \
                mock.patch.object(chat, "_viewer_participant_id", return_value=who), \
                mock.patch.object(chat, "is_chat_commissioner", return_value=who == "host"):
            return fn({"draft_room_participant_id": who, "active_shared_draft_room_code": CODE}, *args, **kwargs)

    def _messages(self):
        return self.store.load(CODE)["chat"]["messages"]

    def test_an_announcement_and_a_message_at_once_are_both_kept_once(self) -> None:
        self.table.before_patch.append(lambda: self.assertTrue(
            self._as("guest", chat.append_live_draft_chat_message, "from the guest")[0]))
        self.assertTrue(self._as("host", chat.post_announcement, "Draft in five minutes")[0])
        self.assertCountEqual([m["text"] for m in self._messages()], ["from the guest", "Draft in five minutes"])
        self.assertEqual(self.store.load(CODE)["room"]["status"], "in_progress")

    def test_a_guest_cannot_announce(self) -> None:
        self.assertFalse(self._as("guest", chat.post_announcement, "I am in charge")[0])
        self.assertEqual(self._messages(), [])

    def test_a_private_message_survives_a_presence_update_and_stays_private(self) -> None:
        def heartbeat():
            d = self.store.load(CODE)
            d["joined_participants"] = {"third": {"user_id": "third", "team_name": "C", "last_seen_at": "now"}}
            self.assertTrue(self.store.save_if_revision(d, expected_revision=d["revision"])[0])

        self.table.before_patch.append(heartbeat)
        ok, err = self._as("host", chat.append_direct_message, recipient_participant_id="guest", text="just us")
        self.assertTrue(ok, err)
        (message,) = self._messages()
        self.assertIn("third", self.store.load(CODE)["joined_participants"])
        self.assertEqual([p for p in ("host", "guest", "third") if chat.participant_may_view_message(message, p)],
                         ["host", "guest"])

    def test_a_message_and_a_pick_at_once_leave_board_and_turn_right(self) -> None:
        self.table.before_patch.append(self._pick)
        self.assertTrue(self._as("host", chat.post_announcement, "Nice pick")[0])
        self.assertEqual([m["text"] for m in self._messages()], ["Nice pick"])
        self.assertEqual(self.store.load(CODE)["room"]["current_pick_index"], 1)


if __name__ == "__main__":
    unittest.main()
