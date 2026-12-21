"""The Draft Room Simulator keeps its own League setup (team names, count, Your Team).

Owner-approved defect (QA, 2026-12-12, account qa.other, active league = a completed 3-team Shared
Live Draft "Team A/B/C"): the Simulator was set to 4 teams "QA North/South/East/West", Your Team
"QA North". Leaving the page and coming back showed "Team A"; a refresh or sign-in showed "Team 1"
and later "Daniel"; Draft Assistant's Simulator override read "Team C"; a new 4-team mock read as a
"Hypothetical mock draft based on your Live Draft".

Causes, each covered here:
- Streamlit drops the League setup widget keys on every run off the Simulator page, and
  ``room_team_names`` was not in the account copy, so the setup fell back to its defaults.
- The Active League pushed its size into ``room_team_count`` (``sync_league_defaults``).
- A finished Live Draft could re-take the board after the user explicitly restored a previous board,
  reset it or deleted the Live Draft, whenever no handoff record vouched for that move
  (``ensure_live_draft_synced_to_canonical_board``). Owner rules 2026-12-12: a Live Draft in progress
  mirrors; a finished one stays the current board until such an explicit action.
- Restoring a board kept while League setup was off-page lost its team names and rounds.
- ``board_provenance`` matched a board to the Live Draft by pick numbers alone.
"""

from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

import pandas as pd

from draft_room_state import build_snake_board, table_to_persist_dict
from simulator_team_selection import (
    SIMULATOR_SETUP_KEY,
    SIMULATOR_TEAM_KEY,
    keep_simulator_setup_off_page,
    mark_simulator_setup_shown,
    remember_simulator_setup,
    resolve_simulator_team,
    user_simulator_setup,
)

SIM_TEAMS = ["QA North", "QA South", "QA East", "QA West"]
LIVE_TEAMS = ["Team A", "Team B", "Team C"]
ROOM_ID = "room-9oaipz"
LIVE_PICKS = ["Aaron Judge", "Shohei Ohtani", "Juan Soto", "Bobby Witt Jr.", "Jose Ramirez", "Mookie Betts"]


def _auth(uid: str = "user:qa-other", external: str = "qa.other") -> dict:
    return {
        "_suite_auth_session": True,
        "_suite_auth_user_id": uid,
        "_suite_cloud_user_id": uid,
        "_suite_auth_external_id": external,
        "_suite_active_workspace_id": external,
        "_suite_owned_workspace_id": external,
    }


def _live_rows() -> list[dict]:
    rows, pick = [], 1
    for rnd in (1, 2):
        for team in (LIVE_TEAMS if rnd == 1 else list(reversed(LIVE_TEAMS))):
            name = LIVE_PICKS[pick - 1]
            rows.append({"Round": rnd, "Pick": pick, "Team": team, "Fantasy Team": team, "Player": name,
                         "fullName": name})
            pick += 1
    return rows


def _completed_room(status: str = "complete") -> dict:
    return {"draft_room_id": ROOM_ID, "status": status, "teams": list(LIVE_TEAMS), "pool": None, "revision": 7,
            "config": {"your_team": "Team C", "picks_per_team": 2, "rounds": 2, "scoring_type": "5x5 Roto"},
            "draft_board": _live_rows()}


def _user_setup_session(**extra) -> dict:
    """The user built 4 named teams in League setup and chose QA North (what the setup callback records)."""
    s = {**_auth(), "room_team_names": "\n".join(SIM_TEAMS), "room_team_count": 4, "room_rounds": 20,
         "room_your_team": "QA North", SIMULATOR_TEAM_KEY: "QA North",
         "draft_room_table": build_snake_board(SIM_TEAMS, rounds=20)}
    remember_simulator_setup(s)
    s.update(extra)
    return s


class _RecordingSession(dict):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.writes: list[str] = []

    def __setitem__(self, key, value):
        self.writes.append(key)
        super().__setitem__(key, value)


class SetupSurvivesOtherPages(unittest.TestCase):
    def test_setup_values_are_re_stored_on_runs_off_the_simulator(self) -> None:
        s = _RecordingSession({"room_team_names": "\n".join(SIM_TEAMS), "room_team_count": 4, "room_rounds": 14})
        keep_simulator_setup_off_page(s, "Historical Explorer")
        self.assertEqual(sorted(s.writes), ["room_rounds", "room_team_count", "room_team_names"])
        self.assertEqual(s["room_team_names"], "\n".join(SIM_TEAMS))
        self.assertEqual(s["room_team_count"], 4)

    def test_the_simulator_page_itself_leaves_its_widgets_alone(self) -> None:
        s = _RecordingSession({"room_team_names": "x", "room_team_count": 4})
        mark_simulator_setup_shown(s)  # the fields are on screen (before that their values are sent to the browser)
        s.writes.clear()
        keep_simulator_setup_off_page(s, "Draft Room Simulator")
        self.assertEqual(s.writes, [])

    def test_absent_values_are_not_invented(self) -> None:
        s = _RecordingSession()
        keep_simulator_setup_off_page(s, "Fantasy Lineup Assistant")
        self.assertEqual(s.writes, [])
        self.assertEqual(dict(s), {})


