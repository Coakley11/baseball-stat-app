"""Simulator setup AppTest 8 of 8 (one per file, so each stays under the per-file suite limit)."""
from __future__ import annotations

import unittest

from tests.test_simulator_team_identity_setup_app import SimulatorSetupBase


class SimulatorSetupThroughTheAppH(SimulatorSetupBase, unittest.TestCase):
    def test_another_account_never_adopts_this_accounts_setup(self) -> None:
        self._test_another_account_never_adopts_this_accounts_setup()
