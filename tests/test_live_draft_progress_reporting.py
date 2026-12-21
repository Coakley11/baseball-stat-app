"""Command Center reporting for the Live Draft lifecycle: milestones, one updating card, no write per pick,
completed/ended drafts stop being current work, and a reporting failure never reaches the draft."""
from __future__ import annotations

import unittest
from unittest import mock

import baseball_live_draft_progress as P


def _room(picks: int, *, status: str = "in_progress", teams: int = 12, rounds: int = 5, rid: str = "ROOM1") -> dict:
    names = [f"Team {i + 1}" for i in range(teams)]
    return {"draft_room_id": rid, "status": status, "teams": names, "pick_order": [{"Pick": i + 1} for i in range(teams * rounds)],
            "draft_board": [{"Pick": i + 1} for i in range(picks)],
            "config": {"league_name": "QA League", "your_team": "Team 3"}}


class _Writers:
    def __init__(self) -> None:
        self.cards: list[tuple[str, str, str]] = []
        self.events: list[str] = []
        self.invalidated: list[str] = []

    def __enter__(self):
        self._p = [
            mock.patch.object(P, "_write_card", side_effect=lambda rid, t, s: self.cards.append((rid, t, s)) or True),
            mock.patch.object(P, "_write_event", side_effect=lambda ses, room, ev, facts: self.events.append(ev) or True),
            mock.patch.object(P, "_invalidate", side_effect=lambda rid: self.invalidated.append(rid)),
            mock.patch.object(P, "_peer_reported", return_value=False),  # no storage from these tests
        ]
        for p in self._p:
            p.start()
        return self

    def __exit__(self, *a):
        for p in reversed(self._p):
            p.stop()


class LiveDraftProgressReportingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.clock = [1000.0]
        self._c = mock.patch.object(P, "_now", side_effect=lambda: self.clock[0])
        self._c.start()

    def tearDown(self) -> None:
        self._c.stop()

    def _run_draft(self, session: dict, total: int = 60) -> None:
        P.sync_live_draft_activity(session, _room(0, status="not_started"))
        for n in range(0, total + 1):
            self.clock[0] += 30  # a pick every 30 s
            status = "complete" if n == total else "in_progress"
            P.sync_live_draft_activity(session, _room(n, status=status))

    def test_a_60_pick_draft_writes_far_less_than_one_write_per_pick(self) -> None:
        session: dict = {}
        with _Writers() as w:
            self._run_draft(session)
        new_writes = len(w.cards) + len(w.events) + len(w.invalidated)
        old_writes = 60 * 2 + 3  # the previous behaviour: a card upsert and an event row for every pick, plus completion
        self.assertLessEqual(new_writes, old_writes // 4, (len(w.cards), w.events, w.invalidated))
        self.assertEqual(w.events, ["live_draft_started", "completed_live_draft"])
        self.assertEqual(w.invalidated, ["ROOM1"])

    def test_card_is_updated_in_place_with_league_team_and_progress(self) -> None:
        session: dict = {}
        with _Writers() as w:
            self._run_draft(session, total=24)
        rid, title, subtitle = w.cards[-1]
        self.assertEqual({c[0] for c in w.cards}, {"ROOM1"})  # one draft, one card
        self.assertEqual(title, "Continue Live Draft")
        self.assertIn("QA League", subtitle)
        self.assertIn("Team 3", subtitle)
        self.assertIn("of 60 picks", subtitle)

    def test_pause_and_resume_are_recorded_immediately(self) -> None:
        session: dict = {}
        with _Writers() as w:
            P.sync_live_draft_activity(session, _room(3))
            self.clock[0] += 1
            P.sync_live_draft_activity(session, _room(3, status="paused"))
            self.clock[0] += 1
            P.sync_live_draft_activity(session, _room(3))
        self.assertEqual(w.events, ["live_draft_paused", "live_draft_resumed"])
        self.assertEqual(w.cards[1][1], "Resume Live Draft")

    def test_a_refresh_shows_the_card_once_and_records_no_new_event(self) -> None:
        with _Writers() as w:
            P.sync_live_draft_activity({}, _room(7))  # a brand new server session meets a running draft
        self.assertEqual(len(w.cards), 1)
        self.assertEqual(w.events, [])

    def test_a_completed_draft_met_after_refresh_is_not_current_work_and_not_re_recorded(self) -> None:
        with _Writers() as w:
            P.sync_live_draft_activity({}, _room(60, status="complete"))
        self.assertEqual(w.invalidated, ["ROOM1"])
        self.assertEqual(w.events, [])
        self.assertEqual(w.cards, [])

    def test_nothing_more_is_written_once_the_draft_is_closed(self) -> None:
        session: dict = {}
        with _Writers() as w:
            P.sync_live_draft_activity(session, _room(59))
            P.sync_live_draft_activity(session, _room(60, status="complete"))
            n = (len(w.cards), len(w.events), len(w.invalidated))
            for _ in range(5):
                self.clock[0] += 60
                P.sync_live_draft_activity(session, _room(60, status="complete"))
        self.assertEqual((len(w.cards), len(w.events), len(w.invalidated)), n)

    def test_ending_a_draft_invalidates_its_resume_link_and_a_rejoin_is_a_first_look(self) -> None:
        session: dict = {}
        with _Writers() as w:
            P.sync_live_draft_activity(session, _room(4))
            P.forget_live_draft(session, "ROOM1")
            P.sync_live_draft_activity(session, _room(4))
        self.assertEqual(w.invalidated, ["ROOM1"])
        self.assertEqual(w.events, [])
        self.assertEqual(len(w.cards), 2)

    def test_a_streamlit_style_session_mapping_that_is_not_a_dict_is_reported_too(self) -> None:
        from collections.abc import MutableMapping

        class _State(MutableMapping):  # like st.session_state: a mapping, not a dict
            def __init__(self): self._d = {}
            def __getitem__(self, k): return self._d[k]
            def __setitem__(self, k, v): self._d[k] = v
            def __delitem__(self, k): del self._d[k]
            def __iter__(self): return iter(self._d)
            def __len__(self): return len(self._d)

        state = _State()
        with _Writers() as w:
            P.sync_live_draft_activity(state, _room(3))
            self.clock[0] += 1
            P.sync_live_draft_activity(state, _room(3, status="paused"))
            P.forget_live_draft(state, "ROOM1")
        self.assertEqual(len(w.cards), 2)
        self.assertEqual(w.events, ["live_draft_paused"])
        self.assertEqual(w.invalidated, ["ROOM1"])
        self.assertNotIn("ROOM1", state[P.MARK_KEY])

    def test_a_reporting_failure_never_reaches_the_draft(self) -> None:
        boom = mock.Mock(side_effect=RuntimeError("storage down"))
        with mock.patch.object(P, "_write_card", boom), mock.patch.object(P, "_invalidate", boom):
            out = P.sync_live_draft_activity({}, _room(5))
            P.forget_live_draft({}, "ROOM1")
        self.assertIn("card", out)

    def test_each_account_session_keeps_its_own_markers(self) -> None:
        a: dict = {}
        b: dict = {}
        with _Writers() as w:
            P.sync_live_draft_activity(a, _room(2))
            P.sync_live_draft_activity(b, _room(2))
        self.assertIsNot(a[P.MARK_KEY], b[P.MARK_KEY])
        self.assertEqual(len(w.cards), 2)

    def test_guests_write_nothing(self) -> None:
        with mock.patch("suite_guest_storage.guest_session", return_value=True):
            self.assertFalse(P._write_card("ROOM1", "t", "s"))


class TwoTabsOfOneAccountTests(unittest.TestCase):
    """Two browser tabs are two server sessions with the same account: a transition both see is reported once."""

    def setUp(self) -> None:
        self.clock = [1000.0]
        self._c = mock.patch.object(P, "_now", side_effect=lambda: self.clock[0])
        self._c.start()
        self.card: dict = {}
        self.events: list[str] = []

        def write_card(rid, title, subtitle):
            self.card[rid] = subtitle
            return True

        def write_event(ses, room, ev, facts):
            self.events.append(ev)
            return True

        def invalidate(rid):
            self.card.pop(rid, None)

        def claim(key, title, subtitle, state):  # the conditional update: only a card in another state changes
            rid = key.rsplit(":", 1)[-1]
            if rid in self.card and self.card[rid].endswith(state):
                return False
            self.card[rid] = subtitle
            return True

        def retire(key, only_valid=False):
            return 1 if self.card.pop(key.rsplit(":", 1)[-1], None) is not None else 0

        self._p = [
            mock.patch.object(P, "_write_card", side_effect=write_card),
            mock.patch.object(P, "_write_event", side_effect=write_event),
            mock.patch.object(P, "_invalidate", side_effect=invalidate),
            mock.patch("suite_guest_storage.guest_session", return_value=False),
            mock.patch("suite_storage_config.cloud_storage_enabled", return_value=True),
            mock.patch("baseball_resume_card.claim_card", side_effect=claim),
            mock.patch("baseball_resume_card.retire_card", side_effect=retire),
        ]
        for p in self._p:
            p.start()

    def tearDown(self) -> None:
        for p in reversed(self._p):
            p.stop()
        self._c.stop()

    def _both(self, a: dict, b: dict, room: dict) -> None:
        self.clock[0] += 1
        P.sync_live_draft_activity(a, room)
        P.sync_live_draft_activity(b, room)

    def test_a_pause_resume_and_completion_seen_by_two_tabs_is_recorded_once(self) -> None:
        a: dict = {}
        b: dict = {}
        self._both(a, b, _room(3))
        self._both(a, b, _room(3, status="paused"))
        self._both(a, b, _room(3))
        self._both(a, b, _room(60, status="complete"))
        self.assertEqual(self.events, ["live_draft_paused", "live_draft_resumed", "completed_live_draft"])
        self.assertEqual(self.card, {})

    def test_repeated_pause_resume_cycles_are_each_recorded_once(self) -> None:
        a: dict = {}
        b: dict = {}
        self._both(a, b, _room(3))
        for _ in range(3):
            self._both(a, b, _room(3, status="paused"))
            self._both(a, b, _room(3))
        self.assertEqual(self.events, ["live_draft_paused", "live_draft_resumed"] * 3)

    def test_one_tab_alone_records_repeated_cycles(self) -> None:
        a: dict = {}
        P.sync_live_draft_activity(a, _room(3))
        for _ in range(3):
            self.clock[0] += 1
            P.sync_live_draft_activity(a, _room(3, status="paused"))
            self.clock[0] += 1
            P.sync_live_draft_activity(a, _room(3))
        self.assertEqual(self.events, ["live_draft_paused", "live_draft_resumed"] * 3)

    def test_tabs_holding_the_same_old_view_record_the_transition_once(self) -> None:
        a: dict = {}
        b: dict = {}
        self._both(a, b, _room(3))
        self._both(a, b, _room(3, status="paused"))
        self.clock[0] += 1
        P.sync_live_draft_activity(b, _room(3))
        P.sync_live_draft_activity(a, _room(3))
        self.assertEqual(self.events.count("live_draft_resumed"), 1)

    def test_a_failed_check_never_loses_a_transition(self) -> None:
        a: dict = {}
        P.sync_live_draft_activity(a, _room(3))
        with mock.patch("baseball_resume_card.claim_card", side_effect=RuntimeError("down")):
            self.clock[0] += 1
            P.sync_live_draft_activity(a, _room(3, status="paused"))
        self.assertEqual(self.events, ["live_draft_paused"])


class CardClaimTests(unittest.TestCase):
    def _claim(self, answers):
        import baseball_resume_card as C

        calls = []
        def request(method, table, **kw):
            calls.append((method, kw.get("params")))
            return answers[method]
        with mock.patch.object(C, "_row_filter", return_value=("baseball", {"item_key": "eq.k"})), \
                mock.patch("suite_storage_supabase._request", side_effect=request), \
                mock.patch("suite_storage_supabase.upsert_resume_item") as create:
            won = C.claim_card("k", "t", "x · Paused", "Paused")
        return won, calls, create.call_count

    def test_the_condition_is_part_of_the_update(self) -> None:
        won, calls, created = self._claim({"PATCH": [{}], "GET": []})
        self.assertEqual((won, created), (True, 0))
        self.assertEqual(calls, [("PATCH", {"item_key": "eq.k", "subtitle": "not.like.*Paused"})])

    def test_a_card_already_in_that_state_is_not_claimed_and_a_missing_one_is_created(self) -> None:
        self.assertEqual(self._claim({"PATCH": [], "GET": [{}]})[::2], (False, 0))
        self.assertEqual(self._claim({"PATCH": [], "GET": []})[::2], (True, 1))


if __name__ == "__main__":
    unittest.main()
