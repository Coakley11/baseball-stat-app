"""QA 2026-11-29: the account received a 47-pick Live Draft while the session was at 51 (an older snapshot of the
same draft written over newer progress). An older snapshot of the same draft must never overwrite newer picks."""
from __future__ import annotations

import unittest

import suite_cloud_state as scs
import workspace_merge as wm
from suite_cloud_state import CLOUD_READ_OK
from workspace_cloud_guard import (
    cloud_record_identity,
    keep_newer_stored_live_draft,
    note_cloud_revision_seen,
    prepare_cloud_full_session_write,
    stored_live_draft_is_newer,
)


def draft(n: int, draft_id: str = "D1") -> dict:
    return {"draft_room_id": draft_id, "status": "in_progress",
            "draft_board": [{"playerID": f"p{i}", "fullName": f"Player {i}"} for i in range(n)]}


def state(n: int, draft_id: str = "D1") -> dict:
    return {"live_draft_state": draft(n, draft_id), "active_page": "Live Draft Room"}


class RuleTests(unittest.TestCase):
    def test_an_older_prefix_of_the_same_draft_is_older(self) -> None:
        self.assertTrue(stored_live_draft_is_newer(draft(47), draft(51)))

    def test_a_longer_or_equal_copy_is_not_older(self) -> None:
        self.assertFalse(stored_live_draft_is_newer(draft(51), draft(47)))
        self.assertFalse(stored_live_draft_is_newer(draft(51), draft(51)))

    def test_a_reset_or_another_draft_is_never_treated_as_older(self) -> None:
        self.assertFalse(stored_live_draft_is_newer(draft(0), draft(51)))
        self.assertFalse(stored_live_draft_is_newer(draft(10, "D2"), draft(51, "D1")))

    def test_diverged_picks_are_not_a_prefix(self) -> None:
        mine = draft(10)
        mine["draft_board"][3] = {"playerID": "other", "fullName": "Someone Else"}
        self.assertFalse(stored_live_draft_is_newer(mine, draft(20)))


class WriteTests(unittest.TestCase):
    def _session(self) -> dict:
        ss = {"_suite_auth_user_id": "qa", "_suite_active_workspace_id": "qa_danny"}
        note_cloud_revision_seen(ss, "2026-11-29T20:00:00.000001+00:00")
        return ss

    def test_the_write_keeps_the_stored_newer_draft(self) -> None:
        plan = prepare_cloud_full_session_write(state(47), session=self._session(), read_status=CLOUD_READ_OK,
                                                cloud_state=state(51), cloud_updated_at="2026-11-29T20:00:00.000001+00:00",
                                                save_reason="autosave")
        self.assertTrue(plan.allowed)
        self.assertTrue(plan.kept_newer_live_draft)
        self.assertEqual(len(plan.state["live_draft_state"]["draft_board"]), 51)

    def test_a_newer_session_draft_is_written(self) -> None:
        plan = prepare_cloud_full_session_write(state(52), session=self._session(), read_status=CLOUD_READ_OK,
                                                cloud_state=state(51), cloud_updated_at="2026-11-29T20:00:00.000001+00:00",
                                                save_reason="live_draft_pick")
        self.assertFalse(plan.kept_newer_live_draft)
        self.assertEqual(len(plan.state["live_draft_state"]["draft_board"]), 52)

    def test_mirror_copies_follow_the_kept_draft(self) -> None:
        out = state(47)
        out["live_draft_room"] = draft(47)
        out["page_filter_state"] = {"Live Draft Room": {"live_draft_room": draft(47)}}
        self.assertTrue(keep_newer_stored_live_draft(out, state(51)))
        self.assertEqual(len(out["live_draft_room"]["draft_board"]), 51)
        self.assertEqual(len(out["page_filter_state"]["Live Draft Room"]["live_draft_room"]["draft_board"]), 51)


