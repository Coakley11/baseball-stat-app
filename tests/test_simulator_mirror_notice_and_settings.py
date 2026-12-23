"""Simulator mirroring notice, and scoring / projection settings inheritance in the conversion panel."""

from __future__ import annotations

import unittest
from unittest import mock

import draft_ui
import simulator_board_ui as ui
from tests.test_simulator_live_conversion_end import _convert, _simulator_session, _live_picks, _Base
import simulator_board_history as h


class _St:
    def __init__(self) -> None:
        self.infos: list[str] = []
        self.captions: list[str] = []

    def info(self, text, *a, **k):
        self.infos.append(text)

    def caption(self, text, *a, **k):
        self.captions.append(text)

    def warning(self, *a, **k):
        pass

    def button(self, *a, **k):
        return False


class MirrorNoticeTests(_Base):
    def test_notice_shows_while_a_converted_draft_runs_and_not_before_or_after(self) -> None:
        session = _simulator_session()
        before = _St()
        ui.render_provenance_banner(before, session)
        self.assertNotIn(ui.MIRRORED_BOARD_NOTICE, before.infos)
        room = _convert(session)
        _live_picks(session, room, ["Juan Soto"])
        running = _St()
        ui.render_provenance_banner(running, session)
        self.assertEqual(running.infos, [ui.MIRRORED_BOARD_NOTICE])
        self.assertEqual(
            ui.MIRRORED_BOARD_NOTICE,
            "This board is currently synchronized with your active Live Draft. "
            "Your original Simulator board is preserved in Previous Boards.",
        )
        self.assertTrue(any(e.get("pinned") for e in h.list_previous_boards(session)))

    def test_a_plain_live_draft_without_a_kept_original_does_not_claim_one(self) -> None:
        session = _simulator_session()
        st = _St()
        with mock.patch("draft_room_state.is_live_draft_runtime_active", return_value=True):
            ui.render_provenance_banner(st, session)
        self.assertNotIn(ui.MIRRORED_BOARD_NOTICE, st.infos)


class SettingsInheritanceTests(unittest.TestCase):
    def test_scoring_timer_and_auto_rule_start_from_the_live_draft_setup(self) -> None:
        session = {"live_draft_scoring": "Points League", "live_draft_timer": "90 seconds",
                   "live_draft_auto_rule": "Best Available"}
        with mock.patch.object(draft_ui, "sim_convert_canonical_defaults", return_value=(4, "Aggressive")):
            draft_ui.seed_sim_convert_settings_from_canonical(session)
        self.assertEqual(session["sim_convert_live_draft_scoring"], "Points League")
        self.assertEqual(session["sim_convert_live_draft_timer"], "90 seconds")
        self.assertEqual(session["sim_convert_live_draft_auto_rule"], "Best Available")
        self.assertEqual((session["sim_convert_live_draft_proj_window"], session["sim_convert_live_draft_proj_style"]),
                         (4, "Aggressive"))

    def test_changes_made_in_the_panel_win_and_are_copied_to_the_live_draft_only(self) -> None:
        session = {"live_draft_scoring": "Roto (5x5)", "sim_convert_live_draft_scoring": "Points League",
                   "sim_convert_live_draft_proj_window": 5, "sim_convert_live_draft_proj_style": "Conservative"}
        with mock.patch.object(draft_ui, "sim_convert_canonical_defaults", return_value=(3, "Balanced")):
            draft_ui.seed_sim_convert_settings_from_canonical(session)  # setdefault: panel choices are kept
        self.assertEqual(session["sim_convert_live_draft_scoring"], "Points League")
        self.assertEqual(session["sim_convert_live_draft_proj_window"], 5)
        draft_ui.copy_sim_convert_settings_to_live(session)
        self.assertEqual(session["live_draft_scoring"], "Points League")
        self.assertEqual((session["live_draft_proj_window"], session["live_draft_proj_style"]), (5, "Conservative"))


if __name__ == "__main__":
    unittest.main()
