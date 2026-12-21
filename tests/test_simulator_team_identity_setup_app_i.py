"""Simulator setup AppTest 9 (one per file, so each stays under the per-file suite limit): Reset."""
from __future__ import annotations

import unittest

from tests.test_simulator_team_identity_setup_app import SimulatorSetupBase


class SimulatorSetupThroughTheAppI(SimulatorSetupBase, unittest.TestCase):
    def test_reset_keeps_setup_and_the_previous_board_and_starts_at_pick_1(self) -> None:
        self._test_reset_keeps_setup_and_the_previous_board_and_starts_at_pick_1()
