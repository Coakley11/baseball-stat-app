"""The Draft Room Simulator keeps its own "Your Team"; account identity sync never overwrites it.

Owner-approved defect (QA, 2026-12-12): an account owning "Team C" in its official league chose
"QA North" in the Simulator, but every saved-state apply ran the account identity sync, which wrote
the league team into ``room_your_team`` (the Simulator selectbox key). The Simulator now keeps its
choice in ``simulator_your_team``; official ownership stays authoritative everywhere else.
"""

from __future__ import annotations

import copy
import unittest
from unittest.mock import MagicMock, patch

import pandas as pd

from draft_room_state import table_to_persist_dict
from fantasy_league_context import FANTASY_LEAGUE_CONTEXT_STATE_KEY
from simulator_team_selection import (
    SIMULATOR_TEAM_KEY,
    adopt_saved_simulator_team,
    remember_simulator_team,
    resolve_simulator_team,
    selected_simulator_team,
    simulator_team_names,
)

UID = "user:qa-other"
OTHER_UID = "user:qa-next"
LEAGUE_TEAMS = ["Team A", "Team B", "Team C", "Team D"]
SIM_TEAMS = ["QA East", "QA West", "QA North", "QA South"]


def _ownership(owner_team: str = "Team C", teams=LEAGUE_TEAMS) -> dict:
    out = {t: {"user_id": f"user:manager-{t[-1].lower()}"} for t in teams}
    out[owner_team] = {"user_id": UID}
    return out


def _context(ctx_id: str = "ctx1", league_id: str = "league:qa1", owner_team: str = "Team C",
             teams=LEAGUE_TEAMS, my_team: str | None = None) -> dict:
    return {
        "league_context_id": ctx_id,
        "context_type": "real_league",
        "display_name": f"QA League {ctx_id}",
        "my_team_name": owner_team if my_team is None else my_team,
        "metadata": {"league_id": league_id},
        "league_rosters": {t: {} for t in teams},
        "team_ownership": _ownership(owner_team, teams),
    }


def _board(teams) -> pd.DataFrame:
    return pd.DataFrame({"Round": [1] * len(teams), "Pick": list(range(1, len(teams) + 1)),
                         "Team": list(teams), "Player": [""] * len(teams)})


def _auth(uid: str = UID, external: str = "qa.other") -> dict:
    return {
        "_suite_auth_session": True,
        "_suite_auth_user_id": uid,
        "_suite_cloud_user_id": uid,
        "_suite_auth_external_id": external,
        "_suite_active_workspace_id": external,
        "_suite_owned_workspace_id": external,
    }


def _session(*, sim_team: str | None = "QA North", sim_teams=SIM_TEAMS, contexts=None, active="ctx1") -> dict:
    contexts = contexts or {"ctx1": _context()}
    s = {
        **_auth(),
        FANTASY_LEAGUE_CONTEXT_STATE_KEY: {"active_league_context_id": active, "contexts": contexts},
        "room_team_names": "\n".join(sim_teams),
        "room_team_count": len(sim_teams),
        "draft_room_table": _board(sim_teams),
    }
    if sim_team:
        s["room_your_team"] = sim_team
        s[SIMULATOR_TEAM_KEY] = sim_team
    return s


def _shared_doc_for(session: dict):
    """Shared-league document for whichever official league is active (ownership is authoritative)."""
    def _load(context):
        ctx = context if isinstance(context, dict) else {}
        return {"league_id": (ctx.get("metadata") or {}).get("league_id"),
                "team_ownership": copy.deepcopy(ctx.get("team_ownership") or {})}
    return _load


def _identity_sync(session: dict) -> dict:
    from suite_identity_guard import enforce_identity_after_state_apply

    with patch("fantasy_workspace_team_identity._load_shared_doc_for_context", side_effect=_shared_doc_for(session)):
        return enforce_identity_after_state_apply(session, reason="test_state_apply", last_mutator="test")


def _simulator_page_team(session: dict, teams=SIM_TEAMS) -> tuple[str, str]:
    """What the Simulator "Your Team" selectbox shows (the page writes it to room_your_team first)."""
    team, note = resolve_simulator_team(session, teams)
    if team:
        session["room_your_team"] = team
    return team, note


