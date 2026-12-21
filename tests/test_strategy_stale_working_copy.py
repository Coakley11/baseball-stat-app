"""A player added from another page must show on Draft Strategy (owner 2026-12-21): the editor's clean working copy,
which is saved with the account, is not allowed to hide what is stored. Unsaved edits are never replaced."""
from __future__ import annotations

import copy
import unittest
from unittest import mock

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

    def test_unsaved_edits_and_an_add_from_elsewhere_are_both_kept_and_saved(self) -> None:
        work.open_strategy(self.s, "gbl")
        work.edit(self.s, "gbl", v2.insert, {"name": "Pete Alonso"})
        self.assertTrue(ui.add({}, "gbl", "Matt Olson")[0])
        self.assertEqual(self.queue_shown(self.s), ["José Ramírez", "Pete Alonso", "Matt Olson"])
        self.assertTrue(work.is_dirty(self.s, "gbl"))
        work.save(self.s, "gbl")
        self.assertEqual(self.names("gbl"), ["José Ramírez", "Pete Alonso", "Matt Olson"])

    def _removed_elsewhere(self) -> None:
        work.open_strategy(self.s, "gbl")
        work.edit(self.s, "gbl", v2.insert, {"name": "Pete Alonso"})
        other: dict = {}
        work.open_strategy(other, "gbl")
        work.edit(other, "gbl", v2.remove, "José Ramírez")
        work.save(other, "gbl")

    def test_another_kind_of_change_keeps_both_sides_and_says_so(self) -> None:
        self._removed_elsewhere()
        self.assertEqual(self.queue_shown(self.s), ["José Ramírez", "Pete Alonso"])
        self.assertTrue(self.s[work.WORK_KEY]["gbl"]["behind"])
        with self.assertRaises(Exception):
            work.save(self.s, "gbl")
        self.assertEqual(self.names("gbl"), [])

    def test_adding_here_never_lets_old_edits_overwrite_a_change_made_elsewhere(self) -> None:
        self._removed_elsewhere()
        self.assertTrue(ui.add(self.s, "gbl", "Matt Olson")[0])
        with self.assertRaises(Exception):
            work.save(self.s, "gbl")
        self.assertEqual(self.names("gbl"), ["Matt Olson"])


class ConfirmationTests(_Base):
    def shown(self, player: str = "Matt Olson") -> list[tuple[str, str]]:
        st = mock.Mock()
        ui._result(st, self.s, "k", player, "gbl")
        return [(c[0], c[1][0]) for c in st.method_calls]

    def click(self) -> None:
        ui._on_add(self.s, "pick", {}, "gbl", "Matt Olson", "k")

    def test_success_is_named_shown_after_saving_and_survives_a_rerun(self) -> None:
        self.click()
        self.assertEqual(self.names("gbl"), ["José Ramírez", "Matt Olson"])
        expected = [("success", "Matt Olson was added to Good balanced lineup.")]
        self.assertEqual(self.shown(), expected)
        self.assertEqual(self.shown(), expected)
        self.assertEqual(self.shown("Pete Alonso"), [])

    def test_a_second_add_says_it_is_already_there(self) -> None:
        self.click()
        self.click()
        self.assertEqual(self.shown()[0][0], "info")
        self.assertEqual(self.names("gbl"), ["José Ramírez", "Matt Olson"])

    def test_a_failed_save_is_an_error_never_a_success(self) -> None:
        with mock.patch.object(self.mem, "put", side_effect=OSError("down")):
            self.click()
        (kind, message), = self.shown()
        self.assertEqual(kind, "error")
        self.assertIn("Matt Olson", message)
        self.assertEqual(self.names("gbl"), ["José Ramírez"])


if __name__ == "__main__":
    unittest.main()
