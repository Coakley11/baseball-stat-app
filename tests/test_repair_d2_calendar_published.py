"""D2 (manual acceptance 2026-12-24, QA Reserve R and QA League Two): creating a season calendar saved it only in the
commissioner's own copy; the shared league record (what every other manager reads) got it only when the commissioner
later saved a lineup or finalized a week. The calendar is commissioner-controlled league data: it must reach the
shared record when it is created, and a calendar created before this fix must be published the next time the
commissioner opens the page."""
from __future__ import annotations

import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

from fantasy_league_context import get_active_league_context, upsert_league_context
from fantasy_league_identity import resolve_canonical_league_id
from fantasy_season_ledger import configure_season_calendar, league_today
from fantasy_shared_league_store import (
    LocalFileSharedLeagueStore,
    load_shared_league,
    push_league_context_to_shared,
    set_shared_league_store,
)
from tests.test_team_control_and_local_saves import _as, _league


class _Rerun(Exception):
    pass


def _fake_st(first_day: date, weeks: int, past_ok: bool):
    st = mock.MagicMock()
    st.expander.return_value.__enter__ = lambda *_: None
    st.expander.return_value.__exit__ = lambda *_: False
    st.form.return_value.__enter__ = lambda *_: None
    st.form.return_value.__exit__ = lambda *_: False
    st.date_input.return_value = first_day
    st.number_input.return_value = weeks
    st.checkbox.return_value = past_ok
    st.form_submit_button.return_value = True
    st.rerun.side_effect = _Rerun
    return st


class CalendarReachesSharedRecord(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        set_shared_league_store(LocalFileSharedLeagueStore(root=Path(self._tmp.name)))
        self.session: dict = {}
        _league(self.session)
        with _as("local:qa"):
            ctx = get_active_league_context(self.session)
            push_league_context_to_shared(self.session, ctx)
        self.league_id = resolve_canonical_league_id(get_active_league_context(self.session))
        self.assertTrue(load_shared_league(self.league_id), "fixture: the league must be shared")

    def tearDown(self):
        set_shared_league_store(None)
        self._tmp.cleanup()

    def _shared_periods(self):
        return sorted(((load_shared_league(self.league_id) or {}).get("season_ledger") or {}).get("periods") or {})

    def test_creating_the_calendar_publishes_it(self):
        from fantasy_season_ledger_ui import render_season_calendar_setup

        first = league_today() + timedelta(days=3)
        st = _fake_st(first, 2, False)
        with _as("local:qa"), self.assertRaises(_Rerun):
            render_season_calendar_setup(st, self.session, get_active_league_context(self.session), is_commissioner=True)
        self.assertEqual(self._shared_periods(), ["P1", "P2"])

    def test_an_unpublished_calendar_is_published_when_the_commissioner_opens_the_page(self):
        from fantasy_season_ledger_ui import render_season_calendar_setup

        with _as("local:qa"):
            ctx = get_active_league_context(self.session)
            ok, err = configure_season_calendar(ctx, first_day=league_today() + timedelta(days=3), period_count=2)
            self.assertTrue(ok, err)
            upsert_league_context(self.session, ctx)        # the pre-fix state: only the commissioner's copy has it
        self.assertEqual(self._shared_periods(), [])
        with _as("local:qa"):
            shown = render_season_calendar_setup(mock.MagicMock(), self.session, get_active_league_context(self.session),
                                                 is_commissioner=True)
        self.assertTrue(shown)
        self.assertEqual(self._shared_periods(), ["P1", "P2"])

    def test_a_manager_opening_the_page_publishes_nothing(self):
        from fantasy_season_ledger_ui import render_season_calendar_setup

        with _as("local:qa"):
            ctx = get_active_league_context(self.session)
            configure_season_calendar(ctx, first_day=league_today() + timedelta(days=3), period_count=2)
            upsert_league_context(self.session, ctx)
            render_season_calendar_setup(mock.MagicMock(), self.session, get_active_league_context(self.session),
                                         is_commissioner=False)
        self.assertEqual(self._shared_periods(), [])


if __name__ == "__main__":
    unittest.main()
