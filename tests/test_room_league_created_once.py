"""A Shared Live Draft's league is created once, and the completed-draft screen follows it (owner, 2026-12-11).

Browser QA (F15): the "Enter League Discussion Room" button never appeared, because the panel checked for the league
before processing the confirmed creation, and other managers' screens were never redrawn. Creating it again (a stale
tab, a refresh, a second confirm, two at once) wrote the post-draft rosters and settings over the official league.
"""

from __future__ import annotations

import copy
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from fantasy_shared_league_store import (
    LocalFileSharedLeagueStore,
    SharedLeagueAlreadyExists,
    SharedLeagueCreateUnverified,
    get_shared_league_store,
    set_shared_league_store,
)
from live_draft_completion import apply_live_draft_completion
from live_draft_shared_league import save_live_draft_shared_league_context

CODE = "ROOMQ7"
LID = "league:room-roomq7"


def _shared_room() -> dict:
    board = [
        {"Pick": 1, "Round": 1, "Team": "Daniel", "playerID": "p1", "fullName": "Juan Soto", "Primary Position": "OF"},
        {"Pick": 2, "Round": 1, "Team": "Team 2", "playerID": "p2", "fullName": "Aaron Judge", "Primary Position": "OF"},
        {"Pick": 3, "Round": 2, "Team": "Team 2", "playerID": "p3", "fullName": "Gunnar Henderson", "Primary Position": "SS"},
        {"Pick": 4, "Round": 2, "Team": "Daniel", "playerID": "p4", "fullName": "Mookie Betts", "Primary Position": "OF"},
    ]
    rosters = {"Daniel": [dict(board[0]), dict(board[3])], "Team 2": [dict(board[1]), dict(board[2])]}
    return {
        "draft_room_id": "shared-room-test",
        "room_code": CODE,
        "sync": {"room_code": CODE},
        "status": "complete",
        "current_pick_index": 4,
        "teams": ["Daniel", "Team 2"],
        "config": {"league_name": "Room League", "num_teams": 2, "picks_per_team": 2, "fantasy_format": "5x5 Roto",
                   "scoring_type": "Roto (5x5)", "slots": {"OF": 2, "SS": 1, "BN": 1}},
        "pick_order": [{"Pick": i + 1, "Round": b["Round"], "Team": b["Team"]} for i, b in enumerate(board)],
        "draft_board": board,
        "rosters": rosters,
        "drafted_player_ids": ["p1", "p2", "p3", "p4"],
        "pool": [],
    }


class _StoreCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        set_shared_league_store(LocalFileSharedLeagueStore(root=Path(self._tmp.name)))
        self.addCleanup(self._tmp.cleanup)
        self.addCleanup(set_shared_league_store, None)
        # The stored host is this account (host rule tested elsewhere).
        p = mock.patch("live_draft_shared_league.room_host_creation_error", return_value="")
        p.start()
        self.addCleanup(p.stop)

    def _create(self, session: dict) -> dict:
        room = _shared_room()
        apply_live_draft_completion(room, session)
        session["active_shared_draft_room_code"] = CODE
        _entry, ctx = save_live_draft_shared_league_context(
            session, room, my_team_name="Daniel", league_name="Room League", assign_team=True,
            preassign_owners={"Daniel": {"user_id": "user:daniel", "email": "daniel@test", "display_name": "Daniel"}},
        )
        return ctx

    @staticmethod
    def _stored() -> dict:
        doc = get_shared_league_store().load(LID)
        assert isinstance(doc, dict), "the league was not stored"
        return doc

    def _season_changes(self) -> dict:
        """What happens to a league after its draft: a trade, a settings change, a member, a new name."""
        store = get_shared_league_store()
        doc = copy.deepcopy(self._stored())
        ros = doc["league_rosters"]
        a, b = ros["Daniel"]["players"][0], ros["Team 2"]["players"][0]
        ros["Daniel"]["players"][0], ros["Team 2"]["players"][0] = b, a  # completed trade
        doc.setdefault("trade_proposals", []).append({"proposal_id": "tp:done", "status": "accepted"})
        doc["roster_settings"] = {**dict(doc.get("roster_settings") or {}), "lineup_format": "weekly"}
        doc["team_ownership"] = {**dict(doc.get("team_ownership") or {}),
                                 "Team 2": {"user_id": "user:barry", "claim_status": "claimed", "provisional": False}}
        doc.setdefault("league_invites", []).append({"invite_id": "inv1", "status": "accepted"})
        doc["league_name"] = "Renamed in season"
        store.save(doc)
        return copy.deepcopy(self._stored())


