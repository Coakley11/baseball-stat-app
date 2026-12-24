"""Phase 2: one player identity (MLB id first, then a unique name) and one position-eligibility rule on every page."""
from __future__ import annotations

import unittest

import pandas as pd

import fantasy_position_eligibility as fpe
from fantasy_league_context import _normalize_player_entry, build_roster_stats_from_league_context
from live_draft_fast_solo_start import _backfill_drafted_analytics_from_pool
from player_identity import player_rows_mask, resolve_player_rows, roster_rows, taken_rows_mask
from player_name_normalization import normalize_player_name_for_merge

POOL = pd.DataFrame(
    [
        {"playerID": "tatisfe02", "fullName": "Fernando Tatis", "Primary Position": "OF"},
        {"playerID": "wittbo02", "fullName": "Bobby Witt", "Primary Position": "SS"},
        {"playerID": "guerrvl02", "fullName": "Vladimir Guerrero", "Primary Position": "1B"},
        {"playerID": "ramirjo01", "fullName": "José Ramírez", "Primary Position": "3B"},
        {"playerID": "muncyma01", "fullName": "Max Muncy", "Primary Position": "3B", "MLBAM ID": 571970},
        {"playerID": "muncyma02", "fullName": "Max Muncy", "Primary Position": "SS", "MLBAM ID": 691777},
    ],
    index=[10, 11, 12, 13, 14, 15],
)

# Fixture feeds in the shape fetch_current_season_fielding / Lahman produce (2026 MLB, 2025 Lahman).
CURRENT = {
    665487: {"name": "Fernando Tatis Jr.", "birth_date": "1999-01-02", "primary": "RF", "games": {"RF": 120, "2B": 53, "DH": 2}},
    682928: {"name": "CJ Abrams", "birth_date": "2000-10-03", "primary": "SS", "games": {"SS": 132, "2B": 14, "DH": 11}},
    700250: {"name": "Ben Rice", "birth_date": "1999-02-22", "primary": "1B", "games": {"1B": 56, "DH": 95}},
}
PRIOR = {
    "tatisfe02": {"RF": 140},
    "abramcj01": {"SS": 142},
    "ricebe01": {"C": 36, "1B": 60},
    "oldguy01": {"2B": 30, "SS": 5},
}
KEYS = {
    "tatisfe02": ("1999-01-02", "tatis", "f"),
    "tatisfe01": ("1975-01-01", "tatis", "f"),  # the retired Sr.: another person, never linked
    "abramcj01": ("2000-10-03", "abrams", "c"),
    "ricebe01": ("1999-02-22", "rice", "b"),
    "oldguy01": ("1980-05-05", "guy", "o"),
}


def _elig(**kw):
    return fpe.lahman_player_eligibility(
        2026, kw.pop("ids", list(KEYS)), current=kw.pop("current", CURRENT), prior_games=PRIOR, person_keys=KEYS, **kw
    )


class PlayerIdentityTests(unittest.TestCase):
    def test_suffix_and_accent_spellings_find_the_one_player(self):
        hits = resolve_player_rows(POOL, ["Fernando Tatis Jr.", "Bobby Witt Jr.", "Vladimir Guerrero Jr.", "Jose Ramirez"])
        self.assertEqual(hits, [10, 11, 12, 13])

    def test_a_shared_name_matches_nothing_unless_an_id_settles_it(self):
        self.assertEqual(resolve_player_rows(POOL, ["Max Muncy"]), [None])
        self.assertEqual(resolve_player_rows(POOL, [{"playerID": "muncyma02", "Player": "Max Muncy"}]), [15])
        self.assertEqual(resolve_player_rows(POOL, [{"MLBAM ID": "571970.0", "Player": "Max Muncy"}]), [14])

    def test_a_roster_counts_each_player_once(self):
        rows = roster_rows(POOL, ["Fernando Tatis Jr.", "Fernando Tatis", "Max Muncy"])
        self.assertEqual(list(rows.index), [10])
        self.assertEqual(int(player_rows_mask(POOL, ["Bobby Witt Jr."]).sum()), 1)

    def test_a_taken_name_never_leaves_that_player_available(self):
        taken = taken_rows_mask(POOL, ["Fernando Tatis Jr.", "Max Muncy"])
        self.assertEqual(sorted(POOL.index[taken]), [10, 14, 15])
        self.assertEqual(sorted(POOL.index[taken_rows_mask(POOL, [{"playerID": "muncyma01", "Player": "Max Muncy"}])]), [14])


