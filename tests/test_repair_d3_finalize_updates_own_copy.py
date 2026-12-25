"""D3 (manual acceptance 2026-12-24, QA Reserve R): after Finalize Week 1 the shared league record had the finalized
week but the commissioner's own copy of the league (what the Week picker reads, and what the account saves) did not,
so the picker still said "Ended — awaiting finalization" until a browser refresh merged it in from the shared record.

The finalize button must leave the finalized week in the commissioner's own stored copy in the same run, and the
week picker label must say Final on the rerun that follows."""
from __future__ import annotations

import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest import mock

from fantasy_league_context import get_active_league_context, upsert_league_context
from fantasy_season_ledger import configure_season_calendar, get_period, league_today
from fantasy_shared_league_store import (
    LocalFileSharedLeagueStore,
    load_shared_league,
    push_league_context_to_shared,
    set_shared_league_store,
)
from tests.test_repair_d4_points_category_list import WEEK1, _roster_df
from tests.test_team_control_and_local_saves import _as, _league


class _Rerun(Exception):
    pass


class FinalizeUpdatesTheCommissionersCopy(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        set_shared_league_store(LocalFileSharedLeagueStore(root=Path(self._tmp.name)))
        self.session: dict = {}
        _league(self.session)
        with _as("local:qa"):
            ctx = get_active_league_context(self.session)
            push_league_context_to_shared(self.session, ctx)
            ctx = get_active_league_context(self.session)
            # A past week (ended): the commissioner sets the lineup as a correction, then finalizes.
            first = league_today() - timedelta(days=20)
            ok, err = configure_season_calendar(ctx, first_day=first, period_count=2, allow_past_start=True)
            self.assertTrue(ok, err)
            upsert_league_context(self.session, ctx)
            from fantasy_weekly_lineup import LEDGER_CORRECTION_REASON_KEY, save_weekly_lineup

            self.session[LEDGER_CORRECTION_REASON_KEY] = "fixture: correction"
            res = save_weekly_lineup(self.session, week=1, slots=["C", "OF"],
                                     assignments={"C": "Cal Raleigh", "OF": "Aaron Judge"}, my_team="Team A",
                                     roster_df=_roster_df("Team A", ["Cal Raleigh", "Aaron Judge"]))
            self.assertTrue(res["ok"], res)

    def tearDown(self):
        set_shared_league_store(None)
        self._tmp.cleanup()

    def _press_finalize(self):
        from fantasy_season_results_ui import _STATS_CACHE_KEY, render_period_finalize_panel

        ctx = get_active_league_context(self.session)
        period = get_period(ctx, 1)
        self.session[_STATS_CACHE_KEY] = {f"{period.get('start')}|{period.get('end')}": WEEK1}
        self.session["_season_preview_1"] = True
        st = mock.MagicMock()
        st.button.side_effect = lambda label, *a, **k: str(label).startswith("Finalize")
        st.checkbox.return_value = True
        st.rerun.side_effect = _Rerun
        with _as("local:qa"), self.assertRaises(_Rerun):
            render_period_finalize_panel(st, self.session, ctx, 1, is_commissioner=True)

    def test_the_commissioners_own_copy_has_the_finalized_week(self):
        self._press_finalize()
        league_id = str((get_active_league_context(self.session) or {}).get("league_id")
                        or ((get_active_league_context(self.session) or {}).get("metadata") or {}).get("league_id") or "")
        shared_p1 = (((load_shared_league(league_id) or {}).get("season_ledger") or {}).get("periods") or {}).get("P1") or {}
        self.assertTrue(shared_p1.get("finalized_at"), "the shared record must have it (it did in acceptance)")
        own_p1 = get_period(get_active_league_context(self.session), 1) or {}
        self.assertEqual(own_p1.get("finalized_at"), shared_p1.get("finalized_at"))
        self.assertTrue(own_p1.get("result"))

    def test_the_week_picker_says_final_on_the_rerun(self):
        from fantasy_season_ledger_ui import period_option_label

        self._press_finalize()
        self.assertTrue(period_option_label(get_active_league_context(self.session), 1).endswith("Final"))


if __name__ == "__main__":
    unittest.main()
