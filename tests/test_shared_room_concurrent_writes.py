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


class ConcurrentWriteTests(unittest.TestCase):
    def setUp(self) -> None:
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


WRITER = next(n for n, f in vars(chat).items() if callable(f) and getattr(f, "__module__", "") == chat.__name__
              and "mutator" in getattr(getattr(f, "__code__", None), "co_varnames", ())[:2])


if __name__ == "__main__":
    unittest.main()
