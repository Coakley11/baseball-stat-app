"""The conversion uses the Simulator's own "Your Team", not the official league team that identity sync puts in
room_your_team (browser QA 2026-12-13: the panel said "Your team: Team C" and blocked Start)."""
import sys
import types
import unittest

import simulator_live_conversion as slc


class SimulatorYourTeamTests(unittest.TestCase):
    def test_uses_the_simulator_choice_when_present(self):
        fake = types.ModuleType("simulator_team_selection")
        fake.selected_simulator_team = lambda session, team_names=None: "QA North"
        sys.modules["simulator_team_selection"] = fake
        try:
            self.assertEqual(slc.simulator_your_team({"room_your_team": "Team C"}), "QA North")
        finally:
            del sys.modules["simulator_team_selection"]

    def test_falls_back_to_room_your_team(self):
        fake = types.ModuleType("simulator_team_selection")
        fake.selected_simulator_team = lambda session, team_names=None: ""
        sys.modules["simulator_team_selection"] = fake
        try:
            self.assertEqual(slc.simulator_your_team({"room_your_team": "QA East"}), "QA East")
        finally:
            del sys.modules["simulator_team_selection"]

    def test_without_the_selection_module(self):
        saved = sys.modules.pop("simulator_team_selection", None)
        sys.modules["simulator_team_selection"] = None  # import fails
        try:
            self.assertEqual(slc.simulator_your_team({"room_your_team": "QA West"}), "QA West")
        finally:
            del sys.modules["simulator_team_selection"]
            if saved is not None:
                sys.modules["simulator_team_selection"] = saved


if __name__ == "__main__":
    unittest.main()