class ConflictPinTests(unittest.TestCase):
    def test_an_open_conflict_never_pins_an_older_draft_over_the_session(self) -> None:
        ss: dict = {}
        wm.note_conflicts(ss, "baseball", [("live_draft_state",)], state(51), state(47))
        outgoing = state(51)
        wm.pin_conflicts_to_remote(ss, "baseball", outgoing, state(47))
        self.assertEqual(len(outgoing["live_draft_state"]["draft_board"]), 51)

    def test_other_conflicts_still_pin_to_the_account(self) -> None:
        ss: dict = {}
        wm.note_conflicts(ss, "baseball", [("active_page",)], {"active_page": "A"}, {"active_page": "B"})
        outgoing = {"active_page": "A", "live_draft_state": draft(5)}
        wm.pin_conflicts_to_remote(ss, "baseball", outgoing, {"active_page": "B", "live_draft_state": draft(5)})
        self.assertEqual(outgoing["active_page"], "B")


class AdoptRecordsTheMergeBaseTests(unittest.TestCase):
    def test_adopting_an_interrupted_write_records_what_it_wrote_as_the_merge_base(self) -> None:
        ss = {"_suite_auth_user_id": "qa", "_suite_active_workspace_id": "qa_danny"}
        old, own = "2026-11-29T20:12:39.01868+00:00", "2026-11-29T20:14:44.839668+00:00"
        note_cloud_revision_seen(ss, old)
        written = state(48)
        ss[scs.PENDING_OWN_WRITE_KEY] = {"token": own, "expected": old, "record": cloud_record_identity(ss),
                                         "state": written}
        self.assertTrue(scs.adopt_interrupted_own_write(ss, own, app_id="baseball"))
        base = wm.session_base(ss, "baseball")
        self.assertEqual(base, wm.compact_base(written))  # stored compacted, as after any successful write


class MergePrefersTheNewerDraftTests(unittest.TestCase):
    """Browser trace: a rebase three-way merge kept the account's 15 picks over the session's 16 and recorded Live
    Draft conflicts, so every later save was pinned to 15."""

    def test_the_sessions_longer_draft_wins_the_merge_and_no_live_draft_conflict_remains(self) -> None:
        base, local, remote = state(13), state(16), state(15)
        local["live_draft_room"] = dict(draft(16), meta={"sync": {"revision": 16}})
        remote["live_draft_room"] = dict(draft(15), meta={"sync": {"revision": 15}})
        merged, conflicts = wm.three_way_merge(base, local, remote)
        conflicts = wm.prefer_newer_live_draft(merged, conflicts, local, remote)
        self.assertEqual(len(merged["live_draft_state"]["draft_board"]), 16)
        self.assertEqual(len(merged["live_draft_room"]["draft_board"]), 16)
        self.assertFalse([p for p in conflicts if p and p[0] in ("live_draft_state", "live_draft_room")])

    def test_the_accounts_longer_draft_wins_when_the_session_is_behind(self) -> None:
        merged, conflicts = wm.three_way_merge(state(13), state(14), state(18))
        wm.prefer_newer_live_draft(merged, conflicts, state(14), state(18))
        self.assertEqual(len(merged["live_draft_state"]["draft_board"]), 18)

    def test_different_drafts_are_left_to_the_normal_merge(self) -> None:
        merged, conflicts = wm.three_way_merge(state(0, "D0"), state(5, "D1"), state(9, "D2"))
        before = list(conflicts)
        self.assertEqual(wm.prefer_newer_live_draft(merged, conflicts, state(5, "D1"), state(9, "D2")), before)


class ReadCacheIsClearedBeforeAWriteTests(unittest.TestCase):
    def test_a_write_clears_cached_reads_before_it_is_sent(self) -> None:
        from unittest import mock

        import suite_storage_supabase as sss

        bucket = {("GET", "suite_app_current_state", ()): (1, [{"updated_at": "old"}], 0.0)}
        seen_at_send = {}

        class Resp:
            status_code = 200
            content = b""
            text = ""

        def fake_request(method, url, **kw):
            seen_at_send["cached_keys"] = list(bucket)
            return Resp()

        cfg = mock.Mock(url="https://example.invalid", key="k")
        with mock.patch.object(sss, "_read_cache_bucket", return_value=bucket),                 mock.patch("requests.request", side_effect=fake_request):
            sss._request("PATCH", "suite_app_current_state", cfg=cfg, params={"app": "eq.x"}, json_body={"a": 1})
        self.assertEqual(seen_at_send["cached_keys"], [])


if __name__ == "__main__":
    unittest.main()
