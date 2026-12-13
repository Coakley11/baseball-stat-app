"""Simulator setup AppTest 5 of 8 (one per file, so each stays under the per-file suite limit)."""
from __future__ import annotations

import unittest

from tests.test_simulator_team_identity_setup_app import SimulatorSetupBase


class SimulatorSetupThroughTheAppE(SimulatorSetupBase, unittest.TestCase):
    def test_delete_reset_set_up_save_then_refresh_keeps_names_and_label(self) -> None:
        self._test_delete_reset_set_up_save_then_refresh_keeps_names_and_label()
