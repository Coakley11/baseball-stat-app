"""Owner QA 2026-11-29 (signed in, QA project): an ended Shared room's code leaked into a Solo Live Draft.

Browser trace: after Start Draft a workspace sync re-applied the saved ``active_shared_draft_room_code`` (an ended,
tombstoned Shared room). ``prepare_live_draft_state`` then judged the new Solo room "ended_tombstone" and removed it,
and the stale-membership repair cleared the live draft again -> Setup. The same leftover code made
``is_solo_live_draft`` False (Shared page layout mid-draft).
"""
from __future__ import annotations

import unittest

import live_draft_state as lds
from live_draft_solo_timer import is_solo_live_draft
from live_draft_stale_shared_code import (
    clear_shared_code_for_solo,
    drop_ended_shared_room_code,
    room_is_solo,
)
from live_draft_termination import TERMINATION_TOMBSTONES_KEY

ENDED = "SYICYH"


def solo_room(status: str = "in_progress", draft_id: str = "4F3609D0") -> dict:
    return {"draft_room_id": draft_id, "status": status, "config": {"draft_setup_mode": "solo", "picks_per_team": 2},
            "teams": ["Team A", "Team B"], "pick_order": ["Team A", "Team B"], "draft_board": []}


def shared_room(code: str, status: str = "in_progress") -> dict:
    return {"draft_room_id": "SHAREDID1", "status": status, "room_code": code,
            "config": {"draft_setup_mode": "shared_multiplayer", "room_code": code},
            "teams": ["Team A", "Team B"], "pick_order": ["Team A", "Team B"], "draft_board": []}


def tombstones(codes=(ENDED,), ids=()) -> dict:
    return {TERMINATION_TOMBSTONES_KEY: {"room_codes": list(codes), "draft_ids": list(ids), "room_ids": []}}


class SoloIdentityTests(unittest.TestCase):
    def test_a_solo_room_is_not_judged_ended_by_a_leftover_shared_code(self) -> None:
        session = {"active_shared_draft_room_code": ENDED, **tombstones()}
        self.assertEqual(lds._room_blocked_from_auto_restore(session, solo_room()), "")

    def test_an_ended_shared_room_is_still_blocked(self) -> None:
        session = {"active_shared_draft_room_code": ENDED, **tombstones()}
        self.assertEqual(lds._room_blocked_from_auto_restore(session, shared_room(ENDED)), "ended_tombstone")

    def test_a_tombstoned_solo_draft_id_is_still_blocked(self) -> None:
        session = tombstones(codes=(), ids=("4F3609D0",))
        self.assertEqual(lds._room_blocked_from_auto_restore(session, solo_room()), "ended_tombstone")

    def test_closed_or_deleted_solo_rooms_are_still_blocked(self) -> None:
        for status in ("closed", "ended", "deleted"):
            self.assertTrue(lds._room_blocked_from_auto_restore({}, solo_room(status=status)), status)

    def test_room_is_solo_needs_the_explicit_stamp_and_no_share_code(self) -> None:
        self.assertTrue(room_is_solo(solo_room()))
        self.assertFalse(room_is_solo(shared_room("ABC123")))
        unstamped = solo_room()
        unstamped["config"] = {"picks_per_team": 2}
        self.assertFalse(room_is_solo(unstamped))
        with_code = solo_room()
        with_code["room_code"] = "ABC123"
        self.assertFalse(room_is_solo(with_code))


class DropEndedCodeTests(unittest.TestCase):
    def test_an_ended_code_is_dropped(self) -> None:
        session = {"active_shared_draft_room_code": ENDED, "live_draft_room": solo_room(), **tombstones()}
        self.assertEqual(drop_ended_shared_room_code(session, reason="t"), ENDED)
        self.assertFalse(session.get("active_shared_draft_room_code"))

    def test_a_live_shared_rooms_code_is_kept(self) -> None:
        session = {"active_shared_draft_room_code": "LIVE01", "live_draft_room": shared_room("LIVE01"), **tombstones()}
        self.assertEqual(drop_ended_shared_room_code(session, reason="t"), "")
        self.assertEqual(session["active_shared_draft_room_code"], "LIVE01")

    def test_the_code_of_the_live_room_itself_is_left_to_the_end_handling(self) -> None:
        session = {"active_shared_draft_room_code": ENDED, "live_draft_room": shared_room(ENDED), **tombstones()}
        self.assertEqual(drop_ended_shared_room_code(session, reason="t"), "")

    def test_starting_solo_clears_any_shared_code_but_a_shared_room_never_does(self) -> None:
        session = {"active_shared_draft_room_code": "LIVE01"}
        self.assertEqual(clear_shared_code_for_solo(session, solo_room(), reason="t"), "LIVE01")
        self.assertFalse(session.get("active_shared_draft_room_code"))
        session = {"active_shared_draft_room_code": "LIVE01"}
        self.assertEqual(clear_shared_code_for_solo(session, shared_room("LIVE01"), reason="t"), "")
        self.assertEqual(session["active_shared_draft_room_code"], "LIVE01")


