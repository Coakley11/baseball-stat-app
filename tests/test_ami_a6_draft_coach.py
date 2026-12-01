"""A6: live-draft coaching (Part 2-E), positional depth (2-A), OPS floors and follow-ups (2-F).

The rules under test:
* an available-player answer never offers a drafted or rostered player;
* Live Draft Room and Draft Assistant Simulator boards are never mixed;
* AMI never drafts, queues or saves (asking leaves every non-conversation session key untouched);
* advice says whether it is general or tailored to the open draft;
* plan-gated tools keep the shared Pro gate;
* every follow-up is a question, at most three.
"""

from __future__ import annotations

import copy
import unittest
from unittest import mock

import pandas as pd

from ami_assistant.draft_coach import DRAFT_COACH, general_position_depth, handle_draft_question
from ami_assistant.engine import ask
from ami_assistant.strategy_coach import apply_floors, detect_floors
from ami_assistant.tools import REGISTRY
from ami_assistant.tools.draft_board import board_state, category_from_text
from tests.ami_assistant_fixtures import synthetic_dataset

DA = "Draft Assistant Simulator"
LIVE = "Live Draft Room"
CONV_KEY = "_ami_assistant_conversation"


def da_session() -> dict:
    """Simulator: I have Juan Soto; Aaron Judge went to Rivals. Pool lookup still lists Judge (stale) on purpose."""
    board = pd.DataFrame([{"Round": 1, "Pick": 1, "Team": "Rivals", "Player": "Aaron Judge"},
                          {"Round": 1, "Pick": 2, "Team": "Me", "Player": "Juan Soto"},
                          {"Round": 1, "Pick": 3, "Team": "Third", "Player": "Corey Seager"}])
    lookup = {n.lower(): {"player": n, "Primary Position": pos, "Player Grade": g}
              for n, pos, g in (("Aaron Judge", "OF", 95.0), ("Bobby Witt", "SS", 90.0), ("Mookie Betts", "SS", 80.0),
                                ("Rookie Guy", "2B", 60.0))}
    return {
        "room_your_team": "Me",
        "room_team_count": 3,
        "draft_room_table": board,
        "_ami_undrafted_pool_lookup": lookup,
        "_ami_draft_snapshot": {"page": DA, "current_pick": 4, "my_next_pick": 9, "draft_round": 2,
                                "user_roster": ["Juan Soto"], "needed_positions": ["SS", "C"],
                                "drafted_players": ["Aaron Judge", "Juan Soto", "Corey Seager"],
                                "recommended_players": [{"player": "Bobby Witt", "Primary Position": "SS",
                                                         "Player Grade": 90.0}]},
        "_ami_draft_projection": {"assistant_team": "Me"},
    }


def live_session() -> dict:
    """Live room: Bobby Witt is gone (fast-pool name with Jr.), I have Mookie Betts. The Simulator board in the
    same session (Judge drafted there) must not count here."""
    pool = pd.DataFrame([{"fullName": n, "Primary Position": p} for n, p in
                         (("Bobby Witt Jr.", "SS"), ("Aaron Judge", "OF"), ("Juan Soto", "OF"), ("Corey Seager", "SS"),
                          ("Rookie Guy", "2B"), ("Mookie Betts", "SS"))])
    s = da_session()
    s.update({
        "live_draft_room": {"draft_board": [{"fullName": "Bobby Witt Jr.", "team": "Them"},
                                            {"fullName": "Mookie Betts", "team": "Me"}],
                            "pool": pool, "teams": ["Them", "Me"], "user_team": "Me"},
        "_ami_draft_snapshot": {"page": LIVE, "current_pick": 3, "my_next_pick": 4, "user_roster": ["Mookie Betts"],
                                "needed_positions": ["OF"], "your_team": "Me"},
        "_ami_draft_projection": {"assistant_team": "Me"},
    })
    return s


def _ask(q: str, session: dict, page: str, **kw):
    return ask(q, session_state=session, active_page=page, dataset=synthetic_dataset(), **kw)


