"""QA 2026-11-29: "Bobby Witt" was drafted after "Bobby Witt Jr." (fast market pool -> projection pool swap), and
the exact-name fallback hid the Athletics' Max Muncy once the Dodgers' Max Muncy was drafted."""
from __future__ import annotations

import unittest

import pandas as pd

import live_draft_state as lds
from live_draft_autopick import _candidate_still_valid, _drafted_keys
from live_draft_player_identity import drafted_pool_mask, is_synthetic_player_id, normalized_player_key

PROJECTION_POOL = pd.DataFrame([
    {"playerID": "wittbo02", "fullName": "Bobby Witt", "Primary Position": "SS"},
    {"playerID": "acunaro01", "fullName": "Ronald Acuña", "Primary Position": "OF"},
    {"playerID": "muncyma01", "fullName": "Max Muncy", "Primary Position": "3B"},
    {"playerID": "muncyma02", "fullName": "Max Muncy", "Primary Position": "3B"},
    {"playerID": "sotoju01", "fullName": "Juan Soto", "Primary Position": "OF"},
])


def room(board: list[dict], pool: pd.DataFrame = PROJECTION_POOL) -> dict:
    return {"draft_board": board, "pool": pool.copy(), "teams": ["A", "B"], "config": {}}


def available_ids(r: dict) -> list[str]:
    return sorted(lds.live_draft_get_available(r)["playerID"].astype(str))


class NormalizationTests(unittest.TestCase):
    def test_suffixes_accents_and_punctuation(self) -> None:
        self.assertEqual(normalized_player_key("Bobby Witt Jr."), normalized_player_key("Bobby Witt"))
        self.assertEqual(normalized_player_key("Ronald Acuna Jr."), normalized_player_key("Ronald Acuña"))
        self.assertTrue(is_synthetic_player_id("17"))
        self.assertFalse(is_synthetic_player_id("wittbo02"))


class AvailabilityTests(unittest.TestCase):
    def test_a_fast_pool_pick_is_not_draftable_again_after_the_projection_pool_swap(self) -> None:
        board = [{"playerID": "4", "fullName": "Bobby Witt Jr.", "team": "B"},
                 {"playerID": "9", "fullName": "Ronald Acuna Jr.", "team": "A"}]
        ids = available_ids(room(board))
        self.assertNotIn("wittbo02", ids)
        self.assertNotIn("acunaro01", ids)
        self.assertIn("sotoju01", ids)

    def test_two_players_with_the_same_name_stay_apart(self) -> None:
        ids = available_ids(room([{"playerID": "muncyma01", "fullName": "Max Muncy", "team": "A"}]))
        self.assertNotIn("muncyma01", ids)
        self.assertIn("muncyma02", ids)

    def test_the_same_fast_pool_still_excludes_by_synthetic_id_and_name(self) -> None:
        fast = pd.DataFrame([{"playerID": "4", "fullName": "Bobby Witt Jr."}, {"playerID": "5", "fullName": "Juan Soto"}])
        ids = available_ids(room([{"playerID": "4", "fullName": "Bobby Witt Jr."}], pool=fast))
        self.assertEqual(ids, ["5"])

    def test_an_ambiguous_normalized_name_never_hides_two_players(self) -> None:
        # Board row without a stable ID whose normalized name matches two pool rows: exact name only.
        pool = pd.DataFrame([{"playerID": "garcilu04", "fullName": "Luis Garcia"},
                             {"playerID": "garcilu05", "fullName": "Luis Garcia Jr."}])
        mask = drafted_pool_mask(pool, [{"playerID": "", "fullName": "Luis Garcia Jr."}])
        self.assertEqual(list(mask), [False, True])

    def test_a_drafted_star_is_never_left_available_when_ids_mismatch(self) -> None:
        board = [{"playerID": "lahman-unknown", "fullName": "Juan Soto"}]
        self.assertNotIn("sotoju01", available_ids(room(board)))


class AutoPickTests(unittest.TestCase):
    def test_auto_pick_rejects_the_suffix_variant_of_a_fast_pool_pick(self) -> None:
        keys = _drafted_keys(room([{"playerID": "4", "fullName": "Bobby Witt Jr."}]))
        self.assertFalse(_candidate_still_valid({"playerID": "wittbo02", "fullName": "Bobby Witt"}, drafted=keys))

    def test_auto_pick_keeps_the_other_max_muncy(self) -> None:
        keys = _drafted_keys(room([{"playerID": "muncyma01", "fullName": "Max Muncy"}]))
        self.assertFalse(_candidate_still_valid({"playerID": "muncyma01", "fullName": "Max Muncy"}, drafted=keys))
        self.assertTrue(_candidate_still_valid({"playerID": "muncyma02", "fullName": "Max Muncy"}, drafted=keys))


if __name__ == "__main__":
    unittest.main()