class MembershipRepairTests(unittest.TestCase):
    def test_the_stale_repair_keeps_an_unrelated_solo_draft(self) -> None:
        from shared_room_membership_gate import clear_stale_shared_room_local_state

        room = solo_room()
        session = {"active_shared_draft_room_code": ENDED, "live_draft_room": room,
                   "live_draft_state": dict(room), "draft_room_shared_meta": {"x": 1}}
        diag = clear_stale_shared_room_local_state(session, reason="test")
        self.assertIs(session.get("live_draft_room"), room)
        self.assertIn("live_draft_state", session)
        self.assertNotIn("active_shared_draft_room_code", session)
        self.assertNotIn("draft_room_shared_meta", session)
        self.assertTrue(diag["kept_unrelated_live_draft"])

    def test_the_stale_repair_still_clears_the_stale_shared_room_itself(self) -> None:
        from shared_room_membership_gate import clear_stale_shared_room_local_state

        session = {"active_shared_draft_room_code": ENDED, "live_draft_room": shared_room(ENDED)}
        diag = clear_stale_shared_room_local_state(session, reason="test")
        self.assertFalse(isinstance(session.get("live_draft_room"), dict))
        self.assertFalse(diag["kept_unrelated_live_draft"])


class LayoutTests(unittest.TestCase):
    def test_a_solo_draft_stays_solo_with_a_leftover_shared_code(self) -> None:
        session = {"active_shared_draft_room_code": ENDED}
        self.assertTrue(is_solo_live_draft(session, solo_room()))

    def test_a_shared_room_is_still_not_solo(self) -> None:
        session = {"active_shared_draft_room_code": "LIVE01"}
        self.assertFalse(is_solo_live_draft(session, shared_room("LIVE01")))


class PrepareKeepsTheSoloDraftTests(unittest.TestCase):
    def test_prepare_live_draft_state_keeps_a_solo_draft_with_an_ended_shared_code(self) -> None:
        room = solo_room()
        session = {"active_shared_draft_room_code": ENDED, "live_draft_room": room, **tombstones()}
        lds.prepare_live_draft_state(session)
        self.assertNotEqual(str(session.get("_live_draft_restore_blocked_reason") or "")[:20], "prepare_skip_runtime")
        self.assertIsInstance(session.get("live_draft_room"), dict)
        self.assertEqual(session["live_draft_room"].get("draft_room_id"), "4F3609D0")


