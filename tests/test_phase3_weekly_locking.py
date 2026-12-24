"""Phase 3.7: completed weeks are protected. After a week ends a lineup change is a commissioner correction with a
reason; a final week changes only through an explicit, recorded correction rescored under its own scoring; dropped or
traded starters are flagged at finalize."""
from __future__ import annotations

import unittest
import unittest.mock
from datetime import datetime, timezone

import pandas as pd

from fantasy_season_ledger import build_lineup_snapshot, configure_season_calendar, get_period, save_period_lineup
from fantasy_season_results import correct_finalized_period, finalize_period, flagged_starters, official_standings

COMM = {"user_id": "local:qa", "acting_as": "owner"}
OWNER = {"user_id": "local:a", "acting_as": "owner"}
BEFORE = datetime(2026, 7, 5, 16, tzinfo=timezone.utc)   # before Week 1 (2026-07-06 .. 07-12)
AFTER = datetime(2026, 7, 20, 16, tzinfo=timezone.utc)   # Week 1 has ended
IDS = {"Aaron Judge": 592450, "Juan Soto": 665742, "Cal Raleigh": 663728, "Adley Rutschman": 668939}
POS = {"Aaron Judge": "OF", "Juan Soto": "OF", "Cal Raleigh": "C", "Adley Rutschman": "C"}


def _league():
    ctx = {"league_context_id": "archive:lock", "context_type": "real_league", "fantasy_format": "5x5 Roto",
           "league_rosters": {"A": {"players": [{"player_name": n} for n in ("Aaron Judge", "Cal Raleigh")]},
                              "B": {"players": [{"player_name": n} for n in ("Juan Soto", "Adley Rutschman")]}}}
    assert configure_season_calendar(ctx, first_day="2026-07-06", period_count=2, allow_past_start=True, now=BEFORE)[0]
    return ctx


def _snap(team, assign):
    roster = pd.DataFrame([{"Player": n, "MLBAM ID": IDS[n], "Eligible Positions": POS[n]} for n in assign.values()])
    return build_lineup_snapshot(team=team, slots=list(assign), slot_assignments=assign, roster_df=roster)


def _stat(name, **c):
    row = {"MLBAM ID": IDS[name], "Player": name}
    for comp in ("PA", "AB", "H", "2B", "3B", "HR", "R", "RBI", "SB", "BB", "HBP", "SF", "TB", "G", "SO", "CS"):
        row[comp] = c.get(comp, 0)
    return row


W1 = pd.DataFrame([_stat("Aaron Judge", AB=10, H=4, HR=2, R=3, RBI=5), _stat("Cal Raleigh", AB=10, H=2, HR=1, R=1, RBI=1),
                   _stat("Juan Soto", AB=10, H=5, HR=1, R=4, RBI=2, SB=1), _stat("Adley Rutschman", AB=10, H=3, RBI=4)])


