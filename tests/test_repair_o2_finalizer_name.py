"""O2 (manual acceptance 2026-12-24): the finalized-week line on Lineup Management and the completed-week history on
League Standings showed the commissioner's raw account id ("Finalized … by ae28c164-…"). They must show the
commissioner's league team and role, e.g. "by Danny (Commissioner)", and plain "Commissioner" when the account
cannot be matched; never the id. The stored record keeps the id."""
from __future__ import annotations

import copy
import re
import unittest
from unittest import mock

UID = "ae28c164-d9ad-4e33-8f2a-fb55a05b3c64"
UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def _context(owner_uid=UID):
    period = {"number": 1, "label": "Week 1", "start": "2026-08-03", "end": "2026-08-09",
              "finalized_at": "2026-12-25T02:56:45+00:00", "finalized_by": {"user_id": UID, "acting_as": "owner"},
              "lineups": {}, "result": {"teams": {}, "stats_source": "MLB Stats API byDateRange"}, "audit": []}
    return {
        "league_context_id": "archive:x", "context_type": "real_league", "league_id": "league:x",
        "metadata": {"league_id": "league:x", "commissioner_user_id": UID},
        "team_ownership": {"Danny": {"team_name": "Danny", "user_id": owner_uid, "claim_status": "claimed"},
                           "Barry": {"team_name": "Barry", "user_id": "other-user", "claim_status": "claimed"}},
        "league_rosters": {"Danny": {"players": []}, "Barry": {"players": []}},
        "workflow": {"season_ledger": {"periods": {"P1": period}, "calendar": {"first_day": "2026-08-03"}}},
    }


def _texts(st):
    out = []
    for call in st.method_calls:
        for arg in list(call.args) + list(call.kwargs.values()):
            if isinstance(arg, str):
                out.append(arg)
    return " | ".join(out)


class FinalizerShownByName(unittest.TestCase):
    def test_lineup_page_final_line_names_the_commissioner(self):
        from fantasy_season_results_ui import render_period_finalize_panel

        st = mock.MagicMock()
        render_period_finalize_panel(st, {}, _context(), 1, is_commissioner=False)
        text = _texts(st)
        self.assertIn("by Danny (Commissioner)", text)
        self.assertIsNone(UUID_RE.search(text), text)

    def test_unmatched_account_reads_commissioner(self):
        from fantasy_season_results_ui import render_period_finalize_panel

        st = mock.MagicMock()
        render_period_finalize_panel(st, {}, _context(owner_uid="someone-else"), 1, is_commissioner=False)
        text = _texts(st)
        self.assertIn("by Commissioner", text)
        self.assertIsNone(UUID_RE.search(text), text)

    def test_completed_weeks_history_names_the_commissioner(self):
        from fantasy_season_results_ui import render_completed_weeks

        st = mock.MagicMock()
        st.selectbox.return_value = 1
        with mock.patch("fantasy_season_results_ui.period_result", return_value={"teams": {}, "stats_source": "MLB"}):
            render_completed_weeks(st, _context())
        text = _texts(st)
        self.assertIn("by Danny (Commissioner)", text)
        self.assertIsNone(UUID_RE.search(text), text)

    def test_the_stored_record_keeps_the_id(self):
        ctx = _context()
        before = copy.deepcopy(ctx)
        from fantasy_season_results_ui import render_period_finalize_panel

        render_period_finalize_panel(mock.MagicMock(), {}, ctx, 1, is_commissioner=False)
        self.assertEqual(ctx, before)


if __name__ == "__main__":
    unittest.main()
