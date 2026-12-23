"""Step A: Pause/Resume in a shared room refreshes only its own section and defers the full saved state; chat sends are
idempotent and keep the typed text until the message is stored."""

from __future__ import annotations

import time
import unittest
from unittest import mock

import live_draft_state as lds
from draft_room_context import create_and_host_shared_room, join_shared_draft_room, sync_shared_draft_room
from draft_room_shared_state import (
    ACTIVE_SHARED_ROOM_CODE_KEY,
    SHARED_ROOM_META_KEY,
    bump_revision,
    invalidate_shared_room_document_cache,
    shared_document_room_blob,
)
from live_draft_chat import append_live_draft_chat_message, load_live_draft_chat
from live_draft_chat_ui import CHAT_PUBLIC_CLIENT_ID_KEY, post_chat_message
from live_draft_state import LIVE_DRAFT_ROOM_KEY
from tests.test_live_draft_chat_timer_sync_fix import (
    ChatPostNoFragmentRerunTests,
    TimerZeroAndRevisionSyncTests,
    _room,
)


class DeferredFullSaveTests(unittest.TestCase):
    def test_deferred_commit_writes_the_room_but_not_the_full_state(self) -> None:
        session: dict = {}
        room = _room(status="paused")
        with mock.patch("baseball_persistent_state.force_save_baseball_state") as save:
            trace = lds.commit_live_draft_room(mock.MagicMock(session_state=session), session, room,
                                               reason="pause_draft", defer_full_save=True)
            save.assert_not_called()
        self.assertTrue(trace["deferred"])
        self.assertEqual(str((session.get(LIVE_DRAFT_ROOM_KEY) or {}).get("status")), "paused")
        self.assertTrue(session.get(lds.DEFERRED_FULL_SAVE_KEY))

    def test_the_next_section_refresh_writes_it_once(self) -> None:
        session: dict = {lds.DEFERRED_FULL_SAVE_KEY: {"save_reason": "live_draft_pick", "reason": "pause_draft"}}
        st = mock.MagicMock(session_state=session)
        with mock.patch("baseball_persistent_state.force_save_baseball_state", return_value=True) as save:
            self.assertTrue(lds.flush_deferred_live_draft_save(st, session))
            self.assertFalse(lds.flush_deferred_live_draft_save(st, session))
        self.assertEqual(save.call_count, 1)
        self.assertNotIn(lds.DEFERRED_FULL_SAVE_KEY, session)

    def test_a_page_run_autosave_writes_a_pending_deferred_save(self) -> None:
        import baseball_persistent_state as bps

        session: dict = {lds.DEFERRED_FULL_SAVE_KEY: {"save_reason": "live_draft_pick"}}
        st = mock.MagicMock(session_state=session)
        with mock.patch.object(bps, "force_save_baseball_state", return_value=True) as save, \
                mock.patch.object(bps, "autosave_if_changed"):
            bps.autosave_baseball_state(st)
        self.assertEqual(save.call_count, 1)

    def test_without_deferral_the_full_save_runs_in_the_click_as_before(self) -> None:
        session: dict = {}
        with mock.patch("baseball_persistent_state.force_save_baseball_state", return_value=True) as save:
            lds.commit_live_draft_room(mock.MagicMock(session_state=session), session, _room(), reason="pause_draft")
        self.assertEqual(save.call_count, 1)
        self.assertNotIn(lds.DEFERRED_FULL_SAVE_KEY, session)


class RefreshControlsOnlyTests(unittest.TestCase):
    def _call(self, session, fragment_id):
        from live_draft_control_center_ui import _refresh_controls_only

        st = mock.MagicMock()
        ctx = mock.MagicMock(fragment_ids_this_run=[fragment_id] if fragment_id else [])
        with mock.patch("streamlit.runtime.scriptrunner.get_script_run_ctx", return_value=ctx):
            out = _refresh_controls_only(st, session, {}, "pause_draft")
        return out, st

    def test_not_deferred_means_the_old_page_run(self) -> None:
        out, st = self._call({"_live_draft_last_save_trace": {"reason": "pause_draft"}}, "frag1")
        self.assertFalse(out)
        st.rerun.assert_not_called()

    def test_deferred_inside_the_section_reruns_only_the_section(self) -> None:
        session = {"_live_draft_last_save_trace": {"reason": "pause_draft", "deferred": True},
                   LIVE_DRAFT_ROOM_KEY: {"status": "paused", "current_pick_index": 3}}
        out, st = self._call(session, "frag1")
        self.assertTrue(out)
        st.rerun.assert_called_once_with(scope="fragment")
        from live_draft_poll_ui import SELF_COMMIT_REPAINT_KEY

        self.assertEqual(session.get(SELF_COMMIT_REPAINT_KEY), "paused|3")  # its own poll will not full-run for it

    def test_outside_a_section_falls_back(self) -> None:
        session = {"_live_draft_last_save_trace": {"reason": "pause_draft", "deferred": True}}
        out, st = self._call(session, "")
        self.assertFalse(out)


