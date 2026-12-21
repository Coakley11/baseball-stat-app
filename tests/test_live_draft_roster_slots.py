"""Regression tests for host-configured roster slots (Live Draft Room)."""

from __future__ import annotations

import unittest
from pathlib import Path

import pandas as pd

from live_draft_pick_scoring import _draft_compute_position_replacement, apply_draft_pick_scoring
from live_draft_roster_slots import (
    filter_candidates_to_legal_roster_positions,
    freeze_slot_instances_on_config,
    format_open_position_needs,
    get_active_draft_roster_slots,
    get_remaining_position_needs,
    get_required_position_counts,
    normalize_draft_slot_config,
    session_slot_count,
    sync_live_slot_widgets_from_config,
)
from live_draft_roster_tracker import build_roster_checklist

_REPO = Path(__file__).resolve().parents[1]


def _minimal_config(**slot_overrides) -> dict:
    slots = {
        "C": 1,
        "1B": 1,
        "2B": 1,
        "3B": 0,
        "SS": 1,
        "OF": 1,
        "DH": 0,
        "P": 0,
        "BN": 0,
    }
    slots.update(slot_overrides)
    return freeze_slot_instances_on_config({"slots": slots})


class LiveDraftRosterSlotsTests(unittest.TestCase):
    def test_required_counts_respect_host_zeros(self) -> None:
        cfg = _minimal_config()
        counts = get_required_position_counts(cfg)
        self.assertEqual(counts["3B"], 0)
        self.assertEqual(counts["P"], 0)
        self.assertNotIn("3B", {s["position"] for s in get_active_draft_roster_slots(cfg)})

    def test_three_of_slots_are_separate_instances(self) -> None:
        cfg = freeze_slot_instances_on_config(
            {"slots": {"C": 1, "1B": 1, "2B": 0, "3B": 0, "SS": 0, "OF": 3, "DH": 0, "P": 0, "BN": 0}}
        )
        slots = get_active_draft_roster_slots(cfg)
        of_labels = [s["label"] for s in slots if s["position"] == "OF"]
        self.assertEqual(of_labels, ["OF 1", "OF 2", "OF 3"])
        self.assertEqual(len(of_labels), 3)

    def test_remaining_of_need_after_one_drafted(self) -> None:
        cfg = freeze_slot_instances_on_config(
            {"slots": {"C": 0, "1B": 0, "2B": 0, "3B": 0, "SS": 0, "OF": 3, "DH": 0, "P": 0, "BN": 0}}
        )
        roster = pd.DataFrame([{"fullName": "Player A", "Primary Position": "OF"}])
        needs = get_remaining_position_needs(roster, cfg)
        self.assertEqual(needs.count("OF"), 2)

    def test_checklist_reflects_slot_instances(self) -> None:
        cfg = _minimal_config()
        checklist = build_roster_checklist(pd.DataFrame(), cfg)
        labels = [ln["label"] for ln in checklist["lines"]]
        self.assertEqual(labels, ["C", "1B", "2B", "SS", "OF"])
        self.assertEqual(checklist["target"], 5)

    def test_scarcity_map_only_active_positions(self) -> None:
        cfg = _minimal_config()
        pool = pd.DataFrame(
            [
                {"fullName": "C1", "Primary Position": "C", "Expected Fantasy Value": 0.9},
                {"fullName": "3B1", "Primary Position": "3B", "Expected Fantasy Value": 0.8},
                {"fullName": "SS1", "Primary Position": "SS", "Expected Fantasy Value": 0.85},
            ]
        )
        active = {s["position"] for s in get_active_draft_roster_slots(cfg)}
        _, rows = _draft_compute_position_replacement(pool, active_positions=active, league_demand={"C": 1})
        positions = {r["Position"] for r in rows}
        self.assertIn("C", positions)
        self.assertIn("SS", positions)
        self.assertNotIn("3B", positions)

    def test_infer_draft_assistant_needs_respects_host_slots(self) -> None:
        from draft_ami_helpers import infer_draft_assistant_needs

        cfg = _minimal_config()
        roster = pd.DataFrame([{"fullName": "Catcher", "Primary Position": "C"}])
        pool = pd.DataFrame(
            [
                {"fullName": "Catcher", "Primary Position": "C", "proj_HR": 20, "proj_RBI": 80},
                {"fullName": "Other", "Primary Position": "SS", "proj_HR": 25, "proj_RBI": 90},
            ]
        )
        needed, _cats = infer_draft_assistant_needs(roster, pool, draft_format="5x5 Roto", config=cfg)
        self.assertIn("SS", needed)
        self.assertIn("OF", needed)
        self.assertNotIn("3B", needed)
        self.assertNotIn("DH", needed)

    def test_resolve_draft_slot_config_from_session(self) -> None:
        from live_draft_roster_slots import position_codes_in_slot_order, resolve_draft_slot_config_from_session

        cfg = _minimal_config()
        session = {"live_draft_room": {"config": cfg, "status": "in_progress"}}
        resolved = resolve_draft_slot_config_from_session(session)
        self.assertEqual(resolved.get("slots"), cfg["slots"])
        order = position_codes_in_slot_order(resolved)
        self.assertEqual(order, ["C", "1B", "2B", "SS", "OF"])
        self.assertNotIn("3B", order)
        self.assertNotIn("DH", order)

    def test_resolve_draft_slot_config_from_live_draft_state_blob(self) -> None:
        from live_draft_roster_slots import resolve_draft_slot_config_from_session

        cfg = _minimal_config()
        session = {"live_draft_state": {"config": cfg, "draft_room_id": "ROOM1", "status": "in_progress"}}
        resolved = resolve_draft_slot_config_from_session(session)
        self.assertEqual(resolved.get("slots"), cfg["slots"])

    def test_infer_draft_assistant_needs_without_host_slots_returns_empty(self) -> None:
        from draft_ami_helpers import infer_draft_assistant_needs

        needed, _cats = infer_draft_assistant_needs(pd.DataFrame(), pd.DataFrame(), config={})
        self.assertEqual(needed, [])

    def test_infer_draft_assistant_needs_accepts_draft_complete(self) -> None:
        """Regression: Draft Assistant passes draft_complete=... (streamlit_app.py ~18585)."""
        import inspect

        from draft_ami_helpers import infer_draft_assistant_needs

        params = inspect.signature(infer_draft_assistant_needs).parameters
        self.assertIn("draft_complete", params)

        cfg = _minimal_config()
        roster = pd.DataFrame([{"fullName": "Catcher", "Primary Position": "C"}])
        pool = pd.DataFrame(
            [
                {"fullName": "Catcher", "Primary Position": "C", "proj_HR": 20, "proj_RBI": 80},
                {"fullName": "Other", "Primary Position": "SS", "proj_HR": 25, "proj_RBI": 90},
            ]
        )
        needed, _cats = infer_draft_assistant_needs(
            roster,
            pool,
            draft_format="5x5 Roto",
            config=cfg,
            draft_complete=True,
        )
        self.assertEqual(needed, [])

    def test_infer_draft_assistant_needs_matches_draft_context_call(self) -> None:
        """Regression: exercise the exact Draft Assistant call chain with resolve_draft_context."""
        from draft_ami_helpers import infer_draft_assistant_needs
        from draft_context import resolve_draft_context

        cfg = _minimal_config()
        session = {"live_draft_room": {"config": cfg, "status": "in_progress"}}
        roster = pd.DataFrame([{"fullName": "Catcher", "Primary Position": "C"}])
        pool = pd.DataFrame(
            [
                {"fullName": "Catcher", "Primary Position": "C", "proj_HR": 20, "proj_RBI": 80},
                {"fullName": "Other", "Primary Position": "SS", "proj_HR": 25, "proj_RBI": 90},
            ]
        )
        draft_ctx = resolve_draft_context(session)
        needed, _cats = infer_draft_assistant_needs(
            roster,
            pool,
            draft_format="5x5 Roto",
            config=cfg,
            draft_complete=bool(draft_ctx.draft_complete),
        )
        self.assertIn("SS", needed)

    def test_completion_panel_has_analyze_and_save_actions(self) -> None:
        text = (_REPO / "streamlit_app.py").read_text(encoding="utf-8")
        self.assertIn("render_live_draft_completion_panel", text)
        self.assertIn("export_frames_fn=live_draft_export_frames", text)
        ui_text = (_REPO / "draft_archive_ui.py").read_text(encoding="utf-8")
        self.assertIn("Save to Draft Library", ui_text)
        self.assertIn('"Analyze Draft"', ui_text)
        self.assertIn('"Create Shared League"', ui_text)
        self.assertIn('"Review Draft Results"', ui_text)
        self.assertIn("on_click=_on_live_draft_save_click", ui_text)
        self.assertIn("on_click=_on_analyze_draft_click", ui_text)
        self.assertIn("record_save_button_click", ui_text)
        self.assertNotIn("from streamlit_app import", ui_text)
        app_text = (_REPO / "streamlit_app.py").read_text(encoding="utf-8")
        self.assertIn("format_fantasy_table(clean_ui_columns(board_df))", app_text)
        self.assertIn("_rec_team = str(on_clock_team", app_text)
        self.assertIn("board_df_fn=live_draft_build_board_df", app_text)

    def test_rec_table_drops_redundant_score_columns(self) -> None:
        text = (_REPO / "streamlit_app.py").read_text(encoding="utf-8")
        marker = 'key="live_draft_rec_top"'
        idx = text.find(marker)
        self.assertNotEqual(idx, -1)
        rec_cols_start = text.rfind("rec_cols = [", 0, idx)
        self.assertNotEqual(rec_cols_start, -1, "rec_cols whitelist must be defined before rec table render")
        rec_cols_end = text.find("]", rec_cols_start)
        rec_cols_block = text[rec_cols_start:rec_cols_end + 1]
        self.assertIn('"Why this pick"', rec_cols_block,
                       "rec_cols must include 'Why this pick'")
        self.assertNotIn('"Sleeper Score"', rec_cols_block,
                         "rec_cols must not include 'Sleeper Score'")
        self.assertNotIn('"Positional Fit"', rec_cols_block,
                         "rec_cols must not include 'Positional Fit'")

    def test_pick_snapshots_persisted_on_make_pick(self) -> None:
        from live_draft_pick_engine import live_draft_make_pick

        room = {
            "status": "in_progress",
            "current_pick_index": 0,
            "config": _minimal_config(),
            "teams": ["Team A"],
            "pick_order": [{"Pick": 1, "Round": 1, "Team": "Team A"}],
            "draft_board": [],
            "rosters": {"Team A": []},
            "drafted_player_ids": [],
            "pool": pd.DataFrame(),
        }
        row = {
            "playerID": "p1",
            "fullName": "Test Player",
            "Primary Position": "SS",
            "Decision Score": 0.88,
            "Draft Fit Score": 1.2,
            "Scarcity Score": 0.4,
        }
        ok, _ = live_draft_make_pick(room, row, verdict="Manual Pick", pick_source="Manual Pick")
        self.assertTrue(ok)
        pick = room["draft_board"][0]
        self.assertEqual(pick.get("decision_score_at_pick"), 0.88)
        self.assertEqual(pick.get("roster_fit_score_at_pick"), 1.2)
        self.assertEqual(pick.get("pick_source"), "Manual Pick")

    def test_apply_pick_time_snapshots_prefers_frozen_scores(self) -> None:
        from draft_lab_analysis import apply_pick_time_snapshots, enrich_lab_draft_metrics

        draft = pd.DataFrame(
            [
                {
                    "Pick": 1,
                    "Fantasy Team": "Team A",
                    "playerID": "p1",
                    "fullName": "Test Player",
                    "decision_score_at_pick": 0.91,
                    "roster_fit_score_at_pick": 1.05,
                }
            ]
        )
        out = apply_pick_time_snapshots(draft)
        self.assertAlmostEqual(float(out.iloc[0]["Decision Score"]), 0.91)
        self.assertAlmostEqual(float(out.iloc[0]["Draft Fit Score"]), 1.05)
        enriched = enrich_lab_draft_metrics(out, pd.DataFrame(), _minimal_config())
        self.assertAlmostEqual(float(enriched.iloc[0]["Decision Score"]), 0.91)

    def test_structured_pick_verdict_uses_short_value_prose(self) -> None:
        from live_draft_pick_engine import build_structured_pick_verdict

        text = build_structured_pick_verdict(
            {
                "Pick": 50,
                "Primary Position": "OF",
                "Market Rank": 145,
                "Fantasy Edge": 31,
                "Decision Score": 0.82,
            },
            pick_source="Draft Assistant Pick",
            gaps=["OF", "OF"],
        )
        self.assertNotIn("Draft Assistant Pick:", text)
        self.assertIn("ADP", text)

    def test_session_slot_count_preserves_zero(self) -> None:
        session = {"live_slot_3b": 0, "live_slot_dh": 0, "live_slot_bench": 0}
        self.assertEqual(session_slot_count(session, "live_slot_3b", 1), 0)
        self.assertEqual(session_slot_count(session, "live_slot_dh", 1), 0)
        self.assertEqual(session_slot_count(session, "live_slot_bench", 5), 0)
        self.assertEqual(session_slot_count(session, "live_slot_c", 1), 1)

    def test_normalize_draft_slot_config_drops_stale_slot_instances(self) -> None:
        cfg = _minimal_config()
        stale = freeze_slot_instances_on_config(
            {
                "slots": {
                    "C": 1,
                    "1B": 1,
                    "2B": 1,
                    "3B": 1,
                    "SS": 1,
                    "OF": 3,
                    "DH": 1,
                    "P": 0,
                    "BN": 5,
                }
            }
        )
        cfg["slot_instances"] = stale["slot_instances"]
        normalized = normalize_draft_slot_config(cfg)
        labels = [s["label"] for s in get_active_draft_roster_slots(normalized)]
        self.assertEqual(labels, ["C", "1B", "2B", "SS", "OF"])
        self.assertEqual(len(labels), 5)

    def test_restore_round_trip_preserves_five_position_format(self) -> None:
        from live_draft_state import LIVE_DRAFT_STATE_KEY, prepare_live_draft_state, room_from_persist_dict, room_to_persist_dict

        cfg = _minimal_config()
        room = {
            "draft_room_id": "ROOM5",
            "status": "in_progress",
            "config": cfg,
            "teams": ["Team A", "Team B"],
            "pick_order": [
                {"Pick": 1, "Round": 1, "Team": "Team A"},
                {"Pick": 2, "Round": 1, "Team": "Team B"},
            ],
            "current_pick_index": 0,
            "draft_board": [],
            "rosters": {"Team A": [], "Team B": []},
            "drafted_player_ids": [],
            "pool": pd.DataFrame(
                [
                    {"fullName": "C1", "Primary Position": "C", "Expected Fantasy Value": 0.9, "playerID": "c1"},
                    {"fullName": "SS1", "Primary Position": "SS", "Expected Fantasy Value": 0.85, "playerID": "s1"},
                ]
            ),
        }
        blob = room_to_persist_dict(room)
        session = {LIVE_DRAFT_STATE_KEY: blob}
        restored_room = prepare_live_draft_state(session)
        self.assertIsNotNone(restored_room)
        restored_cfg = normalize_draft_slot_config(dict(restored_room.get("config") or {}))
        checklist = build_roster_checklist(pd.DataFrame(), restored_cfg)
        self.assertEqual(checklist["target"], 5)
        needs = get_remaining_position_needs(pd.DataFrame(), restored_cfg)
        need_label = format_open_position_needs(needs)
        self.assertNotIn("3B", need_label)
        self.assertNotIn("DH", need_label)
        self.assertNotIn("BN", need_label)
        active = {s["position"] for s in get_active_draft_roster_slots(restored_cfg)}
        self.assertEqual(active, {"C", "1B", "2B", "SS", "OF"})
        round_trip = room_from_persist_dict(blob)
        assert round_trip is not None
        self.assertEqual(
            [s["label"] for s in get_active_draft_roster_slots(round_trip["config"])],
            ["C", "1B", "2B", "SS", "OF"],
        )

    def test_sync_live_slot_widgets_from_config(self) -> None:
        session: dict = {"live_slot_3b": 1, "live_slot_dh": 1, "live_slot_bench": 5}
        sync_live_slot_widgets_from_config(session, _minimal_config())
        self.assertEqual(session["live_slot_3b"], 0)
        self.assertEqual(session["live_slot_dh"], 0)
        self.assertEqual(session["live_slot_bench"], 0)
        self.assertEqual(session["live_slot_c"], 1)

    def test_full_fifteen_player_roster_fills_util_and_bench(self) -> None:
        cfg = freeze_slot_instances_on_config(
            {
                "slots": {
                    "C": 1,
                    "1B": 1,
                    "2B": 1,
                    "3B": 1,
                    "SS": 1,
                    "OF": 3,
                    "DH": 1,
                    "P": 0,
                    "BN": 5,
                }
            }
        )
        roster = pd.DataFrame(
            [
                {"fullName": "C1", "Primary Position": "C"},
                {"fullName": "B1", "Primary Position": "1B"},
                {"fullName": "B2", "Primary Position": "2B"},
                {"fullName": "B3", "Primary Position": "3B"},
                {"fullName": "SS1", "Primary Position": "SS"},
                {"fullName": "OF1", "Primary Position": "OF"},
                {"fullName": "OF2", "Primary Position": "OF"},
                {"fullName": "OF3", "Primary Position": "OF"},
                {"fullName": "UTIL1", "Primary Position": "SS"},
                {"fullName": "BN1", "Primary Position": "1B"},
                {"fullName": "BN2", "Primary Position": "2B"},
                {"fullName": "BN3", "Primary Position": "3B"},
                {"fullName": "BN4", "Primary Position": "OF"},
                {"fullName": "BN5", "Primary Position": "C"},
            ]
        )
        checklist = build_roster_checklist(roster, cfg)
        self.assertEqual(checklist["filled"], 14)
        self.assertEqual(checklist["target"], 14)
        self.assertEqual(checklist["gaps"], [])
        labels = [ln["label"] for ln in checklist["lines"]]
        self.assertIn("UTIL", labels)
        self.assertIn("BN 1", labels)
        self.assertTrue(all(ln["filled"] for ln in checklist["lines"]))

    def test_util_filled_by_non_dh_overflow_hitter(self) -> None:
        cfg = freeze_slot_instances_on_config(
            {"slots": {"C": 1, "1B": 1, "2B": 0, "3B": 0, "SS": 1, "OF": 1, "DH": 1, "P": 0, "BN": 0}}
        )
        roster = pd.DataFrame(
            [
                {"fullName": "C1", "Primary Position": "C"},
                {"fullName": "B1", "Primary Position": "1B"},
                {"fullName": "SS1", "Primary Position": "SS"},
                {"fullName": "OF1", "Primary Position": "OF"},
                {"fullName": "Extra", "Primary Position": "SS"},
            ]
        )
        checklist = build_roster_checklist(roster, cfg)
        util_line = next(ln for ln in checklist["lines"] if ln["label"] == "UTIL")
        self.assertTrue(util_line["filled"])
        self.assertEqual(checklist["filled"], 5)

    def test_illegal_of_excluded_when_slots_are_1b_3b_only(self) -> None:
        cfg = freeze_slot_instances_on_config(
            {"slots": {"C": 0, "1B": 1, "2B": 0, "3B": 1, "SS": 0, "OF": 0, "DH": 0, "P": 0, "BN": 0}}
        )
        pool = pd.DataFrame(
            [
                {"fullName": "Aaron Judge", "Primary Position": "OF", "Expected Fantasy Value": 0.99},
                {"fullName": "Matt Olson", "Primary Position": "1B", "Expected Fantasy Value": 0.80},
                {"fullName": "Austin Riley", "Primary Position": "3B", "Expected Fantasy Value": 0.78},
                {"fullName": "Jose Ramirez", "Primary Position": "3B", "Expected Fantasy Value": 0.85},
            ]
        )
        filtered = filter_candidates_to_legal_roster_positions(pool, config=cfg, room=None)
        names = set(filtered["fullName"].astype(str))
        self.assertNotIn("Aaron Judge", names)
        self.assertIn("Matt Olson", names)
        self.assertIn("Austin Riley", names)
        self.assertIn("Jose Ramirez", names)

        scored, _gaps = apply_draft_pick_scoring(
            pool,
            pd.DataFrame(),
            target_counts=get_required_position_counts(cfg),
            room={"config": cfg, "teams": ["Team 1"], "rosters": {"Team 1": []}},
        )
        scored_names = set(scored["fullName"].astype(str)) if not scored.empty else set()
        self.assertNotIn("Aaron Judge", scored_names)
        self.assertTrue({"Matt Olson", "Austin Riley", "Jose Ramirez"} & scored_names)

    def test_of_stopped_when_league_demand_exhausted(self) -> None:
        cfg = freeze_slot_instances_on_config(
            {"slots": {"C": 0, "1B": 0, "2B": 0, "3B": 0, "SS": 0, "OF": 1, "DH": 0, "P": 0, "BN": 0}}
        )
        room = {
            "config": cfg,
            "teams": ["Team 1", "Team 2"],
            "rosters": {
                "Team 1": [{"fullName": "OF1", "Primary Position": "OF"}],
                "Team 2": [{"fullName": "OF2", "Primary Position": "OF"}],
            },
        }
        pool = pd.DataFrame(
            [
                {"fullName": "Aaron Judge", "Primary Position": "OF", "Expected Fantasy Value": 0.99},
                {"fullName": "Extra 1B", "Primary Position": "1B", "Expected Fantasy Value": 0.50},
            ]
        )
        filtered = filter_candidates_to_legal_roster_positions(pool, config=cfg, room=room)
        self.assertTrue(filtered.empty)

    def test_util_primary_uses_adp_fantasypros_eligibility(self) -> None:
        """Fast Solo market pools often stamp Primary Position=UTIL for every row."""
        cfg = freeze_slot_instances_on_config(
            {"slots": {"C": 1, "1B": 1, "2B": 1, "3B": 1, "SS": 0, "OF": 0, "DH": 0, "P": 0, "BN": 0}}
        )
        pool = pd.DataFrame(
            [
                {
                    "fullName": "Jose Ramirez",
                    "Primary Position": "UTIL",
                    "FantasyPros Position": "3B1",
                    "ADP Position": "3B,DH",
                    "Expected Fantasy Value": 0.9,
                },
                {
                    "fullName": "Aaron Judge",
                    "Primary Position": "UTIL",
                    "FantasyPros Position": "OF1",
                    "ADP Position": "LF,CF,RF,DH",
                    "Expected Fantasy Value": 0.99,
                },
                {
                    "fullName": "Cal Raleigh",
                    "Primary Position": "UTIL",
                    "FantasyPros Position": "C1",
                    "ADP Position": "C,DH",
                    "Expected Fantasy Value": 0.7,
                },
            ]
        )
        filtered = filter_candidates_to_legal_roster_positions(pool, config=cfg, room=None)
        names = set(filtered["fullName"].astype(str))
        self.assertIn("Jose Ramirez", names)
        self.assertIn("Cal Raleigh", names)
        self.assertNotIn("Aaron Judge", names)

        scored, _gaps = apply_draft_pick_scoring(
            pool,
            pd.DataFrame(),
            target_counts=get_required_position_counts(cfg),
            room={"config": cfg, "teams": ["Team 1"], "rosters": {"Team 1": []}},
        )
        self.assertFalse(scored.empty)
        scored_names = set(scored["fullName"].astype(str))
        self.assertIn("Jose Ramirez", scored_names)
        self.assertIn("Cal Raleigh", scored_names)
        self.assertNotIn("Aaron Judge", scored_names)


