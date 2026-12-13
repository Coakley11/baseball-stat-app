"""Simulator setup AppTest 4 of 8 (one per file, so each stays under the per-file suite limit)."""
from __future__ import annotations

import unittest

from tests.test_simulator_team_identity_setup_app import SimulatorSetupBase


class SimulatorSetupThroughTheAppD(SimulatorSetupBase, unittest.TestCase):
    def test_reset_keeps_an_older_guest_room_off_the_new_board(self) -> None:
        self._test_reset_keeps_an_older_guest_room_off_the_new_board()
