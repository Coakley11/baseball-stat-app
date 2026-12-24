"""Owner QA 2026-12-23: a newer league record (rename, settings, color) must survive later saves and restores.

Two sessions (browsers / servers) share one cloud store; each has its own disk copy. The real Baseball build/apply
functions are used, with the shared persistence protocol (sync, merge, force_autosave) and a fake cloud store."""

from __future__ import annotations

import copy
import unittest
from contextlib import ExitStack
from types import SimpleNamespace
from unittest import mock

import pandas as pd

import baseball_persistent_state as bps
import suite_cloud_state as scs
import suite_user_persistence as sup
from fantasy_league_context import ensure_fantasy_league_context_state, save_simulator_league_context

APP = "baseball"


class FakeStore:
    def __init__(self):
        self.blob = None
        self.n = 0
        self.updated_at = "2026-12-23T10:00:00+00:00"

    def normalize_app_key(self, key):
        return key

    def load_current_state_meta_for_app(self, app_id):
        return {"updated_at": self.updated_at} if self.blob is not None else {}

    def load_current_state_for_app(self, app_id):
        if self.blob is None:
            return None
        return {"updated_at": self.updated_at, "metrics": {scs.FULL_SESSION_KEY: copy.deepcopy(self.blob)}}

    def save_current_state(self, app_key, *, page, summary, metrics, skip_metrics_merge_read=False):
        from suite_storage_supabase import _merge_full_session_preserve_richer_draft

        incoming = metrics[scs.FULL_SESSION_KEY]
        # The real store keeps the previous copy and lays the new values over it.
        self.blob = _merge_full_session_preserve_richer_draft(self.blob or {}, copy.deepcopy(incoming))
        self.n += 1
        self.updated_at = f"2026-12-23T11:{self.n:02d}:00+00:00"


class Session:
    def __init__(self, store: FakeStore):
        self.store = store
        self.disk_state, self.disk_ts = {}, None
        self.session: dict = {"_suite_auth_user_id": "owner-1", "_suite_cloud_user_id": "owner-1"}
        self.st = SimpleNamespace(session_state=self.session, warning=mock.Mock(), success=mock.Mock(), toast=mock.Mock(),
                                  info=mock.Mock(), error=mock.Mock())
        self.stack = ExitStack()

    def __enter__(self):
        p = self.stack.enter_context
        p(mock.patch("suite_storage_config.cloud_storage_enabled", return_value=True))
        p(mock.patch.object(scs, "_import_storage", return_value=(self.store, "fake")))
        p(mock.patch.object(scs, "_streamlit_session", return_value=self.session))
        p(mock.patch.object(scs, "invalidate_cloud_full_session_cache", lambda app_id: None))
        p(mock.patch.object(sup, "_load_raw", side_effect=lambda app_id, workspace_id=None: (self.disk_state, None, self.disk_ts)))
        p(mock.patch.object(sup, "save_user_state", side_effect=self._write_disk))
        p(mock.patch("suite_egress_policy.cloud_autosave_allowed", return_value=(True, "")))
        return self

    def __exit__(self, *exc):
        self.stack.close()

    def _write_disk(self, app_id, state, **_kw):
        self.disk_state, self.disk_ts = dict(state), sup._utc_now_iso()
        return True

    def sync(self):
        return sup.sync_workspace_protocol(self.st, APP, apply_state=bps.apply_baseball_disk_state)

    def save(self, reason):
        out = sup.force_autosave(self.st, APP, build_state=bps.build_baseball_disk_state, reason=reason)
        sup.clear_workspace_autosave_block(self.st, APP)
        return out


