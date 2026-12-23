"""Phase 1.7 / 1.8 (Owner QA A, additional 2 and 5): one identity line on league pages, and a persistent league color."""

from __future__ import annotations

import unittest
from unittest import mock

import league_authority as la
import league_identity as li

OWNER = "11111111-1111-1111-1111-111111111111"


def _ctx(**extra) -> dict:
    base = {"league_context_id": "archive:abc", "context_type": "mock_draft_simulation", "league_name": "Simulator",
            "display_name": "Converted Simulator", "my_team_name": "Joe", "metadata": {"commissioner_user_id": OWNER},
            "team_ownership": {"Joe": {"user_id": OWNER}}}
    base.update(extra)
    return base


def _no_doc():
    return mock.patch.object(la, "_stored_shared_document", return_value=("missing", None))


class IdentityLineTests(unittest.TestCase):
    def test_the_owners_league_reads_as_one_line(self) -> None:
        with _no_doc():
            ident = li.league_identity({}, _ctx())
        self.assertEqual(ident["line"], "Converted Simulator · Private Practice League · My team: Joe")

    def test_a_managed_team_is_shown_separately_from_my_team(self) -> None:
        with _no_doc():
            ident = li.league_identity({}, _ctx(), managing_team="Sam")
        self.assertEqual(ident["my_team"], "Joe")
        self.assertIn("Currently managing: Sam", ident["line"])
        with _no_doc():
            self.assertNotIn("Currently managing", li.league_identity({}, _ctx(), managing_team="Joe")["line"])

    def test_the_workflow_header_and_research_badge_use_it(self) -> None:
        import fantasy_context_source as fcs

        with _no_doc(), mock.patch.object(fcs, "active_league_identity", return_value=li.league_identity({}, _ctx())):
            src = mock.MagicMock(kind=fcs.SOURCE_ACTIVE_DRAFT, badge_text="x")
            with mock.patch.object(fcs, "resolve_fantasy_context_source", return_value=src), \
                    mock.patch.object(fcs, "_context_team_name", return_value="Joe"):
                badge = fcs.fantasy_context_source_badge_text({})
        self.assertEqual(badge, "Active league: **Converted Simulator** · Private Practice League · My team: **Joe**")

    def test_set_active_switches_off_temporary_sources(self) -> None:
        from draft_archive_ui import clear_temporary_fantasy_sources
        from fantasy_context_source import USE_LIVE_DRAFT_AS_FANTASY_CONTEXT_KEY, USE_SIMULATOR_BOARD_AS_FANTASY_CONTEXT_KEY

        session = {USE_LIVE_DRAFT_AS_FANTASY_CONTEXT_KEY: True, USE_SIMULATOR_BOARD_AS_FANTASY_CONTEXT_KEY: True}
        clear_temporary_fantasy_sources(session)
        self.assertFalse(session[USE_LIVE_DRAFT_AS_FANTASY_CONTEXT_KEY])
        self.assertFalse(session[USE_SIMULATOR_BOARD_AS_FANTASY_CONTEXT_KEY])


def _luminance(hex_color: str) -> float:
    rgb = [int(hex_color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


class ColorTests(unittest.TestCase):
    def test_every_accent_is_readable_on_white(self) -> None:
        for key, color in li.PALETTE.items():
            ratio = (1.0 + 0.05) / (_luminance(color["hex"]) + 0.05)
            self.assertGreaterEqual(ratio, 4.5, f"{key} {color['hex']} {ratio:.2f}")

    def test_a_league_gets_the_first_color_no_other_league_uses(self) -> None:
        contexts = {"a": {"league_context_id": "a", "accent_color": "red"}, "b": {"league_context_id": "b", "accent_color": "green"}}
        new = li.assign_accent(contexts, {"league_context_id": "c"})
        self.assertEqual(new["accent_color"], "blue")

    def test_a_stored_color_is_kept(self) -> None:
        self.assertEqual(li.assign_accent({}, {"league_context_id": "c", "accent_color": "purple"})["accent_color"], "purple")

    def test_an_older_league_without_a_color_gets_the_same_one_every_time(self) -> None:
        ctx = {"league_context_id": "archive:old"}
        self.assertEqual(li.accent_for(ctx), li.accent_for(dict(ctx)))


if __name__ == "__main__":
    unittest.main()
