"""Simulator setup AppTest 3 of 8 (one per file, so each stays under the per-file suite limit)."""
from __future__ import annotations

import unittest

from tests.test_simulator_team_identity_setup_app import SimulatorSetupBase


class SimulatorSetupThroughTheAppC(SimulatorSetupBase, unittest.TestCase):
    def test_a_users_board_is_not_labelled_a_version_of_the_live_draft(self) -> None:
        self._test_a_users_board_is_not_labelled_a_version_of_the_live_draft()
