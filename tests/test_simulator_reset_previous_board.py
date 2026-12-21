"""Reset Draft Room Simulator keeps the board it clears in Previous Boards; the Pick selector follows the board.

Owner rules 2026-12-13: Reset clears the picks, keeps League setup (teams, names, rounds, the Simulator's team)
and keeps the pre-reset board restorable as "Board before Reset". Restore Previous Mock Draft brings back its
picks and setup. After Reset, Restore or any other board replacement the "Assign player to pick" Pick selector
starts at the first open pick, never a pick remembered from another board.
"""

from __future__ import annotations

import unittest

import pandas as pd

from draft_room_state import (
    BOARD_FORM_PICK_KEY,
    DRAFT_ROOM_TABLE_KEY,
    apply_programmatic_board_update,
    coerce_board_table,
    default_board_form_pick,
    open_pick_row_options,
    reset_simulator_board_only,
)
from simulator_board_history import (
    MAX_PREVIOUS_BOARDS,
    PREVIOUS_BOARDS_KEY,
    list_previous_boards,
    restore_previous_board,
)

TEAMS = ["QA North", "QA South", "QA East", "QA West"]
PICKS = ["Aaron Judge", "Shohei Ohtani", "Juan Soto", "Bobby Witt Jr.", "Jose Ramirez", "Mookie Betts"]


def _snake(players: list[str], rounds: int = 3) -> pd.DataFrame:
    rows, pick = [], 1
    for rnd in range(1, rounds + 1):
        for team in (TEAMS if rnd % 2 else list(reversed(TEAMS))):
            rows.append({"Round": rnd, "Pick": pick, "Team": team,
                         "Player": players[pick - 1] if pick <= len(players) else ""})
            pick += 1
    return pd.DataFrame(rows)


def _session(players: list[str] = PICKS) -> dict:
    session: dict = {"_suite_auth_user_id": "qa-user-a", "room_team_names": "\n".join(TEAMS), "room_rounds": 3,
                     "room_team_count": 4, "room_your_team": "QA West", "simulator_your_team": "QA West",
                     "room_format": "5x5 Roto"}
    apply_programmatic_board_update(session, _snake(players), reason="draft_room_pick")
    return session


def _board(session: dict) -> pd.DataFrame:
    return coerce_board_table(session.get(DRAFT_ROOM_TABLE_KEY))


def _players(session: dict) -> list[str]:
    return [p for p in _board(session)["Player"].astype(str).tolist() if p.strip()]


def _labels(session: dict) -> list[str]:
    return [label for _, label in open_pick_row_options(_board(session))]


def _render_pick_selector(session: dict) -> str:
    """What the app does before drawing the selector; the widget shows this value."""
    labels = _labels(session)
    default_board_form_pick(session, _board(session), labels)
    value = session.get(BOARD_FORM_PICK_KEY)
    return value if value in labels else labels[0]


