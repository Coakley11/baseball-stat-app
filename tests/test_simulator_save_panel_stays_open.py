"""Browser QA 2026-12-24 (Job 3, screenshot save_panel_closed_after_name): typing a Draft name in the Draft Room
Simulator's "Save this mock draft" panel reran the page with the panel folded, so Save as Mock Draft / Set Active Draft
were hidden until it was opened again. The name edit now keeps the panel open for that rerun."""
import unittest

from streamlit.testing.v1 import AppTest


def _app() -> None:
    import pandas as pd
    import streamlit as st

    from draft_archive_ui import render_save_simulator_draft_team

    board = pd.DataFrame([{"Round": 1, "Pick": 1, "Team": "Joe", "Player": "Aaron Judge"}])
    render_save_simulator_draft_team(st, st.session_state, board, team_name="Joe", key_prefix="sim_t")


def _save_panel(at: AppTest):
    # An expander with an icon is reported by AppTest as a Status block; both carry the Expandable proto.
    return next(e for e in list(at.expander) + list(at.get("status")) if "Save this mock draft" in str(e.proto.label))


class SimulatorSavePanelStaysOpenTests(unittest.TestCase):
    def test_panel_starts_folded(self) -> None:
        at = AppTest.from_function(_app, default_timeout=60).run()
        self.assertFalse(at.exception)
        self.assertFalse(_save_panel(at).proto.expanded)

    def test_entering_a_name_keeps_the_panel_open_with_its_buttons(self) -> None:
        at = AppTest.from_function(_app, default_timeout=60).run()
        at.text_input(key="sim_t_name_input").input("Converted Simulator QA 1741").run()
        self.assertFalse(at.exception)
        self.assertTrue(_save_panel(at).proto.expanded)
        self.assertEqual(at.text_input(key="sim_t_name_input").value, "Converted Simulator QA 1741")
        labels = [b.label for b in at.button]
        self.assertIn("Save as Mock Draft", labels)
        self.assertIn("Set Active Draft", labels)


if __name__ == "__main__":
    unittest.main()
