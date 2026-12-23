"""Simulator -> Live Draft conversion (Phase A): exact carry-over, all-or-nothing, idempotent."""

from __future__ import annotations

import copy
import threading
import time
import unittest
import unittest.mock

import pandas as pd

import simulator_live_conversion as slc
from live_draft_state import live_draft_get_available, write_canonical_live_draft_state
from live_draft_termination import reset_live_runtime_for_new_live_draft
from live_draft_timer_logic import live_draft_current_slot

TEAMS = ["Daniel", "Team 2", "Team 3"]
SLOTS_6 = {"C": 1, "1B": 1, "2B": 1, "3B": 0, "SS": 1, "OF": 1, "DH": 1, "P": 0, "BN": 0}  # 6 rounds


def _pool(extra: list[dict] | None = None) -> pd.DataFrame:
    rows = [
        {"playerID": "c1", "fullName": "Adley Rutschman", "Primary Position": "C"},
        {"playerID": "c2", "fullName": "Cal Raleigh", "Primary Position": "C"},
        {"playerID": "c3", "fullName": "William Contreras", "Primary Position": "C"},
        {"playerID": "f1", "fullName": "Freddie Freeman", "Primary Position": "1B"},
        {"playerID": "f2", "fullName": "Matt Olson", "Primary Position": "1B"},
        {"playerID": "f3", "fullName": "Pete Alonso", "Primary Position": "1B"},
        {"playerID": "s1", "fullName": "Marcus Semien", "Primary Position": "2B"},
        {"playerID": "s2", "fullName": "Jose Altuve", "Primary Position": "2B"},
        {"playerID": "s3", "fullName": "Ozzie Albies", "Primary Position": "2B"},
        {"playerID": "ss1", "fullName": "Bobby Witt Jr.", "Primary Position": "SS"},
        {"playerID": "ss2", "fullName": "Francisco Lindor", "Primary Position": "SS"},
        {"playerID": "ss3", "fullName": "Trea Turner", "Primary Position": "SS"},
        {"playerID": "o1", "fullName": "Aaron Judge", "Primary Position": "OF"},
        {"playerID": "o2", "fullName": "Juan Soto", "Primary Position": "OF"},
        {"playerID": "o3", "fullName": "Ronald Acuna Jr.", "Primary Position": "OF"},
        {"playerID": "u1", "fullName": "Shohei Ohtani", "Primary Position": "DH"},
        {"playerID": "u2", "fullName": "Yordan Alvarez", "Primary Position": "DH"},
        {"playerID": "u3", "fullName": "Kyle Schwarber", "Primary Position": "DH"},
        {"playerID": "vg_sr", "fullName": "Vladimir Guerrero", "Primary Position": "1B"},
        {"playerID": "vg_jr", "fullName": "Vladimir Guerrero Jr.", "Primary Position": "1B"},
        {"playerID": "ws_c", "fullName": "Will Smith", "Primary Position": "C"},
        {"playerID": "ws_p", "fullName": "Will Smith", "Primary Position": "RP"},
        {"playerID": "p1", "fullName": "Gerrit Cole", "Primary Position": "SP"},
    ]
    return pd.DataFrame(rows + list(extra or []))


def _board(players: list[str], *, teams: list[str] = TEAMS, rounds: int = 6) -> pd.DataFrame:
    rows = []
    for pick in range(1, len(teams) * rounds + 1):
        rnd, team = slc.snake_team_for_pick(teams, pick)
        rows.append({"Round": rnd, "Pick": pick, "Team": team,
                     "Player": players[pick - 1] if pick <= len(players) else ""})
    return pd.DataFrame(rows)


def _init_room(config: dict, pool: pd.DataFrame) -> dict:
    """Mirror of streamlit_app.live_draft_init_room (snake pick order, empty board)."""
    teams = list(config.get("teams", []))
    order, n = [], 1
    for rnd in range(1, int(config["picks_per_team"]) + 1):
        for team in (teams if rnd % 2 == 1 else list(reversed(teams))):
            order.append({"Round": rnd, "Pick": n, "Team": team})
            n += 1
    room = {
        "draft_room_id": f"R{time.perf_counter_ns() % 10**8}", "config": config, "status": "not_started",
        "teams": teams, "pick_order": order, "current_pick_index": 0, "drafted_player_ids": [],
        "draft_board": [], "rosters": {t: [] for t in teams}, "pool": pool.copy(),
        "timer_started_at": None, "timer_deadline": None, "timer_handled_index": -1,
        "meta": {"turn_model": {"current_pick_index": 0}, "sync": {"revision": 0}},
    }
    from live_draft_team_identity import ensure_room_team_slots

    ensure_room_team_slots(room)
    return room


