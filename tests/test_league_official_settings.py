"""Official league settings (owner assignment 2026-12-08): saved scoring configuration, commissioner-only changes
with confirmation and history, no retroactive recalculation, shared-league sync by version."""

from __future__ import annotations

import unittest
from unittest import mock

import league_official_settings as los
from fantasy_league_context import (
    CONTEXT_TYPE_REAL_LEAGUE,
    create_league_context,
    get_league_context,
    set_active_league_context,
    upsert_league_context,
)


class _NoShared:
    def load(self, _lid):
        return None


def _session(**scoring):
    s: dict = {"_suite_auth_user_id": "uid-commish"}
    ctx = create_league_context(
        league_context_id="ctx-robbins", context_type=CONTEXT_TYPE_REAL_LEAGUE, league_name="Robbins League",
        my_team_name="Dingers", league_rosters={"Dingers": {"players": []}, "Bat Flips": {"players": []}},
        fantasy_format=scoring.pop("fantasy_format", "5x5 Roto"), scoring_settings=dict(scoring))
    upsert_league_context(s, ctx)
    set_active_league_context(s, "ctx-robbins")
    return s


def _private():
    return mock.patch("fantasy_shared_league_store.get_shared_league_store", return_value=_NoShared())


class Reading(unittest.TestCase):
    def test_legacy_league_shows_documented_defaults(self) -> None:
        s = _session(fantasy_format="")
        r = los.read_official_settings(get_league_context(s, "ctx-robbins"))
        self.assertEqual((r["fantasy_format"], r["hitter_categories"]), ("5x5 Roto", list(los.STANDARD_5X5)))
        self.assertFalse(r["saved"]["hitter_categories"])
        notes = " ".join(los.legacy_notes(r))
        self.assertIn("No scoring categories are saved", notes)
        self.assertIn("5x5 Roto", notes)

    def test_saved_points_are_read(self) -> None:
        s = _session(fantasy_format="Points League", points_weights={"HR": 5, "SB": 3})
        r = los.read_official_settings(get_league_context(s, "ctx-robbins"))
        self.assertEqual(r["points_weights"], {"HR": 5.0, "SB": 3.0})
        self.assertTrue(r["saved"]["points_weights"])


class Changing(unittest.TestCase):
    def test_commissioner_changes_scoring_with_history(self) -> None:
        s = _session(projection_window=3)
        with _private():
            out = los.save_official_settings(s, "ctx-robbins", {"fantasy_format": "Points League",
                                                                "points_weights": {"HR": 4, "RBI": 1, "SB": 2},
                                                                "projection_window": 4}, reason="league vote")
        self.assertTrue(out["ok"], out)
        ctx = get_league_context(s, "ctx-robbins")
        self.assertEqual(ctx["fantasy_format"], "Points League")
        self.assertEqual(ctx["scoring_settings"]["points_weights"], {"HR": 4.0, "RBI": 1.0, "SB": 2.0})
        self.assertEqual(ctx["scoring_settings"]["projection_window"], 4)
        self.assertEqual(ctx[los.OFFICIAL_KEY]["version"], 1)
        h = ctx[los.HISTORY_KEY][-1]
        self.assertEqual((h["reason"], h["changes"]["projection_window"]), ("league vote", {"before": 3, "after": 4}))

    def test_app_settings_follow_the_league(self) -> None:
        from fantasy_settings_context import effective_fantasy_settings

        s = _session()
        with _private():
            los.save_official_settings(s, "ctx-robbins", {"hitter_categories": ["R", "HR", "RBI", "SB", "OBP", "SLG"]})
        with mock.patch("fantasy_context_source.resolve_fantasy_context_source") as src, \
                mock.patch("fantasy_context_source.get_effective_fantasy_context",
                           return_value=get_league_context(s, "ctx-robbins")):
            src.return_value = mock.Mock(kind="active_draft")
            eff = effective_fantasy_settings(s)
        self.assertEqual(tuple(eff.categories), ("R", "HR", "RBI", "SB", "OBP", "SLG"))

    def test_validation(self) -> None:
        s = _session()
        with _private():
            out = los.save_official_settings(s, "ctx-robbins", {"hitter_categories": ["HR"]})
        self.assertFalse(out["ok"])
        self.assertIn("between 3 and 8", out["message"])

    def test_scoring_locked_once_a_period_is_final(self) -> None:
        s = _session()
        ctx = get_league_context(s, "ctx-robbins")
        with mock.patch("fantasy_season_ledger.list_periods",
                        return_value=[{"number": 1, "label": "Week 1", "finalized_at": "2026-04-06T00:00:00Z"}]):
            self.assertIn("Scoring is locked", los.scoring_lock(ctx))
            with _private():
                out = los.save_official_settings(s, "ctx-robbins", {"fantasy_format": "Points League"})
                self.assertFalse(out["ok"])
                ok = los.save_official_settings(s, "ctx-robbins", {"projection_window": 5})
                self.assertTrue(ok["ok"], ok)  # projection defaults can still change

    def test_member_of_a_shared_league_cannot_change(self) -> None:
        s = _session()
        doc = {"league_id": "L1", "commissioner_user_id": "uid-someone-else", "revision": 3}
        store = mock.Mock(); store.load.return_value = doc
        with mock.patch("fantasy_shared_league_store.get_shared_league_store", return_value=store), \
                mock.patch("fantasy_league_identity.resolve_canonical_league_id", return_value="L1"), \
                mock.patch("fantasy_shared_league_authz.is_league_commissioner", return_value=False):
            out = los.save_official_settings(s, "ctx-robbins", {"projection_window": 5})
        self.assertFalse(out["ok"])
        self.assertIn("Only the league's commissioner", out["message"])
        self.assertNotIn(los.OFFICIAL_KEY, get_league_context(s, "ctx-robbins"))


