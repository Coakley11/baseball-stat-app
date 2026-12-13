"""The AMI panel's folded "Strategy objectives" section after a refresh (browser QA 2026-12-11, ami-abc-5 H2).

After a refresh the selected strategy is known but not yet open in the Draft Strategy editor; its saved objectives
must still be read (from the saved strategy), so the section shows without visiting Draft Strategy first.
"""

from __future__ import annotations

import draft_strategy_v2 as v2
from ami_assistant import strategy_objectives as so
from tests.test_ami_my_strategy import _Base


class ObjectivesAfterRefresh(_Base):
    def test_saved_objectives_read_without_the_editor(self) -> None:
        rows = self.stores["A"][v2.ITEM_TYPE].rows
        rows["P"] = v2.set_preferences(rows["P"], {"obj_require": ["AVG>=0.25"], "obj_prioritize": ["HR"]})
        fresh_session: dict = {"active_page": "Home"}  # signed in after a refresh, nothing open in the editor
        got = so.saved_for(fresh_session, "P")
        self.assertFalse(got.empty())
        self.assertEqual(got.prioritize, ["HR"])
        self.assertTrue(so.saved_for(fresh_session, "S").empty())  # a strategy without objectives
        self.assertTrue(so.saved_for(fresh_session, "missing").empty())  # never an error


class PanelAfterRefresh(_Base):
    """The panel itself (browser QA 2026-12-13, ami-ab H2): after a refresh and sign-in nothing is open in the editor; the
    account's selected strategy (``selected_draft_strategy_id``, restored with the account) is the one AMI answers
    about, so its saved objectives show too."""

    def labels(self, session: dict) -> list[str]:
        from unittest import mock as _mock

        from ami_assistant import ui

        st = _mock.MagicMock()
        ui._render_objectives(st, session)
        return [c.args[0] for c in st.expander.call_args_list]

    def test_the_selected_strategy_objectives_show_after_a_refresh(self) -> None:
        rows = self.stores["A"][v2.ITEM_TYPE].rows
        rows["P"] = v2.set_preferences(rows["P"], {"obj_require": ["AVG>=0.25"], "obj_improving": ["HR"]})
        restored = {"active_page": "Home", "selected_draft_strategy_id": "P"}  # signed in again, editor not open
        self.assertEqual(self.labels(restored), ["Strategy objectives — Power-Hitting"])
        self.assertEqual(self.labels({"active_page": "Home", "selected_draft_strategy_id": "S"}), [])  # no objectives
        self.assertEqual(self.labels({"active_page": "Home"}), [])  # two strategies, none selected: nothing guessed
        self.assertEqual(self.writes(), [])  # reading only
