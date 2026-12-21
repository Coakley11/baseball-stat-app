"""Draft Room Simulator League setup through the real app (AppTest), on the QA account's league shape.

Browser QA 2026-12-12 (qa.other): the Active League is a finished 3-team Shared Live Draft ("Team A/B/C",
the account owns Team C) converted to a league. The Simulator is set to 4 teams "QA North/South/East/West",
Your Team "QA North". It then came back as "Team A" after another page, "Team 1"/"Daniel" after a refresh
or sign-in, and a new 4-team mock read as a "Hypothetical mock draft based on your Live Draft". The setup
must survive all of that. A finished Live Draft is the current board until the user restores a previous
board (owner rules 2026-12-12), and never re-takes it afterwards. Slow by design (real app).
"""

from __future__ import annotations

import copy
import json
import unittest

from tests.cloud_restore_harness import CloudRestoreHarness, Device

SIM_TEAMS = ["QA North", "QA South", "QA East", "QA West"]
LIVE_TEAMS = ["Team A", "Team B", "Team C"]
ROOM_ID = "room-9oaipz"
LIVE_PICKS = ["Aaron Judge", "Shohei Ohtani", "Juan Soto", "Bobby Witt Jr.", "Jose Ramirez", "Mookie Betts"]
LEAGUE_KEY = "fantasy_league_context_state"
RESET_PICKS = ["Aaron Judge", "Shohei Ohtani", "Juan Soto"]


def _live_rows() -> list[dict]:
    rows, pick = [], 1
    for rnd in (1, 2):
        for team in (LIVE_TEAMS if rnd == 1 else list(reversed(LIVE_TEAMS))):
            name = LIVE_PICKS[pick - 1]
            rows.append({"Round": rnd, "Pick": pick, "Team": team, "Fantasy Team": team, "Player": name,
                         "fullName": name})
            pick += 1
    return rows


def _seed_league(dev: Device) -> Device:
    """The account's Active League: the finished Live Draft, converted (archive:<room>)."""
    from fantasy_league_context import migrate_archive_to_league_context

    rows = _live_rows()
    players = {t: [{"Player": r["Player"], "playerID": r["Player"].lower().replace(" ", ""), "Primary Position": "OF"}
                   for r in rows if r["Team"] == t] for t in LIVE_TEAMS}
    entry = {"draft_id": ROOM_ID, "draft_type": "live_draft_room", "draft_name": "QA Shared", "team_name": "Team C",
             "fantasy_format": "5x5 Roto", "players": players["Team C"], "draft_board": rows,
             "league_rosters": {t: {"team_name": t, "players": players[t], "is_user_team": t == "Team C"}
                                for t in LIVE_TEAMS},
             "league_context_id": f"archive:{ROOM_ID}",
             "created_at": "2026-12-10T00:00:00+00:00", "updated_at": "2026-12-10T00:00:00+00:00"}
    dev.at.session_state["draft_archive_teams"] = [entry]
    dev.at.session_state["active_draft_archive_id"] = ROOM_ID
    dev.at.session_state[LEAGUE_KEY] = {"active_league_context_id": f"archive:{ROOM_ID}",
                                        "contexts": {f"archive:{ROOM_ID}": migrate_archive_to_league_context(entry)}}
    return dev


def _finished_live_draft(dev: Device, *, handoff: bool) -> None:
    """The account's finished Live Draft room comes back into the session (as its saved Live Draft state does).
    ``handoff``: with the handoff record an earlier visit left (an older record: no team list)."""
    from simulator_board_history import _identity

    dev.at.session_state["live_draft_room"] = {
        "draft_room_id": ROOM_ID, "status": "complete", "teams": list(LIVE_TEAMS), "pool": None, "revision": 7,
        "config": {"your_team": "Team C", "picks_per_team": 2, "rounds": 2, "scoring_type": "5x5 Roto"},
        "draft_board": _live_rows(),
    }
    if handoff:
        user_id, workspace = _identity(dev.state())
        dev.at.session_state["simulator_live_handoff"] = {
            "user_id": user_id, "workspace_id": workspace, "draft_room_id": ROOM_ID, "status": "complete",
            "board_signature": "x", "original_picks": {str(i + 1): n for i, n in enumerate(LIVE_PICKS)},
        }


