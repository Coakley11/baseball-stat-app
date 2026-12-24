"""Phase 2.2: the fast market pool and every page use the one games-played eligibility rule.

Uses the repo's Lahman and FantasyPros files and a fixture 2026 MLB fielding feed (no network).
"""
from __future__ import annotations

import os
import unittest
from unittest import mock

import pandas as pd

import fantasy_position_eligibility as fpe

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# 2026 MLB fielding feed fixture, same shape as fetch_current_season_fielding (birth dates from People.csv).
CURRENT = {
    665487: {"name": "Fernando Tatis Jr.", "birth_date": "1999-01-02", "primary": "RF",
             "games": {"RF": 120, "2B": 53, "DH": 2}},
    682928: {"name": "CJ Abrams", "birth_date": "2000-10-03", "primary": "SS",
             "games": {"SS": 132, "2B": 14, "DH": 11}},
    700250: {"name": "Ben Rice", "birth_date": "1999-02-22", "primary": "1B", "games": {"1B": 56, "DH": 95}},
}


def _market(names):
    return pd.DataFrame({"Player": names, "FantasyPros Position": ["SS"] * len(names), "Market Rank": range(1, len(names) + 1)})


class FastPoolMatchesFullPoolTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.season = fpe._lahman_latest_season(ROOT) + 1
        cls.market = pd.read_csv(os.path.join(ROOT, "FantasyPros_2026_Draft_H_Rankings.csv"))
        name_col = next(c for c in ("PLAYER NAME", "Player", "PLAYER", "Name") if c in cls.market.columns)
        cls.names = [str(n).strip() for n in cls.market[name_col].dropna().head(300)]

    def _both(self, current):
        fast = fpe.market_player_eligibility(self.names, season=self.season, current=current, base_dir=ROOT)
        ids = sorted({rec["lahman_id"] for rec in fast.values() if rec.get("lahman_id")})
        career = fpe._lahman_career_primary(ROOT)
        full = fpe.lahman_player_eligibility(self.season, ids, current=current, base_dir=ROOT,
                                             fallback_primary={p: career.get(p) or "DH" for p in ids})
        return fast, full

    def test_every_linked_market_player_gets_the_projection_pools_positions(self):
        for current in ({}, CURRENT):
            fast, full = self._both(current)
            linked = [n for n, rec in fast.items() if rec.get("lahman_id")]
            self.assertGreater(len(linked), 200)  # nearly the whole top-300 market list links to a Lahman hitter
            for name in linked:
                rec = fast[name]
                self.assertEqual(rec["positions"], full[rec["lahman_id"]]["positions"], name)
                self.assertEqual(rec["primary"], full[rec["lahman_id"]]["primary"], name)

    def test_tatis_jr_one_identity_with_both_positions(self):
        fast, _ = self._both(CURRENT)
        rec = fast["Fernando Tatis Jr."]
        self.assertEqual(rec["lahman_id"], "tatisfe02")
        self.assertEqual(rec["mlbam"], 665487)
        self.assertEqual(rec["positions"], {"2B", "OF"})
        self.assertEqual(rec["primary"], "OF")

    def test_abrams_is_second_base_eligible_only_with_2026_games(self):
        fast, _ = self._both(CURRENT)
        self.assertEqual(fast["CJ Abrams"]["positions"], {"2B", "SS", "DH"})
        offline, _ = self._both({})
        self.assertEqual(offline["CJ Abrams"]["positions"], {"SS"})  # 2025 only: SS 142 G

    def test_build_fast_market_pool_carries_the_rule_not_the_market_list(self):
        from live_draft_fast_solo_start import build_fast_market_pool

        with mock.patch.object(fpe, "current_season_fielding", return_value=CURRENT):
            pool = build_fast_market_pool(_market(["Fernando Tatis Jr.", "CJ Abrams", "Ben Rice", "Nobody Real Atall"]),
                                          min_rows=10)
        by = pool.set_index("fullName")
        self.assertEqual(by.at["Fernando Tatis Jr.", "Eligible Positions"], "2B, OF")
        self.assertEqual(by.at["CJ Abrams", "Eligible Positions"], "2B, SS, DH")
        self.assertEqual(by.at["Ben Rice", "Eligible Positions"], "C, 1B, DH")
        # Unknown to the rule: unavailable, not the FantasyPros "SS".
        self.assertEqual(by.at["Nobody Real Atall", "Eligible Positions"], "")
        self.assertEqual(by.at["Nobody Real Atall", "Primary Position"], "")
        self.assertEqual(by.at["Nobody Real Atall", fpe.SOURCE_COL], "unavailable")
        self.assertEqual(fpe.positions_label(by.loc["Nobody Real Atall"]), "Unavailable")
        self.assertEqual(int(by.at["Fernando Tatis Jr.", "MLBAM ID"]), 665487)


