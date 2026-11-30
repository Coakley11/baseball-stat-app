"""Signed-in QA 2026-11-29: a save stopped by a Streamlit rerun after its write landed never recorded the new
revision, so every later save in that session was refused as "stale" (stale_or_unhydrated_cloud_revision) and the
Live Draft stopped reaching Supabase; a refresh then reopened the draft several picks earlier.

Only the session's OWN interrupted write is adopted; another tab's or device's newer write is still refused.
"""
from __future__ import annotations

import unittest

import suite_cloud_state as scs
from workspace_cloud_guard import (
    CLOUD_REVISION_SEEN_KEY,
    cloud_record_identity,
    note_cloud_revision_seen,
    seen_cloud_revision,
)

OLD = "2026-11-29T20:12:39.01868+00:00"       # what PostgREST returns (trailing zero trimmed)
OWN = "2026-11-29T20:14:44.839668+00:00"      # the token this session's write stored
OTHER = "2026-11-29T20:14:50.000001+00:00"    # another device's write


def session() -> dict:
    ss = {"_suite_auth_user_id": "qa-user", "_suite_active_workspace_id": "qa_danny"}
    note_cloud_revision_seen(ss, OLD)
    return ss


def pending(ss: dict, token: str = OWN, expected: str = OLD) -> None:
    ss[scs.PENDING_OWN_WRITE_KEY] = {"token": token, "expected": expected, "record": cloud_record_identity(ss)}


class AdoptOwnWriteTests(unittest.TestCase):
    def test_the_sessions_own_interrupted_write_is_adopted(self) -> None:
        ss = session()
        pending(ss)
        self.assertTrue(scs.adopt_interrupted_own_write(ss, OWN))
        self.assertEqual(seen_cloud_revision(ss), OWN)
        self.assertNotIn(scs.PENDING_OWN_WRITE_KEY, ss)

    def test_trimmed_microseconds_still_match(self) -> None:
        ss = session()
        pending(ss, token="2026-11-29T20:14:44.839660+00:00")
        self.assertTrue(scs.adopt_interrupted_own_write(ss, "2026-11-29T20:14:44.83966+00:00"))

    def test_another_devices_newer_write_is_not_adopted(self) -> None:
        ss = session()
        pending(ss)
        self.assertFalse(scs.adopt_interrupted_own_write(ss, OTHER))
        self.assertEqual(seen_cloud_revision(ss), OLD)
        self.assertNotIn(scs.PENDING_OWN_WRITE_KEY, ss)

    def test_another_account_record_is_not_adopted(self) -> None:
        ss = session()
        pending(ss)
        ss[scs.PENDING_OWN_WRITE_KEY]["record"] = "someone-else|ws"
        self.assertFalse(scs.adopt_interrupted_own_write(ss, OWN))
        self.assertEqual(seen_cloud_revision(ss), OLD)

    def test_a_write_based_on_another_revision_is_not_adopted(self) -> None:
        ss = session()
        pending(ss, expected="2026-11-29T20:00:00.000001+00:00")
        self.assertFalse(scs.adopt_interrupted_own_write(ss, OWN))
        self.assertEqual(seen_cloud_revision(ss), OLD)

    def test_no_pending_write_changes_nothing(self) -> None:
        ss = session()
        self.assertFalse(scs.adopt_interrupted_own_write(ss, OWN))
        self.assertEqual(ss[CLOUD_REVISION_SEEN_KEY], OLD)

    def test_after_adoption_the_next_write_is_allowed(self) -> None:
        from suite_cloud_state import CLOUD_READ_OK
        from workspace_cloud_guard import prepare_cloud_full_session_write

        ss = session()
        state = {"live_draft_state": {"draft_room_id": "X", "draft_board": [{"pick": 1}]}}
        refused = prepare_cloud_full_session_write(state, session=ss, read_status=CLOUD_READ_OK, cloud_state=state,
                                                   cloud_updated_at=OWN, save_reason="live_draft_pick")
        self.assertFalse(refused.allowed)  # the stuck state the browser trace showed
        pending(ss)
        scs.adopt_interrupted_own_write(ss, OWN)
        allowed = prepare_cloud_full_session_write(state, session=ss, read_status=CLOUD_READ_OK, cloud_state=state,
                                                   cloud_updated_at=OWN, save_reason="live_draft_pick")
        self.assertTrue(allowed.allowed)


class _Stopped(BaseException):
    """Stands in for Streamlit's StopException / RerunException (not an Exception subclass)."""


class PendingIsRecordedBeforeTheWriteTests(unittest.TestCase):
    def test_a_write_stopped_after_it_landed_leaves_its_token_in_the_session(self) -> None:
        stored = {}

        class Storage:
            @staticmethod
            def next_state_revision(previous=None):
                return OWN

            @staticmethod
            def save_current_state(app_key, *, page="", summary="", metrics=None, skip_metrics_merge_read=False,
                                   expected_updated_at=None, revision_token=None):
                stored["revision"] = revision_token  # the write landed …
                raise _Stopped()                      # … and the run was stopped before it returned

        ss = session()
        with self.assertRaises(_Stopped):
            scs._save_guarded_state(Storage, "baseball__qa_danny", page="", summary="", metrics={},
                                    skip_metrics_merge_read=True, expected_updated_at=OLD, session=ss)
        self.assertEqual(stored["revision"], OWN)
        self.assertEqual(ss[scs.PENDING_OWN_WRITE_KEY]["token"], OWN)
        self.assertTrue(scs.adopt_interrupted_own_write(ss, OWN))


if __name__ == "__main__":
    unittest.main()
