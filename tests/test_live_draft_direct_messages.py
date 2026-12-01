"""Direct private messages (Part 6): only the sender and the chosen recipient ever see one.

Visibility is decided in the server process by participant id (``participant_may_view_message``)
before a transcript is drawn or cached, so a third manager's browser never receives the text.
Three managers: host (A), guest B, guest C.
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

import live_draft_chat as chat
import live_draft_chat_ui as chat_ui
from draft_room_shared_state import LocalFileSharedRoomStore, shared_room_document

CODE = "DMROOM"
PIDS = {"A": "user:aaa", "B": "user:bbb", "C": "user:ccc"}


def _seed(store: LocalFileSharedRoomStore) -> None:
    doc = shared_room_document(
        room_code=CODE,
        host_participant_id=PIDS["A"],
        live_room={"draft_room_id": "R1", "status": "in_progress", "config": {"num_teams": 3},
                   "teams": ["Aces", "Bats", "Cards"], "rosters": {"Aces": [], "Bats": [], "Cards": []},
                   "draft_board": [], "pool_records": [], "pool_columns": []},
        revision=2,
    )
    doc["participants"] = {
        PIDS["A"]: {"assigned_team": "Aces", "display_name": "alice@example.com"},
        PIDS["B"]: {"assigned_team": "Bats", "display_name": "bob@example.com"},
        PIDS["C"]: {"assigned_team": "Cards", "display_name": "cara@example.com"},
    }
    doc["chat"] = {"messages": [], "chat_revision": 1}
    store.save(doc)


class DirectMessageTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.store = LocalFileSharedRoomStore(Path(self._tmp.name))
        _seed(self.store)
        self.patches = [
            mock.patch("draft_room_shared_state.get_shared_room_store", return_value=self.store),
            mock.patch("draft_room_shared_state.load_shared_room", side_effect=lambda code: self.store.load(code)),
            mock.patch.object(chat, "_active_room_code", return_value=CODE),
            mock.patch.object(chat, "_is_authenticated_league_session", return_value=True),
            mock.patch.object(chat, "_league_and_draft_ids", return_value=("league:room-DMROOM", "R1")),
            mock.patch.object(chat, "_room_generation", return_value=1),
            mock.patch.object(chat, "canonical_chat_scope", return_value="room:DMROOM"),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self) -> None:
        for p in reversed(self.patches):
            p.stop()
        self._tmp.cleanup()

    def _as(self, who: str):
        pid = PIDS[who]
        team = {"A": "Aces", "B": "Bats", "C": "Cards"}[who]
        return mock.patch.multiple(
            chat,
            _resolve_author=mock.Mock(return_value=(pid, who.lower(), team)),
            _viewer_participant_id=mock.Mock(return_value=pid),
        )

    def _visible(self, who: str) -> list[dict]:
        stored = chat.normalize_chat_payload(self.store.load(CODE)["chat"])
        return chat.filter_messages_for_participant(stored["messages"], PIDS[who])

    def test_only_sender_and_recipient_see_it(self) -> None:
        with self._as("A"):
            ok, err = chat.append_direct_message({}, recipient_participant_id=PIDS["B"], text="Trade Soto?")
        self.assertTrue(ok, err)
        with self._as("C"):
            chat.append_live_draft_chat_message({}, "Public hello")
        texts = lambda who: [m["text"] for m in self._visible(who)]  # noqa: E731
        self.assertIn("Trade Soto?", texts("A"))
        self.assertIn("Trade Soto?", texts("B"))
        self.assertNotIn("Trade Soto?", texts("C"))
        self.assertIn("Public hello", texts("C"))
        dm = next(m for m in self._visible("B") if m["text"] == "Trade Soto?")
        self.assertEqual(dm["message_type"], chat.MSG_TYPE_DIRECT)
        self.assertEqual(dm["visibility"], chat.VISIBILITY_PRIVATE)
        self.assertEqual(chat.direct_message_label(dm, PIDS["B"]), "Private message from a")

    def test_viewer_cache_never_holds_others_private_messages(self) -> None:
        with self._as("A"):
            chat.append_direct_message({}, recipient_participant_id=PIDS["B"], text="secret plan")
        session: dict = {}
        with self._as("C"), mock.patch.object(chat, "_load_chat_sidecar_document",
                                              side_effect=lambda s, c: self.store.load(c)):
            chat.refresh_live_draft_chat_if_newer(session)
        cached = session[chat.CHAT_SESSION_CACHE_KEY]["chat"]["messages"]
        self.assertFalse(any(m.get("text") == "secret plan" for m in cached))

    def test_refuses_self_unknown_and_non_member_recipients(self) -> None:
        with self._as("A"):
            self.assertFalse(chat.append_direct_message({}, recipient_participant_id=PIDS["A"], text="me")[0])
            self.assertFalse(chat.append_direct_message({}, recipient_participant_id="user:zzz", text="x")[0])
            self.assertFalse(chat.append_direct_message({}, recipient_participant_id="", text="x")[0])
        with mock.patch.multiple(chat, _resolve_author=mock.Mock(return_value=("user:outsider", "o", "")),
                                 _viewer_participant_id=mock.Mock(return_value="user:outsider")):
            ok, err = chat.append_direct_message({}, recipient_participant_id=PIDS["B"], text="hi")
        self.assertFalse(ok)
        self.assertIn("not a participant", err)
        self.assertEqual(self.store.load(CODE)["chat"]["messages"], [])

    def test_a_retried_send_posts_once(self) -> None:
        with self._as("A"):
            chat.append_direct_message({}, recipient_participant_id=PIDS["B"], text="once", client_message_id="c1")
            chat.append_direct_message({}, recipient_participant_id=PIDS["B"], text="once", client_message_id="c1")
        self.assertEqual(len(self.store.load(CODE)["chat"]["messages"]), 1)

    def test_recipient_picker_lists_other_managers_without_emails(self) -> None:
        session = {chat.CHAT_STATUS_DOC_KEY: {"room_code": CODE, "participants": self.store.load(CODE)["participants"],
                                              "host_participant_id": PIDS["A"]}}
        with self._as("A"):
            recipients = chat.direct_message_recipients(session)
        self.assertEqual([pid for pid, _ in recipients], [PIDS["B"], PIDS["C"]])
        self.assertFalse(any("@" in label for _, label in recipients))
        self.assertIn("Bats", recipients[0][1])

    def test_only_the_commissioner_can_announce(self) -> None:
        with self._as("B"), mock.patch.object(chat, "is_chat_commissioner", return_value=False):
            ok, err = chat.post_announcement({}, "I'm the boss now")
            self.assertFalse(ok)
            self.assertIn("Only the commissioner", err)
            # The composer's flag can't get around it either.
            ok, _ = chat_ui.post_chat_message({chat_ui.CHAT_ANNOUNCE_KEY: True}, "sneaky")
            self.assertFalse(ok)
            # Nor an unknown message type.
            self.assertFalse(chat.append_live_draft_chat_message({}, "x", message_type="admin")[0])
        with self._as("A"), mock.patch.object(chat, "is_chat_commissioner", return_value=True):
            ok, err = chat.post_announcement({}, "Draft at 8 PM sharp")
        self.assertTrue(ok, err)
        stored = chat.normalize_chat_payload(self.store.load(CODE)["chat"])
        self.assertEqual([m["text"] for m in stored["messages"]], ["Draft at 8 PM sharp"])
        self.assertEqual(chat.latest_announcement(stored)["text"], "Draft at 8 PM sharp")
        self.assertIn("Draft at 8 PM sharp", [m["text"] for m in self._visible("C")])  # public

    def test_composer_routes_to_direct_message_when_a_recipient_is_chosen(self) -> None:
        session = {chat_ui.CHAT_DM_TARGET_KEY: PIDS["C"]}
        with self._as("B"):
            ok, err = chat_ui.post_chat_message(session, "psst")
        self.assertTrue(ok, err)
        self.assertEqual([m["text"] for m in self._visible("C")], ["psst"])
        self.assertEqual(self._visible("A"), [])


if __name__ == "__main__":
    unittest.main()
