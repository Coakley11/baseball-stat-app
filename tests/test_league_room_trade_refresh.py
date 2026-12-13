"""G7 (QA 2026-12-12): a completed official trade reaches every member of the league, including managers who were not
in the trade, while they keep the room open; open, declined and other teams' negotiations stay private.

The room was drawn once per full run: barry entered before the trade, kept the room open, and minutes after Team A
and Team C completed their trade the Trades tab still said "No completed trades yet" (the server log shows no new
room render for him in between). Completed trades and the official rosters now refresh from the stored league.
"""

from __future__ import annotations

import copy
from unittest import mock

import league_discussion as ld
import league_discussion_ui as ui
from tests.test_league_discussion_room import DOC, LEAGUE, _Base

ROSTERS = {"Aces": {"players": [{"player_name": "Aaron Judge"}, {"player_name": "Cal Raleigh"}]},
           "Bats": {"players": [{"player_name": "Juan Soto"}, {"player_name": "Ben Rice"}]},
           "Cards": {"players": [{"player_name": "Julio Rodriguez"}]}}
TRADED = {"Aces": {"players": [{"player_name": "Julio Rodriguez"}, {"player_name": "Cal Raleigh"}]},
          "Bats": {"players": [{"player_name": "Juan Soto"}, {"player_name": "Ben Rice"}]},
          "Cards": {"players": [{"player_name": "Aaron Judge"}]}}
ACCEPTED = {"proposal_id": "t-done", "status": "accepted", "proposer_team": "Aces", "recipient_team": "Cards",
            "proposer_gives": [{"player_name": "Aaron Judge"}], "proposer_receives": [{"player_name": "Julio Rodriguez"}],
            "accepted_at": "2026-12-12T10:42:00+00:00"}
PRIVATE = [
    {"proposal_id": "t-open", "status": "pending", "proposer_team": "Aces", "recipient_team": "Cards",
     "proposer_gives": [{"player_name": "Cal Raleigh"}], "proposer_receives": [{"player_name": "Secret Pending"}],
     "created_at": "2026-12-12T10:50:00+00:00"},
    {"proposal_id": "t-no", "status": "declined", "proposer_team": "Cards", "recipient_team": "Aces",
     "proposer_gives": [{"player_name": "Secret Declined"}], "proposer_receives": [{"player_name": "Cal Raleigh"}]},
    {"proposal_id": "t-ctr", "status": "countered", "proposer_team": "Aces", "recipient_team": "Cards",
     "proposer_gives": [{"player_name": "Secret Countered"}], "proposer_receives": []},
]


class _Ctx:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeSt(_Ctx):
    """Records what the room draws and the fragments it registers (Streamlit reruns those on its own)."""

    def __init__(self) -> None:
        self.text: list[str] = []
        self.fragments: list[tuple[float | None, object]] = []

    def fragment(self, run_every=None):
        def deco(fn):
            self.fragments.append((run_every, fn))
            return fn
        return deco

    def _say(self, body="", *a, **k):
        self.text.append(str(body))

    markdown = caption = info = success = error = warning = write = _say

    def expander(self, *a, **k):
        return _Ctx()

    container = expander

    def columns(self, spec, **k):
        return [self] * (spec if isinstance(spec, int) else len(spec))

    def selectbox(self, label, options, **k):
        return options[0] if options else None

    def multiselect(self, *a, **k):
        return []

    def button(self, *a, **k):
        return False

    def joined(self) -> str:
        return "\n".join(self.text)


class TradesTabRefreshTests(_Base):
    def setUp(self) -> None:
        super().setUp()
        self.doc = dict(copy.deepcopy(DOC), league_rosters=copy.deepcopy(ROSTERS), trade_proposals=[], revision=1)
        for patcher in (
            mock.patch("fantasy_shared_league_store.load_shared_league",
                       side_effect=lambda lid: copy.deepcopy(self.doc) if lid == LEAGUE else None),
            mock.patch("fantasy_league_context.get_active_league_context", return_value={}),
            mock.patch("fantasy_league_identity.resolve_canonical_league_id", return_value=LEAGUE),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def _trade_completes_elsewhere(self) -> None:
        self.doc = dict(self.doc, league_rosters=copy.deepcopy(TRADED), revision=3,
                        trade_proposals=[copy.deepcopy(ACCEPTED), *copy.deepcopy(PRIVATE)])

    def _refresh(self, st: FakeSt) -> str:
        st.text = []
        for _every, fn in st.fragments:
            fn()
        return st.joined()

    def test_non_party_manager_sees_the_completed_trade_without_a_rerun(self) -> None:
        bats = self.as_("suite:bbb")  # owns Bats: not in the Aces-Cards trade
        st = FakeSt()
        ui._render_trades(st, {}, bats)
        self.assertIn("No completed trades yet.", st.joined())
        self._trade_completes_elsewhere()
        self.assertTrue(st.fragments, "the completed-trades list must refresh on its own")
        self.assertTrue(all(every for every, _fn in st.fragments))
        shown = self._refresh(st)
        self.assertIn("**Aces** sent Aaron Judge to **Cards** for Julio Rodriguez", shown)
        self.assertNotIn("No completed trades yet.", shown)

    def test_non_party_never_sees_other_teams_open_or_declined_offers(self) -> None:
        self._trade_completes_elsewhere()
        st = FakeSt()
        ui._render_trades(st, {}, self.as_("suite:bbb"))
        shown = st.joined() + self._refresh(st)
        self.assertIn("Aaron Judge", shown)
        for secret in ("Secret Pending", "Secret Declined", "Secret Countered"):
            self.assertNotIn(secret, shown)
        summary = ld.trade_summary(self.as_("suite:bbb"))
        self.assertEqual([r["proposal_id"] for r in summary["completed"]], ["t-done"])
        self.assertEqual(summary["pending"], [])

    def test_parties_still_see_their_own_open_offer(self) -> None:
        self._trade_completes_elsewhere()
        summary = ld.trade_summary(self.as_("suite:ccc"))  # owns Cards
        self.assertEqual([(r["proposal_id"], r["direction"]) for r in summary["pending"]], [("t-open", "received")])

    def test_rosters_tab_refreshes_from_the_stored_league(self) -> None:
        st = FakeSt()
        ui._render_rosters_live(st, {}, self.as_("suite:bbb"), set())
        self.assertIn("Aaron Judge, Cal Raleigh", st.joined())  # Aces before the trade
        self._trade_completes_elsewhere()
        shown = self._refresh(st)
        self.assertIn("Julio Rodriguez, Cal Raleigh", shown)  # Aces after it
        self.assertNotIn("Aaron Judge, Cal Raleigh", shown)

    def test_refresh_rechecks_membership(self) -> None:
        st = FakeSt()
        ui._render_trades(st, {}, self.as_("suite:bbb"))
        self._trade_completes_elsewhere()
        self.who = "suite:xxx"  # no longer a member (or signed out): the refresh shows nothing of the league
        shown = self._refresh(st)
        self.assertNotIn("Aaron Judge", shown)
