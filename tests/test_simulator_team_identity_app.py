"""Draft Room Simulator "Your Team" through the real app (AppTest), with an official league team.

The account's Active League says its team is "Team C". In the Simulator the user names four teams and
picks "QA North". The Active League sync rewrites ``room_your_team`` with "Team C" on every run and the
identity sync does so on every state apply; the Simulator must keep showing "QA North", on this
device and after signing in on a fresh one. Slow by design (real ``streamlit_app.py``).
"""

from __future__ import annotations

import unittest

from tests.cloud_restore_harness import CloudRestoreHarness, Device

SIM_TEAMS = ["QA East", "QA West", "QA North", "QA South"]
LEAGUE_KEY = "fantasy_league_context_state"


def _league() -> dict:
    return {
        "active_league_context_id": "ctx-official",
        "contexts": {
            "ctx-official": {
                "league_context_id": "ctx-official",
                "context_type": "real_league",
                "display_name": "QA Official League",
                "my_team_name": "Team C",
                "league_rosters": {t: {} for t in ("Team A", "Team B", "Team C", "Team D")},
            }
        },
    }


class SimulatorTeamThroughTheApp(CloudRestoreHarness, unittest.TestCase):
    def setUp(self) -> None:
        self.start_cloud()

    def _with_league(self, dev: Device) -> Device:
        dev.at.session_state[LEAGUE_KEY] = _league()
        return dev

    def _set_up_simulator(self, dev: Device) -> Device:
        self.store.who = dev.name
        dev.at.number_input(key="room_team_count").set_value(4).run()
        dev.at.text_area(key="room_team_names").set_value("\n".join(SIM_TEAMS)).run()
        return dev

    def test_simulator_team_survives_league_sync_reruns_and_a_fresh_sign_in(self) -> None:
        dell = self._with_league(self.device("dell")).run()
        self.assertFalse(dell.at.exception)
        self._set_up_simulator(dell)
        self.assertEqual(list(dell.at.selectbox(key="room_your_team").options), SIM_TEAMS)

        dell.at.selectbox(key="room_your_team").select("QA North").run()
        self.assertFalse(dell.at.exception)
        for _ in range(2):
            dell.run()
            self.assertEqual(dell.at.selectbox(key="room_your_team").value, "QA North")
        self.assertEqual(dell.state().get("simulator_your_team"), "QA North")
        # The official league team is unchanged.
        ctx = dell.state()[LEAGUE_KEY]["contexts"]["ctx-official"]
        self.assertEqual(ctx["my_team_name"], "Team C")

        # Another page: the Simulator's choice is kept in its own key, not in the app-wide team.
        dell.go("Historical Explorer")
        self.assertNotEqual(dell.state().get("room_your_team"), "QA North")
        self.assertEqual(dell.state().get("simulator_your_team"), "QA North")

        # Sign in on a fresh device: cloud restore + identity sync keep the Simulator's choice.
        phone = self._with_league(self.device("phone")).run()
        self.assertFalse(phone.at.exception)
        # It reopens the last page (Historical Explorer): the app-wide team there is the official one.
        self.assertEqual(phone.state().get("room_your_team"), "Team C")
        phone.go("Draft Room Simulator")
        self.assertEqual(phone.at.selectbox(key="room_your_team").value, "QA North")

    def test_renaming_away_the_simulator_team_falls_back_to_a_simulator_team(self) -> None:
        dell = self._with_league(self.device("dell")).run()
        self._set_up_simulator(dell)
        dell.at.selectbox(key="room_your_team").select("QA North").run()
        renamed = ["QA East", "QA West", "QA Central", "QA South"]
        dell.at.text_area(key="room_team_names").set_value("\n".join(renamed)).run()
        self.assertFalse(dell.at.exception)
        self.assertEqual(dell.at.selectbox(key="room_your_team").value, "QA East")
        self.assertTrue(any("no longer in this League setup" in str(c.value) for c in dell.at.caption))
        dell.run()
        self.assertEqual(dell.at.selectbox(key="room_your_team").value, "QA East")


if __name__ == "__main__":
    unittest.main()