# Daniel: picks 1, 6, 7 (C, 1B, 2B) · Team 2: 2, 5, 8 (1B, OF, C) · Team 3: 3, 4 (2B, SS).
FIRST_EIGHT = ["Adley Rutschman", "Freddie Freeman", "Marcus Semien", "Bobby Witt Jr.", "Aaron Judge",
               "Matt Olson", "Jose Altuve", "Cal Raleigh"]


def _session(players: list[str] | None = None, **extra) -> dict:
    session = {
        "draft_room_table": _board(FIRST_EIGHT if players is None else players),
        "room_your_team": "Daniel",
        "draft_queue": ["Aaron Judge", "Juan Soto"],
        "workflow_favorite_targets": ["Bobby Witt Jr."],
        "draft_assistant_focus_players": ["Pete Alonso"],
        "simulator_previous_boards": [{"entry_id": "keep", "user_id": "", "records": []}],
        "_simulator_board_epoch": 3,
        "live_slot_c": 1, "live_slot_1b": 1, "live_slot_2b": 1, "live_slot_3b": 0, "live_slot_ss": 1,
        "live_slot_of": 1, "live_slot_dh": 1, "live_slot_p": 0, "live_slot_bench": 0,
    }
    session.update(extra)
    # Phase B: Start plans from the roster confirmed in the panel. These Phase A tests confirm a
    # Position-based roster equal to the Live setup slots they used before.
    session.setdefault(slc.CONFIRMED_ROSTER_KEY, {
        "mode": slc.ROSTER_MODE_POSITIONS,
        "position_slots": {pos: int(session.get(key) or 0) for pos, key in slc.LIVE_SLOT_KEYS.items()},
        "source": slc.SOURCE_SAVED,
        "source_label": slc.SAVED_SETTINGS_LABEL,
        "mismatch_confirmed": False,
    })
    return session


SIM_KEYS = ("draft_room_table", "draft_room_state", "draft_room_board_editor_cache", "simulated_draft_room_table",
            "draft_queue", "workflow_favorite_targets", "draft_assistant_focus_players",
            "simulator_previous_boards", "resumable_live_draft_slot", "_simulator_board_epoch", "room_team_names",
            "room_rounds", "room_team_count")


def _sim_snapshot(session: dict) -> dict:
    out = {}
    for key in SIM_KEYS:
        val = session.get(key, "<absent>")
        out[key] = val.to_dict("records") if isinstance(val, pd.DataFrame) else copy.deepcopy(val)
    return out


def _convert(session: dict, pool: pd.DataFrame | None = None, *, owner: str | None = None) -> dict:
    """The Start handler's sequence: plan -> gates -> one claimed room -> install into the session."""
    pool = _pool() if pool is None else pool
    plan = slc.plan_from_session(session, pool=pool)
    gate = slc.gate_conversion(session, plan)
    if gate.get("already"):
        return {"status": "already", "plan": plan, "gate": gate}
    if not gate["ok"]:
        return {"status": "blocked", "plan": plan, "gate": gate}
    status, room = slc.claim_conversion(
        slc.conversion_owner(session) if owner is None else owner,
        plan["conversion_key"],
        lambda: slc.build_converted_room(plan, {"timer_seconds": 60}, pool, init_room_fn=_init_room),
        retired_ids=slc.retired_draft_ids(session),
    )
    write_canonical_live_draft_state(session, room, reason="start_draft", local_edit=True)
    session["room_your_team"] = plan["your_team"]
    reset_live_runtime_for_new_live_draft(session)
    slc.switch_draft_assistant_to_converted_draft(session)
    return {"status": status, "plan": plan, "gate": gate, "room": room}


class _Base(unittest.TestCase):
    def setUp(self) -> None:
        slc.reset_registry_for_tests()