class UserBuiltSetup(unittest.TestCase):
    def test_setup_edit_records_the_users_teams(self) -> None:
        s = _user_setup_session()
        self.assertEqual(s[SIMULATOR_SETUP_KEY], SIM_TEAMS)
        self.assertEqual(user_simulator_setup(s), SIM_TEAMS)

    def test_a_setup_replaced_by_another_flow_is_no_longer_the_users(self) -> None:
        s = _user_setup_session()
        s["room_team_names"], s["room_team_count"] = "\n".join(LIVE_TEAMS), 3  # e.g. Keep this board / a resume
        self.assertEqual(user_simulator_setup(s), [])

    def test_unknown_setup_is_never_treated_as_the_users(self) -> None:
        self.assertEqual(user_simulator_setup({SIMULATOR_SETUP_KEY: SIM_TEAMS}), [])
        self.assertEqual(user_simulator_setup({"room_team_names": "\n".join(SIM_TEAMS), "room_team_count": 4}), [])


def _later_iso(seconds: int = 60) -> str:
    from datetime import datetime, timedelta, timezone

    return (datetime.now(timezone.utc) + timedelta(seconds=seconds)).isoformat()


def _guest_room(room_id: str, completed_at: str) -> dict:
    """A 2-team Shared Draft the account joined as a guest (Team B), finished in another browser session."""
    teams = ["Daniel", "Team B"]
    rows = [{"Round": (i // 2) + 1, "Pick": i + 1, "Team": teams[i % 2] if (i // 2) % 2 == 0 else teams[1 - i % 2],
             "Fantasy Team": "", "Player": name, "fullName": name} for i, name in enumerate(LIVE_PICKS[:4])]
    for row in rows:
        row["Fantasy Team"] = row["Team"]
    return {"draft_room_id": room_id, "status": "complete", "teams": teams, "pool": None,
            "config": {"your_team": "Team B", "picks_per_team": 2, "rounds": 2, "scoring_type": "5x5 Roto"},
            "draft_board": rows, "meta": {"sync": {"revision": 9, "updated_at": 1765530000.0}},
            "live_draft_completion_record": {"completed_at": completed_at}}


def _board_teams(s: dict) -> list[str]:
    return list(dict.fromkeys(str(t) for t in s["draft_room_table"]["Team"]))


def _board_players(s: dict) -> list[str]:
    return [str(p) for p in s["draft_room_table"]["Player"] if str(p).strip()]


def _persisted(s: dict) -> dict:
    """What a refresh or sign-in brings back: the saved keys, without this session's run-time markers."""
    keep = ("simulator_superseded_live_draft", "simulator_live_handoff", "simulator_previous_boards",
            "room_team_names", "room_team_count", "room_rounds", SIMULATOR_TEAM_KEY, "room_your_team",
            "draft_room_table", "draft_archive_teams", "fantasy_league_context_state")
    import copy as _copy

    out = {**_auth(), "live_draft_room": _completed_room()}
    out.update({k: _copy.deepcopy(s[k]) for k in keep if k in s})
    return out


class FinishedLiveDraftIsTheCurrentBoardUntilTheUserMovesOn(unittest.TestCase):
    """Owner rules 2026-12-12: a Live Draft in progress mirrors; a finished one stays the current Simulator
    board; once the user explicitly restores a previous board, resets / starts a new board or deletes the
    Live Draft, that finished Live Draft never re-takes the board; a new or changed Live Draft mirrors again."""

    def _ensure(self, s: dict) -> dict:
        from draft_room_state import ensure_live_draft_synced_to_canonical_board

        return ensure_live_draft_synced_to_canonical_board(s, reason="test")

    def _users_mock_then_finished_live_draft(self) -> dict:
        s = _user_setup_session(draft_archive_teams=[{"draft_id": ROOM_ID, "draft_type": "live_draft_room",
                                                      "draft_board": _live_rows()}],
                                fantasy_league_context_state={"active_league_context_id": f"archive:{ROOM_ID}",
                                                              "contexts": {f"archive:{ROOM_ID}": {
                                                                  "my_team_name": "Team C"}}})
        board = s["draft_room_table"].copy()
        board.loc[board["Pick"] == 1, "Player"] = "Mike Trout"
        board.loc[board["Pick"] == 2, "Player"] = "Corbin Carroll"
        s["draft_room_table"] = board
        s["live_draft_room"] = _completed_room()
        self._ensure(s)
        return s

    def test_a_live_draft_in_progress_mirrors(self) -> None:
        s = _user_setup_session(live_draft_room=_completed_room(status="in_progress"))
        self._ensure(s)
        self.assertEqual(_board_teams(s), LIVE_TEAMS)
        self.assertEqual(s["room_team_names"], "\n".join(LIVE_TEAMS))

    def test_a_finished_live_draft_becomes_and_stays_the_current_board(self) -> None:
        s = self._users_mock_then_finished_live_draft()
        self.assertEqual(_board_teams(s), LIVE_TEAMS)
        self.assertEqual(_board_players(s), LIVE_PICKS)
        # The user's mock was kept in Previous Boards before the Live Draft took the board.
        from simulator_board_history import list_previous_boards

        kept = list_previous_boards(s)
        self.assertEqual(kept[0]["teams"], SIM_TEAMS)
        # Refresh / sign-in: still the finished Live Draft.
        again = _persisted(s)
        self._ensure(again)
        self.assertEqual(_board_players(again), LIVE_PICKS)

    def test_restored_previous_board_stays_through_refresh_and_sign_in(self) -> None:
        import copy as _copy

        from simulator_board_history import list_previous_boards, restore_previous_board

        s = self._users_mock_then_finished_live_draft()
        archive, league = _copy.deepcopy(s["draft_archive_teams"]), _copy.deepcopy(s["fantasy_league_context_state"])
        s[SIMULATOR_TEAM_KEY] = "Team C"  # what the Live Draft mirror left
        res = restore_previous_board(s, list_previous_boards(s)[0]["entry_id"])
        self.assertTrue(res.get("ok"), res)
        # Picks, teams, rounds, the Simulator team and setup come back.
        self.assertEqual(_board_players(s), ["Mike Trout", "Corbin Carroll"])
        self.assertEqual(s["room_team_names"], "\n".join(SIM_TEAMS))
        self.assertEqual(s["room_team_count"], 4)
        self.assertEqual(s["room_rounds"], 20)
        self.assertEqual(s[SIMULATOR_TEAM_KEY], "QA North")
        self.assertEqual(resolve_simulator_team(s, SIM_TEAMS), ("QA North", ""))
        # Refresh / sign-in, with neither the handoff record nor this session's markers to lean on.
        for drop_handoff in (False, True):
            again = _persisted(s)
            if drop_handoff:
                again.pop("simulator_live_handoff", None)
            diag = self._ensure(again)
            if drop_handoff:  # with the handoff record the older guard already keeps the board
                self.assertEqual(diag.get("skip_reason"), "live_draft_complete_superseded_by_user")
            self.assertEqual(_board_players(again), ["Mike Trout", "Corbin Carroll"])
            self.assertEqual(again["room_team_names"], "\n".join(SIM_TEAMS))
        # The saved Live Draft and the official league are unchanged.
        self.assertEqual(s["draft_archive_teams"], archive)
        self.assertEqual(s["fantasy_league_context_state"], league)

    def test_reset_keeps_the_finished_live_draft_off_the_new_board(self) -> None:
        from draft_room_state import reset_simulator_board_only

        s = self._users_mock_then_finished_live_draft()
        reset_simulator_board_only(s)
        self.assertEqual(_board_players(s), [])
        again = _persisted(s)  # the room comes back with the account's saved Live Draft state
        again.pop("simulator_live_handoff", None)
        diag = self._ensure(again)
        self.assertEqual(diag.get("skip_reason"), "live_draft_complete_superseded_by_user")
        self.assertEqual(_board_players(again), [])

    def test_deleting_the_live_draft_stops_it_re_taking_the_board(self) -> None:
        # "Delete Live Draft Room draft" leaves the board as it is (by design); the deleted Live Draft
        # coming back from saved state must not mirror again.
        from draft_room_state import delete_live_draft_only

        s = self._users_mock_then_finished_live_draft()
        delete_live_draft_only(s)
        self.assertEqual(s["simulator_superseded_live_draft"]["draft_room_id"], ROOM_ID)
        again = _persisted(s)
        again.pop("simulator_live_handoff", None)
        again["draft_room_table"] = build_snake_board(SIM_TEAMS, rounds=20)  # the user then starts drafting
        diag = self._ensure(again)
        self.assertEqual(diag.get("skip_reason"), "live_draft_complete_superseded_by_user")
        self.assertEqual(_board_teams(again), SIM_TEAMS)

    def test_a_new_or_changed_live_draft_mirrors_again_after_a_restore(self) -> None:
        from simulator_board_history import list_previous_boards, restore_previous_board

        s = self._users_mock_then_finished_live_draft()
        restore_previous_board(s, list_previous_boards(s)[0]["entry_id"])
        newer = {**_completed_room(), "draft_room_id": "room-next",
                 "live_draft_completion_record": {"completed_at": _later_iso()}}
        again = _persisted(s)
        again["live_draft_room"] = newer
        again.pop("simulator_live_handoff", None)
        self._ensure(again)
        self.assertEqual(_board_players(again), LIVE_PICKS)
        self.assertNotIn("simulator_superseded_live_draft", again)
        # The same room still drafting mirrors as well.
        again = _persisted(s)
        again["live_draft_room"] = _completed_room(status="in_progress")
        self._ensure(again)
        self.assertEqual(_board_players(again), LIVE_PICKS)

    def test_reset_keeps_off_a_guest_room_finished_elsewhere_through_picks_refresh_and_sign_in(self) -> None:
        # QA 2026-12-13 (qa.other): Reset, then picks; an older 2-team Shared Draft the account joined as a
        # guest, finished in another browser and never loaded in this session, mirrored over the new board.
        from draft_room_state import reset_simulator_board_only

        s = _user_setup_session()
        self.assertNotIn("live_draft_room", s)
        reset_simulator_board_only(s)
        self.assertEqual(s["simulator_superseded_live_draft"]["draft_room_id"], "")
        board = s["draft_room_table"].copy()
        board.loc[board["Pick"] == 1, "Player"] = "Aaron Judge"  # equals the guest room's pick 1
        board.loc[board["Pick"] == 2, "Player"] = "Mike Trout"
        s["draft_room_table"] = board
        for room_id in ("8SEBT5", "V1Q1LV"):  # the account's finished guest rooms load afterwards
            s["live_draft_room"] = _guest_room(room_id, "2026-12-12T18:00:00+00:00")
            diag = self._ensure(s)
            self.assertEqual(diag.get("skip_reason"), "live_draft_complete_superseded_by_user", room_id)
            self.assertEqual(_board_teams(s), SIM_TEAMS)
            self.assertEqual(s["room_team_names"], "\n".join(SIM_TEAMS))
            self.assertEqual(s["room_team_count"], 4)
            self.assertEqual(s["room_rounds"], 20)
            self.assertEqual(s[SIMULATOR_TEAM_KEY], "QA North")
        # Refresh / sign-in: the saved state, with the guest room loaded again and no handoff record.
        again = _persisted(s)
        again["live_draft_room"] = _guest_room("MW07W6", "2026-12-12T19:00:00+00:00")
        self._ensure(again)
        self.assertEqual(_board_players(again), ["Aaron Judge", "Mike Trout"])
        self.assertEqual(_board_teams(again), SIM_TEAMS)

    def test_a_room_finished_after_the_reset_mirrors(self) -> None:
        from draft_room_state import reset_simulator_board_only

        s = _user_setup_session()
        reset_simulator_board_only(s)
        again = _persisted(s)  # a later visit, after that room finished in another browser
        again["live_draft_room"] = _guest_room("NEWER1", _later_iso())
        self._ensure(again)
        self.assertEqual(_board_teams(again), ["Daniel", "Team B"])
        self.assertNotIn("simulator_superseded_live_draft", again)

    def test_restoring_an_older_kept_board_without_saved_setup_uses_its_teams_and_rounds(self) -> None:
        from simulator_board_history import PREVIOUS_BOARDS_KEY, restore_previous_board

        s = {**_auth(), "room_team_names": "Daniel\nTeam 2", "room_team_count": 2, "room_rounds": 20,
             "draft_room_table": build_snake_board(["Daniel", "Team 2"], rounds=20)}
        records = build_snake_board(SIM_TEAMS, rounds=5)
        records.loc[records["Pick"] == 1, "Player"] = "Mike Trout"
        s[PREVIOUS_BOARDS_KEY] = [{"entry_id": "e1", "user_id": "user:qa-other", "workspace_id": "qa.other",
                                   "teams": SIM_TEAMS, "rounds": 5, "pick_count": 1, "settings": {},
                                   "records": records.to_dict(orient="records"), "signature": "s"}]
        self.assertTrue(restore_previous_board(s, "e1").get("ok"))
        self.assertEqual(s["room_team_names"], "\n".join(SIM_TEAMS))
        self.assertEqual(s["room_team_count"], 4)
        self.assertEqual(s["room_rounds"], 5)


class ActiveLeagueSizeDoesNotReseed(unittest.TestCase):
    def _official(self, s: dict, team_count: int = 3) -> None:
        from fantasy_settings_context import FantasySettings, SOURCE_OFFICIAL

        settings = FantasySettings()
        settings.source, settings.team_count, settings.rounds = SOURCE_OFFICIAL, team_count, 2
        settings.origin = {"team_count": SOURCE_OFFICIAL, "rounds": SOURCE_OFFICIAL}
        return settings

    def test_league_switch_keeps_the_users_team_count(self) -> None:
        import fantasy_settings_context as fsc

        s = _user_setup_session()
        with patch.object(fsc, "effective_fantasy_settings", return_value=self._official(s)):
            fsc.sync_league_defaults(s, force=True)
        self.assertEqual(s["room_team_count"], 4)
        self.assertEqual(s["room_rounds"], 20)

    def test_without_a_user_setup_the_league_size_still_applies(self) -> None:
        import fantasy_settings_context as fsc

        s = {"room_team_names": "Daniel\nTeam 2", "room_team_count": 2, "room_rounds": 20}
        with patch.object(fsc, "effective_fantasy_settings", return_value=self._official(s)):
            fsc.sync_league_defaults(s, force=True)
        self.assertEqual(s["room_team_count"], 3)


class BoardProvenance(unittest.TestCase):
    def _handoff(self, *, with_teams: bool) -> dict:
        rec = {"user_id": "user:qa-other", "workspace_id": "qa.other", "draft_room_id": ROOM_ID,
               "status": "complete", "board_signature": "x",
               "original_picks": {str(i + 1): name for i, name in enumerate(LIVE_PICKS)}}
        if with_teams:
            rec["teams"] = list(LIVE_TEAMS)
        return rec

    def _board(self, teams, picks) -> pd.DataFrame:
        board = build_snake_board(teams, rounds=4)
        for pick, name in picks.items():
            board.loc[board["Pick"] == pick, "Player"] = name
        return board

    def _provenance(self, s: dict) -> dict:
        from simulator_board_edit import board_provenance

        with patch("simulator_board_history._belongs", return_value=True):
            return board_provenance(s)

    def test_a_new_board_for_other_teams_is_not_a_version_of_the_live_draft(self) -> None:
        own = self._board(SIM_TEAMS, {1: "Aaron Judge", 2: "Mike Trout", 3: "Corbin Carroll", 4: "Kyle Tucker"})
        for with_teams in (True, False):
            s = {**_auth(), "simulator_live_handoff": self._handoff(with_teams=with_teams), "draft_room_table": own}
            if not with_teams:  # an older record: the Live Draft's teams come from its library entry
                s["draft_archive_teams"] = [{"draft_id": ROOM_ID, "draft_type": "live_draft_room",
                                             "draft_board": _live_rows()}]
            self.assertEqual(self._provenance(s)["kind"], "other", with_teams)

    def test_the_live_drafts_own_board_and_its_edits_are_still_recognised(self) -> None:
        live = self._board(LIVE_TEAMS, {i + 1: n for i, n in enumerate(LIVE_PICKS)})
        s = {**_auth(), "simulator_live_handoff": self._handoff(with_teams=True), "draft_room_table": live}
        self.assertEqual(self._provenance(s)["kind"], "live_draft")
        edited = live.copy()
        edited.loc[edited["Pick"] == 2, "Player"] = "Mike Trout"
        s["draft_room_table"] = edited
        prov = self._provenance(s)
        self.assertEqual(prov["kind"], "hypothetical")
        self.assertEqual(prov["changed_picks"], [2])

    def test_handoff_records_the_live_drafts_teams(self) -> None:
        from simulator_board_history import after_live_board_mirror

        s = {**_auth(), "draft_room_table": self._board(LIVE_TEAMS, {1: "Aaron Judge"})}
        after_live_board_mirror(s, _completed_room())
        self.assertEqual(s["simulator_live_handoff"]["teams"], LIVE_TEAMS)


class SetupTravelsWithTheAccountOnly(unittest.TestCase):
    def _apply(self, session: dict, state: dict, *, owned: bool = True) -> dict:
        from baseball_persistent_state import apply_baseball_disk_state

        st = MagicMock()
        st.session_state = session
        with patch("live_draft_state.workspace_blob_owned_by_session",
                   return_value=(owned, "owned" if owned else "external_id_mismatch")), \
                patch("fantasy_workspace_team_identity._load_shared_doc_for_context", return_value={}):
            apply_baseball_disk_state(st, state)
        return session

    def _saved(self, page: str = "Historical Explorer") -> dict:
        """The account copy as the app now saves it. The League setup is also in the Simulator's page block
        (reopening on the Simulator restores its widgets from there); the draft-room blob is left without
        it, as a save made while the user was on another page used to be."""
        setup = {"room_team_names": "\n".join(SIM_TEAMS), "room_team_count": 4, "room_rounds": 20,
                 SIMULATOR_TEAM_KEY: "QA North", "room_your_team": "QA North"}
        return {"active_page": page, "page_filter_state": {"Draft Room Simulator": dict(setup)},
                "draft_room_state": table_to_persist_dict(build_snake_board(SIM_TEAMS, rounds=20), settings={}),
                SIMULATOR_SETUP_KEY: list(SIM_TEAMS), **setup}

    def test_setup_is_part_of_the_account_copy(self) -> None:
        import baseball_persistent_state as bps
        from live_draft_navigation import PRIVATE_SIMULATOR_RUNTIME_KEYS

        for key in ("room_team_names", SIMULATOR_SETUP_KEY):
            self.assertIn(key, bps._GLOBAL_KEYS)
            self.assertIn(key, bps._DRAFT_ROOM_SETTINGS_GLOBALS)
            self.assertIn(key, PRIVATE_SIMULATOR_RUNTIME_KEYS)
        self.assertIn("simulator_superseded_live_draft", bps._WORKFLOW_KEYS)

    def test_refresh_or_sign_in_restores_names_count_and_your_team(self) -> None:
        for page in ("Historical Explorer", "Draft Room Simulator"):
            s = self._apply({**_auth(), "page_filter_state": {}}, self._saved(page))
            self.assertEqual(s["room_team_names"], "\n".join(SIM_TEAMS), page)
            self.assertEqual(s["room_team_count"], 4, page)
            self.assertEqual(user_simulator_setup(s), SIM_TEAMS, page)
            self.assertEqual(resolve_simulator_team(s, SIM_TEAMS), ("QA North", ""), page)

    def test_a_foreign_accounts_setup_is_never_adopted(self) -> None:
        # Also when the foreign copy reopens on the Simulator, whose widgets restore from its page block.
        for page in ("Historical Explorer", "Draft Room Simulator"):
            s = self._apply({**_auth("user:qa-next", "qa.next"), "page_filter_state": {}}, self._saved(page),
                            owned=False)
            self.assertNotEqual(s.get("room_team_names"), "\n".join(SIM_TEAMS), page)
            self.assertNotEqual(s.get("room_team_count"), 4, page)
            self.assertNotIn(SIMULATOR_SETUP_KEY, s)
            self.assertNotEqual(s.get(SIMULATOR_TEAM_KEY), "QA North", page)

    def test_sign_out_clears_the_setup(self) -> None:
        from baseball_persistent_state import clear_baseball_account_workspace

        s = self._apply({**_auth(), "page_filter_state": {}}, self._saved())
        clear_baseball_account_workspace(s)
        for key in ("room_team_names", "room_team_count", SIMULATOR_SETUP_KEY, SIMULATOR_TEAM_KEY):
            self.assertNotIn(key, s)


if __name__ == "__main__":
    unittest.main()


class DraftAssistantReadsTheRestoredBoardAtOnce(unittest.TestCase):
    """Restore → the Draft Assistant (Simulator override on) reads the restored board in the same run: its team,
    rosters, the players still available and positional needs; nothing cached from the replaced board."""

    POOL = pd.DataFrame([
        {"fullName": "Aaron Judge", "playerID": "judgeaa01", "Primary Position": "OF", "Position": "OF"},
        {"fullName": "Shohei Ohtani", "playerID": "ohtansh01", "Primary Position": "DH", "Position": "DH"},
        {"fullName": "Juan Soto", "playerID": "sotoju01", "Primary Position": "OF", "Position": "OF"},
        {"fullName": "Bobby Witt Jr.", "playerID": "wittbo02", "Primary Position": "SS", "Position": "SS"},
        {"fullName": "Jose Ramirez", "playerID": "ramirjo01", "Primary Position": "3B", "Position": "3B"},
        {"fullName": "Mookie Betts", "playerID": "bettsmo01", "Primary Position": "SS", "Position": "SS"},
        {"fullName": "Mike Trout", "playerID": "troutmi01", "Primary Position": "OF", "Position": "OF"},
        {"fullName": "Corbin Carroll", "playerID": "carroco02", "Primary Position": "OF", "Position": "OF"},
        {"fullName": "Freddie Freeman", "playerID": "freemfr01", "Primary Position": "1B", "Position": "1B"},
    ])

    SLOTS = {"slots": {"C": 1, "1B": 1, "2B": 1, "3B": 1, "SS": 1, "OF": 3, "UTIL": 1}}

    def _read(self, s: dict) -> dict:
        from active_team_context import resolve_active_team_context
        from draft_ami_helpers import infer_draft_assistant_needs
        from draft_assistant_board import effective_source_board
        from fantasy_context_source import (
            get_effective_fantasy_context,
            resolve_fantasy_workflow_source_descriptor,
        )
        from fantasy_waiver_wire import my_team_roster_dataframe

        ctx = resolve_active_team_context(s, pool_df=self.POOL)
        league = get_effective_fantasy_context(s) or {}
        board = effective_source_board(s)
        roster = my_team_roster_dataframe(league) if league else pd.DataFrame()
        name_col = next((c for c in ("player_name", "Player", "fullName", "Name") if c in roster.columns), None)
        if name_col and "Primary Position" not in roster.columns:
            pos = dict(zip(self.POOL["fullName"], self.POOL["Primary Position"]))
            roster = roster.assign(**{"Primary Position": roster[name_col].map(pos).fillna("")})
        needs, _ = infer_draft_assistant_needs(roster, self.POOL, config=self.SLOTS)
        desc = resolve_fantasy_workflow_source_descriptor(s)
        return {
            "team": ctx.active_team,
            "drafted": sorted(ctx.drafted_names),
            "available": sorted(ctx.available_pool(self.POOL)["fullName"]),
            "league_teams": sorted((league.get("league_rosters") or {}).keys()),
            "league_my_team": league.get("my_team_name"),
            "my_roster": sorted(roster[name_col].astype(str)) if name_col else [],
            "position_needs": list(needs),
            "board_players": sorted(str(p) for p in board.get("Player", []) if str(p).strip()),
            "descriptor": {k: desc.get(k) for k in ("my_team_name", "team_names", "board_pick_count", "source_kind")},
        }

    def test_restore_is_read_immediately_with_no_stale_cache(self) -> None:
        import copy as _copy

        from simulator_board_history import list_previous_boards, restore_previous_board

        s = FinishedLiveDraftIsTheCurrentBoardUntilTheUserMovesOn()._users_mock_then_finished_live_draft()
        s["use_simulator_board_as_fantasy_context"] = True
        before = self._read(s)  # warms every cache on the Live Draft board
        self.assertEqual(before["board_players"], sorted(LIVE_PICKS))
        self.assertEqual(before["team"], "Team C")

        self.assertTrue(restore_previous_board(s, list_previous_boards(s)[0]["entry_id"]).get("ok"))
        after = self._read(s)  # same run, no refresh
        self.assertEqual(after["team"], "QA North")
        self.assertEqual(after["board_players"], ["Corbin Carroll", "Mike Trout"])
        self.assertEqual(after["drafted"], ["Corbin Carroll", "Mike Trout"])
        self.assertEqual(after["my_roster"], ["Mike Trout"])  # QA North's pick 1
        self.assertNotEqual(after["position_needs"], before["position_needs"])
        self.assertIn("SS", after["position_needs"])  # Team C had its SS; QA North (an OF only) does not
        self.assertEqual(after["descriptor"]["my_team_name"], "QA North")
        self.assertEqual(after["descriptor"]["board_pick_count"], 2)
        self.assertEqual(after["league_teams"], sorted(SIM_TEAMS))
        self.assertEqual(after["league_my_team"], "QA North")
        self.assertNotIn("Mike Trout", after["available"])
        self.assertIn("Aaron Judge", after["available"])  # a Live Draft pick, free again on this board
        # Identical to a fresh read of the restored state (nothing kept from the Live Draft board).
        fresh = {k: _copy.deepcopy(v) for k, v in s.items() if not k.startswith("_") or k.startswith("_suite")}
        self.assertEqual(after, self._read(fresh))


class BlankTeamNamesNeverReplaceTheUsersSetup(unittest.TestCase):
    """QA 2026-12-13: the account copy ended with room_team_names '' and simulator_setup_teams
    ['Team 1'..'Team 4'], so a refresh showed "Team 1"."""

    def test_blank_names_do_not_overwrite_the_recorded_setup(self) -> None:
        from simulator_team_selection import remember_simulator_setup

        s = _user_setup_session()
        s["room_team_names"] = ""
        self.assertEqual(remember_simulator_setup(s), SIM_TEAMS)
        self.assertEqual(s[SIMULATOR_SETUP_KEY], SIM_TEAMS)
        fresh = {"room_team_names": "", "room_team_count": 4}
        remember_simulator_setup(fresh)
        self.assertNotIn(SIMULATOR_SETUP_KEY, fresh)

    def test_blank_or_missing_names_come_back_from_the_recorded_setup(self) -> None:
        from simulator_team_selection import restore_blank_setup_names

        for names in ("", "  \n ", None):
            s = {"room_team_count": 4, SIMULATOR_SETUP_KEY: list(SIM_TEAMS), SIMULATOR_TEAM_KEY: "QA North"}
            if names is not None:
                s["room_team_names"] = names
            self.assertTrue(restore_blank_setup_names(s))
            self.assertEqual(s["room_team_names"], "\n".join(SIM_TEAMS))
            self.assertEqual(resolve_simulator_team(s, SIM_TEAMS), ("QA North", ""))
        typed = {"room_team_names": "A\nB", "room_team_count": 2, SIMULATOR_SETUP_KEY: list(SIM_TEAMS)}
        self.assertFalse(restore_blank_setup_names(typed))
        self.assertEqual(typed["room_team_names"], "A\nB")
        self.assertFalse(restore_blank_setup_names({"room_team_names": "", "room_team_count": 4}))


class ProvenanceAfterTheUserMovesOn(unittest.TestCase):
    """QA 2026-12-13: after Delete Live Draft and Reset, a new 4-team board read as "Hypothetical mock draft
    based on your Live Draft — 1 kept, 3 changed, 24 undone" (an older 2-team Live Draft's handoff record)."""

    def _session(self) -> dict:
        board = build_snake_board(SIM_TEAMS, rounds=3)
        for pick, name in {1: "Aaron Judge", 2: "Mike Trout", 3: "Corbin Carroll", 4: "Kyle Tucker"}.items():
            board.loc[board["Pick"] == pick, "Player"] = name
        handoff = {"user_id": "user:qa-other", "workspace_id": "qa.other", "draft_room_id": "8SEBT5",
                   "status": "complete", "board_signature": "x", "at": "2026-12-12T18:05:00+00:00",
                   "original_picks": {str(i + 1): n for i, n in enumerate((LIVE_PICKS * 5)[:28])}}
        return {**_auth(), "simulator_live_handoff": handoff, "draft_room_table": board}

    def _kind(self, s: dict) -> str:
        from simulator_board_edit import board_provenance

        return board_provenance(s)["kind"]

    def test_before_any_move_the_old_label_logic_applies(self) -> None:
        self.assertEqual(self._kind(self._session()), "hypothetical")  # what QA saw: teams unknown, picks overlap

    def test_after_reset_or_deleting_the_live_draft_the_board_is_its_own(self) -> None:
        from simulator_board_history import note_live_draft_superseded

        for reason in ("reset_simulator_board", "delete_live_draft", "delete_active_draft"):
            s = self._session()
            note_live_draft_superseded(s, reason=reason)
            self.assertEqual(self._kind(s), "other", reason)

    def test_a_later_live_draft_mirror_is_labelled_again(self) -> None:
        from simulator_board_history import after_live_board_mirror, note_live_draft_superseded

        s = self._session()
        note_live_draft_superseded(s, reason="reset_simulator_board")
        s["draft_room_table"] = _board_with(LIVE_TEAMS, LIVE_PICKS)
        after_live_board_mirror(s, _completed_room())
        self.assertEqual(self._kind(s), "live_draft")


def _board_with(teams, picks) -> pd.DataFrame:
    board = build_snake_board(teams, rounds=2)
    for i, name in enumerate(picks):
        board.loc[board["Pick"] == i + 1, "Player"] = name
    return board


class ResetKeepsLeagueSetup(unittest.TestCase):
    def test_board_fingerprint_scrub_keeps_setup_and_account_change_clears_it(self) -> None:
        from live_draft_navigation import clear_private_baseball_simulator_runtime

        for reason, kept in (("missing_current_board_fingerprint", True), ("mismatch_board_fingerprint", True),
                             ("mismatch_workspace_id", False), ("auth_sign_out", False),
                             ("legacy_unowned_board_rejected", False)):
            s = _user_setup_session()
            clear_private_baseball_simulator_runtime(s, reason=reason)
            self.assertNotIn("draft_room_table", s, reason)
            for key in ("room_team_names", "room_team_count", "room_rounds", SIMULATOR_SETUP_KEY):
                self.assertEqual(key in s, kept, (reason, key))
