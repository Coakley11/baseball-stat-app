"""Reset Setup to Defaults sticks after a refresh (QA 2026-12-13, account qa.other).

After a converted Simulator draft (Flexible roster, BN 3) the setup Roster Settings held
C..P 0 / BN 3. "Reset Setup to Defaults" popped the live_slot_* keys from the session, but the
saved "Live Draft Room" page snapshot keeps every key the session no longer holds, so the Reset's
own save still carried BN 3. A refresh restored it, and the Simulator -> Live Draft conversion
panel read "Roster slots: BN 3" instead of the default 14-slot roster.
"""

from __future__ import annotations

import copy
import os
import types
import unittest
from unittest.mock import patch

os.environ.setdefault("SUITE_STORAGE_ISOLATED", "1")

import page_state as pg_state
from baseball_persistent_state import apply_baseball_disk_state, build_baseball_disk_state
from user_page_preferences import (
    PAGE_KEY_LIVE_DRAFT_SETUP,
    live_draft_setup_number_default,
    reset_live_draft_setup_to_defaults,
)

# The setup page's Roster Settings fallbacks (streamlit_app.py): the default 14-slot roster.
DEFAULT_ROSTER = {
    "live_slot_c": 1, "live_slot_1b": 1, "live_slot_2b": 1, "live_slot_3b": 1, "live_slot_ss": 1,
    "live_slot_of": 3, "live_slot_dh": 1, "live_slot_p": 0, "live_slot_bench": 5,
}
CONVERTED_ROSTER = {key: 0 for key in DEFAULT_ROSTER} | {"live_slot_bench": 3}
UID, WID = "user:qaother", "wsqaother"


def _session_after_converted_draft() -> dict:
    """Setup as the converted 4 x 3 draft and End/Delete left it, saved in the page snapshot."""
    session = {
        "auth_user_id": UID,
        "workspace_id": WID,
        "active_page": "Live Draft Room",
        "room_window": 3,
        **CONVERTED_ROSTER,
        "live_draft_team_count": 4,
        "live_draft_num_teams": 4,
        "live_draft_picks_per_team": 3,
        "live_draft_team_name_1": "Simulator Team",
    }
    store = session.setdefault("page_filter_state", {})
    pg_state.save_page_state(session, "Live Draft Room", store)
    store["Live Draft Room"]["live_draft_room"] = {"sentinel": "kept"}
    store["_user_page_preferences"] = {
        PAGE_KEY_LIVE_DRAFT_SETUP: {
            "user_id": UID,
            "workspace_id": WID,
            "settings": {**CONVERTED_ROSTER, "live_draft_team_count": 4, "live_draft_picks_per_team": 3},
        }
    }
    return session


def _reset_and_capture_saved_state(session: dict) -> dict:
    """Press Reset Setup to Defaults; return what its own force save writes (disk and cloud)."""
    saved: dict = {}

    def _force_save(st, *, reason: str = "") -> bool:  # noqa: ANN001
        saved["state"] = copy.deepcopy(build_baseball_disk_state(st))
        return True

    with patch("baseball_persistent_state.force_save_baseball_state", side_effect=_force_save):
        reset_live_draft_setup_to_defaults(session, st=types.SimpleNamespace(session_state=session))
    return saved["state"]


class ResetSetupSnapshotTests(unittest.TestCase):
    def test_reset_save_carries_no_old_roster_or_team_names(self) -> None:
        state = _reset_and_capture_saved_state(_session_after_converted_draft())
        block = state["page_filter_state"]["Live Draft Room"]
        stale = sorted(k for k in block if k.startswith(("live_slot_", "live_draft_team_name_")))
        self.assertEqual(stale, [])
        self.assertEqual(block["live_draft_picks_per_team"], 14)
        self.assertEqual((block.get("live_draft_room") or {}).get("sentinel"), "kept")  # Reset never wipes a board

    def test_refresh_after_reset_shows_the_default_roster_and_picks(self) -> None:
        state = _reset_and_capture_saved_state(_session_after_converted_draft())
        refreshed = {"auth_user_id": UID, "workspace_id": WID}
        apply_baseball_disk_state(types.SimpleNamespace(session_state=refreshed, query_params={}), state)
        roster = {k: live_draft_setup_number_default(refreshed, k, fb) for k, fb in DEFAULT_ROSTER.items()}
        self.assertEqual(roster, DEFAULT_ROSTER)
        self.assertEqual(sum(roster.values()), 14)
        self.assertEqual(live_draft_setup_number_default(refreshed, "live_draft_picks_per_team", 14), 14)
        self.assertNotIn("live_draft_team_name_1", refreshed)

    def test_returning_to_the_page_after_reset_does_not_bring_the_roster_back(self) -> None:
        session = _session_after_converted_draft()
        _reset_and_capture_saved_state(session)
        pg_state.restore_page_state(session, "Live Draft Room", session["page_filter_state"])
        self.assertEqual(sorted(k for k in session if k.startswith("live_slot_")), [])


if __name__ == "__main__":
    unittest.main()