class AvailabilityTests(unittest.TestCase):
    def test_category_leaders_never_include_drafted_or_rostered_players(self) -> None:
        s = da_session()
        r = _ask("Which available players provide the most home runs?", s, DA)
        self.assertEqual(r.intent, DRAFT_COACH)
        for gone in ("Aaron Judge", "Juan Soto", "Corey Seager"):
            self.assertNotIn(gone, r.answer)  # Judge leads HR in the data but is drafted
        self.assertIn("Bobby Witt", r.answer)
        self.assertIn("not projections", r.answer)
        self.assertIn("Tailored to this draft", r.answer)

    def test_stolen_bases_leader_is_the_available_one(self) -> None:
        res = REGISTRY.call("get_available_category_leaders", {"category": "SB"}, dataset=synthetic_dataset(),
                            session=da_session())
        self.assertTrue(res.ok)
        names = [r["player"] for r in res.data["rows"]]
        self.assertEqual(names[0], "Bobby Witt")
        self.assertNotIn("Juan Soto", names)

    def test_pick_effect_refuses_a_drafted_player(self) -> None:
        r = _ask("How would drafting Aaron Judge affect my team?", da_session(), DA)
        self.assertIn("already drafted", r.answer)
        self.assertNotIn("If you draft Aaron Judge", r.answer)

    def test_alternatives_are_available_and_exclude_the_player(self) -> None:
        res = REGISTRY.call("get_draft_alternatives", {"player": "Bobby Witt"}, dataset=synthetic_dataset(),
                            session=da_session())
        names = [a["player"] for a in res.data["alternatives"]]
        self.assertNotIn("Bobby Witt", names)
        for gone in ("Aaron Judge", "Juan Soto", "Corey Seager"):
            self.assertNotIn(gone, names)

    def test_strategy_fit_lists_drafted_queue_players_as_drafted(self) -> None:
        s = da_session()
        fake = mock.Mock(ok=True, tool="get_my_strategy",
                         data={"saved": {"name": "Power", "preferences": {"category_priorities": ["HR"]},
                                         "entries": [{"name": "Aaron Judge"}, {"name": "Bobby Witt"}]}})
        real = REGISTRY.call

        def call(name, args, **kw):
            return fake if name == "get_my_strategy" else real(name, args, **kw)

        with mock.patch.object(REGISTRY, "call", side_effect=call):
            r = _ask("Which available player best fits my strategy?", s, DA)
        self.assertIn("Already drafted from your queue: Aaron Judge", r.answer)
        self.assertIn("still available: **Bobby Witt**", r.answer)
        ranked = r.answer.split("Best category fit")[1]
        self.assertNotIn("Aaron Judge", ranked)


class ContextIsolationTests(unittest.TestCase):
    def test_live_room_reads_only_its_own_board(self) -> None:
        b = board_state(live_session())
        self.assertTrue(b["live"])
        pool = [r["player"] for r in b["pool"]]
        self.assertNotIn("Bobby Witt Jr.", pool)      # drafted in the live room
        self.assertNotIn("Mookie Betts", pool)        # mine in the live room
        self.assertIn("Aaron Judge", pool)            # drafted only on the Simulator board: available here
        self.assertEqual(set(b["teams"]), {"Them", "Me"})

    def test_simulator_reads_only_its_own_board(self) -> None:
        s = da_session()
        s["live_draft_room"] = live_session()["live_draft_room"]
        b = board_state(s)
        self.assertFalse(b["live"])
        self.assertIn("Rivals", b["teams"])
        self.assertNotIn("Them", b["teams"])

    def test_no_draft_means_general_answers_only(self) -> None:
        self.assertIsNone(board_state({}))
        self.assertIsNone(handle_draft_question({}, "Am I falling behind in home runs?",
                                                dataset=synthetic_dataset(), call=REGISTRY.call))
        r = _ask("Which positions should I prioritize early?", {}, "Home")
        self.assertEqual(r.intent, DRAFT_COACH)
        self.assertIn("General advice", r.answer)
        self.assertNotIn("Tailored to this draft", r.answer)


