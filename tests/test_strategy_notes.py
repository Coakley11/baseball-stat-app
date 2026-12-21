"""Several notes per player in one strategy: one collection, nothing lost by adding, migrating or an older release."""

from __future__ import annotations

import copy
import unittest

import draft_strategy_v2 as v2

T0, T1 = "2026-11-01T10:00:00+00:00", "2026-12-10T12:00:00+00:00"


def _strategy() -> dict:
    return v2.new_strategy("Good balanced lineup", queue=["Jose Ramirez"], at=T0, strategy_id="s1")


class NotesTests(unittest.TestCase):
    def test_another_note_keeps_the_earlier_ones_and_the_count_is_right(self) -> None:
        s = v2.add_note(_strategy(), "Jose Ramirez", "Good overall player", source="ami_confirmed", at=T0)
        s = v2.add_note(s, "Jose Ramirez", "Watch his age", at=T1)
        s = v2.add_note(s, "Josh Naylor", "RBI improving", at=T1)  # not queued
        self.assertEqual([n["text"] for n in v2.notes_of(s, "jose ramirez")], ["Good overall player", "Watch his age"])
        self.assertEqual([n["source"] for n in v2.notes_of(s, "Jose Ramirez")], ["ami_confirmed", "user"])
        self.assertEqual(v2.note_count(s), 3)
        self.assertEqual([e["name"] for e in s["queue"]], ["Jose Ramirez"])  # a note never queues anyone

    def test_the_same_words_are_kept_once(self) -> None:
        s = v2.add_note(_strategy(), "Jose Ramirez", "Good")
        self.assertIs(v2.add_note(s, "Jose Ramirez", " Good ")["revision"], s["revision"])

    def test_edit_and_delete_touch_one_note(self) -> None:
        s = v2.add_note(v2.add_note(_strategy(), "Jose Ramirez", "A", at=T0), "Jose Ramirez", "B", at=T0)
        a, b = v2.notes_of(s, "Jose Ramirez")
        s = v2.edit_note(s, "Jose Ramirez", b["id"], "B2", at=T1)
        self.assertEqual(v2.notes_of(s, "Jose Ramirez")[0], a)
        self.assertEqual(v2.notes_of(s, "Jose Ramirez")[1]["text"], "B2")
        s = v2.delete_note(s, "Jose Ramirez", a["id"])
        self.assertEqual([n["text"] for n in v2.notes_of(s, "Jose Ramirez")], ["B2"])
        self.assertNotIn("jose ramirez", v2.delete_note(s, "Jose Ramirez", b["id"])["notes"])
        for gone in (lambda: v2.delete_note(s, "Jose Ramirez", "nope"), lambda: v2.edit_note(s, "Jose Ramirez", "nope", "x"),
                     lambda: v2.add_note(s, "Jose Ramirez", "  "), lambda: v2.edit_note(s, "Jose Ramirez", b["id"], "")):
            with self.assertRaises(v2.StrategyError):
                gone()

    def test_a_single_note_from_before_is_migrated_without_loss_and_repeatably(self) -> None:
        old = _strategy()
        old["notes"] = {"jose ramirez": {"text": "Good overall player\nsecond line", "updated_at": T0, "source": "ami_confirmed"}}
        old["players"][0]["note"] = old["notes"]["jose ramirez"]["text"]
        raw = copy.deepcopy(old)
        once = v2.upgrade(old)
        self.assertEqual(old, raw)
        self.assertEqual(v2.upgrade(once), once)
        (note,) = v2.notes_of(once, "Jose Ramirez")
        self.assertEqual((note["text"], note["source"], note["at"]), ("Good overall player\nsecond line", "ami_confirmed", T0))
        both = v2.add_note(once, "Jose Ramirez", "New", at=T1)
        self.assertEqual([n["text"] for n in v2.notes_of(both, "Jose Ramirez")], ["Good overall player\nsecond line", "New"])

    def test_an_older_release_sees_every_note_as_one_text_and_loses_none(self) -> None:
        s = v2.add_note(v2.add_note(_strategy(), "Jose Ramirez", "A"), "Jose Ramirez", "B")
        self.assertEqual(s["players"][0]["note"], "A\nB")
        rolled_back = copy.deepcopy(s)
        rolled_back["notes"]["jose ramirez"].pop("items")  # what the previous release keeps when it saves
        self.assertEqual([n["text"] for n in v2.notes_of(v2.upgrade(rolled_back), "Jose Ramirez")], ["A\nB"])

    def test_a_players_notes_follow_his_stable_id(self) -> None:
        s = v2.new_strategy("X", queue=[{"name": "Luis Garcia Jr.", "mlbam_id": "671277", "id_status": v2.ID_OK}], strategy_id="s")
        s = v2.add_note(s, "Luis Garcia Jr.", "A")
        s["queue"][0]["name"] = "Luis Garcia"
        s["players"] = v2._mirror(s)
        s = v2.add_note(s, "Luis Garcia", "B")
        self.assertEqual([n["text"] for n in v2.notes_of(s, "Luis Garcia", "671277")], ["A", "B"])
        self.assertEqual(len(s["notes"]), 1)


if __name__ == "__main__":
    unittest.main()