class EveryRemovalPathKeepsTheSoloDraftTests(unittest.TestCase):
    """Second browser trace (fix branch): the sidebar 'Return to Live Draft Lobby' card and the per-run page
    lifecycle still removed the Solo draft, because resolve_shared_room_code re-wrote the active code from
    shared_room_code / draft_room_shared_meta."""

    def _session(self) -> dict:
        room = solo_room()
        return {"active_shared_draft_room_code": ENDED, "shared_room_code": ENDED,
                "draft_room_shared_meta": {"room_code": ENDED}, "live_draft_room": room,
                "live_draft_state": dict(room), **tombstones()}

    def test_the_drop_clears_every_key_the_resolver_rebuilds_the_code_from(self) -> None:
        session = self._session()
        self.assertEqual(drop_ended_shared_room_code(session, reason="t"), ENDED)
        for key in ("active_shared_draft_room_code", "shared_room_code", "draft_room_shared_meta"):
            self.assertFalse(session.get(key), key)
            # Overwritten, not removed: the cloud save merges onto the stored record, so a removed key would survive
            # there and come back on the next sign-in.
            self.assertIn(key, session)
        from draft_room_context import resolve_shared_room_code

        self.assertEqual(resolve_shared_room_code(session), "")

    def test_the_central_tombstone_check_ignores_a_leftover_code_for_a_solo_draft(self) -> None:
        from live_draft_completion import is_live_draft_ended_tombstoned
        from live_draft_termination import is_live_draft_permanently_retired

        session = self._session()
        self.assertFalse(is_live_draft_ended_tombstoned(session, room_code=ENDED, draft_room_id="4F3609D0"))
        self.assertFalse(is_live_draft_permanently_retired(session, room_code=ENDED, room=solo_room()))
        # still retired: the ended Shared room itself, and a tombstoned Solo draft id
        self.assertTrue(is_live_draft_permanently_retired(session, room_code=ENDED))
        self.assertTrue(is_live_draft_permanently_retired(session, room_code=ENDED, room=shared_room(ENDED)))
        session[TERMINATION_TOMBSTONES_KEY]["draft_ids"] = ["4F3609D0"]
        self.assertTrue(is_live_draft_ended_tombstoned(session, room_code="", draft_room_id="4F3609D0"))

    def test_the_sidebar_return_card_never_clears_or_replaces_a_solo_draft(self) -> None:
        from live_draft_navigation import _try_hydrate_shared_room

        session = self._session()
        room = session["live_draft_room"]
        self.assertIsNone(_try_hydrate_shared_room(session, ENDED))
        self.assertIs(session.get("live_draft_room"), room)

    def test_the_page_lifecycle_keeps_a_solo_draft(self) -> None:
        from live_draft_completion import resolve_live_draft_lifecycle

        session = self._session()
        room = session["live_draft_room"]
        resolve_live_draft_lifecycle(session)
        self.assertIs(session.get("live_draft_room"), room)
        self.assertIn("live_draft_state", session)


class StoredRecordTests(unittest.TestCase):
    def test_the_cleared_code_replaces_the_stored_value_in_the_cloud_merge(self) -> None:
        from suite_storage_supabase import _merge_full_session_preserve_richer_draft

        stored = {"active_shared_draft_room_code": ENDED, "draft_room_shared_meta": {"room_code": ENDED}}
        session = {"active_shared_draft_room_code": ENDED, "draft_room_shared_meta": {"room_code": ENDED},
                   "live_draft_room": solo_room(), **tombstones()}
        drop_ended_shared_room_code(session, reason="t")
        outgoing = {k: session[k] for k in ("active_shared_draft_room_code", "draft_room_shared_meta")}
        merged = _merge_full_session_preserve_richer_draft(stored, outgoing)
        self.assertFalse(merged.get("active_shared_draft_room_code"))
        self.assertFalse((merged.get("draft_room_shared_meta") or {}).get("room_code"))


class SaveClearsTheStoredCodeTests(unittest.TestCase):
    def test_a_session_without_a_shared_room_saves_empty_shared_keys(self) -> None:
        from types import SimpleNamespace

        from baseball_persistent_state import build_baseball_disk_state
        from suite_storage_supabase import _merge_full_session_preserve_richer_draft

        st = SimpleNamespace(session_state={"active_page": "Live Draft Room"})
        state = build_baseball_disk_state(st)
        self.assertEqual(state.get("active_shared_draft_room_code"), "")
        self.assertEqual(state.get("draft_room_shared_meta"), {})
        stored = {"active_shared_draft_room_code": ENDED, "draft_room_shared_meta": {"room_code": ENDED}}
        merged = _merge_full_session_preserve_richer_draft(stored, state)
        self.assertFalse(merged.get("active_shared_draft_room_code"))
        self.assertFalse((merged.get("draft_room_shared_meta") or {}).get("room_code"))

    def test_a_shared_participant_still_saves_its_room_code(self) -> None:
        from types import SimpleNamespace

        from baseball_persistent_state import build_baseball_disk_state

        st = SimpleNamespace(session_state={"active_page": "Live Draft Room", "active_shared_draft_room_code": "LIVE01",
                                            "draft_room_shared_meta": {"room_code": "LIVE01"}})
        state = build_baseball_disk_state(st)
        self.assertEqual(state.get("active_shared_draft_room_code"), "LIVE01")
        self.assertEqual(state.get("draft_room_shared_meta"), {"room_code": "LIVE01"})


if __name__ == "__main__":
    unittest.main()