class TestCarryOverExactly(_Base):
    def test_every_pick_keeps_its_number_and_team(self) -> None:
        session = _session()
        out = _convert(session)
        self.assertEqual(out["status"], "created")
        room = out["room"]
        self.assertEqual(room["teams"], TEAMS)
        self.assertEqual(room["config"]["picks_per_team"], 6)
        self.assertEqual(len(room["pick_order"]), 18)
        board = _board(FIRST_EIGHT)
        for rec in room["draft_board"]:
            src = board[board["Pick"] == rec["Pick"]].iloc[0]
            self.assertEqual(rec["fullName"], src["Player"])
            self.assertEqual(rec["Team"], src["Team"])
            self.assertEqual(rec["Fantasy Team"], src["Team"])
            self.assertIn(rec, room["rosters"][src["Team"]])
        self.assertEqual([r["Pick"] for r in room["draft_board"]], list(range(1, 9)))
        self.assertEqual(room["config"]["your_team"], "Daniel")
        self.assertEqual(room["config"]["draft_type"], "snake")

    def test_live_setup_team_count_and_rounds_never_override(self) -> None:
        session = _session(live_draft_team_count=12, live_draft_picks_per_team=23)
        room = _convert(session)["room"]
        self.assertEqual(len(room["teams"]), 3)
        self.assertEqual(room["config"]["num_teams"], 3)
        self.assertEqual(room["config"]["picks_per_team"], 6)

    def test_previously_shifting_board_is_blocked_not_shifted(self) -> None:
        # Old replay skipped "Unknown Player" at pick 2, so Freeman (pick 3, Team 3) landed on Team 2.
        players = ["Adley Rutschman", "Unknown Player", "Freddie Freeman"]
        session = _session(players)
        before = _sim_snapshot(session)
        out = _convert(session)
        self.assertEqual(out["status"], "blocked")
        text = " ".join(out["gate"]["problems"])
        self.assertIn("Pick 2 (Team 2): Unknown Player", text)
        self.assertNotIn("live_draft_room", session)
        self.assertNotIn("live_draft_state", session)
        self.assertEqual(_sim_snapshot(session), before)

    def test_board_out_of_snake_order_is_blocked(self) -> None:
        board = _board(FIRST_EIGHT)
        board.loc[board["Pick"] == 4, "Team"] = "Team 2"  # round 2 should start with Team 3
        board.loc[board["Pick"] == 5, "Team"] = "Team 3"
        session = _session(draft_room_table=board)
        plan = slc.plan_from_session(session, pool=_pool())
        self.assertFalse(plan["ok"])
        self.assertTrue(any("not in snake order" in p for p in plan["problems"]))

    def test_gap_before_filled_pick_is_blocked(self) -> None:
        players = ["Adley Rutschman", "", "Freddie Freeman"]
        plan = slc.plan_from_session(_session(players), pool=_pool())
        self.assertFalse(plan["ok"])
        self.assertTrue(any("Pick 2 is empty but later picks are filled" in p for p in plan["problems"]))


class TestIdentity(_Base):
    def test_jr_and_sr_are_different_players(self) -> None:
        index = slc.build_pool_identity_index(_pool())
        jr, _ = slc.resolve_player("Vladimir Guerrero Jr.", "", index)
        sr, _ = slc.resolve_player("Vladimir Guerrero", "", index)
        self.assertEqual(jr["playerID"], "vg_jr")
        self.assertEqual(sr["playerID"], "vg_sr")
        # No suffix stripping and no last-name fallback.
        missing, reason = slc.resolve_player("Ronald Acuna", "", index)
        self.assertIsNone(missing)
        self.assertIn("no player with exactly this name", reason)
        nope, _ = slc.resolve_player("Mike Judge", "", index)
        self.assertIsNone(nope)

    def test_accents_case_and_punctuation_normalise(self) -> None:
        index = slc.build_pool_identity_index(_pool())
        row, _ = slc.resolve_player("ronald acuña jr", "", index)
        self.assertEqual(row["playerID"], "o3")
        self.assertEqual(slc.identity_name_key("J. D. Martinez"), slc.identity_name_key("J.D. Martinez"))

    def test_identical_names_are_ambiguous_and_block(self) -> None:
        session = _session(["Will Smith"])
        out = _convert(session)
        self.assertEqual(out["status"], "blocked")
        self.assertTrue(any("2 players in the Live Draft player pool have this name" in p
                            for p in out["gate"]["problems"]))
        self.assertNotIn("live_draft_room", session)

    def test_stable_player_id_wins_over_name(self) -> None:
        board = _board(["Will Smith"])
        board["playerID"] = ["ws_p"] + [""] * (len(board) - 1)
        session = _session(draft_room_table=board, live_slot_p=1, live_slot_dh=0)  # ws_p is a pitcher
        room = _convert(session)["room"]
        self.assertEqual(room["draft_board"][0]["playerID"], "ws_p")

    def test_unknown_player_id_blocks(self) -> None:
        board = _board(["Aaron Judge"])
        board["playerID"] = ["zzz"] + [""] * (len(board) - 1)
        plan = slc.plan_from_session(_session(draft_room_table=board), pool=_pool())
        self.assertFalse(plan["ok"])
        self.assertTrue(any("player id zzz" in p for p in plan["problems"]))

    def test_missing_player_blocks_and_nothing_is_created(self) -> None:
        plan = slc.plan_from_session(_session(["Aaron Judge", "Nobody Atall"]), pool=_pool())
        self.assertFalse(plan["ok"])
        with self.assertRaises(slc.ConversionError):
            slc.build_converted_room(plan, {}, _pool(), init_room_fn=_init_room)


