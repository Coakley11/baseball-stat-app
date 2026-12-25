"""O1 (manual acceptance 2026-12-24): baseball_shared_leagues.updated_at did not advance when the shared league was
updated. Every save starts from a loaded copy, and the row builder wrote that copy's old updated_at back."""
from __future__ import annotations

import unittest
from unittest import mock

import fantasy_shared_league_supabase_store as sb

LID = "league-o1-timestamp"
OLD = "2026-12-24T02:00:00+00:00"
NOW = "2026-12-25T15:30:00+00:00"


class SharedLeagueUpdatedAtAdvances(unittest.TestCase):
    def _loaded_copy(self):
        return {"league_id": LID, "revision": 4, "updated_at": OLD, "league_name": "QA"}

    def test_a_revision_checked_update_writes_the_current_time(self):
        sent = {}

        def fake_request(method, _path, **kw):
            sent.update(method=method, body=kw.get("json_body"))
            return [{"league_id": LID, "revision": 5, "updated_at": kw["json_body"]["updated_at"],
                     "shared_league_json": kw["json_body"]["shared_league_json"]}]

        doc = {**self._loaded_copy(), "revision": 5}
        with mock.patch.object(sb, "_utc_now_iso", return_value=NOW), mock.patch.object(sb, "_request", side_effect=fake_request):
            ok, saved = sb.SupabaseSharedLeagueStore().save_if_revision(doc, expected_revision=4)
        self.assertTrue(ok)
        self.assertEqual(sent["method"], "PATCH")
        self.assertEqual(sent["body"]["updated_at"], NOW)
        self.assertEqual(saved["updated_at"], NOW)

    def test_a_plain_save_writes_the_current_time(self):
        sent = {}

        def fake_request(method, _path, **kw):
            sent.update(method=method, body=kw.get("json_body"))
            return []

        with mock.patch.object(sb, "_utc_now_iso", return_value=NOW), \
                mock.patch.object(sb, "_request", side_effect=fake_request), \
                mock.patch.object(sb.SupabaseSharedLeagueStore, "load", return_value=self._loaded_copy()):
            sb.SupabaseSharedLeagueStore().save(self._loaded_copy())
        self.assertEqual(sent["method"], "PATCH")
        self.assertEqual(sent["body"]["updated_at"], NOW)

    def test_the_timestamp_advances_across_two_updates(self):
        stamps = []

        def fake_request(_method, _path, **kw):
            stamps.append(kw["json_body"]["updated_at"])
            return [{"league_id": LID, "revision": 9, "updated_at": stamps[-1], "shared_league_json": {}}]

        store = sb.SupabaseSharedLeagueStore()
        with mock.patch.object(sb, "_request", side_effect=fake_request):
            with mock.patch.object(sb, "_utc_now_iso", return_value="2026-12-25T10:00:00+00:00"):
                store.save_if_revision({**self._loaded_copy(), "revision": 5}, expected_revision=4)
            with mock.patch.object(sb, "_utc_now_iso", return_value="2026-12-25T10:05:00+00:00"):
                store.save_if_revision({**self._loaded_copy(), "revision": 6, "updated_at": stamps[0]},
                                       expected_revision=5)
        self.assertEqual(stamps, ["2026-12-25T10:00:00+00:00", "2026-12-25T10:05:00+00:00"])
        self.assertLess(OLD, stamps[0])


if __name__ == "__main__":
    unittest.main()
