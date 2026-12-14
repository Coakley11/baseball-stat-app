"""User-provided names are escaped wherever they enter raw HTML.

The host of a shared Live Draft names the teams, and every participant's
browser renders those names (On-the-Clock banner, room header, pick notices,
the completed-draft banner). Trade offers and saved-draft cards carry other
managers' text too. Each surface below is rendered with hostile and with
ordinary names, and the output is parsed: no injected element or event
attribute may appear, and the visible text must equal the name as typed.
"""

from __future__ import annotations

import time
import unittest
from html.parser import HTMLParser
from typing import Any
from unittest import mock

HOSTILE_NAMES = (
    "<script>alert(1)</script>",
    "<img src=x onerror=alert(1)>",
    '"><svg onload=alert(1)>',
    "' onmouseover='alert(1)",
    "</style><b>x</b>",
    "<b>x</b>",
    "Rock & Roll <i>",
)
LEGIT_NAMES = (
    "O'Neil's Nine",
    "A&M Aggies",
    "Café Señor Ñandú",
    "⚾ Bombers 🔥",
    'The "Big" Hurt',
)
INJECTED_TAGS = {"img", "svg", "b", "i"}


class _Collector(HTMLParser):
    """Records every start tag, its attributes, and the decoded text."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tags: list[tuple[str, dict[str, str]]] = []
        self.text: list[str] = []
        self._in_script = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.tags.append((tag, {k: v or "" for k, v in attrs}))
        if tag in ("script", "style"):
            self._in_script += 1

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style") and self._in_script:
            self._in_script -= 1

    def handle_data(self, data: str) -> None:
        if not self._in_script:
            self.text.append(data)


def _parse(markup: str) -> _Collector:
    c = _Collector()
    c.feed(markup)
    c.close()
    return c


class _Base(unittest.TestCase):
    def assert_safe(self, markup: str, name: str, *, scripts_allowed: int = 0) -> None:
        """No element or event handler from ``name``; the name reads back exactly."""
        parsed = _parse(markup)
        tags = [t for t, _ in parsed.tags]
        self.assertFalse(INJECTED_TAGS & set(tags), f"injected element for {name!r}: {tags}")
        self.assertLessEqual(tags.count("script"), scripts_allowed, f"extra <script> for {name!r}")
        for tag, attrs in parsed.tags:
            for attr in attrs:
                self.assertFalse(attr.startswith("on"), f"event attribute {attr} on <{tag}> for {name!r}")
        self.assertIn(name, "".join(parsed.text), f"name not shown verbatim: {name!r}")
        # Escaped exactly once.
        self.assertNotIn("&amp;amp;", markup)
        self.assertNotIn("&amp;lt;", markup)
        self.assertNotIn("&amp;#x27;", markup)
        self.assertNotIn("&amp;quot;", markup)


def _shared_banner(team: str, *, deadline: float | None, fail: tuple[str, ...] = ()) -> tuple[str, str]:
    """Render the shared On-the-Clock banner; return (sink, markup).

    ``fail`` names the sinks that raise, to reach the st.html / markdown fallbacks.
    """
    from live_draft_on_clock_ui import _render_on_clock_banner_html

    st = mock.MagicMock()
    if "st.html" in fail:
        st.html.side_effect = RuntimeError("no st.html")
    with mock.patch("streamlit.components.v1.html") as comp:
        if "components" in fail:
            comp.side_effect = RuntimeError("no components")
        _render_on_clock_banner_html(
            st,
            {"Team": team, "Round": 1, "Pick": 1},
            40,
            pick_index=0,
            deadline=deadline,
            room_id="ROOM1",
        )
    if "components" not in fail:
        return "components.html", str(comp.call_args[0][0])
    if "st.html" not in fail:
        return "st.html", str(st.html.call_args[0][0])
    args, kwargs = st.markdown.call_args
    assert kwargs.get("unsafe_allow_html") is True
    return "markdown", str(args[0])


class SharedOnClockBannerTests(_Base):
    """The host's team name as every other participant's banner renders it."""

    def test_components_iframe_with_countdown_escapes_team(self) -> None:
        for name in HOSTILE_NAMES + LEGIT_NAMES:
            with self.subTest(name=name):
                sink, markup = _shared_banner(name, deadline=time.time() + 40)
                self.assertEqual(sink, "components.html")
                # Exactly one script: the display-only countdown.
                self.assert_safe(markup, name, scripts_allowed=1)
                self.assertNotIn(name, markup.split("<script>")[-1])  # never inside the JS

    def test_components_iframe_without_deadline_escapes_team(self) -> None:
        for name in HOSTILE_NAMES:
            with self.subTest(name=name):
                sink, markup = _shared_banner(name, deadline=None)
                self.assertEqual(sink, "components.html")
                self.assert_safe(markup, name)

    def test_st_html_fallback_escapes_team(self) -> None:
        for name in HOSTILE_NAMES + LEGIT_NAMES:
            with self.subTest(name=name):
                sink, markup = _shared_banner(name, deadline=time.time() + 40, fail=("components",))
                self.assertEqual(sink, "st.html")
                self.assert_safe(markup, name)

    def test_unsafe_markdown_fallback_escapes_team(self) -> None:
        for name in HOSTILE_NAMES + LEGIT_NAMES:
            with self.subTest(name=name):
                sink, markup = _shared_banner(name, deadline=None, fail=("components", "st.html"))
                self.assertEqual(sink, "markdown")
                self.assert_safe(markup, name)

    def test_legacy_markup_builder_escapes_team(self) -> None:
        from live_draft_on_clock_ui import _build_on_clock_banner_markup

        for name in HOSTILE_NAMES + LEGIT_NAMES:
            with self.subTest(name=name):
                markup = _build_on_clock_banner_markup(
                    {"Team": name, "Round": 2, "Pick": 14}, 30, deadline=time.time() + 30, room_id="R"
                )
                self.assert_safe(markup, name)


class HostTeamSeenByGuestTests(_Base):
    """End to end through render_live_on_clock_banner from a guest's session."""

    def _guest_render(self, host_team: str, *, status: str) -> str:
        from live_draft_on_clock_ui import render_live_on_clock_banner

        room = {
            "draft_room_id": "room-1",
            "status": status,
            "teams": [host_team, "Guest Team"],
            "config": {"draft_setup_mode": "shared"},
            "current_pick_index": 0,
            "paused_remaining_seconds": 30,
            "timer_deadline": time.time() + 30,
            "draft_board": [],
        }
        session: dict[str, Any] = {
            "active_shared_draft_room_code": "ABC123",
            "live_draft_setup_mode": "shared",
            "live_draft_room": room,
            "room_your_team": "Guest Team",
        }
        st = mock.MagicMock()
        st.session_state = session
        with mock.patch("streamlit.components.v1.html") as comp, mock.patch(
            "live_draft_on_clock_ui.Path.write_text"
        ), mock.patch("live_draft_on_clock_ui.Path.mkdir"):
            render_live_on_clock_banner(st, session, room, {"Team": host_team, "Round": 1, "Pick": 1})
        rendered = [str(c[0][0]) for c in comp.call_args_list]
        rendered += [str(c[0][0]) for c in st.html.call_args_list]
        rendered += [
            str(c[0][0]) for c in st.markdown.call_args_list if c[1].get("unsafe_allow_html") and c[0]
        ]
        banner = [m for m in rendered if "ld-team-name" in m]
        self.assertTrue(banner, "guest render produced no On-the-Clock banner")
        return banner[-1]

    def test_paused_shared_room_escapes_host_team_for_guest(self) -> None:
        for name in HOSTILE_NAMES:
            with self.subTest(name=name):
                self.assert_safe(self._guest_render(name, status="paused"), name)

    def test_live_shared_room_escapes_host_team_for_guest(self) -> None:
        for name in ("<img src=x onerror=alert(1)>", "<script>alert(1)</script>", "O'Neil's Nine"):
            with self.subTest(name=name):
                markup = self._guest_render(name, status="in_progress")
                self.assert_safe(markup, name, scripts_allowed=markup.count("<script>"))
                self.assertNotIn("alert(1)</script>", markup)


