"""Saved Draft Strategies on the research pages: fit indicators and "Add to <strategy>" (owner 2026-12-10, Parts 6 and 7)."""

from __future__ import annotations

import unittest
from pathlib import Path
from unittest import mock

import draft_strategy_store as store
import draft_strategy_v2 as v2
import draft_strategy_work as work
import strategy_fit as sf
import strategy_player_ui as ui
from ami_assistant import engine
from ami_assistant import strategy_objectives as so
from ami_assistant.data import load_standalone_dataset
from ami_assistant.settings_context import AmiSettings

DS = load_standalone_dataset()
OBJ = {k: v for k, v in so.Objectives({"AVG": 0.25, "G": 120}, ["AVG", "RBI"], ["HR", "R", "SB", "OPS"], ["HR"], True, True,
                                      {"AVG": 0.275}, True).to_prefs().items() if v is not None}


class _Memory:
    """One account's storage."""

    def __init__(self) -> None:
        self.rows: dict[str, dict] = {}

    def put(self, key, title, payload):
        import copy

        self.rows[key] = copy.deepcopy(payload)

    def all(self):
        import copy

        return [copy.deepcopy(r) for r in self.rows.values()]

    def fetch(self, key):
        import copy

        return copy.deepcopy(self.rows.get(key))


class _Base(unittest.TestCase):
    def setUp(self) -> None:
        self.mem, other = _Memory(), _Memory()
        for target, kw in (("draft_strategy_store._backend", {"side_effect": lambda t=store.ITEM_TYPE: self.mem if t == store.ITEM_TYPE else other}),
                           ("draft_strategy_store._require_access", {"side_effect": self.access}),
                           ("ami_assistant.settings_context.ami_settings", {"return_value": AmiSettings(window=4, source="official", league="L")})):
            p = mock.patch(target, **kw)
            p.start()
            self.addCleanup(p.stop)
        self.pro = True
        self.s: dict = {"draft_queue": ["Aaron Judge"]}
        for sid, name, prefs, queue in (("gbl", "Good balanced lineup", OBJ, ["José Ramírez"]), ("gc", "Good catchers", {}, ["Will Smith"])):
            self.mem.rows[sid] = v2.set_preferences(v2.new_strategy(name, queue=queue, strategy_id=sid), prefs)

    def access(self, _session) -> None:
        if not self.pro:
            raise store.StrategyError("Saved Draft Strategies are a Pro feature.")

    def names(self, sid: str) -> list[str]:
        return [e["name"] for e in self.mem.rows[sid]["queue"]]


class AddTests(_Base):
    def test_only_the_chosen_strategy_changes(self) -> None:
        before = self.mem.fetch("gc")
        ok, msg = ui.add(self.s, "gbl", "Ben Rice")
        self.assertTrue(ok, msg)
        self.assertIn("Ben Rice added to Good balanced lineup (#2)", msg)
        self.assertEqual(self.names("gbl"), ["José Ramírez", "Ben Rice"])
        self.assertEqual(self.mem.rows["gc"], before)
        self.assertEqual(self.s["draft_queue"], ["Aaron Judge"])
        self.assertNotIn(work.OPEN_KEY, self.s)

    def test_no_second_copy_whatever_the_spelling_and_one_player_in_two_strategies(self) -> None:
        ok, msg = ui.add(self.s, "gbl", "Jose Ramirez")
        self.assertFalse(ok)
        self.assertIn("already in Good balanced lineup", msg)
        self.assertEqual(len(self.names("gbl")), 1)
        self.assertTrue(ui.add(self.s, "gc", "José Ramírez")[0])

    def test_unsaved_edits_stay_unsaved_and_can_still_be_saved(self) -> None:
        work.open_strategy(self.s, "gbl")
        work.edit(self.s, "gbl", v2.insert, "Trea Turner", 0)
        self.assertTrue(ui.add(self.s, "gbl", "Ben Rice")[0])
        self.assertEqual(self.names("gbl"), ["José Ramírez", "Ben Rice"])
        self.assertTrue(work.is_dirty(self.s, "gbl"))
        work.save(self.s, "gbl")
        self.assertEqual(self.names("gbl"), ["Trea Turner", "José Ramírez", "Ben Rice"])

    def test_an_open_unedited_strategy_shows_the_new_player(self) -> None:
        work.open_strategy(self.s, "gbl")
        ui.add(self.s, "gbl", "Ben Rice")
        self.assertEqual([e["name"] for e in work.current(self.s)["strategy"]["queue"]], ["José Ramírez", "Ben Rice"])
        self.assertFalse(work.is_dirty(self.s, "gbl"))

    def test_free_accounts_and_failures(self) -> None:
        self.assertIn("no longer exists", ui.add(self.s, "nope", "Ben Rice")[1])
        with mock.patch.object(self.mem, "put", side_effect=OSError("down")):
            ok, msg = ui.add(self.s, "gbl", "Ben Rice")
        self.assertFalse(ok)
        self.assertIn("nothing was", msg.lower())
        self.pro = False
        self.assertEqual(ui.strategies(self.s), [])
        self.assertFalse(ui.add(self.s, "gbl", "Ben Rice")[0])
        self.assertEqual(self.names("gbl"), ["José Ramírez"])


