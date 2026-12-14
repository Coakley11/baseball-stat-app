"""Which league the room opens after a reload + sign-in (multiplayer priority 1, 2026-12-08).

The room must (1) ask for sign-in before talking about leagues, (2) follow the official Active League from Saved
Draft Library — never a temporary Simulator / Live Draft research context — and (3) re-select the league the
account saved when the session lost it (an invited manager's league has no saved draft behind it)."""

from __future__ import annotations

import unittest
from unittest import mock

import league_discussion as ld
import league_discussion_ui as ui
from fantasy_league_context import create_league_context, ensure_fantasy_league_context_state, save_league_context
from tests.test_league_discussion_room import DOC, LEAGUE, _Base


def _shared_context(session: dict) -> None:
    ctx = create_league_context(league_context_id=LEAGUE, context_type="shared_league", league_name="Test League",
                                my_team_name="Bats", league_rosters={"Aces": {"players": []}, "Bats": {"players": []}},
                                fantasy_format="5x5 Roto")
    save_league_context(session, ctx)


class SignInFirst(_Base):
    def test_signed_out_is_asked_to_sign_in_not_to_choose_a_league(self) -> None:
        self.who = ""
        a = ld.resolve_room({})
        self.assertFalse(a.ok)
        self.assertIn("Sign in", a.reason)


class OfficialLeagueOnly(_Base):
    def test_room_uses_the_saved_active_league_not_the_research_context(self) -> None:
        s: dict = {}
        _shared_context(s)
        ensure_fantasy_league_context_state(s)["active_league_context_id"] = LEAGUE
        self.who = "suite:bbb"
        # A temporary research context would win for research pages; the room ignores it.
        with mock.patch("fantasy_context_source.get_effective_fantasy_context", return_value={"league_context_id": "sim:x"}):
            with mock.patch("fantasy_league_identity.resolve_canonical_league_id",
                            side_effect=lambda c: (c or {}).get("league_context_id") or ""):
                a = ld.resolve_room(s)
        self.assertTrue(a.ok, a.reason)
        self.assertEqual(a.league_id, LEAGUE)


class RestoreFromAccount(_Base):
    def test_lost_active_league_is_restored_from_the_account_choice(self) -> None:
        s: dict = {"_suite_auth_user_id": "suite:bbb"}
        _shared_context(s)
        ensure_fantasy_league_context_state(s)["active_league_context_id"] = ""
        with mock.patch("account_fantasy_preferences._load_cloud_prefs",
                        return_value={"active_league_context_id": LEAGUE}), \
                mock.patch("fantasy_shared_league_store.sync_context_with_shared_store", side_effect=lambda s_, c: c):
            self.assertEqual(ui.restore_account_active_league(s), LEAGUE)
        self.assertEqual(ensure_fantasy_league_context_state(s)["active_league_context_id"], LEAGUE)

    def test_never_guesses_a_league_the_account_did_not_choose(self) -> None:
        s: dict = {"_suite_auth_user_id": "suite:bbb"}
        _shared_context(s)
        ensure_fantasy_league_context_state(s)["active_league_context_id"] = ""
        with mock.patch("account_fantasy_preferences._load_cloud_prefs", return_value={}):
            self.assertEqual(ui.restore_account_active_league(s), "")
        self.assertEqual(ensure_fantasy_league_context_state(s)["active_league_context_id"], "")

    def test_restore_pending_lapses(self) -> None:
        s: dict = {"_suite_auth_user_id": "suite:bbb"}
        self.assertEqual([ui._restore_pending(s) for _ in range(5)], [True, True, True, False, False])
        s["_suite_startup_canonical_sync_complete"] = True
        self.assertFalse(ui._restore_pending(s))


if __name__ == "__main__":
    unittest.main()


class RoomSwitchUsesLibraryActivation(unittest.TestCase):
    """Cloud QA 2026-12-08: the room's league picker activated only the league context; the next render put the
    old league back. It now uses Saved Draft Library's activation (saved draft + context + account preference)."""

    def test_switch_goes_through_the_library_activation(self) -> None:
        from unittest import mock

        import league_discussion as ld

        s = {"_suite_auth_user_id": "uid"}
        ctx = {"league_context_id": "archive:room-50rjb0", "league_name": "QA Security S"}
        with mock.patch("draft_archive_state.get_draft_archive", return_value={"draft_id": "room-50rjb0"}), \
                mock.patch("account_fantasy_preferences.activate_library_selection_and_sync_preferences",
                           return_value={"entry": {"draft_id": "room-50rjb0"}, "context": ctx}) as act:
            ok, name = ld.switch_active_league(s, "archive:room-50rjb0")
        self.assertTrue(ok)
        self.assertEqual(name, "QA Security S")
        self.assertEqual(act.call_args.kwargs["draft_id"], "room-50rjb0")


class RunningDraftNotice(unittest.TestCase):
    """Owner 2026-12-08: say clearly that a timed draft keeps running while the room is open (nothing is changed)."""

    def test_timed_in_progress_draft_is_announced(self) -> None:
        s = {"live_draft_room": {"status": "in_progress", "config": {"league_name": "My Fantasy League",
                                                                       "timer_seconds": 60}}}
        note = ui.running_draft_note(s)
        self.assertIn("My Fantasy League", note)
        self.assertIn("60-second pick clock keeps counting", note)
        self.assertEqual(s["live_draft_room"]["status"], "in_progress")  # nothing paused or changed

    def test_no_notice_without_a_running_timed_draft(self) -> None:
        self.assertEqual(ui.running_draft_note({}), "")
        self.assertEqual(ui.running_draft_note({"live_draft_room": {"status": "complete", "config": {"timer_seconds": 60}}}), "")
        self.assertIn("paused", ui.running_draft_note({"live_draft_room": {"status": "paused", "config": {}}}))
