"""Owner QA 2026-11-29: Live Draft saves were silently dropped by a lingering post-restore cooldown.

Browser evidence: after Start Draft the durable save ran with the room in progress, but force_autosave returned
False because `_suite_autosave_blocked::baseball` ("post-restore cooldown") was still set from an earlier run;
after a server restart the draft reopened from before Start. Live Draft commits now pass that cooldown only.
"""
from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest import mock

import suite_user_persistence as sup


class CooldownBypassTests(unittest.TestCase):
    def _st(self, block_reason: str, **extra) -> SimpleNamespace:
        ss = {sup._autosave_block_key("baseball"): True, "_suite_autosave_block_reason": block_reason, **extra}
        return SimpleNamespace(session_state=ss)

    def _save(self, st, reason: str) -> bool:
        with mock.patch.object(sup, "_anonymous_guest", return_value=False), \
                mock.patch.object(sup, "_unchanged_resave", return_value=True):  # stop right after the gate
            return sup.force_autosave(st, "baseball", build_state=lambda _st: {"live_draft_state": {"status": "in_progress"}},
                                      reason=reason)

    def test_live_draft_commits_pass_the_lingering_post_restore_cooldown(self) -> None:
        for reason in ("live_draft_pick", "live_draft_manual_save"):
            st = self._st("post-restore cooldown")
            self.assertTrue(self._save(st, reason), reason)
            self.assertEqual(st.session_state.get("_suite_autosave_cooldown_bypassed"), reason)
            self.assertFalse(st.session_state.get("_suite_autosave_blocked_after_restore"))

    def test_other_saves_still_wait_for_the_cooldown(self) -> None:
        st = self._st("post-restore cooldown")
        self.assertFalse(self._save(st, "autosave"))
        self.assertTrue(st.session_state.get("_suite_autosave_blocked_after_restore"))

    def test_the_startup_gate_and_a_skipped_sync_still_block_live_draft_saves(self) -> None:
        st = self._st("startup_read_only_gate")
        self.assertFalse(self._save(st, "live_draft_pick"))
        st = self._st("post-restore cooldown", _suite_workspace_sync_skipped_no_apply=True)
        self.assertFalse(self._save(st, "live_draft_pick"))
        st = self._st("signed_out_or_sync_skipped")
        self.assertFalse(self._save(st, "live_draft_pick"))



class CooldownReachesTheDiskWriteTests(unittest.TestCase):
    """Through the real force_autosave: only the disk/cloud writers are replaced by recorders."""

    def _run(self, block_reason: str, reason: str, **extra) -> list:
        writes: list = []
        ss = {sup._autosave_block_key("baseball"): True, "_suite_autosave_block_reason": block_reason, **extra}
        st = SimpleNamespace(session_state=ss)
        state = {"live_draft_state": {"status": "in_progress", "current_pick_index": 1}}
        with mock.patch.object(sup, "_anonymous_guest", return_value=False), \
                mock.patch.object(sup, "_unchanged_resave", return_value=False), \
                mock.patch.object(sup, "save_user_state", side_effect=lambda app, s: writes.append(s) or True), \
                mock.patch.object(sup, "_cloud_autosave_blocked_reason", return_value="test_no_cloud"), \
                mock.patch("suite_storage_config.cloud_storage_enabled", return_value=False):
            sup.force_autosave(st, "baseball", build_state=lambda _st: state, reason=reason)
        return writes

    def test_a_live_draft_save_is_written_despite_a_lingering_cooldown(self) -> None:
        writes = self._run("post-restore cooldown", "live_draft_pick")
        self.assertEqual(len(writes), 1)
        self.assertEqual(writes[0]["live_draft_state"]["status"], "in_progress")

    def test_the_other_protections_still_prevent_the_write(self) -> None:
        self.assertEqual(self._run("startup_read_only_gate", "live_draft_pick"), [])
        self.assertEqual(self._run("post-restore cooldown", "live_draft_pick",
                                   _suite_workspace_sync_skipped_no_apply=True), [])
        self.assertEqual(self._run("post-restore cooldown", "autosave"), [])


if __name__ == "__main__":
    unittest.main()