class IdentitySyncKeepsSimulatorTeam(unittest.TestCase):
    def test_identity_sync_after_state_apply_keeps_the_simulator_team(self) -> None:
        s = _session()
        trace = _identity_sync(s)
        # Official identity is still enforced on the app-wide keys.
        self.assertEqual(trace.get("resolved_team"), "Team C")
        self.assertEqual(s["room_your_team"], "Team C")
        self.assertEqual(s["draft_room_participant_team"], "Team C")
        # The Simulator's own choice is untouched, and the Simulator shows it.
        self.assertEqual(s[SIMULATOR_TEAM_KEY], "QA North")
        self.assertEqual(_simulator_page_team(s), ("QA North", ""))
        # Repeated syncs (every state apply / cloud hydration) do not wear it down.
        for _ in range(3):
            _identity_sync(s)
            self.assertEqual(_simulator_page_team(s)[0], "QA North")

    def test_any_simulator_team_can_be_chosen_even_one_named_like_another_managers_team(self) -> None:
        s = _session(sim_team="Team A", sim_teams=LEAGUE_TEAMS)
        _identity_sync(s)
        self.assertEqual(s["room_your_team"], "Team C")
        self.assertEqual(_simulator_page_team(s, LEAGUE_TEAMS), ("Team A", ""))

    def test_active_league_canonical_sync_does_not_change_the_simulator_team(self) -> None:
        from global_fantasy_settings_state import sync_active_fantasy_team_to_canonical

        s = _session()
        with patch("fantasy_workspace_team_identity._load_shared_doc_for_context", side_effect=_shared_doc_for(s)):
            self.assertEqual(sync_active_fantasy_team_to_canonical(s), "Team C")
        self.assertEqual(s["room_your_team"], "Team C")
        self.assertEqual(_simulator_page_team(s)[0], "QA North")

    def test_changing_the_active_official_league_keeps_the_simulator_team(self) -> None:
        from fantasy_league_context import activate_league_context

        ctx2 = _context("ctx2", "league:qa2", owner_team="Team Z", teams=["Team Y", "Team Z"])
        s = _session(contexts={"ctx1": _context(), "ctx2": ctx2})
        _identity_sync(s)
        try:
            activate_league_context(s, "ctx2")
        except TypeError:
            s[FANTASY_LEAGUE_CONTEXT_STATE_KEY]["active_league_context_id"] = "ctx2"
        _identity_sync(s)
        self.assertEqual(s["room_your_team"], "Team Z")
        self.assertEqual(s[SIMULATOR_TEAM_KEY], "QA North")
        self.assertEqual(_simulator_page_team(s)[0], "QA North")


class SavedStateAndAccounts(unittest.TestCase):
    def _apply(self, session: dict, state: dict) -> dict:
        from baseball_persistent_state import apply_baseball_disk_state

        st = MagicMock()
        st.session_state = session
        with patch("fantasy_workspace_team_identity._load_shared_doc_for_context", side_effect=_shared_doc_for(session)):
            apply_baseball_disk_state(st, state)
        return session

    def _saved_state(self, **extra) -> dict:
        # The Simulator setup travels in the draft-room blob (DRAFT_ROOM_SETTINGS_KEYS), as the app saves it.
        setup = {"room_team_names": "\n".join(SIM_TEAMS), "room_team_count": 4, "room_your_team": "QA North"}
        if SIMULATOR_TEAM_KEY in extra:
            setup[SIMULATOR_TEAM_KEY] = extra[SIMULATOR_TEAM_KEY]
        state = {
            "active_page": "Draft Room Simulator",
            "page_filter_state": {},
            "draft_room_state": table_to_persist_dict(_board(SIM_TEAMS), settings=setup),
            "room_your_team": "QA North",
            FANTASY_LEAGUE_CONTEXT_STATE_KEY: {"active_league_context_id": "ctx1", "contexts": {"ctx1": _context()}},
        }
        state.update(extra)
        return state

    def test_simulator_team_is_saved_with_the_account_and_draft_room_settings(self) -> None:
        import baseball_persistent_state as bps
        from draft_room_state import DRAFT_ROOM_SETTINGS_KEYS

        self.assertIn(SIMULATOR_TEAM_KEY, bps._GLOBAL_KEYS)
        self.assertIn(SIMULATOR_TEAM_KEY, DRAFT_ROOM_SETTINGS_KEYS)
        self.assertIn(SIMULATOR_TEAM_KEY, bps._DRAFT_ROOM_SETTINGS_GLOBALS)
        self.assertNotIn(SIMULATOR_TEAM_KEY, bps._MULTIPLAYER_SCOPED_GLOBALS)

    def test_cloud_state_hydration_keeps_the_simulator_team(self) -> None:
        s = {**_auth(), "page_filter_state": {}}
        self._apply(s, self._saved_state(**{SIMULATOR_TEAM_KEY: "QA North"}))
        self.assertEqual(s[SIMULATOR_TEAM_KEY], "QA North")
        self.assertEqual(_simulator_page_team(s)[0], "QA North")

    def test_older_save_without_the_simulator_key_keeps_its_choice(self) -> None:
        s = {**_auth(), "page_filter_state": {}}
        self._apply(s, self._saved_state())  # carries the choice only in room_your_team
        self.assertEqual(s[SIMULATOR_TEAM_KEY], "QA North")
        self.assertEqual(_simulator_page_team(s)[0], "QA North")

    def test_adoption_never_takes_a_team_that_is_not_a_simulator_team(self) -> None:
        s = {"room_team_names": "\n".join(SIM_TEAMS), "room_team_count": 4}
        self.assertEqual(adopt_saved_simulator_team(s, {"room_your_team": "Team C"}), "")
        self.assertNotIn(SIMULATOR_TEAM_KEY, s)

    def test_sign_out_and_back_in_restores_the_simulator_team(self) -> None:
        from baseball_persistent_state import clear_baseball_account_workspace

        s = {**_auth(), "page_filter_state": {}}
        self._apply(s, self._saved_state(**{SIMULATOR_TEAM_KEY: "QA North"}))
        clear_baseball_account_workspace(s)
        self.assertNotIn(SIMULATOR_TEAM_KEY, s)
        self.assertNotIn("room_your_team", s)
        self._apply(s, self._saved_state(**{SIMULATOR_TEAM_KEY: "QA North", "room_your_team": "Team C"}))
        self.assertEqual(_simulator_page_team(s)[0], "QA North")

    def test_next_account_inherits_neither_simulator_nor_official_team(self) -> None:
        from baseball_persistent_state import clear_baseball_account_workspace

        s = {**_auth(), "page_filter_state": {}}
        self._apply(s, self._saved_state(**{SIMULATOR_TEAM_KEY: "QA North"}))
        _identity_sync(s)
        clear_baseball_account_workspace(s)
        for key in ("_suite_auth_user_id", "_suite_cloud_user_id"):
            s[key] = OTHER_UID
        s.update({"_suite_auth_external_id": "qa.next", "_suite_active_workspace_id": "qa.next",
                  "_suite_owned_workspace_id": "qa.next"})
        self.assertNotIn(SIMULATOR_TEAM_KEY, s)
        self.assertNotIn("room_your_team", s)
        self.assertNotIn(FANTASY_LEAGUE_CONTEXT_STATE_KEY, s)
        # The next account's own (default) Simulator setup.
        self._apply(s, {"active_page": "Draft Room Simulator", "page_filter_state": {}})
        team, _ = _simulator_page_team(s, simulator_team_names(s))
        self.assertNotIn(team, ("QA North", "Team C"))
        self.assertNotEqual(s.get("room_your_team"), "Team C")


