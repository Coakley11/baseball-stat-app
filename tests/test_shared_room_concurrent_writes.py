"""Simultaneous saves to one Shared Draft room (cloud store): nothing is lost and a lost race is never "saved".

``FakeTable`` answers like PostgREST: a PATCH changes only rows matching every filter, and one that matches nothing
still succeeds — with an empty body for ``return=minimal`` and ``[]`` for ``return=representation``.
"""

from __future__ import annotations

import copy
import unittest
from unittest import mock

import draft_room_supabase_store as cloud
import live_draft_chat as chat
from draft_room_shared_state import bump_revision, shared_room_document

CODE = "ABC123"


class FakeTable:
    def __init__(self) -> None:
        self.row: dict = {}
        self.before_patch: list = []  # run once each, just before a PATCH lands (another manager's save)
        self.full_loads = 0

    def _matches(self, params: dict) -> bool:
        for key, cond in params.items():
            if key in ("select", "limit", "order"):
                continue
            value = self.row
            for part in key.replace("->>", "->").split("->"):
                value = (value or {}).get(part)
            if cond == "is.null":
                if value is not None:
                    return False
            elif str(value) != cond.removeprefix("eq."):
                return False
        return True

    def _project(self, select: str) -> dict:
        if not select or "shared_room_json," in f"{select}," and "->" not in select:
            return copy.deepcopy(self.row)
        out = {}
        for col in select.split(","):
            alias, _, path = col.partition(":") if ":" in col else (col, "", col)
            value = self.row
            for part in path.replace("->>", "->").split("->"):
                value = (value or {}).get(part)
            out[alias] = copy.deepcopy(value)
        return out

    def request(self, method, path, *, params=None, json_body=None, prefer="return=minimal", **_k):
        params = params or {}
        if method != "GET":
            cloud.forget_waiting_rooms()  # what the real _request does for every write (the fake replaces it)
        if method == "POST":
            self.row = copy.deepcopy(json_body)
            return [copy.deepcopy(self.row)]
        if method == "PATCH":
            if self.before_patch:
                self.before_patch.pop(0)()
            hit = self._matches(params)
            if hit:
                self.row.update(copy.deepcopy(json_body))
            if prefer == "return=minimal":
                return None
            return [self._project(params.get("select", ""))] if hit else []
        if "shared_room_json," in params.get("select", "") + ",":
            self.full_loads += 1
        return [self._project(params.get("select", ""))] if self._matches(params) else []


def _doc(pick: int = 0) -> dict:
    d = shared_room_document(
        room_code=CODE, host_participant_id="host", revision=1,
        live_room={"draft_room_id": "R1", "status": "in_progress", "config": {"num_teams": 2}, "teams": ["A", "B"],
                   "draft_board": [], "current_pick_index": pick},
    )
    d["chat"] = {"messages": [], "chat_revision": 1}
    return d


class _RoomCase(unittest.TestCase):
    def setUp(self) -> None:
        cloud.forget_waiting_rooms()
        self.table = FakeTable()
        p = mock.patch.object(cloud, "_request", side_effect=self.table.request)
        p.start()
        self.addCleanup(p.stop)
        self.store = cloud.SupabaseSharedRoomStore()
        self.store.save(_doc())

    def _pick(self) -> None:
        d = self.store.load(CODE)
        rev = d["revision"]
        d = bump_revision(d)
        d["room"]["current_pick_index"] = 1
        self.assertTrue(self.store.save_if_revision(d, expected_revision=rev)[0])

    def _send(self, text: str, who: str = "host") -> None:
        def add(c):
            c["messages"].append({"id": text, "participant_id": who, "text": text, "message_type": "user",
                                  "ts": "2026-12-10T12:00:00Z"})
            c["chat_revision"] = int(c.get("chat_revision") or 0) + 1
            return True, "", c

        with mock.patch.object(chat, "_active_room_code", return_value=CODE), \
                mock.patch("draft_room_shared_state.get_shared_room_store", return_value=self.store), \
                mock.patch.object(chat, "_viewer_participant_id", return_value=who):
            ok, err = getattr(chat, WRITER)({"draft_room_participant_id": who}, add)
        self.assertTrue(ok, err)

    def _texts(self) -> list[str]:
        return [m["text"] for m in self.store.load(CODE)["chat"]["messages"]]


