"""A new Live Draft room takes its Solo/Shared mode from the path that built it, never from the saved preference.

QA 2026-12-14: an account whose saved next-draft mode was Shared converted its Simulator board to a Live Draft.
The room was stamped Shared (no room code), so it ran on the Shared code path. After a page change a leftover
Shared room code made this session a non-host guest of that code, and the next computer pick never happened.
"""

from __future__ import annotations

import os
import unittest
from unittest import mock

from live_draft_setup_mode import (
    DRAFT_SETUP_MODE_CONFIG_KEY,
    SETUP_MODE_SHARED,
    SETUP_MODE_SOLO,
    stamp_room_setup_mode,
)
from simulator_live_conversion import ROSTER_MODE_FLEXIBLE

_SHARED_PREF = {"live_draft_setup_mode": SETUP_MODE_SHARED, "preferred_next_draft_mode": SETUP_MODE_SHARED}


def _mode(room: dict) -> str | None:
    return (room.get("config") or {}).get(DRAFT_SETUP_MODE_CONFIG_KEY)


class ExplicitStampTests(unittest.TestCase):
    def test_explicit_solo_wins_over_a_shared_preference(self) -> None:
        room: dict = {"config": {}}
        stamp_room_setup_mode(room, dict(_SHARED_PREF), mode=SETUP_MODE_SOLO)
        self.assertEqual(_mode(room), SETUP_MODE_SOLO)

    def test_explicit_shared_wins_over_a_solo_preference(self) -> None:
        room: dict = {"config": {}}
        stamp_room_setup_mode(room, {"preferred_next_draft_mode": SETUP_MODE_SOLO}, mode=SETUP_MODE_SHARED)
        self.assertEqual(_mode(room), SETUP_MODE_SHARED)

    def test_without_a_mode_the_preference_is_used_as_before(self) -> None:
        room: dict = {"config": {}}
        stamp_room_setup_mode(room, dict(_SHARED_PREF))
        self.assertEqual(_mode(room), SETUP_MODE_SHARED)


class SimulatorStartUnderSharedPreferenceAppTest(unittest.TestCase):
    """Real app: Start from the Simulator with the saved next-draft mode = Shared."""

    @classmethod
    def setUpClass(cls) -> None:
        from tests import live_draft_real_app_harness as harness

        harness.isolate_environment()
        cls.harness = harness

    def _start_from_simulator(self):
        import pandas as pd
        from streamlit.testing.v1 import AppTest

        teams = ["Team 1", "Team 2", "Team 3", "Team 4"]
        rows, n = [], 1
        for rnd in (1, 2, 3):
            for team in teams if rnd % 2 else list(reversed(teams)):
                rows.append({"Round": rnd, "Pick": n, "Team": team, "Player": ""})
                n += 1
        seed = {
            "main_sidebar_page": "Live Draft Room",
            "active_page": "Live Draft Room",
            "live_draft_setup_mode": SETUP_MODE_SOLO,
            "preferred_next_draft_mode": SETUP_MODE_SHARED,
            "live_draft_team_count": 4,
            "live_draft_num_teams": 4,
            "live_draft_picks_per_team": 3,
            "live_slot_c": 0, "live_slot_1b": 0, "live_slot_2b": 0, "live_slot_3b": 0, "live_slot_ss": 1,
            "live_slot_of": 1, "live_slot_dh": 0, "live_slot_p": 0, "live_slot_bench": 1,
            "draft_room_table": pd.DataFrame(rows),
            "room_team_names": "\n".join(teams),
            "room_team_count": 4,
            "room_rounds": 3,
            "room_your_team": "Team 3",
            "_start_live_draft_pending": True,
            "_start_live_draft_mode": "simulator",
            # A conversion starts only with a roster choice confirmed in the Simulator panel.
            "_simulator_to_live_roster": {"mode": ROSTER_MODE_FLEXIBLE},
        }
        self.harness.fresh_workspace()
        cwd = os.getcwd()
        os.chdir(self.harness.ROOT)
        try:
            at = AppTest.from_file(str(self.harness.ROOT / "streamlit_app.py"), default_timeout=900)
            for key, value in seed.items():
                at.session_state[key] = value
            at.run()
        finally:
            os.chdir(cwd)
        return at

    def test_simulator_start_creates_a_solo_room_that_stays_solo(self) -> None:
        import page_state
        import user_page_preferences as upp
        from live_draft_solo_timer import is_solo_live_draft
        from live_draft_timer_logic import live_draft_reset_timer

        at = self._start_from_simulator()
        self.assertFalse(at.exception, [str(e.value) for e in at.exception])
        room = at.session_state["live_draft_room"]
        self.assertIsInstance(room, dict)
        self.assertEqual(_mode(room), SETUP_MODE_SOLO)

        # The converted draft runs; the setup radio's key is gone on runs that do not draw it, the saved
        # preference is Shared, and a leftover Shared room code reaches the session after a page change.
        session = dict(at.session_state.filtered_state)
        room = dict(room)
        room["status"] = "in_progress"
        live_draft_reset_timer(room)
        session["live_draft_room"] = room
        session.pop("live_draft_setup_mode", None)
        with mock.patch.object(upp, "get_user_page_preferences", return_value=dict(_SHARED_PREF)):
            upp.ensure_live_draft_setup_preferences_loaded(session)
        self.assertEqual(_mode(session["live_draft_room"]), SETUP_MODE_SOLO)

        normalize = lambda page: str(page or "")  # noqa: E731
        session["_page_state_last_active"] = "Live Draft Room"
        page_state.handle_sidebar_page_state(session, "Draft Room Simulator", normalize)
        page_state.handle_sidebar_page_state(session, "Live Draft Room", normalize)
        session["active_shared_draft_room_code"] = "QZX7KP"
        with mock.patch.object(upp, "get_user_page_preferences", return_value=dict(_SHARED_PREF)):
            upp.ensure_live_draft_setup_preferences_loaded(session)
        live = session["live_draft_room"]
        self.assertEqual(_mode(live), SETUP_MODE_SOLO)
        self.assertTrue(is_solo_live_draft(session, live))


if __name__ == "__main__":
    unittest.main()
