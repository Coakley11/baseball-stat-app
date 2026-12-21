"""A player added from another page must show on Draft Strategy (owner 2026-12-21): the editor's clean working copy,
which is saved with the account, is not allowed to hide what is stored. Unsaved edits are never replaced."""
from __future__ import annotations

import copy
import unittest

import draft_strategy_v2 as v2
import draft_strategy_work as work
import strategy_player_ui as ui
from tests.test_strategy_player_ui import _Base


class StaleWorkingCopyTests(_Base):
    def queue_shown(self, session) -> list[str]:
        v2.list_strategies_v2(session)  # the page lists before it opens
        return [e["name"] for e in work.open_strategy(session, "gbl")["strategy"]["queue"]]

    def _old_copy(self) -> dict:
        work.open_strategy(self.s, "gbl")
        return copy.deepcopy(self.s[work.WORK_KEY])

    def test_an_old_clean_copy_is_replaced_by_the_stored_strategy(self) -> None:
        old = self._old_copy()
        self.assertTrue(ui.add(self.s, "gbl", "Matt Olson")[0])
        self.s[work.WORK_KEY] = old  # what a restored workspace, or another device's earlier copy, brings back
        self.assertEqual(self.queue_shown(self.s), ["José Ramírez", "Matt Olson"])
        self.assertFalse(work.is_dirty(self.s, "gbl"))

    def test_an_add_from_another_tab_shows_and_the_next_save_keeps_it(self) -> None:
        self._old_copy()
        other: dict = {}
        self.assertTrue(ui.add(other, "gbl", "Matt Olson")[0])
        self.assertEqual(self.queue_shown(self.s), ["José Ramírez", "Matt Olson"])
        work.edit(self.s, "gbl", v2.insert, {"name": "Pete Alonso"})
        work.save(self.s, "gbl")
        self.assertEqual(self.names("gbl"), ["José Ramírez", "Matt Olson", "Pete Alonso"])

    def test_unsaved_edits_are_kept_and_cannot_overwrite_the_stored_strategy(self) -> None:
        work.open_strategy(self.s, "gbl")
        work.edit(self.s, "gbl", v2.insert, {"name": "Pete Alonso"})
        self.assertTrue(ui.add({}, "gbl", "Matt Olson")[0])
        self.assertEqual(self.queue_shown(self.s), ["José Ramírez", "Pete Alonso"])
        with self.assertRaises(Exception):
            work.save(self.s, "gbl")
        self.assertEqual(self.names("gbl"), ["José Ramírez", "Matt Olson"])


if __name__ == "__main__":
    unittest.main()