class ConcurrentWriteTests(_RoomCase):
    def test_a_write_that_matched_no_row_is_a_conflict_not_a_success(self) -> None:
        mine = bump_revision(self.store.load(CODE))
        mine["room"]["status"] = "paused"
        self.table.before_patch.append(self._pick)
        ok, current = self.store.save_if_revision(mine, expected_revision=1)
        self.assertFalse(ok)
        self.assertEqual((current["revision"], current["room"]["current_pick_index"]), (2, 1))
        self.assertEqual(self.store.load(CODE)["room"]["status"], "in_progress")

    def test_two_messages_sent_at_once_are_both_kept(self) -> None:
        self.table.before_patch.append(lambda: self._send("from the guest", "guest"))
        self._send("from the host")
        self.assertCountEqual(self._texts(), ["from the guest", "from the host"])

    def test_a_message_sent_while_a_pick_lands_is_kept(self) -> None:
        self.table.before_patch.append(self._pick)
        self._send("nice pick")
        self.assertEqual(self._texts(), ["nice pick"])
        self.assertEqual(self.store.load(CODE)["room"]["current_pick_index"], 1)

    def test_a_pick_made_from_an_older_copy_keeps_newer_messages(self) -> None:
        older = self.store.load(CODE)
        self._send("hello")
        mine = bump_revision(older)
        mine["room"]["current_pick_index"] = 1
        self.assertTrue(self.store.save_if_revision(mine, expected_revision=1)[0])
        self.assertEqual(self._texts(), ["hello"])
        self.assertEqual(self.store.load(CODE)["room"]["current_pick_index"], 1)

    def test_a_presence_heartbeat_never_erases_a_message(self) -> None:
        beat = self.store.load(CODE)
        beat["joined_participants"] = {"guest": {"user_id": "guest", "team_name": "B", "last_seen_at": "now"}}
        self.table.before_patch.append(lambda: self._send("still here?"))
        self.assertTrue(self.store.save_if_revision(beat, expected_revision=1)[0])
        self.assertEqual(self._texts(), ["still here?"])

    def test_an_undisturbed_write_downloads_no_full_room(self) -> None:
        mine = bump_revision(self.store.load(CODE))
        before = self.table.full_loads
        self.assertTrue(self.store.save_if_revision(mine, expected_revision=1)[0])
        self.assertEqual(self.table.full_loads, before)