class DraftAssistantSimulatorOverride(unittest.TestCase):
    def test_override_on_evaluates_the_simulator_team_off_the_official_team(self) -> None:
        from fantasy_context_source import get_effective_fantasy_context
        from global_fantasy_settings_state import get_active_fantasy_team, sync_active_fantasy_team_to_canonical

        s = _session(sim_team="QA West")
        _identity_sync(s)  # room_your_team is now the official team
        with patch("fantasy_workspace_team_identity._load_shared_doc_for_context", side_effect=_shared_doc_for(s)):
            s["use_simulator_board_as_fantasy_context"] = True
            self.assertEqual(get_active_fantasy_team(s), "QA West")
            self.assertEqual((get_effective_fantasy_context(s) or {}).get("my_team_name"), "QA West")
            self.assertEqual(sync_active_fantasy_team_to_canonical(s), "QA West")

            s["use_simulator_board_as_fantasy_context"] = False
            self.assertEqual(get_active_fantasy_team(s), "Team C")
            self.assertEqual((get_effective_fantasy_context(s) or {}).get("my_team_name"), "Team C")
            self.assertEqual(sync_active_fantasy_team_to_canonical(s), "Team C")
        self.assertEqual(s[SIMULATOR_TEAM_KEY], "QA West")

    def test_simulator_board_pick_turn_uses_the_simulator_team(self) -> None:
        from draft_actions import _your_team

        s = _session(sim_team="QA South")
        _identity_sync(s)
        self.assertEqual(_your_team(s, simulator=True), "QA South")
        # Live paths keep their own sources.
        self.assertEqual(_your_team(s, live_room={"config": {"user_team": "Team 9"}}), "Team 9")


