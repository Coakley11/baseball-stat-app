"""Simulator setup AppTest 2 of 8 (one per file, so each stays under the per-file suite limit)."""
from __future__ import annotations

import unittest

from tests.test_simulator_team_identity_setup_app import SimulatorSetupBase


class SimulatorSetupThroughTheAppB(SimulatorSetupBase, unittest.TestCase):
    def test_finished_live_draft_stays_current_until_a_previous_board_is_restored(self) -> None:
        self._test_finished_live_draft_stays_current_until_a_previous_board_is_restored()