class ResetKeepsThePreviousBoard(unittest.TestCase):
    def test_reset_keeps_setup_and_the_pre_reset_board_and_restore_brings_it_back(self) -> None:
        session = _session()
        self.assertEqual(_render_pick_selector(session), "Pick 7 — QA South")
        reset_simulator_board_only(session)

        board = _board(session)
        self.assertEqual(_players(session), [])
        self.assertEqual(len(board), 12)
        self.assertEqual(list(dict.fromkeys(board["Team"].tolist())), TEAMS)
        for key, value in (("room_team_names", "\n".join(TEAMS)), ("room_rounds", 3), ("room_team_count", 4),
                           ("simulator_your_team", "QA West"), ("room_format", "5x5 Roto")):
            self.assertEqual(session.get(key), value, key)
        self.assertEqual(_render_pick_selector(session), "Pick 1 — QA North")

        entries = list_previous_boards(session)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["label"], "Board before Reset")
        self.assertEqual(entries[0]["reason"], "replaced_by_reset")
        self.assertEqual(entries[0]["pick_count"], 6)
        self.assertEqual(entries[0]["teams"], TEAMS)

        # The user changes League setup on the empty board, then restores the pre-reset board.
        session["simulator_your_team"] = session["room_your_team"] = "QA North"
        res = restore_previous_board(session, entries[0]["entry_id"])
        self.assertTrue(res["ok"], res)
        self.assertEqual(_players(session), PICKS)
        self.assertEqual(session["simulator_your_team"], "QA West")
        self.assertEqual(session["room_rounds"], 3)
        self.assertEqual(session["room_team_names"], "\n".join(TEAMS))
        self.assertEqual(_render_pick_selector(session), "Pick 7 — QA South")
        self.assertEqual(list_previous_boards(session), [])  # the empty board it replaced is not kept

    def test_reset_on_an_empty_board_adds_no_entry(self) -> None:
        session = _session([])
        reset_simulator_board_only(session)
        self.assertEqual(list_previous_boards(session), [])

    def test_reset_keeps_pinned_boards_and_the_cap(self) -> None:
        session = _session()
        pinned = {"entry_id": "pinned1", "user_id": "qa-user-a", "workspace_id": "", "pinned": True,
                  "label": "", "pick_count": 6, "slot_count": 12, "teams": TEAMS, "signature": "x",
                  "records": _snake(PICKS).to_dict(orient="records")}
        session[PREVIOUS_BOARDS_KEY] = [pinned]
        for n in range(MAX_PREVIOUS_BOARDS + 2):
            apply_programmatic_board_update(session, _snake(PICKS[: n + 1]), reason="draft_room_pick")
            reset_simulator_board_only(session)
        entries = list_previous_boards(session)
        ordinary = [e for e in entries if not e.get("pinned")]
        self.assertEqual(len(ordinary), MAX_PREVIOUS_BOARDS)
        self.assertEqual([e["pick_count"] for e in ordinary], [5, 4, 3])  # newest first
        self.assertEqual([e["entry_id"] for e in entries if e.get("pinned")], ["pinned1"])

    def test_a_pinned_board_with_the_same_picks_is_not_replaced(self) -> None:
        session = _session()
        reset_simulator_board_only(session)
        entry = dict(list_previous_boards(session)[0], entry_id="pinned1", pinned=True)
        session[PREVIOUS_BOARDS_KEY] = [entry]
        apply_programmatic_board_update(session, _snake(PICKS), reason="draft_room_pick")
        reset_simulator_board_only(session)
        ids = [e["entry_id"] for e in list_previous_boards(session)]
        self.assertEqual(len(ids), 2)
        self.assertIn("pinned1", ids)


class PickSelectorFollowsTheBoard(unittest.TestCase):
    def test_a_stale_pick_from_another_board_becomes_the_first_open_pick(self) -> None:
        session = _session([])
        self.assertEqual(_render_pick_selector(session), "Pick 1 — QA North")
        session[BOARD_FORM_PICK_KEY] = "Pick 10 — QA South"  # chosen on an earlier board
        apply_programmatic_board_update(session, _snake(PICKS[:2]), reason="import")  # another board, same names
        session["_simulator_board_generation"] = 99
        self.assertEqual(_render_pick_selector(session), "Pick 3 — QA East")

    def test_a_pick_chosen_on_this_board_stays_chosen(self) -> None:
        session = _session(PICKS[:2])
        self.assertEqual(_render_pick_selector(session), "Pick 3 — QA East")
        session[BOARD_FORM_PICK_KEY] = "Pick 10 — QA South"
        self.assertEqual(_render_pick_selector(session), "Pick 10 — QA South")
        # Picks logged on the same board keep the choice.
        apply_programmatic_board_update(session, _snake(PICKS[:3]), reason="draft_room_pick")
        self.assertEqual(_render_pick_selector(session), "Pick 10 — QA South")

    def test_reset_with_a_remembered_pick_on_a_board_with_the_same_names(self) -> None:
        session = _session()
        _render_pick_selector(session)
        session[BOARD_FORM_PICK_KEY] = "Pick 10 — QA South"
        self.assertEqual(_render_pick_selector(session), "Pick 10 — QA South")
        reset_simulator_board_only(session)
        self.assertEqual(_render_pick_selector(session), "Pick 1 — QA North")

    def test_a_board_whose_picks_changed_is_another_board(self) -> None:
        session = _session(PICKS[:3])
        _render_pick_selector(session)
        session[BOARD_FORM_PICK_KEY] = "Pick 10 — QA South"
        _render_pick_selector(session)
        other = PICKS[:3]
        other[1] = "Mike Trout"
        apply_programmatic_board_update(session, _snake(other), reason="replace_board_pick")
        self.assertEqual(_render_pick_selector(session), "Pick 4 — QA West")


if __name__ == "__main__":
    unittest.main()