class CreatedOnce(_StoreCase):
    def test_creating_again_after_a_trade_changes_nothing(self) -> None:
        self._create({})
        before = self._season_changes()
        stale_tab: dict = {}  # a second tab, a refresh or a reconnect: this session never saw the league
        with self.assertRaises(SharedLeagueAlreadyExists):
            self._create(stale_tab)
        self.assertEqual(self._stored(), before)  # rosters after the trade, trades, owners, invites, settings, name

    def test_nothing_is_saved_locally_when_it_already_exists(self) -> None:
        self._create({})
        stale_tab: dict = {}
        with self.assertRaises(SharedLeagueAlreadyExists):
            self._create(stale_tab)
        self.assertFalse(stale_tab.get("draft_archive_teams"), "no Library entry written by the refused create")
        self.assertFalse(((stale_tab.get("fantasy_league_context_state") or {}).get("contexts") or {}))

    def test_the_same_session_confirming_twice(self) -> None:
        session: dict = {}
        self._create(session)
        before = self._season_changes()
        with self.assertRaises(SharedLeagueAlreadyExists):
            self._create(session)
        self.assertEqual(self._stored(), before)

    def test_two_creates_that_both_saw_no_league(self) -> None:
        # Both requests passed the "does it exist?" check before either wrote: the insert-only write decides.
        from fantasy_shared_league_authz import LOAD_MISSING

        with mock.patch("fantasy_shared_league_authz.checked_load", return_value=(LOAD_MISSING, None)):
            self._create({})
            first = copy.deepcopy(self._stored())
            with self.assertRaises(SharedLeagueAlreadyExists):
                self._create({})
        self.assertEqual(self._stored(), first)

    def test_an_unreadable_store_writes_nothing(self) -> None:
        from fantasy_shared_league_authz import LOAD_ERROR

        session: dict = {}
        with mock.patch("fantasy_shared_league_authz.checked_load", return_value=(LOAD_ERROR, None)):
            with self.assertRaises(SharedLeagueCreateUnverified):
                self._create(session)
        self.assertIsNone(get_shared_league_store().load(LID))
        self.assertFalse(session.get("draft_archive_teams"))


