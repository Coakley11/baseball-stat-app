"""Simulator setup AppTest 7 of 8 (one per file, so each stays under the per-file suite limit)."""
from __future__ import annotations

import unittest

from tests.test_simulator_team_identity_setup_app import SimulatorSetupBase


class SimulatorSetupThroughTheAppG(SimulatorSetupBase, unittest.TestCase):
    def test_reset_on_a_2x20_board_builds_the_4x14_league_setup(self) -> None:
        self._test_reset_on_a_2x20_board_builds_the_4x14_league_setup()
