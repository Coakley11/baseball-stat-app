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


class PageLineTests(unittest.TestCase):
    def test_league_pages_render_the_line_only_for_the_active_league(self) -> None:
        import fantasy_context_source as fcs

        st = mock.MagicMock()
        ident = {"name": "Converted Simulator", "kind_label": "Private Practice League", "my_team": "Joe",
                 "accent": {"hex": "#B3261E"}}
        with mock.patch.object(fcs, "resolve_fantasy_context_source", return_value=mock.MagicMock(kind=fcs.SOURCE_ACTIVE_DRAFT)), \
                mock.patch.object(fcs, "active_league_identity", return_value=ident):
            self.assertTrue(li.render_active_league_identity(st, {}))
        html_out = st.markdown.call_args.args[0]
        for part in ("Converted Simulator", "Private Practice League", "My team: Joe", "#B3261E"):
            self.assertIn(part, html_out)
        st2 = mock.MagicMock()
        with mock.patch.object(fcs, "resolve_fantasy_context_source", return_value=mock.MagicMock(kind=fcs.SOURCE_SIMULATOR_BOARD)):
            self.assertFalse(li.render_active_league_identity(st2, {}))
        st2.markdown.assert_not_called()


class StoredColorTests(unittest.TestCase):
    def test_a_saved_league_stores_its_color_and_keeps_it_on_later_saves(self) -> None:
        import pandas as pd

        from fantasy_league_context import ensure_fantasy_league_context_state, save_simulator_league_context

        session = {"room_your_team": "Joe", "draft_shared_settings": {}}
        board = pd.DataFrame([{"Pick": 1, "Team": "Joe", "Player": "P1"}, {"Pick": 2, "Team": "Sam", "Player": "P2"}])
        _e, ctx = save_simulator_league_context(session, board, my_team_name="Joe", draft_name="Converted Simulator")
        contexts = ensure_fantasy_league_context_state(session)["contexts"]
        first = contexts[ctx["league_context_id"]]["accent_color"]
        self.assertIn(first, li.PALETTE)
        save_simulator_league_context(session, board, my_team_name="Joe", draft_name="Converted Simulator")
        self.assertEqual(contexts[ctx["league_context_id"]]["accent_color"], first)
        board2 = pd.DataFrame([{"Pick": 1, "Team": "Ann", "Player": "Q1"}, {"Pick": 2, "Team": "Bo", "Player": "Q2"}])
        _e2, ctx2 = save_simulator_league_context(session, board2, my_team_name="Ann", draft_name="Danny vs Barry",
                                                  reuse_session_draft_id=False)  # a new board is a new mock draft
        self.assertNotEqual(ctx2["league_context_id"], ctx["league_context_id"])
        self.assertNotEqual(contexts[ctx2["league_context_id"]]["accent_color"], first, "two leagues never share")

    def test_the_library_card_carries_the_league_color(self) -> None:
        from draft_archive_ui import _saved_draft_card_html

        html_out = _saved_draft_card_html({"draft_name": "Converted Simulator"}, is_active=True, player_n=12, team_n=2,
                                          context={"league_context_id": "x", "accent_color": "red"})
        self.assertIn(li.PALETTE["red"]["hex"], html_out)


class SharedLeagueColorTests(unittest.TestCase):
    def test_the_shared_document_carries_the_league_color_to_every_member(self) -> None:
        from fantasy_shared_league_store import merge_shared_into_context

        member_copy = {"league_context_id": "c", "accent_color": "green", "metadata": {}, "league_rosters": {}}
        merged = merge_shared_into_context(member_copy, {"league_id": "L", "accent_color": "purple", "revision": 2})
        self.assertEqual(merged["accent_color"], "purple", "the league's color, not the member's local one")

    def test_an_unknown_color_in_the_document_is_ignored(self) -> None:
        from fantasy_shared_league_store import merge_shared_into_context

        merged = merge_shared_into_context({"league_context_id": "c", "accent_color": "green", "metadata": {}},
                                           {"league_id": "L", "accent_color": "#ff00ff", "revision": 2})
        self.assertEqual(merged["accent_color"], "green")


class DraftingHeaderTests(unittest.TestCase):
    def test_simulator_header_names_the_board_and_the_active_league_separately(self) -> None:
        import fantasy_context_source as fcs

        st = mock.MagicMock()
        ident = {"name": "Converted Simulator", "kind_label": "Private Practice League", "my_team": "Joe", "accent": {"hex": "#B3261E"}}
        with mock.patch.object(fcs, "active_league_identity", return_value=ident):
            li.render_drafting_context_header(st, {}, kind="simulator")
        out = st.markdown.call_args.args[0]
        for part in ("Current Simulator Board", "not a saved league", "Active league", "Converted Simulator", "#B3261E"):
            self.assertIn(part, out)

    def test_live_header_names_the_room(self) -> None:
        import fantasy_context_source as fcs

        st = mock.MagicMock()
        with mock.patch.object(fcs, "active_league_identity", return_value={}):
            li.render_drafting_context_header(st, {"live_draft_room": {"config": {"league_name": "Friday Draft"}}}, kind="live")
        self.assertIn("Live Draft Room — Friday Draft", st.markdown.call_args.args[0])


if __name__ == "__main__":
    unittest.main()