class AnswerQualityTests(unittest.TestCase):
    def test_now_or_wait_leans_now_on_a_big_drop(self) -> None:
        r = _ask("Should I draft a shortstop now or wait?", da_session(), DA)
        self.assertIn("**Lean now.**", r.answer)
        self.assertIn("Bobby Witt", r.answer)
        self.assertIn("doesn't draft for you", r.answer)

    def test_category_standing_ranks_against_the_boards_teams(self) -> None:
        res = REGISTRY.call("get_team_category_standing", {}, dataset=synthetic_dataset(), session=da_session())
        self.assertTrue(res.ok)
        self.assertEqual(res.data["teams_compared"], 3)
        hr = next(r for r in res.data["rows"] if r["category"] == "HR")
        # Synthetic data, 2023-25: Judge ~55 HR, Seager ~37 (rising 1/season), Soto 32 → my Soto ranks last.
        self.assertEqual(hr["rank"], 3)
        sb = next(r for r in res.data["rows"] if r["category"] == "SB")
        self.assertEqual(sb["rank"], 1)  # Soto 10 SB vs Judge 6, Seager 2
        self.assertTrue(hr["per_hitter"])

    def test_pick_effect_reports_open_position_and_rank_changes(self) -> None:
        r = _ask("How would drafting Bobby Witt affect my team?", da_session(), DA)
        self.assertIn("If you draft Bobby Witt", r.answer)
        self.assertIn("Fills an open position: **SS**", r.answer)
        self.assertIn("SB", r.answer)
        self.assertIn("Simulated Next Pick", r.answer)

    def test_pitching_categories_are_declined_honestly(self) -> None:
        r = _ask("Which available pitchers have the most strikeouts?", da_session(), DA)
        self.assertIn("hitting only", r.answer)

    def test_category_words(self) -> None:
        self.assertEqual(category_from_text("most stolen bases"), "SB")
        self.assertEqual(category_from_text("falling behind in home runs"), "HR")
        self.assertEqual(category_from_text("runs batted in"), "RBI")
        self.assertEqual(category_from_text("who should i draft"), "")

    def test_general_depth_compares_positions(self) -> None:
        depth = general_position_depth(synthetic_dataset())
        self.assertEqual({d["position"] for d in depth}, {"C", "1B", "2B", "3B", "SS", "OF"})


class FloorTests(unittest.TestCase):
    def test_detects_rate_floors(self) -> None:
        self.assertEqual(detect_floors("I want power hitters but do not want to sacrifice OPS."), {"OPS": 0.800})
        self.assertEqual(detect_floors("power but not at the cost of my batting average"), {"BA": 0.260})
        self.assertEqual(detect_floors("OPS of at least .820"), {"OPS": 0.820})
        self.assertEqual(detect_floors("I want power hitters"), {})

    def test_filters_candidates_below_the_floor(self) -> None:
        cands = [{"name": "Aaron Judge", "why": ["HR leader"]}, {"name": "Rookie Guy", "why": ["improving"]}]
        kept, removed = apply_floors(cands, {"OPS": 0.800}, synthetic_dataset())
        self.assertEqual([c["name"] for c in kept], ["Aaron Judge"])
        self.assertEqual(removed[0][0], "Rookie Guy")

    def test_coach_answer_states_the_condition(self) -> None:
        r = _ask("I want power hitters but do not want to sacrifice OPS.", {}, "Home")
        self.assertEqual(r.intent, "strategy_coach")
        self.assertIn("**Your condition:** OPS ≥ .800", r.answer)
        self.assertIn("General advice", r.answer)