class LiveDraftDoesNotOverrideTheLeagueElsewhere(unittest.TestCase):
    def test_active_league_wins_outside_the_live_draft_page(self) -> None:
        from fantasy_settings_context import effective_fantasy_settings

        s = _session(projection_window=4)
        league = get_league_context(s, "ctx-robbins")
        live = {"league_context_id": "live", "league_name": "My Fantasy League", "fantasy_format": "5x5 Roto",
                "scoring_settings": {"projection_window": 3}}
        with mock.patch("fantasy_context_source.resolve_fantasy_context_source",
                        return_value=mock.Mock(kind="live_draft")), \
                mock.patch("fantasy_context_source.get_effective_fantasy_context",
                           side_effect=lambda _s, respect_source_priority=True: live if respect_source_priority else league):
            s["active_page"] = "Draft Strategy Assistant"
            eff = effective_fantasy_settings(s)
            self.assertEqual((eff.source, eff.league_name, eff.projection_window), ("official", "Robbins League", 4))
            s["active_page"] = "Live Draft Room"
            eff = effective_fantasy_settings(s)
            self.assertEqual((eff.source, eff.projection_window), ("live", 3))


class SharedFailure(unittest.TestCase):
    def test_failed_share_changes_nothing(self) -> None:
        s = _session(projection_window=3)
        store = mock.Mock(); store.load.return_value = {"league_id": "L1", "commissioner_user_id": "uid-commish"}
        with mock.patch("fantasy_shared_league_store.get_shared_league_store", return_value=store), \
                mock.patch("fantasy_league_identity.resolve_canonical_league_id", return_value="L1"), \
                mock.patch("fantasy_shared_league_authz.is_league_commissioner", return_value=True), \
                mock.patch("fantasy_shared_league_store.push_league_context_to_shared", return_value=None):
            out = los.save_official_settings(s, "ctx-robbins", {"projection_window": 5})
        self.assertFalse(out["ok"])
        self.assertIn("nothing was changed", out["message"])
        ctx = get_league_context(s, "ctx-robbins")
        self.assertEqual(ctx["scoring_settings"]["projection_window"], 3)
        self.assertNotIn(los.OFFICIAL_KEY, ctx)


