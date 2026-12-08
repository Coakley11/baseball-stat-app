"""Answer layout (readability on a phone) and voice input (speech → editable question text, never submitted)."""

from __future__ import annotations

import unittest

import suite_voice_input as v
from ami_assistant.present import layout_answer


class Layout(unittest.TestCase):
    def test_verdict_interpretation_and_notes_are_separated(self) -> None:
        text = ("_I took “he” as **Francisco Lindor**._\n\n**Recommendation: rank Francisco Lindor higher** — wins 5 "
                "of 6.\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\n**Why**\n\n- reason\n\n_Data: 2023–2025, general MLB stats._")
        lay = layout_answer(text)
        self.assertIn("Francisco Lindor", lay.interpretation)
        self.assertTrue(lay.lead.startswith("Recommendation: rank Francisco Lindor higher"))
        self.assertIn("| a | b |", lay.body)
        self.assertNotIn("Recommendation", lay.body)
        self.assertEqual(lay.notes_visible, ["Data: 2023–2025, general MLB stats."])

    def test_long_notes_keep_the_first_visible(self) -> None:
        notes = "\n\n".join(f"_Note {i}: " + "x" * 120 + "_" for i in range(3))
        lay = layout_answer("Body text.\n\n" + notes)
        self.assertEqual(len(lay.notes_visible), 1)   # the first limitation stays visible
        self.assertEqual(len(lay.notes_more), 2)

    def test_tables_are_never_a_lead(self) -> None:
        self.assertEqual(layout_answer("**a** | b\n|---|").lead, "")

    def test_note_only_answer_is_shown_as_the_answer(self) -> None:
        lay = layout_answer("_Only a note._")
        self.assertEqual(lay.body, "Only a note.")


class Voice(unittest.TestCase):
    KEY = "ami_assistant_question"

    def test_transcript_is_appended_once_and_never_submitted(self) -> None:
        ss = {self.KEY: "Compare Lindor"}
        value = {"id": "t1", "text": "with elly de la cruz", "context": self.KEY}
        self.assertTrue(v.apply_transcript(ss, value, question_key=self.KEY, surface="sidebar"))
        self.assertEqual(ss[self.KEY], "Compare Lindor with elly de la cruz")
        self.assertFalse(v.apply_transcript(ss, value, question_key=self.KEY, surface="sidebar"), "applied once")
        self.assertEqual(ss[self.KEY], "Compare Lindor with elly de la cruz")
        self.assertNotIn("_ami_assistant_pending_question", ss)  # nothing is queued to ask

    def test_stale_transcript_for_another_box_is_dropped(self) -> None:
        ss = {self.KEY: ""}
        self.assertFalse(v.apply_transcript(ss, {"id": "t2", "text": "hello", "context": "m_" + self.KEY},
                                            question_key=self.KEY, surface="sidebar"))
        self.assertEqual(ss[self.KEY], "")

    def test_undo_restores_typed_text(self) -> None:
        ss = {self.KEY: "Typed"}
        v.apply_transcript(ss, {"id": "t3", "text": "spoken", "context": self.KEY}, question_key=self.KEY,
                           surface="phone")
        v._undo(ss, "phone")
        self.assertEqual(ss[self.KEY], "Typed")

    def test_baseball_words(self) -> None:
        text, changes = v.baseball_normalizer("who has the best o p s and r b i like lindor in the modern era")
        self.assertIn("OPS", text)
        self.assertIn("RBI", text)
        self.assertIn("modern era", text, "ordinary words stay")
        self.assertIn(("o p s", "OPS"), changes)
        self.assertEqual(v.baseball_normalizer("Francisco Lindor batting average")[0], "Francisco Lindor batting average")

    def test_kill_switch(self) -> None:
        import os
        from unittest import mock

        with mock.patch.dict(os.environ, {"BASEBALL_AMI_VOICE": "0"}):
            self.assertFalse(v.voice_enabled("BASEBALL_AMI_VOICE"))
        self.assertTrue(v.voice_enabled("BASEBALL_AMI_VOICE_UNSET_TEST"))


if __name__ == "__main__":
    unittest.main()
