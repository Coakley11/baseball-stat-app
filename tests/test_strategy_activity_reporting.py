"""Command Center reporting for Draft Strategies and the Global Queue: one updating card each, history only for
meaningful changes, deleted strategies lose their resume link, and a reporting failure never reaches the caller."""
from __future__ import annotations

import unittest
from unittest import mock

import baseball_strategy_activity as A


def _strategy(sid: str = "s1", name: str = "Power bats", players=("Judge", "Soto"), prefs=None, approach: str = "balanced") -> dict:
    return {"id": sid, "name": name, "approach": approach, "players": [{"name": p} for p in players],
            "preferences": prefs or {}, "context": {"league_name": "QA League"}}


class _Capture:
    def __enter__(self):
        self.events: list[tuple[str, dict]] = []
        self.cards: list[tuple[str, str, str]] = []
        self.invalid: list[str] = []
        self._p = [
            mock.patch.object(A, "_cloud_account", return_value=True),
            mock.patch("baseball_activity._record", side_effect=lambda ev, **kw: self.events.append((ev, kw))),
            mock.patch("baseball_resume_card.write_card",
                       side_effect=lambda key, title, subtitle="", action_url="": self.cards.append((key, title, subtitle)) or "updated"),
            mock.patch("baseball_resume_card.retire_card", side_effect=lambda key: self.invalid.append(key) or 1),
            mock.patch("suite_deep_links.build_resume_action_url", return_value="https://example.test/?x=1"),
        ]
        for p in self._p:
            p.start()
        return self

    def __exit__(self, *a):
        for p in reversed(self._p):
            p.stop()


class StrategyActivityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.clock = [1000.0]
        self._c = mock.patch.object(A, "_now", side_effect=lambda: self.clock[0])
        self._c.start()

    def tearDown(self) -> None:
        self._c.stop()

    def test_a_new_strategy_reports_one_event_and_its_card(self) -> None:
        ses: dict = {}
        with _Capture() as c:
            A.report_strategy_saved(ses, None, _strategy())
        self.assertEqual([e for e, _ in c.events], ["strategy_created"])
        kw = c.events[0][1]
        self.assertNotIn("resume_key", kw)  # the history line has no card of its own
        key, title, subtitle = c.cards[0]
        self.assertEqual((key, title), ("bb:strategy:s1", "Continue Draft Strategy"))
        self.assertIn("Power bats", subtitle)
        self.assertIn("2 players", subtitle)
        self.assertNotIn("Judge", str(kw) + subtitle)  # names of players are not reported

    def test_meaningful_changes_are_history_and_small_edits_wait(self) -> None:
        ses: dict = {}
        base = _strategy()
        with _Capture() as c:
            A.report_strategy_saved(ses, None, base)
            self.clock[0] += 5
            A.report_strategy_saved(ses, base, _strategy(players=("Judge", "Soto", "Ohtani")))  # players changed
            self.clock[0] += 5
            A.report_strategy_saved(ses, base, {**base, "notes": "x"})  # nothing meaningful, inside the gap
            self.clock[0] += 60
            A.report_strategy_saved(ses, base, {**base, "notes": "y"})  # nothing meaningful, after the gap: card only
        self.assertEqual([e for e, _ in c.events], ["strategy_created", "strategy_updated"])
        self.assertEqual(len(c.cards), 3)  # created, players changed, and the later small edit; the one inside the gap waited

    def test_objective_and_name_changes_count(self) -> None:
        a, b = _strategy(), _strategy(prefs={"obj_min_avg": 0.26})
        self.assertEqual(A.meaningful_change(a, b), "objectives")
        self.assertEqual(A.meaningful_change(a, _strategy(name="Other")), "renamed")
        self.assertEqual(A.meaningful_change(a, _strategy()), "")

    def test_deleting_removes_the_resume_link_and_keeps_history(self) -> None:
        ses = {A.MARK_KEY: {"s1": 5.0}}
        with _Capture() as c:
            A.report_strategy_deleted(ses, _strategy())
        self.assertEqual([e for e, _ in c.events], ["strategy_deleted"])
        self.assertEqual(c.invalid, ["bb:strategy:s1"])
        self.assertNotIn("s1", ses[A.MARK_KEY])

    def test_queue_reports_only_substantial_changes(self) -> None:
        ses: dict = {}
        with _Capture() as c:
            A.sync_queue_activity(ses, ["a"] * 6)  # first look: the card once, no event
            self.assertEqual((len(c.cards), len(c.events)), (1, 0))
            for n in (7, 8, 9, 10):
                A.sync_queue_activity(ses, ["a"] * n)  # small steps: nothing
            self.assertEqual(len(c.events), 0)
            A.sync_queue_activity(ses, ["a"] * 12)  # +6 from the last report
            self.assertEqual([e for e, _ in c.events], ["queue_updated"])
            A.sync_queue_activity(ses, [])  # emptied: the card goes
        self.assertEqual(c.invalid, ["bb:queue"])

    def test_guests_and_failures_write_nothing_and_never_raise(self) -> None:
        with mock.patch.object(A, "_cloud_account", return_value=False), mock.patch("baseball_activity._record") as rec:
            self.assertEqual(A.report_strategy_saved({}, None, _strategy()), "")
            A.report_strategy_deleted({}, _strategy())
            self.assertEqual(A.sync_queue_activity({}, ["a"]), "")
        rec.assert_not_called()
        with mock.patch.object(A, "_cloud_account", return_value=True), \
                mock.patch("baseball_activity._record", side_effect=RuntimeError("down")):
            self.assertEqual(A.report_strategy_saved({}, None, _strategy()), "")
            A.report_strategy_deleted({}, _strategy())

    def test_works_with_a_streamlit_style_mapping(self) -> None:
        from collections.abc import MutableMapping

        class _State(MutableMapping):
            def __init__(self): self._d = {}
            def __getitem__(self, k): return self._d[k]
            def __setitem__(self, k, v): self._d[k] = v
            def __delitem__(self, k): del self._d[k]
            def __iter__(self): return iter(self._d)
            def __len__(self): return len(self._d)

        with _Capture() as c:
            A.report_strategy_saved(_State(), None, _strategy())
        self.assertEqual(len(c.events), 1)


class DeletionPathTests(unittest.TestCase):
    """The screen deletes through draft_strategy_v2.soft_delete, so the report must hang there."""

    def test_soft_delete_reports_the_deletion(self) -> None:
        import draft_strategy_v2 as v2

        stored = _strategy()
        with mock.patch("strategy_deletion_guard.deletion_allowed", return_value=True), \
                mock.patch.object(v2.store, "_require_access"), mock.patch.object(v2.store, "_backend"), \
                mock.patch.object(v2, "_fetch", return_value=stored), mock.patch.object(v2, "_check_base"), \
                mock.patch.object(v2, "_to_trash", return_value={"trash_id": "t"}), mock.patch.object(v2, "_delete"), \
                mock.patch.object(A, "report_strategy_deleted") as report:
            v2.soft_delete({}, "s1", confirmed=True)
        report.assert_called_once_with({}, stored)


if __name__ == "__main__":
    unittest.main()