class OneReaderTests(unittest.TestCase):
    def test_rule_column_wins_over_market_lists(self):
        from live_draft_roster_slots import _player_position_tokens

        row = pd.Series({"Primary Position": "SS", "Eligible Positions": "SS", "FantasyPros Position": "2B,SS,3B"})
        self.assertEqual(_player_position_tokens(row), ["SS"])
        unavailable = pd.Series({"Primary Position": "", "Eligible Positions": "", "FantasyPros Position": "SS"})
        self.assertEqual(_player_position_tokens(unavailable), [])  # no slot basis: never a guessed SS, no auto-UTIL

    def test_no_nan_positions(self):
        row = {"Eligible Positions": float("nan"), "Primary Position": float("nan"), "Position": "nan"}
        self.assertEqual(fpe.player_positions(row), [])
        self.assertEqual(fpe.positions_label(row), "Unavailable")

    def test_scoring_columns_do_not_invent_a_primary_from_the_market(self):
        from draft_scoring_pool import ensure_draft_scoring_pool_columns

        df = pd.DataFrame([{"fullName": "X", "Primary Position": "", "Eligible Positions": "", "FantasyPros Position": "SS",
                            "Market Rank": 1}])
        self.assertEqual(ensure_draft_scoring_pool_columns(df).at[0, "Primary Position"], "")

    def test_multi_position_player_keeps_every_position_everywhere(self):
        from draft_assistant_ranking import player_position_tokens
        from fantasy_trade_player_index import format_position_label
        from fantasy_weekly_lineup import position_tokens_from_row
        from live_draft_rec_badges import _eligible_tokens

        row = pd.Series({"Player": "Utility Guy", "Primary Position": "2B", "Eligible Positions": "1B, 2B, 3B, OF"})
        want = {"1B", "2B", "3B", "OF"}
        self.assertEqual(player_position_tokens(row), want)
        self.assertEqual(set(position_tokens_from_row(row)), want)
        self.assertEqual(_eligible_tokens(row), want)
        self.assertEqual(format_position_label(pd.DataFrame([row]), "Utility Guy"), "2B/1B/3B/OF")


TATIS = {"fullName": "Fernando Tatis Jr.", "Primary Position": "OF", "Eligible Positions": "2B, OF",
         "Expected Fantasy Value": 0.9}
ALTUVE = {"fullName": "Jose Altuve", "Primary Position": "2B", "Eligible Positions": "2B", "Expected Fantasy Value": 0.5}
ABRAMS_SS = {"fullName": "CJ Abrams", "Primary Position": "SS", "Eligible Positions": "SS", "Expected Fantasy Value": 0.7}
ABRAMS_2026 = dict(ABRAMS_SS, **{"Eligible Positions": "2B, SS, DH"})