class TestPicksAndClock(_Base):
    def test_zero_picks(self) -> None:
        session = _session([])
        before = _sim_snapshot(session)
        out = _convert(session)
        room = out["room"]
        self.assertEqual(room["draft_board"], [])
        self.assertEqual(room["current_pick_index"], 0)
        self.assertEqual(live_draft_current_slot(room)["Team"], "Daniel")
        self.assertEqual(out["plan"]["next_pick"], 1)
        self.assertEqual(_sim_snapshot(session), before)

    def test_partial_next_pick_and_team_on_the_clock(self) -> None:
        players = FIRST_EIGHT[:5]  # 3 teams: picks 4,5,6 are Team 3, Team 2, Daniel
        out = _convert(_session(players))
        room = out["room"]
        self.assertEqual(room["current_pick_index"], 5)
        slot = live_draft_current_slot(room)
        self.assertEqual((slot["Pick"], slot["Round"], slot["Team"]), (6, 2, "Daniel"))
        self.assertEqual((out["plan"]["next_pick"], out["plan"]["next_team"]), (6, "Daniel"))

    def test_complete_simulator_is_blocked_with_no_extra_picks(self) -> None:
        names = ["Adley Rutschman", "Cal Raleigh", "William Contreras", "Freddie Freeman", "Matt Olson",
                 "Pete Alonso", "Marcus Semien", "Jose Altuve", "Ozzie Albies", "Bobby Witt Jr.",
                 "Francisco Lindor", "Trea Turner", "Aaron Judge", "Juan Soto", "Ronald Acuna Jr.",
                 "Shohei Ohtani", "Yordan Alvarez", "Kyle Schwarber"]
        session = _session(names)
        out = _convert(session)
        self.assertEqual(out["status"], "blocked")
        self.assertTrue(out["plan"]["complete"])
        self.assertTrue(any("already complete" in p and "Set Active Draft" in p for p in out["gate"]["problems"]))
        self.assertNotIn("live_draft_room", session)

    def test_drafted_players_leave_the_live_pool_only(self) -> None:
        session = _session()
        queue_before = list(session["draft_queue"])
        room = _convert(session)["room"]
        available = set(live_draft_get_available(room)["fullName"])
        for name in FIRST_EIGHT:
            self.assertNotIn(name, available)
        self.assertIn("Juan Soto", available)
        self.assertEqual(session["draft_queue"], queue_before)  # Judge stays queued (marked drafted per draft)
        self.assertEqual(sorted(room["drafted_player_ids"]), sorted(["c1", "f1", "s1", "ss1", "o1", "c2", "f2", "s2"]))


class TestSimulatorPreserved(_Base):
    def test_board_queue_watchlist_history_unchanged(self) -> None:
        for players in (FIRST_EIGHT, []):
            slc.reset_registry_for_tests()
            session = _session(players, resumable_live_draft_slot=None)
            before = _sim_snapshot(session)
            out = _convert(session)
            self.assertEqual(out["status"], "created")
            self.assertEqual(_sim_snapshot(session), before)

    def test_handler_never_resets_simulator_for_a_conversion(self) -> None:
        from pathlib import Path

        src = (Path(__file__).resolve().parents[1] / "streamlit_app.py").read_text(encoding="utf-8")
        start = src.index("A Simulator conversion")
        block = src[start: start + 900]
        self.assertIn("if _from_simulator:\n                                reset_live_runtime_for_new_live_draft", block)
        self.assertNotIn("replay_simulator_board_on_live_room", src)


