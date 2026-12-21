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

    def test_an_outside_addition_keeps_notes_pins_objectives_and_order(self) -> None:
        work.open_strategy(self.s, "gbl")
        work.edit(self.s, "gbl", v2.insert, {"name": "Pete Alonso"}, 0)
        work.edit(self.s, "gbl", v2.add_note, "Pete Alonso", "late target")
        work.edit(self.s, "gbl", v2.pin, "Pete Alonso")
        before = copy.deepcopy(self.s[work.WORK_KEY]["gbl"]["strategy"])
        self.assertTrue(ui.add({}, "gbl", "Matt Olson")[0])
        self.assertEqual(self.queue_shown(self.s), ["Pete Alonso", "José Ramírez", "Matt Olson"])
        now = self.s[work.WORK_KEY]["gbl"]["strategy"]
        for key in ("notes", "pins", "preferences"):
            self.assertEqual(now[key], before[key], key)
        self.queue_shown(self.s)  # looking again adds nothing twice
        work.save(self.s, "gbl")
        self.assertEqual(self.names("gbl"), ["Pete Alonso", "José Ramírez", "Matt Olson"])
        self.assertEqual(self.mem.rows["gbl"]["preferences"], before["preferences"])

    def test_the_same_player_added_on_both_sides_appears_once(self) -> None:
        work.open_strategy(self.s, "gbl")
        work.edit(self.s, "gbl", v2.insert, {"name": "Matt Olson"})
        self.assertTrue(ui.add({}, "gbl", "Matt Olson")[0])
        self.assertEqual(self.queue_shown(self.s), ["José Ramírez", "Matt Olson"])

    def test_a_conflict_can_be_kept_as_a_copy_without_touching_the_saved_version(self) -> None:
        self._removed_elsewhere()
        self.queue_shown(self.s)
        saved = work.save_copy(self.s, "gbl")
        self.assertEqual(saved["name"], "Good balanced lineup (my edits)")
        self.assertEqual([e["name"] for e in saved["queue"]], ["José Ramírez", "Pete Alonso"])
        self.assertEqual(saved["preferences"], self.mem.rows["gbl"]["preferences"])
        self.assertEqual(self.names("gbl"), [])
        self.assertEqual(self.queue_shown(self.s), [])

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