class InsertOnly(unittest.TestCase):
    def test_local_store_one_winner_of_simultaneous_inserts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = LocalFileSharedLeagueStore(root=Path(tmp))
            results: list[bool] = []

            def insert(n: int) -> None:
                ok, _doc = store.insert_if_absent({"league_id": LID, "league_name": f"attempt {n}"})
                results.append(ok)

            threads = [threading.Thread(target=insert, args=(n,)) for n in range(8)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            self.assertEqual(results.count(True), 1)
            winner = store.load(LID)["league_name"]
            ok, doc = store.insert_if_absent({"league_id": LID, "league_name": "late"})
            self.assertFalse(ok)
            self.assertEqual(doc["league_name"], winner)

    def test_hosted_store_conflict_is_already_exists_and_writes_nothing_else(self) -> None:
        import fantasy_shared_league_supabase_store as sb

        calls: list[str] = []

        def fake_request(method, _path, **_kw):
            calls.append(method)
            if method == "POST":
                raise RuntimeError("Supabase POST baseball_shared_leagues failed (409): duplicate key (23505)")
            return []

        stored = {"league_id": LID, "league_name": "the official one"}
        with mock.patch.object(sb, "_request", side_effect=fake_request), \
                mock.patch.object(sb.SupabaseSharedLeagueStore, "load", return_value=stored):
            ok, doc = sb.SupabaseSharedLeagueStore().insert_if_absent({"league_id": LID, "league_name": "again"})
        self.assertFalse(ok)
        self.assertEqual(doc, stored)
        self.assertEqual(calls, ["POST"])  # never a PATCH over the stored league

    def test_hosted_existence_checks_skip_the_read_cache(self) -> None:
        import fantasy_shared_league_supabase_store as sb

        seen: list[object] = []

        def fake_request(_method, _path, **kw):
            seen.append(kw.get("use_cache"))
            return []

        with mock.patch.object(sb, "_request", side_effect=fake_request), \
                mock.patch("suite_storage_supabase.get_cloud_config", return_value=object()):
            sb.SupabaseSharedLeagueStore().exists(LID, fresh=True)
            sb.SupabaseSharedLeagueStore().load_checked(LID, fresh=True)
            # Everything else keeps the session cache: the library's visibility pass reads every league on each run,
            # and uncached it held a page run for ~18 s on QA (Start Live Draft then timed out, mps-f2-5/6).
            sb.SupabaseSharedLeagueStore().exists(LID)
            sb.SupabaseSharedLeagueStore().load_checked(LID)
        self.assertEqual(seen, [False, False, True, True])

    def test_only_creation_and_the_watch_ask_for_a_fresh_read(self):
        import fantasy_shared_league_authz as authz

        calls: list[bool] = []

        class Store:
            def load_checked(self, lid, *, fresh=False):
                calls.append(fresh)
                return "missing", None

            def exists(self, lid, *, fresh=False):
                calls.append(fresh)
                return False

        authz.checked_load(LID, store=Store())
        authz.checked_load(LID, store=Store(), fresh=True)

        class Legacy:  # a store without the option still works
            def load_checked(self, lid):
                calls.append("legacy")
                return "missing", None

        self.assertEqual(authz.checked_load(LID, store=Legacy(), fresh=True), ("missing", None))
        import league_discussion_ui as ldu

        with mock.patch("fantasy_shared_league_store.get_shared_league_store", return_value=Store()):
            ldu.room_league_stored({"active_shared_draft_room_code": CODE}, _shared_room())  # the completed-screen watch
        self.assertEqual(calls, [False, True, "legacy", True])


class _RecordingSt:
    """Records what a panel draws; a fragment runs once when called (as Streamlit's first run does)."""

    def __init__(self) -> None:
        self.buttons: list[str] = []
        self.captions: list[str] = []
        self.fragments: list[float] = []
        self.reruns = 0
        self.fragment_fns: list = []

    def __enter__(self):
        return self

    def __exit__(self, *_a):
        return False

    def columns(self, n):
        return [self for _ in range(int(n))]

    def expander(self, *_a, **_k):
        return self

    def button(self, label, **_k):
        self.buttons.append(str(label))
        return False

    def caption(self, value, **_k):
        self.captions.append(str(value))

    def fragment(self, run_every=None):
        def deco(fn):
            self.fragments.append(float(run_every or 0))
            self.fragment_fns.append(fn)
            return fn

        return deco

    def rerun(self, *_a, **_k):
        self.reruns += 1

    def __getattr__(self, _name):  # markdown, info, success, dataframe, ...: drawn, not inspected
        return lambda *a, **k: None


class LeagueWatch(unittest.TestCase):
    def setUp(self) -> None:
        self.session = {"active_shared_draft_room_code": CODE}
        self.room = _shared_room()

    def _watch(self, st, stored: bool):
        import league_discussion_ui as ui

        with mock.patch.object(ui, "room_league_stored", return_value=stored):
            ui.render_room_league_watch(st, self.session, self.room, key_prefix="k")  # runs the check once

    def test_checks_every_five_seconds_without_redrawing_until_the_league_exists(self) -> None:
        st = _RecordingSt()
        self._watch(st, stored=False)
        self.assertEqual(st.fragments, [5.0])
        self.assertEqual(st.reruns, 0)

    def test_redraws_once_when_the_league_appears(self) -> None:
        st = _RecordingSt()
        self._watch(st, stored=True)
        self.assertEqual(st.reruns, 1)

    def test_after_thirty_minutes_a_button_checks_on_demand(self) -> None:
        import league_discussion_ui as ui

        self.session[ui.ROOM_LEAGUE_WATCH_KEY] = {"league_id": LID, "since": 0.0}
        st = _RecordingSt()
        self._watch(st, stored=False)
        self.assertEqual(st.fragments, [])  # no more automatic checks
        self.assertIn("Check for the league", st.buttons)
        ui._restart_room_league_watch(self.session, LID)  # pressing it restarts the checks
        st = _RecordingSt()
        self._watch(st, stored=False)
        self.assertEqual(st.fragments, [5.0])

    def test_a_solo_draft_has_nothing_to_watch(self) -> None:
        import league_discussion_ui as ui

        st = _RecordingSt()
        room = {k: v for k, v in self.room.items() if k not in ("room_code", "sync")}
        ui.render_room_league_watch(st, {}, room, key_prefix="k")
        self.assertEqual((st.fragments, st.buttons), ([], []))


class CompletedPanel(unittest.TestCase):
    """The panel shows the room button, never Create, once the league exists — in the run that created it, too."""

    def _render(self, *, room_league: str, stored: bool, process=None) -> _RecordingSt:
        import sys
        from types import SimpleNamespace

        import draft_archive_ui as dau
        import league_discussion_ui as ui

        st = _RecordingSt()
        room = _shared_room()
        session: dict = {"active_shared_draft_room_code": CODE}
        apply_live_draft_completion(room, session)
        trace = SimpleNamespace(render_save_trace_inline=lambda *_a, **_k: None)
        with mock.patch.dict(sys.modules, {"draft_library_save_trace": trace}), \
                mock.patch("live_draft_solo_timer.is_solo_live_draft", return_value=False), \
                mock.patch.object(ui, "completed_draft_room_league", return_value=room_league), \
                mock.patch.object(ui, "room_league_stored", return_value=stored), \
                mock.patch.object(dau, "_process_live_draft_shared_league_create_request", side_effect=process), \
                mock.patch.object(dau, "_persist_archive", return_value=True):
            dau.render_live_draft_completion_panel(st, session, room, team_name="Daniel")
        return st

    def test_league_exists_room_button_and_no_create(self) -> None:
        st = self._render(room_league=LID, stored=True)
        self.assertIn("Enter League Discussion Room", st.buttons)
        self.assertNotIn("Create Shared League", st.buttons)
        self.assertTrue(any("already a member" in c for c in st.captions), st.captions)
        self.assertEqual(st.fragments, [])  # nothing left to watch

    def test_no_league_yet_create_and_a_watch(self) -> None:
        st = self._render(room_league="", stored=False)
        self.assertIn("Create Shared League", st.buttons)
        self.assertNotIn("Enter League Discussion Room", st.buttons)
        self.assertEqual(st.fragments, [5.0])

    def test_creation_is_processed_before_the_buttons_are_drawn(self) -> None:
        order: list[str] = []
        st = self._render(room_league=LID, stored=True, process=lambda *_a, **_k: order.append("processed"))
        self.assertEqual(order[:1], ["processed"])
        self.assertIn("Enter League Discussion Room", st.buttons)

    def test_a_league_this_account_cannot_read_hides_create_without_watching(self) -> None:
        st = self._render(room_league="", stored=True)
        self.assertNotIn("Create Shared League", st.buttons)
        self.assertNotIn("Enter League Discussion Room", st.buttons)
        self.assertEqual(st.fragments, [])


if __name__ == "__main__":
    unittest.main()
