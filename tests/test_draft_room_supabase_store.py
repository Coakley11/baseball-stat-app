"""Tests for Supabase shared draft room backend (PR 4)."""

from __future__ import annotations

import unittest
from unittest.mock import patch
from draft_room_shared_state import sanitize_shared_room_document, shared_room_document
from draft_room_supabase_store import (
    SupabaseSharedRoomStore,
    document_to_row,
    row_to_document,
)


def _sample_document(*, revision: int = 1) -> dict:
    return shared_room_document(
        room_code="ABC123",
        host_participant_id="host-user",
        live_room={
            "draft_room_id": "ROOM1",
            "status": "in_progress",
            "config": {"num_teams": 2},
            "teams": ["Team 1", "Team 2"],
            "rosters": {"Team 1": [], "Team 2": []},
            "draft_board": [],
            "pool_records": [],
            "pool_columns": [],
        },
        revision=revision,
    )


class SharedRoomSanitizeTests(unittest.TestCase):
    def test_strips_private_participant_fields(self) -> None:
        doc = _sample_document()
        doc["queue"] = ["Aaron Judge"]
        doc["notes"] = "secret"
        doc["participants"] = {
            "u1": {
                "assigned_team": "Team 1",
                "display_name": "Host",
                "joined_at": "2026-01-01T00:00:00+00:00",
                "workflow": {"queue": ["Aaron Judge"]},
            }
        }
        cleaned = sanitize_shared_room_document(doc)
        self.assertNotIn("queue", cleaned)
        self.assertNotIn("notes", cleaned)
        self.assertNotIn("workflow", cleaned["participants"]["u1"])


