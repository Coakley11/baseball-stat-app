"""Simulator setup AppTest 10 (one per file, so each stays under the per-file suite limit): restore after Reset."""
from __future__ import annotations

import unittest

from tests.test_simulator_team_identity_setup_app import SimulatorSetupBase


class SimulatorSetupThroughTheAppJ(SimulatorSetupBase, unittest.TestCase):
    def test_restore_after_reset_brings_back_picks_and_setup_at_the_next_pick(self) -> None:
        self._test_restore_after_reset_brings_back_picks_and_setup_at_the_next_pick()