class ReopenAfterDeferredPauseTests(TimerZeroAndRevisionSyncTests):
    """The full saved state may still say "in progress" (the deferred save never ran: tab closed, signed out). Reopening
    must show the room as paused, because the shared room document is the authority."""

    def _paused_room_with_stale_local(self):
        code, _ = create_and_host_shared_room(self.host, _room(), store=self.store)
        join_shared_draft_room(self.guest, code, requested_team="Team B", store=self.store)
        current = self.store.load(code)
        blob = dict(shared_document_room_blob(current) or {})
        rev = int(current.get("revision") or 1)
        paused = bump_revision(current, live_room={**blob, "status": "paused", "paused_remaining_seconds": 7})
        self.store.save(paused)
        stale = {**blob, "status": "in_progress"}
        self.host[ACTIVE_SHARED_ROOM_CODE_KEY] = code
        self.host[SHARED_ROOM_META_KEY] = {"revision": rev, "room_code": code}
        self.host[LIVE_DRAFT_ROOM_KEY] = stale
        invalidate_shared_room_document_cache(self.host, code)
        return code

    def test_reopen_reads_the_paused_room(self) -> None:
        self._paused_room_with_stale_local()
        sync_shared_draft_room(self.host, force=True, store=self.store)
        self.assertEqual(str((self.host.get(LIVE_DRAFT_ROOM_KEY) or {}).get("status")), "paused")

    def test_the_regular_poll_also_corrects_it(self) -> None:
        self._paused_room_with_stale_local()
        sync_shared_draft_room(self.host, store=self.store)
        self.assertEqual(str((self.host.get(LIVE_DRAFT_ROOM_KEY) or {}).get("status")), "paused")


class ChatIdempotencyTests(ChatPostNoFragmentRerunTests):
    def _texts(self):
        return [m.get("text") for m in (load_live_draft_chat(self.daniel).get("messages") or [])
                if m.get("message_type") == "user"]

    def test_the_same_composed_message_is_stored_once(self) -> None:
        self.assertTrue(append_live_draft_chat_message(self.daniel, "hello", client_message_id="c1")[0])
        self.assertTrue(append_live_draft_chat_message(self.daniel, "hello", client_message_id="c1")[0])
        self.assertEqual(self._texts().count("hello"), 1)

    def test_a_failed_send_keeps_its_id_for_the_retry_and_a_stored_one_drops_it(self) -> None:
        with mock.patch("live_draft_chat_ui.append_live_draft_chat_message", return_value=(False, "down")):
            ok, _ = post_chat_message(self.daniel, "retry me")
        self.assertFalse(ok)
        kept = self.daniel.get(CHAT_PUBLIC_CLIENT_ID_KEY)
        self.assertTrue(kept)
        ok, _ = post_chat_message(self.daniel, "retry me")
        self.assertTrue(ok)
        self.assertNotIn(CHAT_PUBLIC_CLIENT_ID_KEY, self.daniel)
        stored = [m for m in load_live_draft_chat(self.daniel).get("messages") or [] if m.get("text") == "retry me"]
        self.assertEqual(len(stored), 1)
        self.assertEqual(stored[0].get("client_message_id"), kept)

    def test_a_repeated_press_of_one_composition_is_stored_once(self) -> None:
        self.assertTrue(post_chat_message(self.daniel, "ok", client_message_id="comp-1")[0])
        self.assertTrue(post_chat_message(self.daniel, "ok", client_message_id="comp-1")[0])  # second press, same id
        self.assertEqual(self._texts().count("ok"), 1)

    def test_the_same_text_sent_again_on_purpose_is_a_new_message(self) -> None:
        self.assertTrue(post_chat_message(self.daniel, "ok", client_message_id="comp-1")[0])
        self.assertTrue(post_chat_message(self.daniel, "ok", client_message_id="comp-2")[0])  # typed again
        texts = [m.get("text") for m in (load_live_draft_chat(self.daniel).get("messages") or [])
                 if m.get("message_type") == "user"]
        self.assertEqual(texts.count("ok"), 2)

    def test_another_manager_with_the_same_id_is_not_swallowed(self) -> None:
        self.assertTrue(append_live_draft_chat_message(self.daniel, "one", client_message_id="same")[0])
        self.assertTrue(append_live_draft_chat_message(self.coakley, "two", client_message_id="same")[0])
        # Read through the session that wrote last (the other session may still hold its 2 s cached copy).
        texts = [m.get("text") for m in (load_live_draft_chat(self.coakley).get("messages") or [])]
        self.assertEqual([t for t in texts if t in ("one", "two")], ["one", "two"])


if __name__ == "__main__":
    unittest.main()