class DraftLineupWaiverAgreeTests(unittest.TestCase):
    def test_multi_position_roster_has_no_false_gap(self):
        from draft_assistant_ranking import open_positions_from_roster
        from fantasy_lineup_fill import unfilled_slots
        from live_draft_roster_slots import get_remaining_position_needs

        roster = pd.DataFrame([TATIS, ALTUVE])
        cfg = {"slots": {"2B": 1, "OF": 1}}
        self.assertEqual(get_remaining_position_needs(roster, cfg), [])  # greedy gave Tatis 2B and left OF open
        self.assertEqual(open_positions_from_roster(roster, {"2B": 1, "OF": 1}), [])
        self.assertEqual(unfilled_slots([fpe.player_positions(r) for _, r in roster.iterrows()], ["2B", "OF"]), [])

    def test_abrams_fills_second_base_only_when_eligible(self):
        from live_draft_rec_badges import _need_position

        self.assertEqual(_need_position(pd.Series(ABRAMS_SS), ["2B"]), "")
        self.assertEqual(_need_position(pd.Series(ABRAMS_2026), ["2B"]), "2B")
        self.assertEqual(_need_position(pd.Series(TATIS), ["2B", "C"]), "2B")
        self.assertEqual(_need_position(pd.Series(TATIS), ["UTIL"]), "")  # any hitter: not a named need

    def test_draft_strategy_and_queue_use_the_matching(self):
        from draft_strategy_in_draft import open_slots_for

        room = {"config": {"slots": {"2B": 1, "OF": 1, "UTIL": 1}}, "rosters": {"Joe": [TATIS, ALTUVE]}}
        with mock.patch("draft_strategy_in_draft.league_slots", return_value={"2B": 1, "OF": 1, "UTIL": 1}):
            self.assertEqual(open_slots_for(room, "Joe"), {"2B": 0, "OF": 0, "UTIL": 1})

    def test_strategy_depth_counts_every_eligible_player(self):
        from draft_strategy_plan import positional_depth

        avail = pd.DataFrame([TATIS, ALTUVE, ABRAMS_2026]).assign(**{"Decision Score": [3, 2, 1]})
        depth = {r["position"]: r["startable_left"] for r in positional_depth(avail)}
        self.assertEqual(depth["2B"], 3)
        self.assertEqual(depth["OF"], 1)

    def test_lineup_builder_reads_every_eligible_position(self):
        from fantasy_lineup_scoring import build_position_aware_lineup

        df = pd.DataFrame([TATIS, ALTUVE]).assign(**{"Lineup Confidence": [0.9, 0.5]})
        out = build_position_aware_lineup(df, slots=["2B", "OF"])
        self.assertEqual(out["missing_slots"], [])

    def test_waiver_keeps_the_other_max_muncy(self):
        from fantasy_waiver_wire import build_waiver_pool

        pool = pd.DataFrame([
            {"Player": "Max Muncy", "MLBAM ID": 571970, "Primary Position": "3B", "Eligible Positions": "3B"},
            {"Player": "Max Muncy", "MLBAM ID": 691777, "Primary Position": "SS", "Eligible Positions": "2B, 3B, DH"},
            {"Player": "Free Agent", "MLBAM ID": 1, "Primary Position": "OF", "Eligible Positions": "OF"},
        ])
        context = {"league_rosters": {"Joe": {"team_name": "Joe", "players": [
            {"player_name": "Max Muncy", "mlbam_id": 571970, "positions": ["3B"]}]}}}
        names = build_waiver_pool(pool, context)[["Player", "MLBAM ID"]].values.tolist()
        self.assertIn(["Max Muncy", 691777], names)
        self.assertNotIn(["Max Muncy", 571970], names)
        legacy = {"league_rosters": {"Joe": {"team_name": "Joe", "players": [{"player_name": "Free Agent"}]}}}
        self.assertNotIn("Free Agent", build_waiver_pool(pool, legacy)["Player"].tolist())


def _muncy_market():
    return pd.DataFrame({"Player": ["Max Muncy", "Max Muncy", "CJ Abrams"], "FantasyPros Team": ["LAD", "ATH", "WSH"],
                         "FantasyPros Position": ["3B", "SS", "SS"], "Market Rank": [1, 2, 3]})