class SoloOnClockCardTests(_Base):
    def test_solo_card_escapes_team(self) -> None:
        from live_draft_on_clock_ui import _render_solo_on_clock_card

        for name in HOSTILE_NAMES + LEGIT_NAMES:
            with self.subTest(name=name):
                st = mock.MagicMock()
                st.session_state = {"_solo_on_clock_css": True}
                _render_solo_on_clock_card(st, {"Team": name, "Round": 1, "Pick": 3}, 20, deadline=time.time() + 20)
                self.assert_safe(str(st.html.call_args[0][0]), name)

    def test_solo_card_fallback_keeps_plain_markdown_raw(self) -> None:
        """The non-HTML markdown fallback is escaped by Streamlit; it must not be pre-escaped."""
        from live_draft_on_clock_ui import _render_solo_on_clock_card

        st = mock.MagicMock()
        st.session_state = {"_solo_on_clock_css": True}
        st.html.side_effect = RuntimeError("no st.html")
        _render_solo_on_clock_card(st, {"Team": "A&M Aggies", "Round": 1, "Pick": 3}, 20)
        plain = [c for c in st.markdown.call_args_list if not c[1].get("unsafe_allow_html")]
        self.assertIn("A&M Aggies", str(plain[-1][0][0]))


class RoomSurfacesTests(_Base):
    def _markdown_html(self, st: mock.MagicMock) -> str:
        return "".join(str(c[0][0]) for c in st.markdown.call_args_list if c[1].get("unsafe_allow_html"))

    def test_room_header_escapes_host_team_for_guest(self) -> None:
        from live_draft_room_ui import render_live_draft_room_header

        for name in HOSTILE_NAMES + LEGIT_NAMES:
            with self.subTest(name=name):
                room = {"teams": [name, "Guest Team"], "status": "in_progress", "config": {}}
                session: dict[str, Any] = {"active_shared_draft_room_code": "ABC123"}
                st = mock.MagicMock()
                with mock.patch(
                    "live_draft_team_ownership.team_claim_rows",
                    return_value=[
                        {"team": name, "claimed": True, "owner_label": name, "is_host": True},
                        {"team": "Guest Team", "claimed": True, "owner_label": "Guest", "is_host": False},
                    ],
                ):
                    render_live_draft_room_header(
                        st,
                        session,
                        room,
                        multiplayer=True,
                        user_team="Guest Team",
                        on_clock_team=name,
                        pick_label="Pick 1 / 24",
                        draft_in_progress=True,
                    )
                self.assert_safe(self._markdown_html(st), name)

    def test_solo_room_header_escapes_team_list(self) -> None:
        from live_draft_room_ui import render_live_draft_room_header

        for name in HOSTILE_NAMES:
            with self.subTest(name=name):
                st = mock.MagicMock()
                render_live_draft_room_header(
                    st, {}, {"teams": [name, "Bots"]}, multiplayer=False, user_team=name
                )
                self.assert_safe(self._markdown_html(st), name)

    def test_room_code_panel_escapes_code(self) -> None:
        from live_draft_room_ui import render_draft_room_code_panel

        st = mock.MagicMock()
        render_draft_room_code_panel(st, '"><img src=x onerror=alert(1)>')
        self.assert_safe(self._markdown_html(st), '"><IMG SRC=X ONERROR=ALERT(1)>')

    def test_team_ownership_line_escapes_team_and_owner(self) -> None:
        from live_draft_team_ownership import format_team_ownership_html

        for name in HOSTILE_NAMES + LEGIT_NAMES:
            for row in (
                {"team": name, "claimed": True, "owner_label": name, "is_host": True},
                {"team": name, "claimed": True, "owner_label": name, "is_host": False},
                {"team": name, "claimed": False},
            ):
                with self.subTest(name=name, row=row):
                    self.assert_safe(format_team_ownership_html(row), name)

    def test_status_badges_escape_on_clock_team(self) -> None:
        from live_draft_room_ui import render_live_draft_status_badges

        for name in HOSTILE_NAMES + LEGIT_NAMES:
            with self.subTest(name=name):
                st = mock.MagicMock()
                render_live_draft_status_badges(st, pick_label="Pick 1", round_no="1", on_clock_team=name)
                self.assert_safe(self._markdown_html(st), name)

    def test_complete_banner_escapes_team_label(self) -> None:
        from live_draft_room_ui import render_live_draft_complete_banner

        for name in HOSTILE_NAMES + LEGIT_NAMES:
            with self.subTest(name=name):
                st = mock.MagicMock()
                render_live_draft_complete_banner(
                    st, team_label=f"{name} vs Guest Team", picks_done=24, total_picks=24, solo=False
                )
                self.assert_safe(self._markdown_html(st), name)

    def test_pick_announcement_escapes_team_and_player(self) -> None:
        from live_draft_ux import record_live_draft_pick_posted, render_live_draft_pick_announcement

        for name in HOSTILE_NAMES + LEGIT_NAMES:
            with self.subTest(name=name):
                session: dict[str, Any] = {}
                record_live_draft_pick_posted(session, pick=1, round_no=1, team=name, player=name)
                st = mock.MagicMock()
                self.assertTrue(render_live_draft_pick_announcement(session, st))
                self.assert_safe(self._markdown_html(st), name)

    def test_board_pick_notice_escapes_team(self) -> None:
        from live_draft_ux import note_live_draft_board_pick_flash

        for name in HOSTILE_NAMES + LEGIT_NAMES:
            with self.subTest(name=name):
                session: dict[str, Any] = {
                    "live_draft_room": {
                        "draft_board": [{"Pick": 1, "fullName": "Aaron Judge", "Fantasy Team": name}]
                    }
                }
                st = mock.MagicMock()
                self.assertTrue(note_live_draft_board_pick_flash(session, st, 1))
                self.assert_safe(self._markdown_html(st), name)