class TestIdempotency(_Base):
    def test_same_session_second_confirm_is_already_converted(self) -> None:
        session = _session(_suite_auth_user_id="u1", _suite_active_workspace_id="w1")
        first = _convert(session)
        second = _convert(session)
        self.assertEqual(first["status"], "created")
        self.assertEqual(second["status"], "already")
        self.assertEqual(second["gate"]["already"]["draft_room_id"], first["room"]["draft_room_id"])

    def test_two_sessions_of_one_account_get_one_draft(self) -> None:
        a = _session(_suite_auth_user_id="u1", _suite_active_workspace_id="w1")
        b = _session(_suite_auth_user_id="u1", _suite_active_workspace_id="w1")
        ra = _convert(a)
        rb = _convert(b)
        self.assertEqual((ra["status"], rb["status"]), ("created", "attached"))
        self.assertEqual(ra["room"]["draft_room_id"], rb["room"]["draft_room_id"])
        self.assertEqual(b["live_draft_room"]["draft_room_id"], ra["room"]["draft_room_id"])
        self.assertIsNot(b["live_draft_room"], a["live_draft_room"])  # each session has its own copy

    def test_simultaneous_confirmations_build_once(self) -> None:
        plan = slc.plan_from_session(_session(), pool=_pool())
        builds: list[int] = []
        results: list[tuple[str, dict]] = []
        barrier = threading.Barrier(2)

        def build() -> dict:
            builds.append(1)
            time.sleep(0.05)
            return slc.build_converted_room(plan, {}, _pool(), init_room_fn=_init_room)

        def worker() -> None:
            barrier.wait()
            results.append(slc.claim_conversion("user:u1|ws:w1", plan["conversion_key"], build))

        threads = [threading.Thread(target=worker) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(len(builds), 1)
        self.assertEqual(sorted(s for s, _ in results), ["attached", "created"])
        self.assertEqual(len({r["draft_room_id"] for _, r in results}), 1)

    def test_two_devices_and_processes_name_the_same_live_draft(self) -> None:
        """Different reset counters, separate registries (as in two server processes): one Live Draft id."""
        owner = "user:u1|ws:w1"
        plan_a = slc.plan_from_session(_session(_simulator_board_epoch=3), pool=_pool())
        plan_b = slc.plan_from_session(_session(_simulator_board_epoch=9), pool=_pool())
        self.assertEqual(plan_a["conversion_key"], plan_b["conversion_key"])
        ids = []
        for plan in (plan_a, plan_b):
            slc.reset_registry_for_tests()  # another server process has no shared memory
            _s, room = slc.claim_conversion(
                owner, plan["conversion_key"],
                lambda plan=plan: slc.build_converted_room(plan, {}, _pool(), init_room_fn=_init_room))
            ids.append(room["draft_room_id"])
            self.assertEqual(room["config"].get("draft_room_id", room["draft_room_id"]), room["draft_room_id"])
            self.assertEqual(len(room["draft_board"]), len(FIRST_EIGHT))
        self.assertEqual(ids[0], ids[1])
        self.assertEqual(ids[0], slc.stable_room_id(owner, plan_a["conversion_key"]))

    def test_a_genuinely_new_draft_from_the_same_board_gets_a_new_id(self) -> None:
        owner = "user:u1|ws:w1"
        plan = slc.plan_from_session(_session(), pool=_pool())
        first = slc.stable_room_id(owner, plan["conversion_key"])
        second = slc.stable_room_id(owner, plan["conversion_key"], {first})
        third = slc.stable_room_id(owner, plan["conversion_key"], {first, second})
        self.assertEqual(len({first, second, third}), 3)
        self.assertEqual(slc.stable_room_id("", plan["conversion_key"]), "")
        self.assertNotEqual(first, slc.stable_room_id("user:u2|ws:w1", plan["conversion_key"]))
        _s, room = slc.claim_conversion(owner, plan["conversion_key"],
                                        lambda: slc.build_converted_room(plan, {}, _pool(), init_room_fn=_init_room),
                                        retired_ids={first})
        self.assertEqual(room["draft_room_id"], second)

    def test_other_accounts_and_retired_drafts_are_not_shared(self) -> None:
        ra = _convert(_session(_suite_auth_user_id="u1"))
        rb = _convert(_session(_suite_auth_user_id="u2"))
        self.assertNotEqual(ra["room"]["draft_room_id"], rb["room"]["draft_room_id"])
        rc = _convert(_session(_suite_auth_user_id="u1", live_draft_termination_tombstones={
            "draft_ids": [ra["room"]["draft_room_id"]], "room_ids": [], "room_codes": []}))
        self.assertEqual(rc["status"], "created")
        self.assertNotEqual(rc["room"]["draft_room_id"], ra["room"]["draft_room_id"])

    def test_signed_out_cloud_sessions_are_not_tied_together(self) -> None:
        with unittest.mock.patch("suite_storage_config.cloud_storage_enabled", return_value=True):
            self.assertEqual(slc.conversion_owner({}), "")
        with unittest.mock.patch("suite_storage_config.cloud_storage_enabled", return_value=False):
            self.assertTrue(slc.conversion_owner({"_suite_active_workspace_id": "w"}).startswith("local|"))

    def test_conversion_key_changes_with_the_board(self) -> None:
        k1 = slc.plan_from_session(_session())["conversion_key"]
        k2 = slc.plan_from_session(_session(FIRST_EIGHT[:7]))["conversion_key"]
        k3 = slc.plan_from_session(_session(_simulator_board_epoch=4))["conversion_key"]
        self.assertTrue(k1.startswith("simconv-"))
        self.assertEqual(len({k1, k2}), 2)
        self.assertEqual(k1, k3)  # a different reset counter on another device is not a different draft
        self.assertEqual(k1, slc.plan_from_session(_session())["conversion_key"])


class TestUnfinishedLiveDraft(_Base):
    def _live(self, status: str) -> dict:
        return {"draft_room_id": "OLD1", "status": status, "teams": ["X", "Y"],
                "draft_board": [{"Pick": 1, "fullName": "Juan Soto"}], "pool": None}

    def test_unfinished_live_draft_blocks_and_is_kept(self) -> None:
        for status in ("in_progress", "paused", "not_started"):
            slc.reset_registry_for_tests()
            old = self._live(status)
            session = _session(live_draft_room=old)
            kept = copy.deepcopy(old)
            out = _convert(session)
            self.assertEqual(out["status"], "blocked", status)
            self.assertIn("unfinished Live Draft", out["gate"]["problems"][0])
            self.assertEqual(session["live_draft_room"], kept)
            self.assertIsNotNone(out["gate"]["unfinished"])

    def test_completed_live_draft_does_not_block(self) -> None:
        session = _session(live_draft_room=self._live("complete"))
        self.assertEqual(_convert(session)["status"], "created")

    def test_saved_for_later_draft_is_kept(self) -> None:
        slot = {"kind": "resumable_live_draft_slot", "draft_id": "PARKED", "room": {"draft_room_id": "PARKED"}}
        session = _session(resumable_live_draft_slot=copy.deepcopy(slot))
        self.assertEqual(_convert(session)["status"], "created")
        self.assertEqual(session["resumable_live_draft_slot"], slot)

    def test_same_draft_saved_for_later_points_to_continue(self) -> None:
        session = _session()
        key = slc.plan_from_session(session)["conversion_key"]
        session["resumable_live_draft_slot"] = {
            "kind": "resumable_live_draft_slot", "draft_id": "P1",
            "room": {"draft_room_id": "P1", slc.CONVERSION_META_KEY: {"key": key}},
        }
        out = _convert(session)
        self.assertEqual(out["status"], "blocked")
        self.assertIn("Continue Saved Draft", out["gate"]["problems"][0])


class TestRosterSlots(_Base):
    def test_slots_must_equal_rounds(self) -> None:
        session = _session(live_slot_bench=3)  # 9 slots, 6 rounds
        out = _convert(session)
        self.assertEqual(out["status"], "blocked")
        self.assertTrue(any("roster has 9 slots" in p and "6 rounds" in p for p in out["gate"]["problems"]))
        self.assertNotIn("live_draft_room", session)

    def test_team_picks_that_cannot_fit_block(self) -> None:
        # Daniel takes three catchers (picks 1, 6, 7): one C slot, one UTIL, no bench.
        players = ["Adley Rutschman", "Freddie Freeman", "Marcus Semien", "Bobby Witt Jr.", "Aaron Judge",
                   "Cal Raleigh", "William Contreras"]
        out = _convert(_session(players))
        self.assertEqual(out["status"], "blocked")
        self.assertTrue(any(p.startswith("Daniel's 3 Simulator picks do not all fit") and "only 2" in p
                            for p in out["gate"]["problems"]), out["gate"]["problems"])

    def test_utility_bench_and_multi_position_fit(self) -> None:
        pool = _pool([{"playerID": "m1", "fullName": "Mookie Betts", "Primary Position": "2B/SS/OF"}])
        # Team 3 doubles up at 1B (Alonso -> UTIL) and adds Betts (2B/SS/OF); Daniel's Ohtani (DH) is UTIL.
        players = ["Adley Rutschman", "Freddie Freeman", "Matt Olson", "Pete Alonso", "Jose Altuve",
                   "Shohei Ohtani", "Marcus Semien", "Ozzie Albies", "Cal Raleigh", "Mookie Betts"]
        out = _convert(_session(players), pool)
        self.assertEqual(out["status"], "created", out["gate"]["problems"])

    def test_pitcher_without_p_or_bench_slot_blocks(self) -> None:
        out = _convert(_session(["Gerrit Cole"]))
        self.assertEqual(out["status"], "blocked")
        ok = _convert(_session(["Gerrit Cole"], live_slot_p=1, live_slot_dh=0))
        self.assertEqual(ok["status"], "created", ok["gate"]["problems"])

    def test_slots_and_source_are_reported(self) -> None:
        plan = slc.plan_from_session(_session())
        self.assertEqual(plan["slots_total"], 6)
        self.assertEqual(plan["slots_source"], slc.SAVED_SETTINGS_LABEL)
        self.assertEqual(slc.describe_slots(plan["slots"]), "C 1, 1B 1, 2B 1, SS 1, OF 1, UTIL 1")


class TestDraftAssistantSwitch(_Base):
    def test_override_cleared_on_success_only(self) -> None:
        from fantasy_context_source import (
            USE_LIVE_DRAFT_AS_FANTASY_CONTEXT_KEY,
            USE_SIMULATOR_BOARD_AS_FANTASY_CONTEXT_KEY,
        )

        blocked = _session(live_slot_bench=4, **{USE_SIMULATOR_BOARD_AS_FANTASY_CONTEXT_KEY: True})
        self.assertEqual(_convert(blocked)["status"], "blocked")
        self.assertTrue(blocked[USE_SIMULATOR_BOARD_AS_FANTASY_CONTEXT_KEY])

        ok = _session(**{USE_SIMULATOR_BOARD_AS_FANTASY_CONTEXT_KEY: True})
        self.assertEqual(_convert(ok)["status"], "created")
        self.assertFalse(ok[USE_SIMULATOR_BOARD_AS_FANTASY_CONTEXT_KEY])
        self.assertTrue(ok[USE_LIVE_DRAFT_AS_FANTASY_CONTEXT_KEY])

    def test_override_off_stays_off(self) -> None:
        from fantasy_context_source import (
            USE_LIVE_DRAFT_AS_FANTASY_CONTEXT_KEY,
            USE_SIMULATOR_BOARD_AS_FANTASY_CONTEXT_KEY,
        )

        session = _session()
        _convert(session)
        self.assertFalse(session.get(USE_SIMULATOR_BOARD_AS_FANTASY_CONTEXT_KEY))
        self.assertFalse(session.get(USE_LIVE_DRAFT_AS_FANTASY_CONTEXT_KEY, False))

    def test_converted_live_draft_feeds_draft_assistant(self) -> None:
        from fantasy_context_source import (
            USE_SIMULATOR_BOARD_AS_FANTASY_CONTEXT_KEY,
            draft_assistant_context_mode,
        )

        session = _session(**{USE_SIMULATOR_BOARD_AS_FANTASY_CONTEXT_KEY: True})
        room = _convert(session)["room"]
        room["status"] = "complete"  # still this draft once finished
        session["live_draft_room"] = room
        self.assertEqual(draft_assistant_context_mode(session), "live_board")


class TestReviewPanel(_Base):
    def test_cancel_changes_nothing_else(self) -> None:
        import streamlit as st

        from draft_ui import on_cancel_simulator_convert_panel

        session = _session(_simulator_to_live_show_confirm=True)
        before = {k: (v.to_dict("records") if isinstance(v, pd.DataFrame) else copy.deepcopy(v))
                  for k, v in session.items() if k != "_simulator_to_live_show_confirm"}
        with unittest.mock.patch.object(st, "session_state", session):
            on_cancel_simulator_convert_panel()
        after = {k: (v.to_dict("records") if isinstance(v, pd.DataFrame) else v) for k, v in session.items()}
        self.assertEqual(after, before)

    def test_plan_without_pool_shows_carry_over(self) -> None:
        plan = slc.plan_from_session(_session())
        self.assertTrue(plan["ok"])
        self.assertFalse(plan["pool_checked"])
        self.assertEqual((plan["team_count"], plan["rounds"], plan["total_picks"]), (3, 6, 18))
        self.assertEqual((plan["completed_picks"], plan["next_pick"], plan["next_team"]), (8, 9, "Team 3"))
        msg = slc.success_message(plan, attached=False, draft_room_id="ABC")
        self.assertIn("**8** pick(s) carried over", msg)
        self.assertIn("unchanged", msg)


if __name__ == "__main__":
    unittest.main()


class ConversionSourceKeptInHistory(unittest.TestCase):
    """Owner 2026-12-12: the original Simulator (and its saved history) is preserved. Live picks are mirrored onto
    the shared board, so the board as it was at conversion is kept pinned, without dropping any kept board."""

    def _session(self):
        import pandas as pd

        board = pd.DataFrame([
            {"Round": 1, "Pick": 1, "Team": "A", "Player": "Aaron Judge"},
            {"Round": 1, "Pick": 2, "Team": "B", "Player": "Juan Soto"},
            {"Round": 2, "Pick": 3, "Team": "B", "Player": ""},
            {"Round": 2, "Pick": 4, "Team": "A", "Player": ""},
        ])
        return {"draft_room_table": board, "room_rounds": 2}

    def _kept(self, n):
        import simulator_board_history as h

        return [{"entry_id": f"old{i}", "user_id": "", "workspace_id": "", "signature": f"s{i}", "pick_count": 1,
                 "records": []} for i in range(n)]

    def test_pinned_source_does_not_drop_kept_boards_and_is_kept_once(self):
        import simulator_board_history as h

        session = self._session()
        with unittest.mock.patch.object(h, "_identity", return_value=("", "")):
            session[h.PREVIOUS_BOARDS_KEY] = self._kept(3)
            entry = h.snapshot_conversion_source(session, conversion_key="k1")
            self.assertIsNotNone(entry)
            self.assertEqual(session[h.PREVIOUS_BOARDS_KEY], self._kept(3))  # snapshot writes nothing
            self.assertTrue(h.pin_conversion_source(session, entry, draft_room_id="R1"))
            self.assertTrue(h.pin_conversion_source(session, entry, draft_room_id="R1"))  # confirmed again
            kept = session[h.PREVIOUS_BOARDS_KEY]
        self.assertEqual([e["entry_id"] for e in kept if not e.get("pinned")], ["old0", "old1", "old2"])
        pinned = [e for e in kept if e.get("pinned")]
        self.assertEqual(len(pinned), 1)
        self.assertEqual(pinned[0]["pick_count"], 2)
        self.assertEqual([r["Player"] for r in pinned[0]["records"]][:2], ["Aaron Judge", "Juan Soto"])
        self.assertIn("Original Simulator board (before conversion to Live Draft)", h.describe_entry(pinned[0]))

    def test_queue_and_watchlist_are_kept_and_restored_with_the_original_board(self):
        import simulator_board_history as h

        session = self._session()
        session.update(draft_queue=["Bobby Witt Jr.", "Corbin Carroll"], workflow_favorite_targets=["Gunnar Henderson"],
                       draft_assistant_focus_players=["Julio Rodriguez"])
        with unittest.mock.patch.object(h, "_identity", return_value=("", "")):
            entry = h.snapshot_conversion_source(session, conversion_key="k1")
            h.pin_conversion_source(session, entry, draft_room_id="R1")
            session["draft_queue"] = ["Corbin Carroll"]  # a Live pick took Bobby Witt Jr. off the queue
            with unittest.mock.patch.object(h, "restore_blocked_reason", return_value=""), \
                    unittest.mock.patch("draft_room_state.apply_programmatic_board_update", side_effect=lambda s, t, **k: t), \
                    unittest.mock.patch("draft_room_state.mark_draft_room_board_authority"), \
                    unittest.mock.patch("draft_room_state.set_canonical_draft_meta"):
                out = h.restore_previous_board(session, entry["entry_id"])
        self.assertTrue(out["ok"], out)
        self.assertEqual(session["draft_queue"], ["Bobby Witt Jr.", "Corbin Carroll"])
        self.assertEqual(session["workflow_favorite_targets"], ["Gunnar Henderson"])
        self.assertEqual(session["draft_assistant_focus_players"], ["Julio Rodriguez"])

    def test_restore_is_refused_while_the_converted_live_draft_runs(self):
        import simulator_board_history as h

        session = self._session()
        with unittest.mock.patch.object(h, "_identity", return_value=("", "")):
            entry = h.snapshot_conversion_source(session, conversion_key="k1")
            h.pin_conversion_source(session, entry, draft_room_id="R1")
            before = (session["draft_room_table"].copy(), list(session[h.PREVIOUS_BOARDS_KEY]))
            with unittest.mock.patch.object(h, "restore_blocked_reason", return_value="live_draft_running"):
                out = h.restore_previous_board(session, entry["entry_id"])
        self.assertFalse(out["ok"])
        self.assertTrue(session["draft_room_table"].equals(before[0]))
        self.assertEqual(session[h.PREVIOUS_BOARDS_KEY], before[1])

    def test_nothing_is_kept_when_no_entry_was_captured(self):
        import simulator_board_history as h

        session = {}
        self.assertFalse(h.pin_conversion_source(session, None))
        self.assertNotIn(h.PREVIOUS_BOARDS_KEY, session)