class IntendedActionTests(_RoomCase):
    """After a lost race the action itself still happens once, or the person is told it did not."""

    def _signed_in(self, who="host"):
        return {"draft_room_participant_id": who, "active_shared_draft_room_code": CODE}

    def _patched_chat(self):
        return (mock.patch.object(chat, "_active_room_code", return_value=CODE),
                mock.patch("draft_room_shared_state.get_shared_room_store", return_value=self.store),
                mock.patch.object(chat, "_is_authenticated_league_session", return_value=True),
                mock.patch.object(chat, "_resolve_author", return_value=("host", "Host", "A")),
                mock.patch.object(chat, "_viewer_participant_id", return_value="host"))

    def _post(self, text):
        ps = self._patched_chat()
        for p in ps:
            p.start()
        try:
            return chat.append_live_draft_chat_message(self._signed_in(), text)
        finally:
            for p in ps:
                p.stop()

    def test_a_message_whose_reply_was_lost_is_not_posted_twice(self) -> None:
        real = self.store.save_if_revision
        calls = []

        def lost_reply(*a, **k):
            out = real(*a, **k)
            if not calls:
                calls.append(1)
                raise RuntimeError("connection reset")  # it was stored; only the answer got lost
            return out

        with mock.patch.object(self.store, "save_if_revision", side_effect=lost_reply):
            ok, err = self._post("once")
        self.assertTrue(ok, err)
        self.assertEqual(self._texts(), ["once"])

    def test_a_message_that_cannot_be_saved_is_reported_and_stays_in_the_box(self) -> None:
        import live_draft_chat_ui as ui

        session = self._signed_in()
        ps = self._patched_chat()
        for p in ps:
            p.start()
            self.addCleanup(p.stop)
        with mock.patch.object(self.store, "save_if_revision", side_effect=RuntimeError("down")), \
                mock.patch.object(chat.time, "sleep"):
            self.assertFalse(ui._post_message(None, session, "please keep me"))
        self.assertTrue(session["_live_draft_chat_post_error"])
        self.assertEqual(session[ui.CHAT_UNSENT_KEY], "please keep me")
        self.assertEqual(self._texts(), [])
        self.assertTrue(ui._post_message(None, session, "please keep me"))
        self.assertNotIn(ui.CHAT_UNSENT_KEY, session)
        self.assertEqual(self._texts(), ["please keep me"])

    def test_two_managers_picking_at_once_one_wins_and_the_other_is_not_replayed(self) -> None:
        from draft_room_shared_state import commit_shared_room_pick

        base = self.store.load(CODE)
        rooms = {}
        for who, player in (("first", "Judge"), ("second", "Soto")):
            room = copy.deepcopy(base["room"])
            room.update(draft_board=[{"Pick": 1, "Team": "A", "fullName": player}], current_pick_index=1)
            rooms[who] = room
        sessions = {w: {"active_shared_draft_room_code": CODE} for w in rooms}
        self.table.before_patch.append(lambda: self.assertTrue(commit_shared_room_pick(
            sessions["first"], rooms["first"], expected_revision=1, store=self.store)[0]))
        ok, current = commit_shared_room_pick(sessions["second"], rooms["second"], expected_revision=1, store=self.store)
        self.assertFalse(ok)
        stored = self.store.load(CODE)["room"]
        self.assertEqual([p["fullName"] for p in stored["draft_board"]], ["Judge"])
        self.assertEqual((stored["current_pick_index"], current["room"]["current_pick_index"]), (1, 1))

    def test_a_guest_leaving_while_the_draft_starts_does_not_undo_the_start(self) -> None:
        import draft_room_context as ctx

        d = self.store.load(CODE)
        d["status"] = d["room"]["status"] = "not_started"
        d["participants"] = {"host": {"assigned_team": "A"}, "guest": {"assigned_team": "B"}}
        self.store.save(d)

        def start():
            fresh = self.store.load(CODE)
            rev = fresh["revision"]
            fresh = bump_revision(fresh)
            fresh["status"] = fresh["room"]["status"] = "in_progress"
            self.assertTrue(self.store.save_if_revision(fresh, expected_revision=rev)[0])

        self.table.before_patch.append(start)
        session = self._signed_in("guest")
        with mock.patch.object(ctx, "get_shared_room_store", return_value=self.store), \
                mock.patch.object(ctx, "load_shared_room", side_effect=lambda c, **_k: self.store.load(c)):
            ctx.leave_shared_draft_room(session)
        stored = self.store.load(CODE)
        self.assertEqual((stored["status"], stored["room"]["status"]), ("in_progress", "in_progress"))
        self.assertEqual(list(stored["participants"]), ["host"])

    def test_only_one_manager_takes_over_an_expired_clock(self) -> None:
        import live_draft_timer_authority as auth

        def lease(who):
            doc = self.store.load(CODE)
            doc[auth.TIMER_AUTHORITY_KEY] = {"user_id": who, "lease_expires_at": 9e9}
            return auth._save_authority_sidecar(self.store, doc, expected_revision=1)

        self.table.before_patch.append(lambda: self.assertTrue(lease("guest")[0]))
        ok, _ = lease("host")
        self.assertFalse(ok)
        self.assertEqual(self.store.load(CODE)[auth.TIMER_AUTHORITY_KEY]["user_id"], "guest")

    def test_taking_over_the_clock_survives_a_chat_message(self) -> None:
        import live_draft_timer_authority as auth

        doc = self.store.load(CODE)
        doc[auth.TIMER_AUTHORITY_KEY] = {"user_id": "host", "lease_expires_at": 9e9}
        self.table.before_patch.append(lambda: self._send("hurry up", "guest"))
        self.assertTrue(auth._save_authority_sidecar(self.store, doc, expected_revision=1)[0])
        self.assertEqual(self._texts(), ["hurry up"])


WRITER = next(n for n, f in vars(chat).items() if callable(f) and getattr(f, "__module__", "") == chat.__name__
              and "mutator" in getattr(getattr(f, "__code__", None), "co_varnames", ())[:2])


if __name__ == "__main__":
    unittest.main()