class OtherSharedSurfacesTests(_Base):
    def test_trade_offer_card_escapes_other_managers_text(self) -> None:
        from fantasy_trade_proposals_ui import _render_proposal_card

        for name in HOSTILE_NAMES + LEGIT_NAMES:
            with self.subTest(name=name):
                st = mock.MagicMock()
                proposal = {
                    "proposal_id": "p1",
                    "status": "declined",
                    "proposer_team": name,
                    "recipient_team": "Guest Team",
                    "proposer_gives": [{"player_name": name}],
                    "proposer_receives": [{"player_name": "Aaron Judge"}],
                }
                _render_proposal_card(
                    st,
                    {},
                    proposal=proposal,
                    context={},
                    my_team_name="Guest Team",
                    direction="incoming",
                    persist_fn=None,
                    key_prefix="t",
                    current_give_players=[],
                    current_get_players=[],
                    verdict="",
                    expires_at="",
                )
                html_calls = [c for c in st.markdown.call_args_list if c[1].get("unsafe_allow_html")]
                self.assert_safe(str(html_calls[0][0][0]), name)

    def test_saved_draft_card_escapes_draft_and_team_names(self) -> None:
        from draft_archive_ui import _saved_draft_card_html

        for name in HOSTILE_NAMES + LEGIT_NAMES:
            with self.subTest(name=name):
                markup = _saved_draft_card_html(
                    {"draft_name": name, "team_name": name, "draft_type": "live"},
                    is_active=True,
                    player_n=10,
                    team_n=2,
                )
                self.assert_safe(markup, name)


if __name__ == "__main__":
    unittest.main()
