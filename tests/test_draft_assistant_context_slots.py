"""Owner QA (2026-11-28): Draft Assistant priorities follow the authoritative fantasy context.

The Danny vs Barry league uses C and 1B; it must not inherit SS/OF requirements from a leftover
Live Draft / Simulator setup, and overrides made in one context must not leak into another.
"""
from __future__ import annotations

import unittest
from unittest import mock

import draft_assistant_slots as das

LEAGUE = {"league_id": "danny-vs-barry", "active_team": "Danny",
          "roster_settings": {"roster_slots": {"C": 1, "1B": 1}, "slot_instances": []}}
LEFTOVER_LIVE = {"draft_room_id": "old-sim", "status": "complete",
                 "config": {"slots": {"SS": 1, "OF": 3}, "your_team": "Mock Team"}}


class SlotSourceTests(unittest.TestCase):
    def setUp(self) -> None:
        p = mock.patch("fantasy_league_context.get_active_league_context", return_value=dict(LEAGUE))
        p.start()
        self.addCleanup(p.stop)

    def test_the_active_league_uses_its_own_slots_not_a_leftover_setup(self) -> None:
        session = {"live_draft_room": dict(LEFTOVER_LIVE)}
        for mode in ("active_draft", "research_context", "none"):
            cfg = das.resolve_draft_assistant_slot_config(session, mode)
            slots = {k: v for k, v in (cfg.get("slots") or {}).items() if v}
            self.assertEqual(set(slots), {"C", "1B"}, mode)

    def test_the_simulator_override_has_no_mandatory_slots(self) -> None:
        self.assertEqual(das.resolve_draft_assistant_slot_config({"live_draft_room": dict(LEFTOVER_LIVE)},
                                                                 "simulator_board"), {})

    def test_an_in_progress_live_draft_keeps_its_room_slots(self) -> None:
        with mock.patch("live_draft_roster_slots.resolve_draft_slot_config_from_session",
                        return_value={"slots": {"SS": 1}}) as live:
            self.assertEqual(das.resolve_draft_assistant_slot_config({}, "live_board"), {"slots": {"SS": 1}})
            live.assert_called_once()

    def test_no_league_roster_means_no_required_slots(self) -> None:
        with mock.patch("fantasy_league_context.get_active_league_context", return_value={}):
            self.assertEqual(das.resolve_draft_assistant_slot_config({"live_draft_room": dict(LEFTOVER_LIVE)},
                                                                     "active_draft"), {})

    def test_every_supported_position_can_be_chosen_league_slots_first(self) -> None:
        cfg = das.resolve_draft_assistant_slot_config({}, "active_draft")
        opts = das.position_options_for(cfg)
        self.assertEqual(opts[:2], ["C", "1B"])
        self.assertEqual(set(opts), set(das.SUPPORTED_POSITIONS))
        self.assertEqual(das.position_options_for({}), list(das.SUPPORTED_POSITIONS))


class OverrideIsolationTests(unittest.TestCase):
    def _overridden(self) -> dict:
        return {das.POSITION_OVERRIDE_KEY: True, das.POSITION_WIDGET_KEY: ["SS", "OF"],
                das.CATEGORY_OVERRIDES_KEY: {"SB": "High"}, "da_cat_priority_SB": "High",
                "da_cat_priority_SB__auto": "Medium", "unrelated": 1}

    def test_overrides_from_the_simulator_do_not_leak_into_the_league(self) -> None:
        with mock.patch("fantasy_league_context.get_active_league_context", return_value=dict(LEAGUE)):
            session = self._overridden()
            self.assertFalse(das.reset_overrides_if_context_changed(session, "simulator_board"))  # first run
            self.assertTrue(session[das.POSITION_OVERRIDE_KEY], "same context keeps the override")
            self.assertFalse(das.reset_overrides_if_context_changed(session, "simulator_board"))
            self.assertTrue(das.reset_overrides_if_context_changed(session, "active_draft"))
            for key in (das.POSITION_OVERRIDE_KEY, das.POSITION_WIDGET_KEY, das.CATEGORY_OVERRIDES_KEY,
                        "da_cat_priority_SB", "da_cat_priority_SB__auto"):
                self.assertFalse(session.get(key), key)
            self.assertEqual(session["unrelated"], 1)

    def test_another_league_or_team_is_another_context(self) -> None:
        session = {}
        with mock.patch("fantasy_league_context.get_active_league_context", return_value=dict(LEAGUE)):
            das.reset_overrides_if_context_changed(session, "active_draft")
        session.update(self._overridden())
        other = dict(LEAGUE, active_team="Barry")
        with mock.patch("fantasy_league_context.get_active_league_context", return_value=other):
            self.assertTrue(das.reset_overrides_if_context_changed(session, "active_draft"))
        self.assertFalse(session.get(das.CATEGORY_OVERRIDES_KEY))


if __name__ == "__main__":
    unittest.main()


class WeightedRateTests(unittest.TestCase):
    def test_team_average_is_weighted_by_at_bats(self) -> None:
        import pandas as pd

        from draft_assistant_ranking import _roster_rate

        roster = pd.DataFrame({"proj_BA": [0.350, 0.250], "proj_AB": [100, 500]})
        self.assertAlmostEqual(_roster_rate(roster, "proj_BA", "AVG", 0.26), (35 + 125) / 600, places=6)
        self.assertAlmostEqual(_roster_rate(pd.DataFrame({"proj_BA": [0.3, 0.2]}), "proj_BA", "AVG", 0.26), 0.25)

    def test_era_is_weighted_by_innings(self) -> None:
        import pandas as pd

        from draft_assistant_ranking import _roster_rate

        staff = pd.DataFrame({"proj_ERA": [2.00, 5.00], "proj_IP": [180, 20]})
        self.assertAlmostEqual(_roster_rate(staff, "proj_ERA", "ERA", 4.0), (360 + 100) / 200, places=6)