class SimulatorSetupBase(CloudRestoreHarness):
    """Shared steps; the AppTests are split one per file so each stays under the per-file suite limit (240 s on the VM)."""

    def setUp(self) -> None:
        self.start_cloud()

    def _set_up(self) -> Device:
        dell = _seed_league(self.device("dell")).run()
        self.assertFalse(dell.at.exception)
        dell.at.number_input(key="room_team_count").set_value(4).run()
        dell.at.text_area(key="room_team_names").set_value("\n".join(SIM_TEAMS)).run()
        dell.at.selectbox(key="room_your_team").select("QA North").run()
        self._assert_setup(dell, "set up")
        return dell

    def _assert_setup(self, dev: Device, where: str) -> None:
        self.assertFalse(dev.at.exception, where)
        self.assertEqual(dev.state().get("active_page"), "Draft Room Simulator", where)
        self.assertEqual(dev.at.text_area(key="room_team_names").value, "\n".join(SIM_TEAMS), where)
        self.assertEqual(int(dev.at.number_input(key="room_team_count").value), 4, where)
        self.assertEqual(list(dev.at.selectbox(key="room_your_team").options), SIM_TEAMS, where)
        self.assertEqual(dev.at.selectbox(key="room_your_team").value, "QA North", where)
        board = dev.state().get("draft_room_table")
        self.assertEqual(list(dict.fromkeys(board["Team"].tolist())), SIM_TEAMS, where)
        text = " ".join(str(x.value) for x in list(dev.at.warning) + list(dev.at.info))
        self.assertNotIn("based on your Live Draft", text, where)
        self.assertNotIn("actual picks from your completed", text, where)

    def _open_simulator(self, dev: Device) -> Device:
        self.assertFalse(dev.at.exception)
        if dev.state().get("active_page") != "Draft Room Simulator":
            dev.go("Draft Room Simulator")
        return dev

    def _test_setup_survives_navigation_refresh_and_sign_in(self) -> None:
        dell = self._set_up()
        dell.pick("Aaron Judge")
        self._assert_setup(dell, "after a pick")

        # Another page and back (S1 showed "Team A"; on this branch before the fix, "Daniel").
        dell.go("Historical Explorer")
        self.assertFalse(dell.at.exception)
        self.assertEqual(dell.state().get("room_team_names"), "\n".join(SIM_TEAMS))
        dell.go("Draft Room Simulator")
        self._assert_setup(dell, "back from another page")

        # Draft Assistant with the Simulator override evaluates the Simulator team; the league keeps Team C.
        from global_fantasy_settings_state import get_active_fantasy_team

        state = dell.state()
        self.assertEqual(get_active_fantasy_team({**state, "use_simulator_board_as_fantasy_context": True}),
                         "QA North")
        self.assertEqual(state[LEAGUE_KEY]["contexts"][f"archive:{ROOM_ID}"]["my_team_name"], "Team C")

        # Refresh: a new session of this browser, restored from the saved state (showed "Team 1").
        refreshed = self._open_simulator(self.device("dell-refresh").run())
        self._assert_setup(refreshed, "refresh")
        self.assertIn("Aaron Judge", refreshed.board())

        # Sign out and in on a fresh phone: only the account's cloud copy (showed "Team 1", later "Daniel").
        self.wipe_local_disk()
        phone = self._open_simulator(self.device("phone").run())
        self._assert_setup(phone, "sign in on a fresh device")

    def _assert_live_board(self, dev: Device, where: str) -> None:
        self.assertFalse(dev.at.exception, where)
        self.assertEqual(dev.board(), LIVE_PICKS, where)
        board = dev.state().get("draft_room_table")
        self.assertEqual(list(dict.fromkeys(board["Team"].tolist())), LIVE_TEAMS, where)

    def _test_finished_live_draft_stays_current_until_a_previous_board_is_restored(self) -> None:
        # Owner rules 2026-12-12: the finished Live Draft is the current Simulator board (the user's mock is
        # kept in Previous Boards); after the user restores that mock, the Live Draft never re-takes it.
        dell = self._set_up()
        dell.pick("Juan Soto")
        _finished_live_draft(dell, handoff=False)
        dell.run()
        self._assert_live_board(dell, "finished live draft mirrored")
        dell.go("Historical Explorer")
        dell.go("Draft Room Simulator")
        self._assert_live_board(dell, "back from another page")
        archive = copy.deepcopy(dell.state()["draft_archive_teams"])
        league = copy.deepcopy(dell.state()[LEAGUE_KEY])

        refreshed = self._open_simulator(self.device("dell-refresh").run())
        self._assert_live_board(refreshed, "refresh")

        # Restore Previous Mock Draft: picks, teams, rounds and the Simulator team come back.
        refreshed.at.checkbox(key="sim_restore_confirm").check().run()
        refreshed.at.button(key="sim_restore_btn").click().run()
        refreshed.run()
        self._assert_setup(refreshed, "restored")
        self.assertEqual(refreshed.board(), ["Juan Soto"])

        again = self._open_simulator(self.device("dell-refresh-2").run())
        self._assert_setup(again, "refresh after restore")
        self.assertEqual(again.board(), ["Juan Soto"])
        self.wipe_local_disk()
        phone = self._open_simulator(self.device("phone").run())
        self._assert_setup(phone, "sign in after restore")
        self.assertEqual(phone.board(), ["Juan Soto"])
        # The saved Live Draft and the official league are untouched.
        self.assertEqual(phone.state()["draft_archive_teams"], archive)
        self.assertEqual(phone.state()[LEAGUE_KEY]["contexts"][f"archive:{ROOM_ID}"]["my_team_name"], "Team C")
        self.assertEqual(phone.state()[LEAGUE_KEY]["active_league_context_id"], league["active_league_context_id"])

    def _test_a_users_board_is_not_labelled_a_version_of_the_live_draft(self) -> None:
        # An older handoff record for this Live Draft: the user's new 4-team board, whose pick 1 equals the
        # Live Draft's, read as "Hypothetical mock draft based on your Live Draft — 1 kept, 5 undone".
        dell = self._set_up()
        _finished_live_draft(dell, handoff=True)
        dell.run()
        dell.pick("Aaron Judge")
        self._assert_setup(dell, "after a pick")
        self.assertIn("Aaron Judge", dell.board())

    def _test_reset_keeps_an_older_guest_room_off_the_new_board(self) -> None:
        # QA 2026-12-13 (qa.other): set up, Reset Draft Room Simulator, log picks; an older 2-team Shared
        # Draft the account joined as a guest (finished in another browser, never in this session) then
        # mirrored over the board as "Hypothetical mock draft ... 24 undone", with 2 teams x 20 rounds.
        dell = self._set_up()
        dell.at.number_input(key="room_rounds").set_value(3).run()
        dell.at.button(key="draft_room_reset_simulator_btn__ask_btn").click().run()
        dell.at.button(key="draft_room_reset_simulator_btn__yes_btn").click().run()
        self.assertFalse(dell.at.exception)
        dell.pick("Aaron Judge")
        rows = _live_rows()[:4]
        for row, team in zip(rows, ["Daniel", "Team B", "Team B", "Daniel"]):
            row["Team"] = row["Fantasy Team"] = team
        dell.at.session_state["live_draft_room"] = {
            "draft_room_id": "8SEBT5", "status": "complete", "teams": ["Daniel", "Team B"], "pool": None,
            "config": {"your_team": "Team B", "picks_per_team": 2, "rounds": 2, "scoring_type": "5x5 Roto"},
            "draft_board": rows, "meta": {"sync": {"revision": 9, "updated_at": 1765530000.0}},
            "live_draft_completion_record": {"completed_at": "2026-12-12T18:00:00+00:00"},
        }
        dell.run()
        dell.pick("Mike Trout")
        for dev, where in ((dell, "after picks"),
                           (self._open_simulator(self.device("dell-refresh").run()), "refresh")):
            self._assert_setup(dev, where)
            self.assertEqual(int(dev.at.number_input(key="room_rounds").value), 3, where)
            self.assertEqual(dev.board(), ["Aaron Judge", "Mike Trout"], where)
        self.wipe_local_disk()
        phone = self._open_simulator(self.device("phone").run())
        self._assert_setup(phone, "sign in")
        self.assertEqual(phone.board(), ["Aaron Judge", "Mike Trout"])

    def _test_delete_reset_set_up_save_then_refresh_keeps_names_and_label(self) -> None:
        # QA 2026-12-13 probe order: the board is a finished guest Live Draft (2 teams); Delete Live Draft
        # Room draft; Reset; Number of Teams 4; Team Names; Your Team QA North; Save; picks; refresh.
        # The account copy came back with room_team_names '' (Your Team "Team 1"), and the new board read as
        # "Hypothetical mock draft based on your Live Draft".
        dell = _seed_league(self.device("dell"))
        rows = _live_rows()[:4]
        for row, team in zip(rows, ["Daniel", "Team B", "Team B", "Daniel"]):
            row["Team"] = row["Fantasy Team"] = team
        dell.at.session_state["live_draft_room"] = {
            "draft_room_id": "8SEBT5", "status": "complete", "teams": ["Daniel", "Team B"], "pool": None,
            "config": {"your_team": "Team B", "picks_per_team": 2, "rounds": 2, "scoring_type": "5x5 Roto"},
            "draft_board": rows, "meta": {"sync": {"revision": 9, "updated_at": 1765530000.0}},
            "live_draft_completion_record": {"completed_at": "2026-12-12T18:00:00+00:00"},
        }
        dell.run()
        self.assertEqual(dell.board(), LIVE_PICKS[:4])  # the finished Live Draft is the current board
        for key in ("draft_room_delete_live_draft_btn", "draft_room_reset_simulator_btn"):
            dell.at.button(key=f"{key}__ask_btn").click().run()
            dell.at.button(key=f"{key}__yes_btn").click().run()
            self.assertFalse(dell.at.exception, key)
        dell.at.number_input(key="room_team_count").set_value(4).run()
        dell.at.text_area(key="room_team_names").set_value("\n".join(SIM_TEAMS)).run()
        dell.at.selectbox(key="room_your_team").select("QA North").run()
        dell.click("Save Draft Board Now")
        dell.pick("Aaron Judge")  # equals the old Live Draft's pick 1
        dell.pick("Mike Trout")
        self._assert_setup(dell, "set up after reset")
        self.assertEqual(dell.board(), ["Aaron Judge", "Mike Trout"])

        refreshed = self._open_simulator(self.device("dell-refresh").run())
        self._assert_setup(refreshed, "refresh")
        self.assertEqual(refreshed.board(), ["Aaron Judge", "Mike Trout"])

        # Even when the saved team names arrive blank (what QA found), the user's names come back.
        row = self.store._read()
        full = row[self.cloud_key]["metrics"]["full_session"]
        full["room_team_names"] = ""
        for block in (full.get("draft_room_state") or {}, (full.get("page_filter_state") or {}).get(
                "Draft Room Simulator") or {}):
            if "room_team_names" in block:
                block["room_team_names"] = ""
        self.store.path.write_text(json.dumps(row, default=str), encoding="utf-8")
        self.wipe_local_disk()
        phone = self._open_simulator(self.device("phone").run())
        self._assert_setup(phone, "sign in with blank saved names")

    def _test_setup_then_delete_then_reset_builds_the_new_board_from_league_setup(self) -> None:
        # QA 2026-12-13 conv_flow order: on a Live-Draft-based mock (2 teams), set League setup to 4 teams x
        # 3 rounds (QA names, QA North); Delete Live Draft Room draft; Reset Draft Room Simulator; picks.
        # The board came back "2 teams x 20 rounds, YOUR NEXT PICK Daniel": the ownership scrub that follows
        # a Reset (empty board, no fingerprint) also cleared League setup.
        dell = _seed_league(self.device("dell"))
        rows = _live_rows()[:4]
        for row, team in zip(rows, ["Daniel", "Team B", "Team B", "Daniel"]):
            row["Team"] = row["Fantasy Team"] = team
        dell.at.session_state["live_draft_room"] = {
            "draft_room_id": "8SEBT5", "status": "complete", "teams": ["Daniel", "Team B"], "pool": None,
            "config": {"your_team": "Team B", "picks_per_team": 2, "rounds": 2, "scoring_type": "5x5 Roto"},
            "draft_board": rows, "meta": {"sync": {"revision": 9, "updated_at": 1765530000.0}},
            "live_draft_completion_record": {"completed_at": "2026-12-12T18:00:00+00:00"},
        }
        dell.run()
        dell.at.button(key="sim_add_round_full_btn").click().run()
        dell.pick("Mike Trout")  # a hypothetical mock based on the Live Draft
        dell.at.number_input(key="room_team_count").set_value(4).run()
        dell.at.number_input(key="room_rounds").set_value(3).run()
        dell.at.text_area(key="room_team_names").set_value("\n".join(SIM_TEAMS)).run()
        dell.at.selectbox(key="room_your_team").select("QA North").run()
        for key in ("draft_room_delete_live_draft_btn", "draft_room_reset_simulator_btn"):
            dell.at.button(key=f"{key}__ask_btn").click().run()
            dell.at.button(key=f"{key}__yes_btn").click().run()
            self.assertFalse(dell.at.exception, key)
        board = dell.state()["draft_room_table"]
        self.assertEqual(len(board), 12)  # 4 teams x 3 rounds
        for player in ("Aaron Judge", "Corbin Carroll", "Juan Soto"):
            dell.pick(player)
        for dev, where in ((dell, "after reset and picks"),
                           (self._open_simulator(self.device("dell-refresh").run()), "refresh")):
            self._assert_setup(dev, where)
            self.assertEqual(int(dev.at.number_input(key="room_rounds").value), 3, where)
            self.assertEqual(len(dev.state()["draft_room_table"]), 12, where)
            self.assertEqual(dev.board(), ["Aaron Judge", "Corbin Carroll", "Juan Soto"], where)

    def _test_reset_on_a_2x20_board_builds_the_4x14_league_setup(self) -> None:
        # QA 2026-12-13: League setup read 4 teams x 14 rounds (QA names, QA North) on top of an existing
        # 2 x 20 board; Reset Draft Room Simulator gave "PICKS 0/40 · 2 teams x 20 rounds".
        dell = _seed_league(self.device("dell")).run()
        self.assertEqual(len(dell.state()["draft_room_table"]), 40)  # the default 2 x 20 board
        dell.pick("Aaron Judge")
        dell.pick("Mike Trout")
        dell.at.number_input(key="room_team_count").set_value(4).run()
        dell.at.number_input(key="room_rounds").set_value(14).run()
        dell.at.text_area(key="room_team_names").set_value("\n".join(SIM_TEAMS)).run()
        dell.at.selectbox(key="room_your_team").select("QA North").run()
        self.assertEqual(len(dell.state()["draft_room_table"]), 40)  # a board with picks is not rebuilt
        dell.at.button(key="draft_room_reset_simulator_btn__ask_btn").click().run()
        dell.at.button(key="draft_room_reset_simulator_btn__yes_btn").click().run()
        for dev, where in ((dell, "after reset"),
                           (self._open_simulator(self.device("dell-refresh").run()), "refresh")):
            self._assert_setup(dev, where)
            self.assertEqual(int(dev.at.number_input(key="room_rounds").value), 14, where)
            self.assertEqual(len(dev.state()["draft_room_table"]), 56, where)  # 4 x 14
            self.assertEqual(dev.board(), [], where)

    def _pick_selector(self, dev: Device) -> str:
        return str(dev.at.selectbox(key="dr_board_form_pick").value)

    def _picks_then_reset(self) -> Device:
        # Owner rules 2026-12-13: Reset clears the picks but keeps League setup and keeps the pre-reset board in
        # Previous Boards; the Pick selector starts at Pick 1 (QA showed "Pick 10 — QA West", remembered from the
        # board before, on a freshly reset board with the same team names). Three picks keep this AppTest under
        # the per-file limit; the six-pick case runs in tests/test_simulator_reset_previous_board.py.
        dell = self._set_up()
        dell.at.number_input(key="room_rounds").set_value(3).run()
        for player in RESET_PICKS:
            dell.pick(player)
        self.assertEqual(dell.board(), RESET_PICKS)
        self.assertEqual(self._pick_selector(dell), "Pick 4 — QA West")
        # The user chooses a later pick: the selector remembers it, and the reset board (same names) has that label.
        later = [o for o in dell.at.selectbox(key="dr_board_form_pick").options if o.startswith("Pick 10 ")][0]
        dell.at.selectbox(key="dr_board_form_pick").set_value(later).run()
        self.assertEqual(self._pick_selector(dell), later)  # a pick chosen on this board stays chosen
        dell.at.button(key="draft_room_reset_simulator_btn__ask_btn").click().run()
        dell.at.button(key="draft_room_reset_simulator_btn__yes_btn").click().run()
        return dell

    def _assert_reset_board(self, dev: Device, where: str) -> None:
        self._assert_setup(dev, where)
        self.assertEqual(int(dev.at.number_input(key="room_rounds").value), 3, where)
        self.assertEqual(len(dev.state()["draft_room_table"]), 12, where)
        self.assertEqual(dev.board(), [], where)
        self.assertTrue(self._pick_selector(dev).startswith("Pick 1 "), f"{where}: {self._pick_selector(dev)}")
        kept = dev.state().get("simulator_previous_boards") or []
        self.assertEqual([(e.get("label"), e.get("pick_count")) for e in kept],
                         [("Board before Reset", len(RESET_PICKS))], where)

    def _test_reset_keeps_setup_and_the_previous_board_and_starts_at_pick_1(self) -> None:
        dell = self._picks_then_reset()
        self._assert_reset_board(dell, "after reset")
        self._assert_reset_board(self._open_simulator(self.device("dell-refresh").run()), "refresh after reset")

    def _test_restore_after_reset_brings_back_picks_and_setup_at_the_next_pick(self) -> None:
        dell = self._picks_then_reset()
        self.assertEqual(dell.board(), [])
        dell.at.checkbox(key="sim_restore_confirm").check().run()
        dell.at.button(key="sim_restore_btn").click().run()  # saved in this run: no further interaction
        self.wipe_local_disk()
        phone = self._open_simulator(self.device("phone").run())
        for dev, where in ((dell, "restored"), (phone, "sign in after restore")):
            self._assert_setup(dev, where)
            self.assertEqual(dev.board(), RESET_PICKS, where)
            self.assertEqual(len(dev.state()["draft_room_table"]), 12, where)
            self.assertEqual(self._pick_selector(dev), "Pick 4 — QA West", where)

    def _test_another_account_never_adopts_this_accounts_setup(self) -> None:
        dell = self._set_up()
        dell.go("Historical Explorer")

        other = self.device("other", account=f"{self.account}_next").run()
        self.assertFalse(other.at.exception)
        if other.state().get("active_page") != "Draft Room Simulator":
            other.go("Draft Room Simulator")
        self.assertNotEqual(other.at.text_area(key="room_team_names").value, "\n".join(SIM_TEAMS))
        self.assertNotIn("QA North", list(other.at.selectbox(key="room_your_team").options))
        self.assertNotIn("simulator_setup_teams", other.state())


class SimulatorSetupThroughTheApp(SimulatorSetupBase, unittest.TestCase):
    def test_setup_survives_navigation_refresh_and_sign_in(self) -> None:
        self._test_setup_survives_navigation_refresh_and_sign_in()