class DistinctIdentityTests(unittest.TestCase):
    """Phase 2 correction (owner 2026-12-24): one Max Muncy drafted, rostered or owned is not the other."""

    def test_fast_pool_keeps_both_max_muncys_with_their_own_ids(self):
        from live_draft_fast_solo_start import build_fast_market_pool

        with mock.patch.object(fpe, "current_season_fielding", return_value=CURRENT):
            pool = build_fast_market_pool(_muncy_market(), min_rows=10)
        muncy = pool[pool["fullName"] == "Max Muncy"]
        self.assertEqual(sorted(muncy["playerID"]), ["muncyma01", "muncyma02"])  # Dodgers' and Athletics'
        self.assertTrue(all(fpe.positions_label(r) != "Unavailable" for _, r in muncy.iterrows()))
        self.assertEqual(pool.set_index("fullName").at["CJ Abrams", "playerID"], "abramcj01")

    def test_drafting_one_muncy_leaves_the_other_after_the_pool_swap(self):
        from live_draft_player_identity import drafted_pool_mask

        full = pd.DataFrame({"playerID": ["muncyma01", "muncyma02", "x"], "fullName": ["Max Muncy", "Max Muncy", "X"]})
        board = [{"Player": "Max Muncy", "player_id": "muncyma02"}]  # picked on the fast pool, which now has real ids
        self.assertEqual(full.loc[drafted_pool_mask(full, board), "playerID"].tolist(), ["muncyma02"])

    def test_manual_draft_choices_name_one_player_each(self):
        from live_draft_player_identity import candidate_labels, resolve_candidate_label

        pool = pd.DataFrame({"playerID": ["muncyma01", "muncyma02", "abramcj01"],
                             "fullName": ["Max Muncy", "Max Muncy", "CJ Abrams"],
                             "FantasyPros Team": ["LAD", "ATH", "WSH"]})
        labels = candidate_labels(pool).tolist()
        self.assertEqual(labels, ["Max Muncy (LAD)", "Max Muncy (ATH)", "CJ Abrams"])
        self.assertEqual(resolve_candidate_label(pool, "Max Muncy (ATH)"), ("Max Muncy", "muncyma02"))
        self.assertEqual(resolve_candidate_label(pool, "CJ Abrams"), ("CJ Abrams", "abramcj01"))

    def test_ownership_by_id_and_trade_checks_per_team(self):
        from fantasy_league_context import build_ownership_map
        from fantasy_trade_proposals import validate_proposal_players

        context = {"league_rosters": {
            "Joe": {"team_name": "Joe", "players": [{"player_name": "Max Muncy", "player_id": "muncyma01",
                                                     "mlbam_id": "571970"}, {"player_name": "A"}]},
            "Ann": {"team_name": "Ann", "players": [{"player_name": "Max Muncy", "player_id": "muncyma02",
                                                     "mlbam_id": "691777"}, {"player_name": "B"}]}}}
        own = build_ownership_map(context)
        self.assertEqual(own["mlbam:571970"]["owner_team"], "Joe")
        self.assertEqual(own["id:muncyma02"]["owner_team"], "Ann")
        from fantasy_league_context import normalize_player_key

        shared = own[normalize_player_key("Max Muncy")]
        self.assertTrue(shared["shared_name"])
        self.assertEqual(shared["owner_teams"], ["Ann", "Joe"])
        ok, msg = validate_proposal_players(context, proposer_team="Joe", recipient_team="Ann",
                                            proposer_gives=["Max Muncy"], proposer_receives=["Max Muncy"])
        self.assertTrue(ok, msg)  # each team's own Muncy, not "Max Muncy is not on Joe's roster"

    def test_waiver_add_of_the_free_muncy_is_not_already_rostered(self):
        from fantasy_waiver_wire import _add_is_rostered, _free_agent_row

        stats = pd.DataFrame([{"Player": "Max Muncy", "MLBAM ID": 571970}, {"Player": "Max Muncy", "MLBAM ID": 691777}])
        context = {"league_rosters": {"Joe": {"team_name": "Joe", "players": [
            {"player_name": "Max Muncy", "mlbam_id": 571970}]}}}
        row = _free_agent_row(context, stats, "Max Muncy")
        self.assertEqual(int(row["MLBAM ID"]), 691777)
        self.assertFalse(_add_is_rostered(context, "Max Muncy", row))
        self.assertTrue(_add_is_rostered(context, "Max Muncy", stats.iloc[0]))


