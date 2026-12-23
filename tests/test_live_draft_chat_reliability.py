"""Live Draft chat reliability (audit 2026-11-30).

* two senders who loaded the same chat can't overwrite each other (an exact save; fix/shared-room-lost-writes);
* a board/presence writer with a stale room keeps messages posted since (store tests cover Supabase);
* the poll reads the tiny head first and downloads the chat only when it changed;
* a failed send keeps the typed text.
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

import live_draft_chat as chat
import live_draft_chat_ui as chat_ui
from draft_room_shared_state import LocalFileSharedRoomStore, shared_room_document


def _room(store: LocalFileSharedRoomStore, code: str = "CHAT01") -> dict:
    doc = shared_room_document(
        room_code=code,
        host_participant_id="host",
        live_room={"draft_room_id": "R1", "status": "in_progress", "config": {"num_teams": 2},
                   "teams": ["A", "B"], "rosters": {"A": [], "B": []}, "draft_board": [],
                   "pool_records": [], "pool_columns": []},
        revision=3,
    )
    doc["chat"] = {"messages": [], "chat_revision": 4}
    return store.save(doc)


class ChatCasTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.store = LocalFileSharedRoomStore(Path(self._tmp.name))
        _room(self.store)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _with_message(self, doc: dict, mid: str) -> dict:
        out = dict(doc)
        c = dict(doc["chat"])
        c["messages"] = list(c["messages"]) + [{"id": mid, "text": mid}]
        c["chat_revision"] = int(c["chat_revision"]) + 1
        out["chat"] = c
        return out

    def test_second_sender_on_the_same_chat_is_refused_then_retries_cleanly(self) -> None:
        a = self.store.load("CHAT01")
        b = self.store.load("CHAT01")
        ok_a, _ = self.store.save_if_revision(self._with_message(a, "from-a"), expected_revision=3,
                                              exact=True)
        ok_b, current = self.store.save_if_revision(self._with_message(b, "from-b"), expected_revision=3,
                                                    exact=True)
        self.assertTrue(ok_a)
        self.assertFalse(ok_b)  # used to succeed and erase "from-a"
        # The sender re-applies on the fresh room (what _mutate_chat does).
        ok_b2, _ = self.store.save_if_revision(self._with_message(current, "from-b"), expected_revision=3,
                                               exact=True)
        self.assertTrue(ok_b2)
        ids = [m["id"] for m in self.store.load("CHAT01")["chat"]["messages"]]
        self.assertEqual(ids, ["from-a", "from-b"])

    def test_board_writer_without_chat_expectation_keeps_newer_chat(self) -> None:
        stale = self.store.load("CHAT01")
        fresh = self.store.load("CHAT01")
        self.store.save_if_revision(self._with_message(fresh, "posted"), expected_revision=3, exact=True)
        stale = dict(stale, revision=4)  # a pick commit from the soft cache
        ok, saved = self.store.save_if_revision(stale, expected_revision=3)
        self.assertTrue(ok)
        self.assertEqual([m["id"] for m in self.store.load("CHAT01")["chat"]["messages"]], ["posted"])

    def test_mutate_chat_saves_exactly_the_copy_it_changed(self) -> None:
        session = {}
        seen = {}

        def save_if_revision(doc, *, expected_revision, exact=False):
            seen.update(exact=exact, revision=expected_revision)
            return True, doc

        store = mock.Mock()
        store.load.return_value = self.store.load("CHAT01")
        store.save_if_revision.side_effect = save_if_revision
        with mock.patch.object(chat, "_active_room_code", return_value="CHAT01"), \
                mock.patch("draft_room_shared_state.get_shared_room_store", return_value=store):
            ok, _ = chat._mutate_chat(session, lambda c: (True, "", {**c, "chat_revision": int(c["chat_revision"]) + 1}))
        self.assertTrue(ok)
        self.assertEqual(seen, {"exact": True, "revision": 3})


class ChatProbeTests(unittest.TestCase):
    def _session(self, rev: int) -> dict:
        return {chat.CHAT_SESSION_CACHE_KEY: {"room_code": "CHAT01", "chat": {"messages": [], "chat_revision": rev}},
                chat.CHAT_PROBE_KEY: {"room_code": "CHAT01", "full_at": __import__("time").monotonic()}}

    def _store(self, head_rev):
        store = mock.Mock()
        store.load_head.return_value = {"revision": 3, "chat_revision": head_rev}
        store.load_head_recent = store.load_head  # polls read the head through load_head_recent when the store has it
        return store

    def test_unchanged_chat_skips_the_download(self) -> None:
        store = self._store(4)
        with mock.patch.object(chat, "_active_room_code", return_value="CHAT01"), \
                mock.patch("draft_room_shared_state.get_shared_room_store", return_value=store), \
                mock.patch.object(chat, "_load_chat_sidecar_document") as sidecar:
            self.assertFalse(chat.refresh_live_draft_chat_if_newer(self._session(4)))
        sidecar.assert_not_called()

    def test_new_chat_downloads(self) -> None:
        store = self._store(5)
        with mock.patch.object(chat, "_active_room_code", return_value="CHAT01"), \
                mock.patch("draft_room_shared_state.get_shared_room_store", return_value=store), \
                mock.patch.object(chat, "_load_chat_sidecar_document", return_value=None) as sidecar:
            chat.refresh_live_draft_chat_if_newer(self._session(4))
        sidecar.assert_called_once()

    def test_quiet_chat_still_refreshes_membership_every_30s(self) -> None:
        s = self._session(4)
        s[chat.CHAT_PROBE_KEY]["full_at"] -= chat.CHAT_FULL_REFRESH_SEC + 1
        with mock.patch.object(chat, "_active_room_code", return_value="CHAT01"), \
                mock.patch("draft_room_shared_state.get_shared_room_store", return_value=self._store(4)), \
                mock.patch.object(chat, "_load_chat_sidecar_document", return_value=None) as sidecar:
            chat.refresh_live_draft_chat_if_newer(s)
        sidecar.assert_called_once()

    def test_store_without_head_chat_revision_always_downloads(self) -> None:
        store = mock.Mock()
        store.load_head.return_value = {"revision": 3}
        with mock.patch.object(chat, "_active_room_code", return_value="CHAT01"), \
                mock.patch("draft_room_shared_state.get_shared_room_store", return_value=store), \
                mock.patch.object(chat, "_load_chat_sidecar_document", return_value=None) as sidecar:
            chat.refresh_live_draft_chat_if_newer(self._session(4))
        sidecar.assert_called_once()

    def test_local_store_head_reports_chat_revision(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = LocalFileSharedRoomStore(Path(tmp))
            _room(store)
            self.assertEqual(store.load_head("CHAT01")["chat_revision"], 4)


class UnsentTextTests(unittest.TestCase):
    def test_failed_send_keeps_the_text_and_success_clears_it(self) -> None:
        session: dict = {}
        with mock.patch.object(chat_ui, "post_chat_message", return_value=(False, "Chat not saved — try again.")):
            self.assertFalse(chat_ui._post_message(None, session, "trade talk later?"))
        self.assertEqual(session[chat_ui.CHAT_UNSENT_KEY], "trade talk later?")
        with mock.patch.object(chat_ui, "post_chat_message", return_value=(True, "")):
            self.assertTrue(chat_ui._post_message(None, session, "trade talk later?"))
        self.assertNotIn(chat_ui.CHAT_UNSENT_KEY, session)


if __name__ == "__main__":
    unittest.main()
