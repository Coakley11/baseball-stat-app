"""A new or re-drawn League setup field must receive the saved value (owner 2026-12-21: names were erased on opening
the Simulator after a refresh). Streamlit sends a value only when Session State set it during that run, which a unit
test cannot show in a browser; these check that the app sets it at exactly those moments."""
from __future__ import annotations

import unittest

import simulator_team_selection as sim


class _Session(dict):
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.sets: list[str] = []

    def __setitem__(self, key, value):
        self.sets.append(key)
        super().__setitem__(key, value)


class ResendTests(unittest.TestCase):
    def setUp(self) -> None:
        self.s = _Session(room_team_names="QA East\nQA West", room_team_count=2, room_rounds=3, room_format="5x5 Roto",
                          room_window=3)

    def run_page(self, page: str) -> list[str]:
        self.s.sets.clear()
        sim.keep_simulator_setup_off_page(self.s, page)
        return [k for k in self.s.sets if k in sim.SETUP_WIDGET_KEYS + sim.SETUP_CHOICE_KEYS]

    def test_a_new_session_sends_the_saved_values_until_the_fields_exist(self) -> None:
        everything = list(sim.SETUP_WIDGET_KEYS + sim.SETUP_CHOICE_KEYS)
        self.assertEqual(self.run_page(sim.SIMULATOR_PAGE), everything)
        self.assertEqual(self.run_page(sim.SIMULATOR_PAGE), everything)  # a run that stopped before drawing them
        sim.mark_simulator_setup_shown(self.s)
        self.assertEqual(self.run_page(sim.SIMULATOR_PAGE), [])  # on screen: typing is never overwritten
        self.assertEqual(self.s["room_team_names"], "QA East\nQA West")

    def test_returning_from_another_page_sends_them_again(self) -> None:
        sim.mark_simulator_setup_shown(self.s)
        self.assertEqual(self.run_page("Home"), list(sim.SETUP_WIDGET_KEYS))
        self.assertIn("room_team_names", self.run_page(sim.SIMULATOR_PAGE))


if __name__ == "__main__":
    unittest.main()
