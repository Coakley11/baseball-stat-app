"""Phase 1.4 (Owner QA B2): one wording for the projection approach; the settings form never saves a default."""

from __future__ import annotations

import unittest

import league_official_settings as los
import league_settings_ui as ui


def _session(style: str = "Aggressive / Upside", window=5) -> tuple[dict, str]:
    ctx = {"league_context_id": "ctx1", "fantasy_format": "5x5 Roto",
           "scoring_settings": {"projection_style": style, "projection_window": window}}
    return {"fantasy_league_context_state": {"contexts": {"ctx1": ctx}}}, "ctx1"


class ApproachWordingTests(unittest.TestCase):
    def test_aggressive_upside_is_the_saved_aggressive_approach(self) -> None:
        s = los.read_official_settings({"scoring_settings": {"projection_style": "Aggressive / Upside"}})
        self.assertEqual(s["projection_style"], "Aggressive")
        self.assertTrue(s["saved"]["projection_style"], "no longer shown as 'default — not saved'")

    def test_every_official_wording_is_recognised(self) -> None:
        for raw, want in (("Conservative", "Conservative"), ("Balanced", "Balanced"), ("Aggressive", "Aggressive"),
                          ("aggressive / upside", "Aggressive")):
            self.assertEqual(los.normalize_style(raw), want)

    def test_an_unsaved_approach_still_shows_the_default_as_a_default(self) -> None:
        s = los.read_official_settings({"scoring_settings": {}})
        self.assertEqual(s["projection_style"], "Balanced")
        self.assertFalse(s["saved"]["projection_style"])


class FormOnlySavesChangesTests(unittest.TestCase):
    def test_changing_the_window_does_not_rewrite_the_approach(self) -> None:
        session, ctx_id = _session()
        changes = {"fantasy_format": "5x5 Roto", "projection_window": 4, "projection_style": "Aggressive",
                   "hitter_categories": list(los.STANDARD_5X5)}
        self.assertEqual(ui._only_changed(session, ctx_id, changes), {"projection_window": 4})

    def test_an_unsaved_default_shown_in_the_form_is_not_saved(self) -> None:
        session, ctx_id = _session(style="", window=3)
        changes = {"projection_window": 5, "projection_style": "Balanced"}
        self.assertEqual(ui._only_changed(session, ctx_id, changes), {"projection_window": 5})

    def test_a_real_approach_change_is_kept(self) -> None:
        session, ctx_id = _session()
        self.assertEqual(ui._only_changed(session, ctx_id, {"projection_style": "Conservative"}),
                         {"projection_style": "Conservative"})


if __name__ == "__main__":
    unittest.main()