def _board() -> pd.DataFrame:
    return pd.DataFrame([{"Pick": i + 1, "Round": i // 2 + 1, "Team": "Joe" if i % 2 == 0 else "Sam", "Player": f"P{i + 1}"}
                         for i in range(6)])


def _stored_ctx(store: FakeStore, cid: str) -> dict:
    return dict(((store.blob or {}).get("fantasy_league_context_state") or {}).get("contexts", {}).get(cid) or {})


class LeagueRecordPersistenceTests(unittest.TestCase):
    def _made_and_renamed(self, store):
        import draft_archive_ui as ui

        a = Session(store)
        with a:
            a.sync()
            a.session["draft_room_table"] = _board()
            entry, ctx = save_simulator_league_context(a.session, _board(), my_team_name="Joe", draft_name="Original")
            a.save("simulator_league_context_saved")
            if getattr(self, "REAL_PERSIST", False):
                with mock.patch("baseball_persistent_state.force_save_baseball_state",
                                side_effect=lambda st, reason="": a.save(reason or "rename")):
                    self.assertTrue(ui._rename_archive_entry(a.st, a.session, entry["draft_id"], "Renamed"))
            else:
                with mock.patch.object(ui, "_persist_archive", side_effect=lambda s, st, **k: a.save(k.get("reason", "rename"))):
                    self.assertTrue(ui._rename_archive_entry(a.st, a.session, entry["draft_id"], "Renamed"))
        return a, entry, ctx["league_context_id"]

    def test_a_rename_survives_a_new_session_and_its_autosave(self) -> None:
        store = FakeStore()
        _a, _entry, cid = self._made_and_renamed(store)
        self.assertEqual(_stored_ctx(store, cid).get("league_name"), "Renamed")
        b = Session(store)  # another browser / a fresh server (the cleanup sign-in)
        with b:
            b.sync()
            self.assertEqual((ensure_fantasy_league_context_state(b.session)["contexts"][cid]).get("league_name"), "Renamed")
            b.save("autosave")
        self.assertEqual(_stored_ctx(store, cid).get("league_name"), "Renamed")

    def test_a_rename_survives_reset_and_a_second_board_in_the_same_session(self) -> None:
        from draft_room_state import reset_simulator_board_only

        store = FakeStore()
        a, _entry, cid = self._made_and_renamed(store)
        with a:
            reset_simulator_board_only(a.session)
            a.save("simulator_reset_only")
            a.session["draft_room_table"] = _board()
            save_simulator_league_context(a.session, _board(), my_team_name="Joe", draft_name="Twin", save_only=True)
            a.save("simulator_league_context_saved")
        self.assertEqual(_stored_ctx(store, cid).get("league_name"), "Renamed")

    def test_an_older_session_saving_later_does_not_bring_back_the_old_name(self) -> None:
        import draft_archive_ui as ui

        store = FakeStore()
        a = Session(store)
        with a:
            a.sync()
            entry, ctx = save_simulator_league_context(a.session, _board(), my_team_name="Joe", draft_name="Original")
            a.save("simulator_league_context_saved")
        cid = ctx["league_context_id"]
        b = Session(store)  # opened before the rename (it holds the old record)
        with b:
            b.sync()
        with a:
            with mock.patch.object(ui, "_persist_archive", side_effect=lambda s, st, **k: a.save(k.get("reason", "rename"))):
                ui._rename_archive_entry(a.st, a.session, entry["draft_id"], "Renamed")
        with b:
            b.session["watchlist_focus"] = ["Someone"]  # an unrelated edit in the older session
            b.save("autosave")
        self.assertEqual(_stored_ctx(store, cid).get("league_name"), "Renamed")


class StaleCopyTests(unittest.TestCase):
    """The proven cause and its guard: an older copy of a league record never replaces a newer one."""

    def _league(self):
        from fantasy_league_context import activate_league_context

        s = {"_suite_auth_user_id": "owner-1", "room_your_team": "Joe", "draft_shared_settings": {}, "draft_room_table": _board()}
        e, c = save_simulator_league_context(s, _board(), my_team_name="Joe", draft_name="Original")
        activate_league_context(s, c["league_context_id"])
        s["active_draft_archive_id"] = e["draft_id"]
        return s, e, c["league_context_id"]

    def _stored(self, s, cid):
        return ensure_fantasy_league_context_state(s)["contexts"][cid]

    def test_rename_then_the_library_render_keeps_the_new_name_settings_and_color(self) -> None:
        import draft_archive_ui as ui
        from fantasy_workspace_team_identity import apply_account_team_identity_to_session
        from saved_draft_library_selection import prepare_saved_draft_library_active_selection

        s, e, cid = self._league()
        prepare_saved_draft_library_active_selection(s)  # the Library caches its selection
        with mock.patch.object(ui, "_persist_archive", return_value=True):
            ui._rename_archive_entry(mock.MagicMock(), s, e["draft_id"], "Renamed")
        self._stored(s, cid)["scoring_settings"]["projection_window"] = 5
        self._stored(s, cid)["accent_color"] = "teal"
        sel = prepare_saved_draft_library_active_selection(s)  # next Library render
        apply_account_team_identity_to_session(s, reason="render_saved_draft_library_page",
                                               context=sel.get("linked_active_context") or sel.get("active_context"))
        st_ = self._stored(s, cid)
        self.assertEqual((st_["league_name"], st_["scoring_settings"]["projection_window"], st_["accent_color"]),
                         ("Renamed", 5, "teal"))

    def test_an_older_copy_written_later_is_recorded_with_its_source(self) -> None:
        from fantasy_league_context import LEAGUE_STALE_WRITE_KEY, get_league_context, upsert_league_context

        s, _e, cid = self._league()
        older = get_league_context(s, cid)  # read before the change
        newer = get_league_context(s, cid)
        newer["scoring_settings"]["projection_window"] = 5
        newer["official_settings"] = {"version": 3}
        upsert_league_context(s, newer)  # the settings change
        upsert_league_context(s, older)  # an older page copy written later (legitimate flows do this)
        log = s.get(LEAGUE_STALE_WRITE_KEY) or []
        self.assertTrue(log and log[-1]["incoming_revision"] < log[-1]["stored_revision"], "the stale write is recorded")
        self.assertTrue(log[-1]["by"], "with where it came from")

    def test_a_deleted_league_is_not_brought_back_by_an_older_copy(self) -> None:
        from fantasy_league_context import get_league_context, upsert_league_context

        s, _e, cid = self._league()
        older = get_league_context(s, cid)
        store = ensure_fantasy_league_context_state(s)
        store["contexts"].pop(cid)
        store["deleted_context_ids"] = [cid]
        upsert_league_context(s, older)
        self.assertNotIn(cid, store["contexts"])

    def test_switching_leagues_never_carries_settings_across(self) -> None:
        from fantasy_league_context import SIMULATOR_SESSION_LIBRARY_DRAFT_KEY, activate_league_context, get_league_context, upsert_league_context

        s, _e, a = self._league()
        ca = get_league_context(s, a); ca["scoring_settings"]["projection_window"] = 5; ca["accent_color"] = "red"; upsert_league_context(s, ca)
        s[SIMULATOR_SESSION_LIBRARY_DRAFT_KEY] = ""  # a new board
        _e2, c2 = save_simulator_league_context(s, _board(), my_team_name="Ann", draft_name="Robbins League")
        b = c2["league_context_id"]
        cb = get_league_context(s, b); cb["scoring_settings"]["projection_window"] = 3; cb["accent_color"] = "blue"; upsert_league_context(s, cb)
        for target in (b, a, b):
            activate_league_context(s, target)
        self.assertEqual((self._stored(s, a)["scoring_settings"]["projection_window"], self._stored(s, a)["accent_color"]), (5, "red"))
        self.assertEqual((self._stored(s, b)["scoring_settings"]["projection_window"], self._stored(s, b)["accent_color"]), (3, "blue"))

    def test_normal_writes_still_work_and_count_up(self) -> None:
        from fantasy_league_context import get_league_context, upsert_league_context

        s, _e, cid = self._league()
        r0 = int(self._stored(s, cid)["metadata"]["record_revision"])
        c = get_league_context(s, cid); c["accent_color"] = "green"; upsert_league_context(s, c)
        c = get_league_context(s, cid); c["league_name"] = "Again"; upsert_league_context(s, c)
        st_ = self._stored(s, cid)
        self.assertEqual((st_["accent_color"], st_["league_name"]), ("green", "Again"))
        self.assertEqual(int(st_["metadata"]["record_revision"]), r0 + 2)


class ConcurrentSessionTests(unittest.TestCase):
    # Pre-existing (the same on Dev a17d84c, checked 2026-12-23 with a name change): when another session saved first,
    # this session's refused save is rebased by the shared persistence protocol (suite_user_persistence, protected) and,
    # as driven here, its own change to a different league is dropped. Reported for Composition; kept as a known gap.
    @unittest.expectedFailure
    def test_changes_to_different_leagues_in_two_sessions_both_survive(self) -> None:
        from fantasy_league_context import SIMULATOR_SESSION_LIBRARY_DRAFT_KEY, get_league_context, upsert_league_context

        store = FakeStore()
        a, b = Session(store), Session(store)
        with a:
            a.sync()
            _e1, c1 = save_simulator_league_context(a.session, _board(), my_team_name="Joe", draft_name="One")
            a.session[SIMULATOR_SESSION_LIBRARY_DRAFT_KEY] = ""
            _e2, c2 = save_simulator_league_context(a.session, _board(), my_team_name="Joe", draft_name="Two")
            a.save("simulator_league_context_saved")
        with b:
            b.sync()
        with a:
            x = get_league_context(a.session, c1["league_context_id"]); x["league_name"] = "One renamed"; upsert_league_context(a.session, x)
            a.save("draft_archive_renamed")
        with b:
            y = get_league_context(b.session, c2["league_context_id"]); y["accent_color"] = "purple"; upsert_league_context(b.session, y)
            if not b.save("league_color"):
                # The cloud changed since B loaded it, so the shared protocol refuses B's write; B's next page run
                # merges (keeping B's own change) and saves again, as the app does.
                import workspace_merge as wm

                b.session[wm.REAPPLY_KEY_PREFIX + APP] = True  # what the next page run sets when the cloud moved
                b.sync()
                b.save("league_color")
        self.assertEqual(_stored_ctx(store, c1["league_context_id"]).get("league_name"), "One renamed")
        self.assertEqual(_stored_ctx(store, c2["league_context_id"]).get("accent_color"), "purple")


class RealPersistArchiveTests(LeagueRecordPersistenceTests):
    """The same, with the Library's real _persist_archive (workflow guard included)."""

    REAL_PERSIST = True


if __name__ == "__main__":
    unittest.main()
