"""The Draft Room Simulator keeps its own League setup (team names, count, Your Team).

Owner-approved defect (QA, 2026-12-12, account qa.other, active league = a completed 3-team Shared
Live Draft "Team A/B/C"): the Simulator was set to 4 teams "QA North/South/East/West", Your Team
"QA North". Leaving the page and coming back showed "Team A"; a refresh or sign-in showed "Team 1"
and later "Daniel"; Draft Assistant's Simulator override read "Team C"; a new 4-team mock read as a
"Hypothetical mock draft based on your Live Draft".

Causes, each covered here:
- Streamlit drops the League setup widget keys on every run off the Simulator page, and
  ``room_team_names`` was not in the account copy, so the setup fell back to its defaults.
- The finished Live Draft re-seeded an empty Simulator board, its team names, count, rounds and
  Your Team (``ensure_live_draft_synced_to_canonical_board``); the Active League pushed its size into
  ``room_team_count`` (``fantasy_settings_context.sync_league_defaults``).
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
    remember_simulator_setup,
    resolve_simulator_team,
    user_setup_differs_from,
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
        self.assertTrue(user_setup_differs_from(s, LIVE_TEAMS))
        self.assertFalse(user_setup_differs_from(s, SIM_TEAMS))

    def test_a_setup_replaced_by_another_flow_is_no_longer_the_users(self) -> None:
        s = _user_setup_session()
        s["room_team_names"], s["room_team_count"] = "\n".join(LIVE_TEAMS), 3  # e.g. Keep this board / a resume
        self.assertEqual(user_simulator_setup(s), [])
        self.assertFalse(user_setup_differs_from(s, LIVE_TEAMS))

    def test_unknown_setup_is_never_treated_as_the_users(self) -> None:
        self.assertEqual(user_simulator_setup({SIMULATOR_SETUP_KEY: SIM_TEAMS}), [])
        self.assertEqual(user_simulator_setup({"room_team_names": "\n".join(SIM_TEAMS), "room_team_count": 4}), [])


class CompletedLiveDraftDoesNotReseed(unittest.TestCase):
    def _ensure(self, s: dict) -> dict:
        from draft_room_state import ensure_live_draft_synced_to_canonical_board

        return ensure_live_draft_synced_to_canonical_board(s, reason="test")

    def test_users_empty_board_keeps_its_teams_when_the_active_league_is_a_finished_live_draft(self) -> None:
        s = _user_setup_session(live_draft_room=_completed_room())
        diag = self._ensure(s)
        self.assertEqual(diag.get("skip_reason"), "live_draft_complete_simulator_user_setup")
        self.assertEqual(s["room_team_names"], "\n".join(SIM_TEAMS))
        self.assertEqual(s["room_team_count"], 4)
        self.assertEqual(s["room_rounds"], 20)
        self.assertEqual(s[SIMULATOR_TEAM_KEY], "QA North")
        board = s["draft_room_table"]
        self.assertEqual(list(dict.fromkeys(board["Team"])), SIM_TEAMS)
        self.assertEqual(resolve_simulator_team(s, SIM_TEAMS), ("QA North", ""))

    def test_users_board_with_a_pick_matching_the_live_draft_is_kept(self) -> None:
        s = _user_setup_session(live_draft_room=_completed_room())
        board = s["draft_room_table"].copy()
        board.loc[board["Pick"] == 1, "Player"] = "Aaron Judge"  # the Live Draft's own pick 1
        s["draft_room_table"] = board
        self._ensure(s)
        self.assertEqual(list(dict.fromkeys(s["draft_room_table"]["Team"])), SIM_TEAMS)
        self.assertEqual(s["room_team_count"], 4)

    def test_without_a_user_setup_the_finished_live_draft_still_fills_an_empty_board(self) -> None:
        s = {**_auth(), "live_draft_room": _completed_room(), "room_team_names": "Daniel\nTeam 2",
             "room_team_count": 2, "draft_room_table": build_snake_board(["Daniel", "Team 2"], rounds=20)}
        self._ensure(s)
        self.assertEqual(s["room_team_names"], "\n".join(LIVE_TEAMS))
        self.assertEqual(int(s["room_team_count"]), 3)

    def test_a_live_draft_in_progress_still_mirrors_over_a_user_setup(self) -> None:
        s = _user_setup_session(live_draft_room=_completed_room(status="in_progress"))
        self._ensure(s)
        self.assertEqual(s["room_team_names"], "\n".join(LIVE_TEAMS))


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
