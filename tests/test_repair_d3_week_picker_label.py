"""D3 (manual acceptance 2026-12-24, QA Reserve R): right after Finalize Week 1 the Week picker still read
"Week 1 · … · Ended — awaiting finalization"; a browser refresh showed Final.

Cause: Streamlit 1.59 keeps a selectbox's picked value in the browser as the option's label text. Finalizing changes
Week 1's label but not the picked week (1), so on the rerun the server sees an unchanged value and does not send the
browser a new one; the browser keeps showing the old label until the next interaction or a refresh.

This drives the real Lineup Management section (tests/d3_lineup_page_harness.py) through the full sequence: open
the ended week, load its stats, confirm, finalize. It then checks what the browser is told to show, without a
refresh: the picker's label and the lineup status both say Final."""
from __future__ import annotations

import unittest
from pathlib import Path

from streamlit.testing.v1 import AppTest

HARNESS = Path(__file__).with_name("d3_lineup_page_harness.py")
PICKER = "weekly_lineup_selected_week"


def _check_if_present(at: AppTest, key: str) -> None:
    for box in at.checkbox:
        if box.key == key:
            box.check()


class WeekPickerSaysFinalRightAfterFinalize(unittest.TestCase):
    def tearDown(self):
        from fantasy_shared_league_store import set_shared_league_store

        set_shared_league_store(None)

    def test_finalize_sequence_on_the_real_lineup_page(self):
        at = AppTest.from_file(str(HARNESS), default_timeout=180)
        at.run()
        self.assertFalse(at.exception, [e.message for e in at.exception])

        at.selectbox(key=PICKER).select(1).run()  # open the ended week
        picker = at.selectbox(key=PICKER)
        browser_label = picker.options[picker.index]  # what the browser holds and shows now
        self.assertTrue(browser_label.startswith("Week 1"), browser_label)
        self.assertTrue(browser_label.endswith("Ended — awaiting finalization"), browser_label)

        at.button(key="season_load_stats_1").click().run()  # load statistics
        for key in ("season_zero_missing_1", "season_accept_flags_1", "season_confirm_1"):  # confirm
            _check_if_present(at, key)
        at.run()
        browser_label = at.selectbox(key=PICKER).options[at.selectbox(key=PICKER).index]

        at.button(key="season_finalize_1").click().run()  # finalize (the handler reruns the page itself)
        self.assertFalse(at.exception, [e.message for e in at.exception])
        self.assertTrue(any("Week 1 is final" in s.value for s in at.success), [s.value for s in at.success])

        picker = at.selectbox(key=PICKER)
        self.assertEqual(picker.value, 1)
        self.assertTrue(picker.options[picker.index].endswith("Final"), picker.options)
        # The browser replaces its held label only when the server sends a value (set_value) with the element.
        shown = picker.proto.raw_value if picker.proto.set_value else browser_label
        self.assertTrue(shown.endswith("Final"), f"the Week picker would still show: {shown!r}")

        # The lineup status (answer card) for the selected week says Final too, and nothing says awaiting.
        texts = [m.value for m in at.markdown]
        self.assertTrue(any("Week 1 ·" in t and "Final" in t for t in texts), "no lineup status line says Final")
        self.assertFalse(any("awaiting finalization" in t for t in texts))


if __name__ == "__main__":
    unittest.main()
