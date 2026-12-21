"""Simulator setup AppTest 6 of 8 (one per file, so each stays under the per-file suite limit)."""
from __future__ import annotations

import unittest

from tests.test_simulator_team_identity_setup_app import SimulatorSetupBase


class SimulatorSetupThroughTheAppF(SimulatorSetupBase, unittest.TestCase):
    def test_setup_then_delete_then_reset_builds_the_new_board_from_league_setup(self) -> None:
        self._test_setup_then_delete_then_reset_builds_the_new_board_from_league_setup()
