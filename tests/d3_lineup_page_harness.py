"""D3 harness: the real Lineup Management section (``render_weekly_lineup_section``) on a seeded 3-team league whose
Week 1 has ended. The commissioner (Team A) loads Week 1 stats, confirms and finalizes it, as in manual acceptance.

Offline and isolated: ``SUITE_STORAGE_ISOLATED=1``, a temporary local-file shared-league store, and the period
stats fetch replaced by a fixed two-player table (no MLB request). Everything else is the app's own code.

Run in a browser (``python -m streamlit run tests/d3_lineup_page_harness.py``) or with ``AppTest.from_file``."""
from __future__ import annotations

import os
import sys
import tempfile
from datetime import timedelta
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
os.environ.setdefault("SUITE_STORAGE_ISOLATED", "1")

import pandas as pd  # noqa: E402
import streamlit as st  # noqa: E402

from tests.test_team_control_and_local_saves import STATS, _as, _league  # noqa: E402

COMMISSIONER = "local:qa"
SEEDED = "_d3_harness_seeded"


def _line(name, h, ab, hr, r, rbi, sb, bb):
    return {"Player": name, "MLBAM ID": None, "PA": ab + bb, "AB": ab, "H": h, "2B": 0, "3B": 0, "HR": hr, "R": r,
            "RBI": rbi, "SB": sb, "BB": bb, "HBP": 0, "SF": 0, "TB": h + 3 * hr, "G": 6, "SO": 5, "CS": 0}


WEEK1 = pd.DataFrame([_line("Cal Raleigh", 4, 24, 1, 3, 2, 0, 1), _line("Aaron Judge", 6, 22, 3, 5, 3, 0, 2)])


def _team_roster(team: str, names: list[str]) -> pd.DataFrame:
    df = STATS[STATS["Player"].isin(names)].copy()
    df["Team"] = team
    return df


def _seed(session) -> None:
    from fantasy_league_context import get_active_league_context, upsert_league_context
    from fantasy_season_ledger import configure_season_calendar, league_today
    from fantasy_shared_league_store import (
        LocalFileSharedLeagueStore,
        push_league_context_to_shared,
        set_shared_league_store,
    )
    from fantasy_weekly_lineup import LEDGER_CORRECTION_REASON_KEY, save_weekly_lineup

    set_shared_league_store(LocalFileSharedLeagueStore(root=Path(tempfile.mkdtemp(prefix="d3_harness_shared_"))))
    _league(session)
    with _as(COMMISSIONER):
        ctx = get_active_league_context(session)
        push_league_context_to_shared(session, ctx)
        ctx = get_active_league_context(session)
        ok, err = configure_season_calendar(ctx, first_day=league_today() - timedelta(days=20), period_count=2,
                                            allow_past_start=True)
        assert ok, err
        upsert_league_context(session, ctx)
        session[LEDGER_CORRECTION_REASON_KEY] = "harness: lineup set after the week ended"
        res = save_weekly_lineup(session, week=1, slots=["C", "OF"],
                                 assignments={"C": "Cal Raleigh", "OF": "Aaron Judge"}, my_team="Team A",
                                 roster_df=_team_roster("Team A", ["Cal Raleigh", "Aaron Judge"]))
        assert res.get("ok"), res
        session.pop(LEDGER_CORRECTION_REASON_KEY, None)
    session[SEEDED] = True


if not st.session_state.get(SEEDED):
    _seed(st.session_state)

with _as(COMMISSIONER), \
        mock.patch("fantasy_period_stats.fetch_period_hitting_stats", side_effect=lambda *a, **k: WEEK1.copy()), \
        mock.patch("fantasy_lineup_stats_loader.ensure_lineup_page_hitter_stats", return_value={}):
    from fantasy_weekly_lineup_ui import render_weekly_lineup_section

    render_weekly_lineup_section(st, st.session_state, team_roster=_team_roster("Team A", ["Cal Raleigh", "Aaron Judge"]),
                                 lineup_team="Team A")
