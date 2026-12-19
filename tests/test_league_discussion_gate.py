"""The League Discussion Room is offered only where its database table is approved: with cloud storage and no
flag it is hidden, and nothing of it touches the store, so drafting, leagues and invitations never depend on it."""
from __future__ import annotations

import os
import unittest
from unittest import mock

import league_discussion_store as lds
import league_discussion_ui as ui


class _St:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def __getattr__(self, name):
        def _call(*a, **k):
            self.calls.append(name)
            return mock.MagicMock()

        return _call


def _env(**kw):
    base = {k: v for k, v in os.environ.items() if not k.startswith("BASEBALL_LEAGUE_DISCUSSION")}
    base.update(kw)
    return mock.patch.dict(os.environ, base, clear=True)


class LeagueDiscussionGateTests(unittest.TestCase):
    def test_hidden_with_cloud_storage_until_flag_is_set(self) -> None:
        with _env(), mock.patch("suite_storage_config.cloud_storage_enabled", return_value=True):
            self.assertFalse(lds.league_discussion_enabled())
        with _env(BASEBALL_LEAGUE_DISCUSSION_ENABLED="1"), mock.patch(
            "suite_storage_config.cloud_storage_enabled", return_value=True
        ):
            self.assertTrue(lds.league_discussion_enabled())

    def test_local_development_keeps_the_room(self) -> None:
        with _env(), mock.patch("suite_storage_config.cloud_storage_enabled", return_value=False):
            self.assertTrue(lds.league_discussion_enabled())

    def test_disabled_draws_nothing_clears_the_open_flag_and_never_reads_the_store(self) -> None:
        boom = mock.Mock(side_effect=AssertionError("store must not be touched"))
        with _env(), mock.patch("suite_storage_config.cloud_storage_enabled", return_value=True), mock.patch.object(
            lds, "get_league_discussion_store", boom
        ), mock.patch.object(ui, "get_league_discussion_store", boom, create=True):
            for fn in (ui.render_entry_choice, ui.render_room_entry_compact, ui.render_league_discussion_room):
                st, session = _St(), {ui.MODE_KEY: True}
                fn(st, session)
                self.assertEqual(st.calls, [], fn.__name__)
                self.assertNotIn(ui.MODE_KEY, session, fn.__name__)
        boom.assert_not_called()


if __name__ == "__main__":
    unittest.main()