class OfficialOwnershipStaysAuthoritative(unittest.TestCase):
    def test_simulator_choice_never_changes_official_ownership_or_access(self) -> None:
        from fantasy_league_context import get_active_league_context
        from fantasy_league_invites import is_league_commissioner
        from fantasy_league_team_ownership import owned_team_for_user
        from fantasy_workspace_team_identity import resolve_current_account_team_for_live_draft_and_league

        s = _session(sim_team="Team A", sim_teams=LEAGUE_TEAMS)  # another manager's league team name
        before = copy.deepcopy(s[FANTASY_LEAGUE_CONTEXT_STATE_KEY])
        remember_simulator_team(s, "Team A")
        _simulator_page_team(s, LEAGUE_TEAMS)  # the Simulator page puts it in room_your_team
        _identity_sync(s)
        _simulator_page_team(s, LEAGUE_TEAMS)

        ctx = get_active_league_context(s, respect_source_priority=False)
        self.assertEqual(ctx["team_ownership"], before["contexts"]["ctx1"]["team_ownership"])
        self.assertEqual(ctx["my_team_name"], "Team C")
        self.assertEqual(owned_team_for_user(ctx, UID), "Team C")
        self.assertEqual(is_league_commissioner(ctx, UID), is_league_commissioner(before["contexts"]["ctx1"], UID))
        with patch("fantasy_workspace_team_identity._load_shared_doc_for_context", side_effect=_shared_doc_for(s)):
            self.assertEqual(resolve_current_account_team_for_live_draft_and_league(s, context=ctx), "Team C")
        # Shared Live Draft seat follows official identity, never the Simulator.
        self.assertEqual(s["draft_room_participant_team"], "Team C")

    def test_league_trade_alerts_follow_ownership_not_the_simulator_team(self) -> None:
        from fantasy_trade_notifications_ui import _active_team_name

        s = _session(sim_team="Team A", sim_teams=LEAGUE_TEAMS,
                     contexts={"ctx1": _context(my_team="")})
        s["room_your_team"] = "Team A"  # as on the Simulator page run
        self.assertEqual(_active_team_name(s), "Team C")

        # An account with no claim in a shared league gets no team, never the Simulator's.
        s2 = _session(sim_team="Team A", sim_teams=LEAGUE_TEAMS,
                      contexts={"ctx1": _context(my_team="", owner_team="Team B")})
        s2.update(_auth(OTHER_UID, "qa.next"))
        s2["room_your_team"] = "Team A"
        self.assertEqual(_active_team_name(s2), "")


class SimulatorSetupChanges(unittest.TestCase):
    def test_removed_simulator_team_falls_back_to_a_simulator_team_with_a_note(self) -> None:
        s = _session()
        _identity_sync(s)  # room_your_team = "Team C"
        renamed = ["QA East", "QA West", "QA Central", "QA South"]
        team, note = _simulator_page_team(s, renamed)
        self.assertEqual(team, "QA East")
        self.assertIn("QA North", note)
        self.assertNotEqual(team, "Team C")
        self.assertEqual(s[SIMULATOR_TEAM_KEY], "QA East")
        # Next render: the new choice is valid, no note.
        self.assertEqual(_simulator_page_team(s, renamed), ("QA East", ""))

    def test_team_count_shrink_keeps_a_team_that_is_still_present(self) -> None:
        s = _session(sim_team="QA West")
        _identity_sync(s)
        self.assertEqual(_simulator_page_team(s, SIM_TEAMS[:2]), ("QA West", ""))
        team, note = _simulator_page_team(s, ["Daniel", "Team 2"])
        self.assertEqual(team, "Daniel")
        self.assertTrue(note)

    def test_no_stored_choice_never_picks_an_unrelated_league_team(self) -> None:
        s = _session(sim_team=None)
        s["room_your_team"] = "Team C"
        self.assertEqual(_simulator_page_team(s), ("QA East", ""))
        self.assertEqual(s[SIMULATOR_TEAM_KEY], "QA East")

    def test_selected_team_is_empty_when_not_on_the_simulator_board(self) -> None:
        s = _session(sim_team="QA North")
        self.assertEqual(selected_simulator_team(s), "QA North")
        self.assertEqual(selected_simulator_team(s, ["Other 1", "Other 2"]), "")

    def test_restoring_an_older_kept_board_restores_its_simulator_team(self) -> None:
        import simulator_board_history as sbh

        s = {**_auth(), SIMULATOR_TEAM_KEY: "QA North"}
        # Kept before the Simulator had its own key: room_your_team was the Simulator's team.
        entry = {"entry_id": "e1", "records": [],
                 "settings": {"room_your_team": "Old 2", "room_team_names": "Old 1\nOld 2", "room_team_count": 2}}
        with patch.object(sbh, "restore_blocked_reason", return_value=""), \
                patch.object(sbh, "_owned_entries", return_value=[entry]), \
                patch.object(sbh, "preserve_current_board", return_value=None), \
                patch.object(sbh, "_write_entries"), \
                patch("draft_room_state.apply_programmatic_board_update", return_value=pd.DataFrame()), \
                patch("draft_room_state.mark_draft_room_board_authority"), \
                patch("draft_room_state.set_canonical_draft_meta"):
            sbh.restore_previous_board(s, "e1")
        self.assertEqual(s[SIMULATOR_TEAM_KEY], "Old 2")
        self.assertIn(SIMULATOR_TEAM_KEY, sbh._SETTINGS_KEYS)

if __name__ == "__main__":
    unittest.main()