class SharedSync(unittest.TestCase):
    def test_pull_applies_newer_version_only(self) -> None:
        local = {"scoring_settings": {"projection_window": 3}, los.OFFICIAL_KEY: {"version": 2}}
        los.apply_shared(local, {los.OFFICIAL_KEY: {"version": 1, "projection_window": 5}})
        self.assertEqual(local["scoring_settings"]["projection_window"], 3)
        los.apply_shared(local, {los.OFFICIAL_KEY: {"version": 3, "projection_window": 5, "fantasy_format": "Points",
                                                    "points_weights": {"HR": 4}}, los.HISTORY_KEY: [{"version": 3}]})
        self.assertEqual((local["scoring_settings"]["projection_window"], local["fantasy_format"]), (5, "Points League"))
        self.assertEqual(local[los.HISTORY_KEY], [{"version": 3}])

    def test_push_never_downgrades(self) -> None:
        doc = {los.OFFICIAL_KEY: {"version": 1}}
        los.newer_of({los.OFFICIAL_KEY: {"version": 4}, los.HISTORY_KEY: [1, 2]}, doc)
        self.assertEqual(doc[los.OFFICIAL_KEY]["version"], 4)

    def test_document_carries_official_settings(self) -> None:
        from fantasy_shared_league_store import shared_league_document_from_context

        s = _session()
        with _private():
            los.save_official_settings(s, "ctx-robbins", {"projection_window": 5})
        doc = shared_league_document_from_context(get_league_context(s, "ctx-robbins"))
        self.assertEqual(doc[los.OFFICIAL_KEY]["projection_window"], 5)
        self.assertEqual(len(doc[los.HISTORY_KEY]), 1)


class NoRetroactiveResults(unittest.TestCase):
    def test_finalized_period_keeps_its_own_categories(self) -> None:
        import fantasy_season_results as fsr

        result = {"teams": {"A": {"totals": {"HR": 10, "R": 5, "RBI": 7, "SB": 1, "H": 9, "AB": 30}},
                            "B": {"totals": {"HR": 3, "R": 9, "RBI": 4, "SB": 4, "H": 8, "AB": 31}}},
                  "categories": ["HR", "R"]}
        with mock.patch.object(fsr, "period_result", return_value=result), \
                mock.patch.object(fsr, "scoring_categories", return_value=("R", "HR", "RBI", "SB", "AVG")):
            table = fsr.period_category_table({}, 1)
        self.assertIn("HR Points", table.columns)
        self.assertNotIn("RBI Points", table.columns)


if __name__ == "__main__":
    unittest.main()


class FormFollowsTheLeague(unittest.TestCase):
    """Cloud QA canon-history-1: League A's form showed League B's "5x5 Roto" (keys shared across leagues)."""

    def test_each_league_form_shows_its_own_values(self) -> None:
        from streamlit.testing.v1 import AppTest

        def app() -> None:
            import streamlit as st
            from unittest import mock

            import league_official_settings as los
            import league_settings_ui as ui

            ctxs = {"A": {"league_context_id": "archive:A", "league_name": "A", "fantasy_format": "Points League",
                          "scoring_settings": {"points_weights": {"HR": 5}, "projection_window": 5}},
                    "B": {"league_context_id": "archive:B", "league_name": "B", "fantasy_format": "5x5 Roto",
                          "scoring_settings": {"projection_window": 3}}}
            with mock.patch.object(los, "can_edit", return_value=(True, "")), \
                    mock.patch.object(los, "scoring_lock", return_value=""):
                ui.render_league_settings(st, st.session_state, context=ctxs[st.session_state.get("which", "B")],
                                          key_prefix="t")

        at = AppTest.from_function(app, default_timeout=60)
        at.session_state["which"] = "B"
        at.run()
        self.assertEqual(at.radio[0].value, "5x5 Roto")
        at.session_state["which"] = "A"
        at.run()
        self.assertEqual(at.radio[0].value, "Points League")


class StaleLocalCopy(unittest.TestCase):
    """Cloud QA 2026-12-09: a local copy one save behind made the next change review as "Nothing would change"."""

    def test_change_is_compared_with_the_stored_settings(self) -> None:
        s = _session(projection_window=4, projection_style="Balanced")  # local copy: the previous settings
        doc = {"league_id": "L1", "commissioner_user_id": "uid-commish",
               los.OFFICIAL_KEY: {"version": 4, "projection_window": 3, "projection_style": "Conservative"}}
        store = mock.Mock(); store.load.return_value = doc
        with mock.patch("fantasy_shared_league_store.get_shared_league_store", return_value=store), \
                mock.patch("fantasy_league_identity.resolve_canonical_league_id", return_value="L1"), \
                mock.patch("fantasy_shared_league_authz.is_league_commissioner", return_value=True), \
                mock.patch("fantasy_shared_league_store.push_league_context_to_shared", return_value={"ok": 1}):
            fresh = los.freshest(get_league_context(s, "ctx-robbins"))
            self.assertEqual(los.read_official_settings(fresh)["projection_window"], 3)
            out = los.save_official_settings(s, "ctx-robbins", {"projection_window": 4})
        self.assertNotIn("Nothing changed", out.get("message", ""))  # 3 (stored) → 4 is a change, not "nothing"