# The user's Live Draft setup Roster Settings: C/1B/2B/3B/SS 1, OF 3, UTIL 1, BN 5 (14 slots).
_USER_SETUP_SLOTS = {
    "live_slot_c": 1, "live_slot_1b": 1, "live_slot_2b": 1, "live_slot_3b": 1, "live_slot_ss": 1,
    "live_slot_of": 3, "live_slot_dh": 1, "live_slot_p": 0, "live_slot_bench": 5,
}


def _converted_room(*, scoped: bool = True) -> dict:
    """A Live Draft made from a 3-round Simulator board with a Flexible roster (BN 3, this draft only)."""
    from tests.test_live_draft_state import _sample_room

    room = _sample_room()
    cfg = dict(room["config"])
    cfg.pop("slot_instances", None)
    cfg["slots"] = {"C": 0, "1B": 0, "2B": 0, "3B": 0, "SS": 0, "OF": 0, "DH": 0, "P": 0, "BN": 3}
    if scoped:
        cfg["roster_slots_scope"] = "this_draft"
    room["config"] = freeze_slot_instances_on_config(cfg)
    return room


class ThisDraftRosterScopeTests(unittest.TestCase):
    """A room whose slots were chosen for that draft only never rewrites the setup Roster Settings,
    even when an older build restores a room a newer build created (QA 2026-12-13: BN 3)."""

    def test_sync_leaves_setup_alone_for_a_this_draft_room(self) -> None:
        session = dict(_USER_SETUP_SLOTS)
        sync_live_slot_widgets_from_config(session, _converted_room()["config"])
        self.assertEqual(session, _USER_SETUP_SLOTS)

    def test_an_ordinary_room_still_mirrors_its_slots(self) -> None:
        session = dict(_USER_SETUP_SLOTS)
        sync_live_slot_widgets_from_config(session, _converted_room(scoped=False)["config"])
        self.assertEqual((session["live_slot_c"], session["live_slot_bench"]), (0, 3))

    def test_refresh_restore_keeps_the_setup_roster_settings(self) -> None:
        from unittest.mock import MagicMock

        from baseball_persistent_state import apply_baseball_disk_state, build_baseball_disk_state
        from live_draft_state import LIVE_DRAFT_ROOM_KEY, prepare_live_draft_state

        st = MagicMock()
        st.session_state = {"active_page": "Live Draft Room", "page_filter_state": {},
                            LIVE_DRAFT_ROOM_KEY: _converted_room(), **_USER_SETUP_SLOTS}
        prepare_live_draft_state(st.session_state)
        blob = build_baseball_disk_state(st)
        st2 = MagicMock()
        st2.session_state = {"page_filter_state": {}, **_USER_SETUP_SLOTS}
        apply_baseball_disk_state(st2, blob)
        room = prepare_live_draft_state(st2.session_state)
        self.assertEqual((room or {}).get("config", {}).get("roster_slots_scope"), "this_draft")
        self.assertEqual({k: st2.session_state.get(k) for k in _USER_SETUP_SLOTS}, _USER_SETUP_SLOTS)

    def test_sign_in_cloud_restore_keeps_the_setup_roster_settings(self) -> None:
        from live_draft_state import (
            LIVE_DRAFT_ROOM_KEY,
            LIVE_DRAFT_STATE_KEY,
            apply_cloud_live_draft_state_if_allowed,
            prepare_live_draft_state,
            room_to_persist_dict,
        )

        blob = room_to_persist_dict(_converted_room())
        cloud = {LIVE_DRAFT_STATE_KEY: blob, "page_filter_state": {"Live Draft Room": {LIVE_DRAFT_ROOM_KEY: blob}}}
        session: dict = dict(_USER_SETUP_SLOTS)
        self.assertTrue(apply_cloud_live_draft_state_if_allowed(session, cloud))
        prepare_live_draft_state(session)
        self.assertEqual({k: session.get(k) for k in _USER_SETUP_SLOTS}, _USER_SETUP_SLOTS)


if __name__ == "__main__":
    unittest.main()