class FitOnPagesTests(_Base):
    def judge(self, **state):
        self.s.update(state)
        return ui._judge(self.s, None)

    def test_which_strategy(self) -> None:
        self.assertIsNone(self.judge(), "two strategies, none chosen: no guess")
        self.assertEqual(self.judge(**{ui.SELECTED_KEY: "gc"}).name, "Good catchers")
        work.open_strategy(self.s, "gbl")
        # Owner 2026-12-13: the strategy open in the editor never replaces the selected one ...
        self.assertEqual(self.judge().name, "Good catchers")
        # ... and is not used when none is selected.
        self.s.pop(ui.SELECTED_KEY)
        self.assertIsNone(self.judge())

    def test_the_indicator_and_ami_agree(self) -> None:
        work.open_strategy(self.s, "gbl")
        work.select(self.s, "gbl")
        j = self.judge()
        for player in ("Aaron Judge", "Kyle Schwarber", "Juan Soto", "Mike Trout", "Bobby Witt Jr.", "Cal Raleigh"):
            self.s.pop("_ami_assistant_conversation", None)
            fit = j.of(player)
            answer = engine.ask(f"Does {player} fit my strategy?", session_state=self.s, active_page="Trend Value", dataset=DS).answer
            first = answer.split("\n\n")[0].lower()
            if fit.verdict == sf.FAILS:
                self.assertIn("requirement", first, player)
                self.assertIn(fit.failed[0].split(" (")[0].lower(), answer.lower(), player)
                self.assertNotIn("★", ui.headline(fit, j.name))
            else:
                self.assertIn(fit.label.lower(), first, (player, first))

    def test_a_changed_objective_changes_the_indicator(self) -> None:
        work.open_strategy(self.s, "gbl")
        work.select(self.s, "gbl")
        self.assertEqual(self.judge().of("Kyle Schwarber").verdict, sf.FAILS)
        work.edit(self.s, "gbl", v2.set_preferences, {"obj_require": None})
        self.assertNotEqual(self.judge().of("Kyle Schwarber").verdict, sf.FAILS)

    def test_names_from_other_sources_and_shared_names(self) -> None:
        j = self.judge(**{ui.SELECTED_KEY: "gbl"})
        self.assertEqual(j.of("Jose Ramirez").in_queue, 1)
        self.assertEqual(j.of("Ronald Acuña Jr.").name, j.of("Ronald Acuna").name)
        self.assertIsNone(j.of("Nobody Atall"))
        rows = [{"name": "Same Name", "player_id": p, "AB": 500, "seasons": 2} for p in ("a", "b")]
        self.assertEqual(sf._ids(rows)["same name"], "")
        self.assertEqual(sf._ids([rows[0], {**rows[1], "AB": 10}])["same name"], "a")

    def test_a_long_list_is_quick_once_the_table_exists(self) -> None:
        import time

        j = self.judge(**{ui.SELECTED_KEY: "gbl"})
        names = [r["name"] for r in sf.table(DS, j.profile, j.queue, settings=j.settings).rows.values()][:400]
        t = time.perf_counter()
        for n in names:
            j.of(n)
        self.assertLess(time.perf_counter() - t, 1.5)


class OneComponentTests(unittest.TestCase):
    def test_every_research_page_uses_the_shared_actions(self) -> None:
        src = (Path(__file__).resolve().parents[1] / "streamlit_app.py").read_text(encoding="utf-8")
        for key in ("hist_table_player_actions", "trend_table_actions_final", "trend_breakout_decline_actions_final",
                    "leaderboards_player_actions", "ml_player_actions"):
            self.assertIn(f'key="{key}"', src)
        self.assertEqual(src.count("strategy_player_ui.render_player("), 1)


if __name__ == "__main__":
    unittest.main()