class SafetyAndFollowupTests(unittest.TestCase):
    QUESTIONS = ("Which available players provide the most stolen bases?", "Am I falling behind in home runs?",
                 "How would drafting Bobby Witt affect my team?", "Should I draft a shortstop now or wait?",
                 "Who are some alternatives if Bobby Witt is selected?", "Which positions should I prioritize early?",
                 "Which available player best fits my strategy?")

    def test_asking_never_writes_draft_or_strategy_state(self) -> None:
        for page, make in ((DA, da_session), (LIVE, live_session)):
            s = make()
            before = copy.deepcopy({k: v for k, v in s.items() if k != CONV_KEY})
            for q in self.QUESTIONS:
                _ask(q, s, page)
            after = {k: v for k, v in s.items() if k != CONV_KEY}
            self.assertEqual(set(after) - set(before), set(), page)
            for k, v in before.items():
                if isinstance(v, pd.DataFrame):
                    pd.testing.assert_frame_equal(v, after[k])
                elif isinstance(v, dict) and any(isinstance(x, pd.DataFrame) for x in v.values()):
                    self.assertEqual(v.keys(), after[k].keys())
                else:
                    self.assertEqual(v, after[k], k)

    def test_followups_are_questions_and_at_most_three(self) -> None:
        for q in self.QUESTIONS:
            r = _ask(q, da_session(), DA)
            self.assertLessEqual(len(r.followups), 3, q)
            self.assertTrue(r.followups, q)
            for f in r.followups:
                self.assertTrue(f.endswith("?") or f.lower().startswith(("compare", "show")), f)
        self.assertTrue(_ask("Who should I draft next?", da_session(), DA).followups)

    def test_plan_gated_tools_keep_the_pro_gate(self) -> None:
        import baseball_monetization as bm
        from baseball_monetization import EntitlementSnapshot, FeatureId, Plan, SubscriptionStatus

        free = EntitlementSnapshot(plan=Plan.FREE, ready=True, status=SubscriptionStatus.AUTHENTICATED_FREE)
        with mock.patch.object(bm, "ENFORCED_FEATURES", frozenset({FeatureId.ADVANCED_DRAFT_INTELLIGENCE})):
            for q in ("How would drafting Bobby Witt affect my team?", "Should I draft a shortstop now or wait?",
                      "Who are some alternatives if Bobby Witt is selected?"):
                self.assertIn("part of Pro", _ask(q, da_session(), DA, entitlement=free).answer, q)
            # Available category leaders and category standing stay Free (like team needs).
            self.assertNotIn("part of Pro", _ask("Am I falling behind in home runs?", da_session(), DA,
                                                 entitlement=free).answer)
        self.assertEqual(bm.enforced_features(), frozenset())  # nothing is enforced in the app today

    def test_panel_renders_followups_on_both_surfaces(self) -> None:
        from pathlib import Path

        src = Path(__file__).resolve().parents[1].joinpath("ami_assistant", "ui.py").read_text(encoding="utf-8")
        body = src[src.index("def _panel_body"):src.index("def _panel(")]
        self.assertIn('f"{prefix}ami_followup_{i}"', body)  # same body for sidebar and phone (prefix differs)
        self.assertIn("on_click=_queue", body)


if __name__ == "__main__":
    unittest.main()


class BrowserQaFixTests(unittest.TestCase):
    """Defects found in the signed-in browser QA on 2026-11-30."""

    def test_draft_assistant_snapshot_cache_survives_a_missing_next_pick(self) -> None:
        # streamlit_app.py crashed with int(None) when the board had no next pick yet, so the Draft
        # Assistant never cached AMI's draft snapshot and every live-draft answer said "no draft".
        from pathlib import Path

        src = Path(__file__).resolve().parents[1].joinpath("streamlit_app.py").read_text(encoding="utf-8")
        self.assertNotIn('int(draft_summary.get("your_next_pick", 0))', src)
        self.assertNotIn('int(draft_summary.get("your_draft_slot", 0))', src)
        self.assertIn('my_next_pick=int(draft_summary.get("your_next_pick") or 0) or None', src)
        summary = {"your_next_pick": None, "your_draft_slot": None}
        self.assertIsNone(int(summary.get("your_next_pick") or 0) or None)

    def test_available_question_without_a_draft_never_shows_an_unfiltered_leaderboard(self) -> None:
        r = _ask("Which available players provide the most stolen bases?", {}, DA)
        self.assertEqual(r.intent, DRAFT_COACH)
        self.assertIn("can't tell who's still available", r.answer)
        self.assertNotIn("Top 10 hitters", r.answer)
        self.assertTrue(any("Who led in SB" in f for f in r.followups))

    def test_strategy_editor_lists_notes_on_unqueued_players(self) -> None:
        import draft_strategy_pro_ui as ui
        import draft_strategy_v2 as v2

        s = v2.new_strategy("X", queue=[{"name": "Aaron Judge"}])
        s = v2.set_note(s, "Juan Soto", "fallback if power goes early")
        s = v2.set_note(s, "Aaron Judge", "elite")
        self.assertEqual([n for n, _ in ui.unqueued_notes(s)], ["Juan Soto"])
        self.assertEqual([e["name"] for e in s["queue"]], ["Aaron Judge"])
