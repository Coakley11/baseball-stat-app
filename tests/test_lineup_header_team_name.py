"""The Lineup & Trades header names the account's league team, also in the running app (QA 2026-12-11).

The running app's session is Streamlit's SessionStateProxy, not a dict; resolve_account_fantasy_team only looked up the
active league for a plain dict, so the header fell back to a temporary Live Draft name ("Team A" instead of "Danny").
"""

from __future__ import annotations

import unittest
from collections.abc import MutableMapping
from unittest import mock

import fantasy_league_team_ownership as own


class ProxyLikeSession(MutableMapping):
    """A mapping that is not a dict, like Streamlit's SessionStateProxy."""

    def __init__(self, data: dict) -> None:
        self._d = dict(data)

    def __getitem__(self, k):
        return self._d[k]

    def __setitem__(self, k, v):
        self._d[k] = v

    def __delitem__(self, k):
        del self._d[k]

    def __iter__(self):
        return iter(self._d)

    def __len__(self):
        return len(self._d)


class HeaderTeam(unittest.TestCase):
    def test_a_non_dict_session_still_uses_the_active_league(self) -> None:
        league = {"league_id": "league:x", "context_type": "real_league"}
        seen = {}

        def resolve(ctx, session=None):
            seen["ctx"] = ctx
            return "Danny" if ctx is league else "Team A"

        with mock.patch.object(own, "get_active_league_context", return_value=league), \
             mock.patch.object(own, "resolve_trade_team_for_session", side_effect=resolve):
            self.assertEqual(own.resolve_account_fantasy_team(ProxyLikeSession({"x": 1})), "Danny")
            self.assertIs(seen["ctx"], league)
            self.assertEqual(own.resolve_account_fantasy_team({"x": 1}), "Danny")  # a dict as before

    def test_no_session(self) -> None:
        with mock.patch.object(own, "resolve_trade_team_for_session", return_value="") as r:
            self.assertEqual(own.resolve_account_fantasy_team(None), "")
            r.assert_called_once_with(None, None)


if __name__ == "__main__":
    unittest.main()