class SupabaseSharedRoomStoreTests(unittest.TestCase):
    def test_row_round_trip(self) -> None:
        doc = _sample_document(revision=3)
        row = document_to_row(doc)
        self.assertEqual(row["room_code"], "ABC123")
        self.assertEqual(row["revision"], 3)
        back = row_to_document(row)
        self.assertIsNotNone(back)
        assert back is not None
        self.assertEqual(back["room_code"], "ABC123")
        self.assertEqual(back["revision"], 3)

    def test_save_if_revision_conflict_returns_current(self) -> None:
        store = SupabaseSharedRoomStore()
        doc = _sample_document(revision=2)
        current_row = document_to_row(_sample_document(revision=2))

        with patch("draft_room_supabase_store._request") as mock_request:
            mock_request.side_effect = [
                [{"room_code": "ABC123", "revision": 2, "status": "", "updated_at": ""}],  # head
                [current_row],  # full load on conflict
            ]
            ok, saved = store.save_if_revision(doc, expected_revision=1)
        self.assertFalse(ok)
        self.assertIsNotNone(saved)
        assert saved is not None
        self.assertEqual(saved["revision"], 2)

    def test_save_if_revision_success(self) -> None:
        store = SupabaseSharedRoomStore()
        doc = _sample_document(revision=1)
        doc["chat"] = {"messages": [], "chat_revision": 1}

        with patch("draft_room_supabase_store._request") as mock_request:
            mock_request.side_effect = [
                [{"room_code": "ABC123", "revision": 1, "status": "", "updated_at": "", "chat_revision": 1}],  # head
                [{"room_code": "ABC123"}],  # PATCH matched the row (only the key comes back)
            ]
            ok, saved = store.save_if_revision(doc, expected_revision=1)
        self.assertTrue(ok)
        self.assertIsNotNone(saved)
        assert saved is not None
        self.assertEqual(saved["revision"], 1)
        patch_call = mock_request.call_args_list[1]
        self.assertEqual(patch_call.kwargs.get("prefer"), "return=representation")
        self.assertEqual(patch_call.kwargs["params"]["select"], "room_code")  # never the room body
        self.assertEqual(patch_call.kwargs["params"]["shared_room_json->chat->>chat_revision"], "eq.1")

    def test_save_if_revision_patch_matching_no_row_is_a_conflict(self) -> None:
        """Audit 2026-11-30: an empty PATCH result used to count as saved, so a chat message
        written while another client's write landed was reported sent and silently lost."""
        store = SupabaseSharedRoomStore()
        doc = _sample_document(revision=1)
        doc["chat"] = {"messages": [{"id": "m1", "text": "hi"}], "chat_revision": 2}
        stored = document_to_row(_sample_document(revision=1))
        with patch("draft_room_supabase_store._request") as mock_request:
            mock_request.side_effect = [
                [{"room_code": "ABC123", "revision": 1, "status": "", "updated_at": "", "chat_revision": 1}],
                [],          # PATCH matched nothing (someone wrote in between)
                [stored],    # reload for the caller
            ]
            ok, current = store.save_if_revision(doc, expected_revision=1, expected_chat_revision=1)
        self.assertFalse(ok)
        self.assertIsNotNone(current)

    def test_chat_writer_conflicts_when_chat_moved_on(self) -> None:
        store = SupabaseSharedRoomStore()
        doc = _sample_document(revision=1)
        doc["chat"] = {"messages": [], "chat_revision": 2}
        stored = document_to_row(_sample_document(revision=1))
        with patch("draft_room_supabase_store._request") as mock_request:
            mock_request.side_effect = [
                [{"room_code": "ABC123", "revision": 1, "status": "", "updated_at": "", "chat_revision": 5}],
                [stored],
            ]
            ok, _ = store.save_if_revision(doc, expected_revision=1, expected_chat_revision=1)
        self.assertFalse(ok)
        self.assertEqual([c.args[0] for c in mock_request.call_args_list], ["GET", "GET"])  # no PATCH sent

    def test_board_writer_with_stale_chat_merges_the_stored_chat(self) -> None:
        """A pick commit holding a soft-cached room must not wipe messages posted since."""
        store = SupabaseSharedRoomStore()
        stale = _sample_document(revision=2)
        stale["chat"] = {"messages": [{"id": "old", "text": "old"}], "chat_revision": 1}
        newer = _sample_document(revision=1)
        newer["chat"] = {"messages": [{"id": "old", "text": "old"}, {"id": "new", "text": "new"}], "chat_revision": 2}
        with patch("draft_room_supabase_store._request") as mock_request:
            mock_request.side_effect = [
                [{"room_code": "ABC123", "revision": 1, "status": "", "updated_at": "", "chat_revision": 2}],
                [document_to_row(newer)],      # full load because the stored chat is newer
                [{"room_code": "ABC123"}],     # PATCH
            ]
            ok, saved = store.save_if_revision(stale, expected_revision=1)
        self.assertTrue(ok)
        assert saved is not None
        self.assertEqual([m["id"] for m in saved["chat"]["messages"]], ["old", "new"])
        self.assertEqual(saved["revision"], 2)  # the board change still lands
        body = mock_request.call_args_list[2].kwargs["json_body"]["shared_room_json"]
        self.assertEqual(len(body["chat"]["messages"]), 2)

    def test_board_writer_retries_itself_when_a_chat_write_lands_mid_save(self) -> None:
        store = SupabaseSharedRoomStore()
        doc = _sample_document(revision=2)
        doc["chat"] = {"messages": [], "chat_revision": 1}
        newer = _sample_document(revision=1)
        newer["chat"] = {"messages": [{"id": "new", "text": "new"}], "chat_revision": 2}
        with patch("draft_room_supabase_store._request") as mock_request:
            mock_request.side_effect = [
                [{"room_code": "ABC123", "revision": 1, "status": "", "updated_at": "", "chat_revision": 1}],
                [],                                  # PATCH lost the race to a chat write
                [{"room_code": "ABC123", "revision": 1, "status": "", "updated_at": "", "chat_revision": 2}],
                [document_to_row(newer)],
                [{"room_code": "ABC123"}],
            ]
            ok, saved = store.save_if_revision(doc, expected_revision=1)
        self.assertTrue(ok)
        assert saved is not None
        self.assertEqual([m["id"] for m in saved["chat"]["messages"]], ["new"])

    def test_exists_and_load(self) -> None:
        store = SupabaseSharedRoomStore()
        row = document_to_row(_sample_document())
        with patch("draft_room_supabase_store._request") as mock_request:
            mock_request.return_value = [{"room_code": "ABC123"}]
            self.assertTrue(store.exists("ABC123"))
            mock_request.return_value = [row]
            loaded = store.load("ABC123")
        self.assertIsNotNone(loaded)
        assert loaded is not None
        self.assertEqual(loaded["room_code"], "ABC123")


    def test_backend_factory_prefers_local_when_forced(self) -> None:
        import os
        from draft_room_shared_state import get_local_shared_room_store, reset_shared_room_store_for_tests, shared_room_backend_name

        with patch.dict(os.environ, {"BASEBALL_SHARED_DRAFT_ROOM_BACKEND": "local"}, clear=False):
            reset_shared_room_store_for_tests(None)
            self.assertEqual(shared_room_backend_name(), "local_file")
            from draft_room_shared_state import get_shared_room_store

            store = get_shared_room_store()
            self.assertIsInstance(store, type(get_local_shared_room_store()))
        reset_shared_room_store_for_tests(None)


if __name__ == "__main__":
    unittest.main()