class LockingTests(unittest.TestCase):
    def setUp(self):
        self.ctx = _league()
        for team, assign in (("A", {"OF": "Aaron Judge", "C": "Cal Raleigh"}), ("B", {"OF": "Juan Soto", "C": "Adley Rutschman"})):
            self.assertTrue(save_period_lineup(self.ctx, number=1, team=team, snapshot=_snap(team, assign), actor=OWNER,
                                               now=BEFORE)[0])

    def test_after_the_week_ends_a_change_needs_a_commissioner_reason(self):
        new = _snap("A", {"OF": "Aaron Judge", "C": "Cal Raleigh"})
        ok, err = save_period_lineup(self.ctx, number=1, team="A", snapshot=new, actor=OWNER, now=AFTER)
        self.assertFalse(ok)                                    # owners cannot change it at all
        ok, err = save_period_lineup(self.ctx, number=1, team="A", snapshot=new, actor=COMM, is_commissioner=True, now=AFTER)
        self.assertFalse(ok)
        self.assertIn("correction", err)
        ok, err = save_period_lineup(self.ctx, number=1, team="A", snapshot=new, actor=COMM, is_commissioner=True, now=AFTER,
                                     correction_reason="wrong player saved")
        self.assertTrue(ok, err)
        self.assertEqual(get_period(self.ctx, 1)["audit"][-1]["reason"], "wrong player saved")

    def test_dropped_or_traded_starter_is_flagged_at_finalize(self):
        # Judge traded to B after Week 1's lineup was saved: he still counts for A in Week 1, but is flagged.
        self.ctx["league_rosters"]["A"]["players"] = [{"player_name": "Cal Raleigh"}]
        self.ctx["league_rosters"]["B"]["players"].append({"player_name": "Aaron Judge"})
        flags = flagged_starters(self.ctx, 1)
        self.assertEqual([(f["team"], f["player_name"]) for f in flags], [("A", "Aaron Judge")])
        ok, err, _ = finalize_period(self.ctx, 1, stats_df=W1, actor=COMM, is_commissioner=True, now=AFTER)
        self.assertFalse(ok)
        self.assertIn("dropped or traded", err)
        ok, err, res = finalize_period(self.ctx, 1, stats_df=W1, actor=COMM, is_commissioner=True, now=AFTER,
                                       accept_flagged_starters=True)
        self.assertTrue(ok, err)
        self.assertEqual(res["teams"]["A"]["totals"]["HR"], 3.0)  # Judge 2 + Raleigh 1 still count for A in Week 1

    def test_a_final_week_changes_only_by_explicit_recorded_correction(self):
        self.assertTrue(finalize_period(self.ctx, 1, stats_df=W1, actor=COMM, is_commissioner=True, now=AFTER)[0])
        before = official_standings(self.ctx)[0].set_index("Team")
        # Later an MLB stat correction arrives.
        fixed = W1.copy()
        fixed.loc[fixed["Player"] == "Cal Raleigh", "HR"] = 2
        self.assertFalse(correct_finalized_period(self.ctx, 1, stats_df=fixed, actor=OWNER, is_commissioner=False,
                                                  reason="MLB scoring change")[0])
        self.assertFalse(correct_finalized_period(self.ctx, 1, stats_df=fixed, actor=COMM, is_commissioner=True,
                                                  reason="")[0])
        self.assertEqual(official_standings(self.ctx)[0].set_index("Team").at["A", "HR"], before.at["A", "HR"])
        ok, err, res = correct_finalized_period(self.ctx, 1, stats_df=fixed, actor=COMM, is_commissioner=True,
                                                reason="MLB scoring change")
        self.assertTrue(ok, err)
        self.assertEqual(res["scoring"]["mode"], "roto")         # rescored under the week's own scoring
        self.assertEqual(res["teams"]["A"]["totals"]["HR"], 4.0)
        corr = get_period(self.ctx, 1)["corrections"][-1]
        self.assertEqual((corr["reason"], corr["previous_result"]["teams"]["A"]["totals"]["HR"]), ("MLB scoring change", 3.0))


class FinalizePanelConfirmsFlaggedStartersTests(unittest.TestCase):
    """The finalize panel lists flagged starters and offers the confirmation the ledger requires (browser QA found the
    panel offered none, so such a week could not be finalized from the app)."""

    def test_flagged_starter_is_listed_and_confirming_finalizes(self):
        import fantasy_season_results_ui as ui

        ctx = _league()
        for team, assign in (("A", {"OF": "Aaron Judge", "C": "Cal Raleigh"}), ("B", {"OF": "Juan Soto", "C": "Adley Rutschman"})):
            self.assertTrue(save_period_lineup(ctx, number=1, team=team, snapshot=_snap(team, assign), actor=OWNER, now=BEFORE)[0])
        ctx["league_rosters"]["A"]["players"] = [{"player_name": "Cal Raleigh"}]          # Judge traded away
        ctx["league_rosters"]["B"]["players"].append({"player_name": "Aaron Judge"})
        period = get_period(ctx, 1)
        session = {ui._STATS_CACHE_KEY: {f"{period['start']}|{period['end']}": W1}, "_season_preview_1": True}

        class _St:
            def __init__(self):
                self.calls = []

            def __getattr__(self, name):
                def _record(*args, **kwargs):
                    self.calls.append((name, args[0] if args else kwargs.get("label")))
                    return True if name in ("checkbox", "button") and "Load" not in str(args[0] if args else "") else None
                return _record

        st = _St()
        with unittest.mock.patch("fantasy_league_context.upsert_league_context"), \
                unittest.mock.patch("fantasy_shared_league_store.push_season_ledger_to_shared"):
            ui.render_period_finalize_panel(st, session, ctx, 1, is_commissioner=True)
        warnings = [str(a) for n, a in st.calls if n == "warning"]
        self.assertTrue(any("Aaron Judge at OF (no longer on this team's roster" in w for w in warnings), warnings)
        self.assertIn(("checkbox", "Score Week 1 with these lineups as saved"), st.calls)
        self.assertTrue(str(get_period(ctx, 1).get("finalized_at") or ""))
        self.assertEqual(get_period(ctx, 1)["result"]["flagged_starters"][0]["player_name"], "Aaron Judge")


if __name__ == "__main__":
    unittest.main()