class EligibilityRuleTests(unittest.TestCase):
    def test_tatis_is_linked_to_his_mlb_record_and_gets_current_and_prior_positions(self):
        rec = _elig()["tatisfe02"]
        self.assertEqual(rec["mlbam"], 665487)
        self.assertEqual(fpe.format_positions(rec["positions"]), "2B, OF")
        self.assertEqual(rec["primary"], "OF")

    def test_rice_keeps_catcher_from_the_prior_season_on_draft_pages_too(self):
        self.assertEqual(fpe.format_positions(_elig()["ricebe01"]["positions"]), "C, 1B, DH")

    def test_abrams_is_2b_eligible_from_14_games_at_2b(self):
        self.assertIn("2B", _elig()["abramcj01"]["positions"])

    def test_without_the_mlb_feed_the_prior_season_decides(self):
        recs = _elig(current={})
        self.assertEqual(fpe.format_positions(recs["tatisfe02"]["positions"]), "OF")
        self.assertIsNone(recs["tatisfe02"]["mlbam"])
        self.assertEqual(fpe.format_positions(recs["oldguy01"]["positions"]), "2B")

    def test_a_player_with_no_games_keeps_only_his_career_primary(self):
        recs = _elig(ids=["nobody01"], fallback_primary={"nobody01": "C"})
        self.assertEqual(recs["nobody01"]["positions"], {"C"})

    def test_an_ambiguous_person_key_is_not_linked(self):
        keys = dict(KEYS, twin01=KEYS["abramcj01"])
        recs = fpe.lahman_player_eligibility(2026, ["abramcj01"], current=CURRENT, prior_games=PRIOR, person_keys=keys)
        self.assertIsNone(recs["abramcj01"]["mlbam"])

    def test_draft_pool_and_lineup_feed_agree_on_every_player(self):
        """The same rule: the draft pool (Lahman ids) and the lineup feed (MLBAM ids) give identical positions."""
        prior_by_key = {KEYS[pid]: games for pid, games in PRIOR.items() if pid in KEYS}
        lineup_map = fpe.build_eligibility_map(2026, current=CURRENT, prior=prior_by_key)
        feed = pd.DataFrame(
            [{"Player": i["name"], "MLBAM ID": mid, "Primary Position": fpe.normalize_position(i["primary"])}
             for mid, i in CURRENT.items()]
        )
        lineup = fpe.attach_eligible_positions(feed, lineup_map).set_index("MLBAM ID")["Eligible Positions"].to_dict()
        draft = _elig()
        for pid in ("tatisfe02", "abramcj01", "ricebe01"):
            self.assertEqual(fpe.format_positions(draft[pid]["positions"]), lineup[draft[pid]["mlbam"]], pid)

    def test_attach_pool_eligibility_sets_positions_primary_and_mlb_id(self):
        pool = pd.DataFrame([{"playerID": "tatisfe02", "fullName": "Fernando Tatis", "Primary Position": "SS"},
                             {"playerID": "unknown9", "fullName": "Nobody", "Primary Position": "C"}])
        out = fpe.attach_pool_eligibility(pool, 2026, current=CURRENT, prior_games=PRIOR, person_keys=KEYS)
        self.assertEqual(out.loc[0, "Eligible Positions"], "2B, OF")
        self.assertEqual(out.loc[0, "Primary Position"], "OF")
        self.assertEqual(out.loc[0, "MLBAM ID"], 665487)
        self.assertEqual(out.loc[1, "Eligible Positions"], "C")


class StoredRosterTests(unittest.TestCase):
    def test_nan_is_never_stored_as_a_position_or_id(self):
        entry = _normalize_player_entry({"Player": "Fernando Tatis Jr.", "Primary Position": float("nan"),
                                         "playerID": float("nan")}, team_name="T")
        self.assertEqual(entry["positions"], [])
        self.assertEqual(entry["player_id"], "")

    def test_saved_entry_keeps_every_eligible_position_and_the_mlb_id(self):
        entry = _normalize_player_entry({"Player": "Fernando Tatis", "Eligible Positions": "2B, OF",
                                         "Primary Position": "OF", "MLBAM ID": 665487.0}, team_name="T")
        self.assertEqual(entry["positions"], ["2B", "OF"])
        self.assertEqual(entry["mlbam_id"], "665487")

    def test_league_roster_join_uses_the_mlb_id_and_never_duplicates_a_player(self):
        context = {"league_rosters": {"A": {"team_name": "A", "players": [
            {"player_name": "Max Muncy", "mlbam_id": "691777", "positions": ["SS"]},
            {"player_name": "Fernando Tatis", "positions": ["OF"]},
        ]}, "B": {"team_name": "B", "players": [{"player_name": "Max Muncy", "positions": ["3B"]}]}}}
        stats = pd.DataFrame([
            {"Player": "Max Muncy", "MLBAM ID": 571970, "HR": 20, "Primary Position": "3B", "Eligible Positions": "3B"},
            {"Player": "Max Muncy", "MLBAM ID": 691777, "HR": 9, "Primary Position": "2B", "Eligible Positions": "2B, 3B"},
            {"Player": "Fernando Tatis Jr.", "MLBAM ID": 665487, "HR": 30, "Primary Position": "OF",
             "Eligible Positions": "2B, OF"},
        ])
        out = build_roster_stats_from_league_context(context, stats, normalize_name_fn=normalize_player_name_for_merge)
        self.assertEqual(len(out), 3)
        a = out[out["Team"] == "A"].set_index("Player")
        self.assertEqual(int(a.loc["Max Muncy", "HR"]), 9)
        self.assertEqual(a.loc["Max Muncy", "Primary Position"], "2B")  # saved SS is not eligible: the feed's wins
        self.assertEqual(int(a.loc["Fernando Tatis", "HR"]), 30)
        b = out[out["Team"] == "B"].iloc[0]
        self.assertTrue(pd.isna(b["HR"]))  # name shared by two players and no id: no stats rather than the wrong ones


class SoloPoolSwapTests(unittest.TestCase):
    def test_a_market_pool_pick_takes_the_projection_pool_row_and_its_positions(self):
        room = {"draft_board": [{"Player": "Fernando Tatis Jr.", "playerID": "7", "Primary Position": "2B"}], "rosters": {}}
        pool = pd.DataFrame([{"playerID": "tatisfe02", "fullName": "Fernando Tatis", "Team": "San Diego Padres",
                              "Primary Position": "OF", "Eligible Positions": "2B, OF", "MLBAM ID": 665487,
                              "Model Rank": 12}])
        self.assertEqual(_backfill_drafted_analytics_from_pool(room, pool), 1)
        rec = room["draft_board"][0]
        self.assertEqual(rec["MLB Team"], "San Diego Padres")
        self.assertEqual(rec["Eligible Positions"], "2B, OF")
        self.assertEqual(rec["MLBAM ID"], 665487)


if __name__ == "__main__":
    unittest.main()