class DraftThePlayerChosenTests(unittest.TestCase):
    def _session(self):
        pool = pd.DataFrame([{"playerID": "muncyma01", "fullName": "Max Muncy", "Primary Position": "3B"},
                             {"playerID": "muncyma02", "fullName": "Max Muncy", "Primary Position": "SS"}])
        room = {"status": "in_progress", "current_pick_index": 0,
                "pick_order": [{"Round": 1, "Pick": 1, "Team": "Team A"}, {"Round": 1, "Pick": 2, "Team": "Team B"}],
                "config": {"your_team": "Team A", "num_teams": 2}, "draft_board": [], "drafted_player_ids": [],
                "rosters": {"Team A": [], "Team B": []}, "pool": pool}
        return {"room_your_team": "Team A", "live_draft_room": room,
                "canonical_draft_meta": {"active_mode": "live_draft_room"}}

    def test_draft_player_commits_the_chosen_id_not_the_first_namesake(self):
        from draft_actions import draft_player
        from live_draft_pick_commit import PickCommitResult

        with mock.patch("live_draft_pick_commit.commit_manual_live_pick") as commit:
            commit.return_value = PickCommitResult(ok=True, message="ok", error="", commit_path="single_user",
                                                   board_size_before=0, board_size_after=1,
                                                   current_pick_index_before=0, current_pick_index_after=1)
            draft_player(self._session(), "Max Muncy", source="live_queue", player_id="muncyma02")
        row = commit.call_args.args[2]
        self.assertEqual(row["playerID"], "muncyma02")

    def test_board_keeps_the_name_across_pools(self):
        import streamlit_app as app

        # A saved board that mixes a full-pool pick (fullName only) with a fast-pool pick (Player + fullName).
        mixed = {"draft_board": [{"Round": 1, "Pick": 1, "Fantasy Team": "A", "playerID": "judgeaa01",
                                  "fullName": "Aaron Judge"},
                                 {"Round": 1, "Pick": 2, "Fantasy Team": "B", "playerID": "wittbo02",
                                  "Player": "Bobby Witt Jr.", "fullName": "Bobby Witt Jr."}]}
        self.assertEqual(app.live_draft_build_board_df(mixed)["Player"].tolist(), ["Aaron Judge", "Bobby Witt Jr."])


class UnavailableEligibilityTests(unittest.TestCase):
    """Unavailable positions are no basis for a lineup slot, UTIL included (owner 2026-12-24)."""

    def test_no_automatic_util(self):
        from fantasy_lineup_fill import unfilled_slots
        from fantasy_roster_validation import missing_positions_for_roster

        self.assertFalse(fpe.can_play([], "UTIL"))
        self.assertTrue(fpe.can_play(["DH"], "UTIL"))
        self.assertTrue(fpe.can_play([], "BN"))
        self.assertEqual(unfilled_slots([[]], ["UTIL"]), ["UTIL"])
        roster = pd.DataFrame([{"Player": "Unknown", "Eligible Positions": "", "Primary Position": ""}])
        self.assertEqual(missing_positions_for_roster(roster, {"UTIL": 1}), ["DH"])  # the utility slot stays open

    def test_lineup_builder_leaves_util_open_for_unavailable(self):
        from fantasy_lineup_scoring import build_position_aware_lineup

        df = pd.DataFrame([{"Player": "Unknown", "Eligible Positions": "", "Primary Position": "",
                            "Lineup Confidence": 90}])
        self.assertEqual(build_position_aware_lineup(df, slots=["UTIL"])["missing_slots"], ["UTIL"])


if __name__ == "__main__":
    unittest.main()
