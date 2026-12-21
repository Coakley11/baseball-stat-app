"""Draft Assistant on a temporary Simulator draft: team, needs against the other teams, the position choice (owner 2026-12-10)."""

from __future__ import annotations

import unittest
from unittest import mock

import pandas as pd

import draft_assistant_slots as das
import fantasy_context_source as fcs
import team_category_standing as tcs


def _player(name, pos, hr, rbi, r, sb, avg, pa=600, elig=""):
    return {"fullName": name, "Primary Position": pos, "Eligible Positions": elig, "proj_HR": hr, "proj_RBI": rbi, "proj_R": r,
            "proj_SB": sb, "proj_BA": avg, "PA": pa}


POOL = pd.DataFrame([
    _player("Speed One", "SS", 8, 55, 90, 45, .255), _player("Speed Two", "OF", 10, 60, 95, 40, .250),
    _player("Power One", "1B", 40, 110, 90, 2, .280), _player("Power Two", "OF", 38, 105, 92, 4, .285),
    _player("Mid One", "C", 22, 75, 70, 3, .270, elig="C, 1B"), _player("Mid Two", "2B", 24, 78, 72, 5, .272),
    _player("Part Timer", "C", 5, 20, 18, 0, .350, pa=100), _player("Only DH", "DH", 30, 90, 80, 1, .260),
])
BOARD = pd.DataFrame([{"Team": t, "Player": p, "Pick": i, "Round": 1} for i, (t, p) in enumerate(
    [("Mine", "Speed One"), ("Rivals", "Power One"), ("Others", "Mid One"), ("Others", "Mid Two"), ("Rivals", "Power Two"),
     ("Mine", "Speed Two")], 1)])
CATS = ["R", "HR", "RBI", "SB", "AVG"]


class StandingTests(unittest.TestCase):
    def rows(self, team="Mine", board=BOARD):
        mine, rivals = tcs.split_teams(board, POOL, team)
        return {s.label: s for s in tcs.standings(mine, rivals, CATS)}

    def test_weak_and_strong_against_the_other_teams(self) -> None:
        s = self.rows()
        self.assertEqual([s[c].level for c in ("HR", "RBI", "AVG", "SB")], [tcs.WEAK, tcs.WEAK, tcs.WEAK, tcs.STRONG])
        self.assertEqual((s["HR"].place, s["HR"].teams, s["SB"].place), (3, 3, 1))
        self.assertEqual(self.rows("Rivals")["HR"].level, tcs.STRONG)

    def test_fewer_picks_are_not_a_weakness(self) -> None:
        board = BOARD[~((BOARD["Team"] == "Rivals") & (BOARD["Player"] == "Power Two"))]
        self.assertEqual(self.rows("Rivals", board)["HR"].level, tcs.STRONG)

    def test_average_is_weighted_by_playing_time(self) -> None:
        board = pd.DataFrame([{"Team": "Mine", "Player": "Speed Two"}, {"Team": "Mine", "Player": "Part Timer"}, {"Team": "R", "Player": "Mid One"}])
        self.assertAlmostEqual(self.rows("Mine", board)["AVG"].mine, (.250 * 600 + .350 * 100) / 700, places=4)

    def test_no_comparison_without_players_on_both_sides(self) -> None:
        self.assertEqual(self.rows("Nobody"), {})
        self.assertEqual(self.rows("Mine", BOARD[BOARD["Team"] == "Mine"]), {})

    def test_summary_names_weaknesses_first(self) -> None:
        lines = tcs.summary_lines(list(self.rows().values()), players=2)
        self.assertTrue(lines[0].startswith("🔻") and "HR 9.0 per player" in lines[0] and "AVG .25" in lines[0], lines)
        self.assertIn("early reading", lines[-1])

    def test_points_use_the_leagues_own_weights(self) -> None:
        self.assertAlmostEqual(tcs.points_per_player(POOL[POOL["fullName"] == "Power One"], {"HR": 4, "SB": 2}), 164)


class PositionChoiceTests(unittest.TestCase):
    def names(self, session, chosen):
        return set(das.limit_to_positions(POOL, das.manual_positions(session, chosen))["fullName"])

    def test_chosen_positions_limit_the_list(self) -> None:
        own = {das.POSITION_OVERRIDE_KEY: True}
        self.assertEqual(self.names(own, ["C", "OF"]), {"Mid One", "Part Timer", "Speed Two", "Power Two"})
        self.assertIn("Mid One", self.names(own, ["1B"]), "a catcher who also qualifies at first base")
        self.assertEqual(self.names(own, []), set(POOL["fullName"]))

    def test_automatic_positions_never_remove_anyone(self) -> None:
        self.assertEqual(self.names({}, ["C", "OF"]), set(POOL["fullName"]))


class ContextTests(unittest.TestCase):
    def team(self, **session):
        src = fcs.FantasyContextSource(kind=fcs.SOURCE_SIMULATOR_BOARD, label="Sim")
        with mock.patch.object(fcs, "_resolve_simulator_board", return_value=BOARD):
            return fcs._resolve_my_team_for_ephemeral(session, source=src)

    def test_my_team_before_its_first_pick(self) -> None:
        names = "Mine\nRivals\nOthers\nLate Team"
        self.assertEqual(self.team(room_your_team="Late Team", room_team_names=names, room_team_count=4), "Late Team")
        self.assertEqual(self.team(room_your_team="Rivals", room_team_names=names, room_team_count=4), "Rivals")

    def test_a_reset_widget_does_not_replace_the_drafted_team(self) -> None:
        self.assertEqual(self.team(room_your_team="Team 1", draft_room_state={"room_your_team": "Others"}), "Others")

    def test_mock_choices_do_not_reach_the_league_after_a_reload(self) -> None:
        import page_state

        saved = next(v for v in vars(page_state).values() if isinstance(v, dict) and "Draft Assistant Simulator" in v)
        self.assertIn(das.CONTEXT_FP_KEY, saved["Draft Assistant Simulator"]["exact"], "the context is kept with the choices it belongs to")
        s = {das.POSITION_OVERRIDE_KEY: True, das.POSITION_WIDGET_KEY: ["C"], "room_your_team": "Mine"}
        das.reset_overrides_if_context_changed(s, "simulator_board")
        with mock.patch.object(das, "_league_context", return_value={"league_id": "official"}):
            self.assertTrue(das.reset_overrides_if_context_changed(s, "active_draft"))
        self.assertIs(s[das.POSITION_OVERRIDE_KEY], False)  # an explicit value replaces the saved one

    def note(self, mode, override, label=""):
        with mock.patch.object(fcs, "draft_assistant_context_mode", return_value=mode), \
                mock.patch.object(fcs, "effective_team_name", return_value="Mine"), \
                mock.patch.object(fcs, "resolve_fantasy_context_source", return_value=fcs.FantasyContextSource("active_draft", "L", label)):
            return fcs.simulator_usage_note({fcs.USE_SIMULATOR_BOARD_AS_FANTASY_CONTEXT_KEY: override})

    def test_the_instruction_says_what_draft_assistant_uses(self) -> None:
        off = self.note("active_draft", False, "Danny vs Barry")
        self.assertIn("uses your active league **Danny vs Barry** now", off)
        self.assertIn("**Draft Room Simulator override** in **Saved Draft Library**", off)
        self.assertIn("your team **Mine**", self.note("simulator_board", True))
        self.assertIn("as soon as the board has a pick", self.note("active_draft", True))
        self.assertIn("follows your Live Draft", self.note("live_board", False))


if __name__ == "__main__":
    unittest.main()
