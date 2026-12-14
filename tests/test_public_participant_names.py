"""Shared Draft rooms show participants by a public name, never their sign-in address.

The room document is loaded whole by every participant, so it keeps account ids (used for seats
and permissions) and a public name: the username, else the part of the address before ``@``.
Rooms stored earlier may still hold addresses; they are shortened wherever they are shown or read.
Synthetic ids and local file stores only.
"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import pandas as pd

from draft_room_participant_state import ACTIVE_PARTICIPANT_ID_KEY

HOST_EMAIL = "host.person@example.org"
GUEST_EMAIL = "guest.person@example.org"


def _session(pid: str, email: str, username: str = "") -> dict:
    session = {
        "_suite_auth_session": True,
        "_suite_auth_user_id": pid,
        "_suite_auth_user_email": email,
        ACTIVE_PARTICIPANT_ID_KEY: pid,
    }
    if username:
        session["_suite_auth_external_id"] = username
    return session


def _old_document() -> dict:
    """A room stored before public names: addresses as display names and as ``email``."""
    return {
        "room_code": "ABCDEF",
        "revision": 3,
        "status": "saved_for_later",
        "host_participant_id": "auth-host-1",
        "host_user_id": "auth-host-1",
        "participants": {
            "auth-host-1": {"assigned_team": "Aces", "display_name": HOST_EMAIL, "email": HOST_EMAIL,
                            "user_id": "suite-host-1", "account_user_id": "suite-host-1"},
            "auth-guest-1": {"assigned_team": "Bats", "display_name": GUEST_EMAIL, "email": GUEST_EMAIL,
                             "user_id": "suite-guest-1", "account_user_id": "suite-guest-1",
                             "external_id": "guest.person"},
        },
        "joined_participants": {
            "suite-guest-1": {"user_id": "suite-guest-1", "team_name": "Bats", "display_name": GUEST_EMAIL},
        },
        "resume_reserved_teams": {
            "Aces": {"participant_id": "auth-host-1", "display_name": HOST_EMAIL, "is_commissioner": True},
            "Bats": {"participant_id": "auth-guest-1", "display_name": GUEST_EMAIL, "is_commissioner": False},
        },
        "room": {"status": "saved_for_later", "teams": ["Aces", "Bats"], "config": {"num_teams": 2}},
    }


def _sample_live_room() -> dict:
    pool = pd.DataFrame([
        {"playerID": "p1", "fullName": "Aaron Judge", "Primary Position": "OF"},
        {"playerID": "p2", "fullName": "Juan Soto", "Primary Position": "OF"},
    ])
    return {
        "draft_room_id": "PUBNM1",
        "status": "in_progress",
        "current_pick_index": 0,
        "config": {"num_teams": 2},
        "teams": ["Team 1", "Team 2"],
        "pick_order": [{"Pick": 1, "Round": 1, "Team": "Team 1"}, {"Pick": 2, "Round": 1, "Team": "Team 2"}],
        "draft_board": [{"Pick": 1, "Round": 1, "Team": "Team 1", "Player": ""},
                        {"Pick": 2, "Round": 1, "Team": "Team 2", "Player": ""}],
        "rosters": {"Team 1": [], "Team 2": []},
        "drafted_player_ids": [],
        "pool": pool,
    }


class PublicNameHelperTests(unittest.TestCase):
    def test_public_participant_name_shortens_addresses(self) -> None:
        from draft_room_membership import public_participant_name

        self.assertEqual(public_participant_name(GUEST_EMAIL), "guest.person")
        self.assertEqual(public_participant_name("coakley11"), "coakley11")
        self.assertEqual(public_participant_name("@example.org", fallback="Guest"), "Guest")
        self.assertEqual(public_participant_name("", fallback="auth-guest-1"), "auth-guest-1")

    def test_signed_in_display_name_is_username_or_local_part(self) -> None:
        from draft_room_membership import participant_display_name

        with mock.patch.dict(os.environ, {"SUITE_AUTH_ENABLED": "1"}):
            self.assertEqual(participant_display_name(_session("auth-g", GUEST_EMAIL, "gperson")), "gperson")
            self.assertEqual(participant_display_name(_session("auth-g", GUEST_EMAIL)), "guest.person")


class NewJoinStoresNoAddressTests(unittest.TestCase):
    def test_register_participant_stores_public_name_and_no_email(self) -> None:
        from draft_room_participant_state import register_participant_in_shared_document

        doc = {"room_code": "ABCDEF", "host_participant_id": "auth-host-1", "participants": {}}
        with mock.patch.dict(os.environ, {"SUITE_AUTH_ENABLED": "1"}):
            doc = register_participant_in_shared_document(
                doc, participant_id="auth-guest-1", assigned_team="Bats",
                session=_session("auth-guest-1", GUEST_EMAIL))
        stored = doc["participants"]["auth-guest-1"]
        self.assertNotIn("email", stored)
        self.assertEqual(stored["display_name"], "guest.person")
        self.assertEqual(stored["assigned_team"], "Bats")
        self.assertNotIn("@", json.dumps(doc))

    def test_explicit_address_as_display_name_is_shortened(self) -> None:
        from draft_room_participant_state import register_participant_in_shared_document

        doc = {"room_code": "ABCDEF", "participants": {}}
        doc = register_participant_in_shared_document(
            doc, participant_id="auth-guest-1", assigned_team="Bats",
            display_name=GUEST_EMAIL, email=GUEST_EMAIL, user_id="suite-guest-1")
        self.assertNotIn("@", json.dumps(doc))
        self.assertEqual(doc["participants"]["auth-guest-1"]["user_id"], "suite-guest-1")

    def test_rejoin_removes_address_kept_from_an_older_entry(self) -> None:
        from draft_room_participant_state import register_participant_in_shared_document

        doc = _old_document()
        doc = register_participant_in_shared_document(
            doc, participant_id="auth-guest-1", assigned_team="Bats", display_name="guest.person")
        entry = doc["participants"]["auth-guest-1"]
        self.assertNotIn("email", entry)
        self.assertEqual(entry["assigned_team"], "Bats")
        self.assertEqual(entry["display_name"], "guest.person")

    def test_saved_document_has_no_address(self) -> None:
        from draft_room_shared_state import sanitize_shared_room_document
        from draft_room_supabase_store import document_to_row

        clean = sanitize_shared_room_document(_old_document())
        for meta in clean["participants"].values():
            self.assertNotIn("email", meta)
        self.assertNotIn("@", json.dumps(clean))
        self.assertNotIn("@", json.dumps(document_to_row(_old_document())["shared_room_json"]))


class JoinFlowTests(unittest.TestCase):
    def setUp(self) -> None:
        from draft_room_shared_state import LocalFileSharedRoomStore

        self._tmp = tempfile.TemporaryDirectory()
        self.store = LocalFileSharedRoomStore(root=Path(self._tmp.name))
        self.patches = [
            mock.patch.dict(os.environ, {"SUITE_AUTH_ENABLED": "1"}),
            mock.patch("draft_room_shared_state.get_shared_room_store", return_value=self.store),
            mock.patch("draft_room_membership.shared_room_requires_auth", return_value=False),
        ]
        for p in self.patches:
            p.start()
        self.host = _session("auth-host-1", HOST_EMAIL)
        self.guest = _session("auth-guest-1", GUEST_EMAIL)

    def tearDown(self) -> None:
        for p in reversed(self.patches):
            p.stop()
        self._tmp.cleanup()

    def _create(self) -> str:
        from draft_room_context import create_and_host_shared_room

        code, _doc = create_and_host_shared_room(self.host, _sample_live_room(), store=self.store)
        self.assertTrue(code)
        return code

    def test_joined_room_document_holds_no_address_and_seats_are_unchanged(self) -> None:
        from draft_room_context import join_shared_draft_room
        from draft_room_membership import is_room_host

        code = self._create()
        ok, msg, _ = join_shared_draft_room(self.guest, code, requested_team="Team 2", store=self.store)
        self.assertTrue(ok, msg)
        stored = self.store.load(code)
        raw = (Path(self._tmp.name) / f"{code}.json").read_text(encoding="utf-8")
        self.assertNotIn("@", raw)
        participants = stored["participants"]
        self.assertEqual(participants["auth-host-1"]["assigned_team"], "Team 1")
        self.assertEqual(participants["auth-guest-1"]["assigned_team"], "Team 2")
        self.assertEqual(self.guest.get("draft_room_participant_team"), "Team 2")
        self.assertTrue(is_room_host(self.host, stored))
        self.assertFalse(is_room_host(self.guest, stored))

    def test_failed_join_returns_no_document(self) -> None:
        from draft_room_context import join_shared_draft_room

        code = self._create()
        ok, msg, _ = join_shared_draft_room(self.guest, code, requested_team="Team 2", store=self.store)
        self.assertTrue(ok, msg)
        other = _session("auth-other-1", "other.person@example.org")
        ok, msg, doc = join_shared_draft_room(other, code, requested_team="Team 2", store=self.store)
        self.assertFalse(ok)
        self.assertTrue(msg)
        self.assertIsNone(doc)


class OldRoomsRenderWithoutAddressTests(unittest.TestCase):
    def test_room_header_team_list(self) -> None:
        from live_draft_team_ownership import format_team_ownership_html, team_claim_rows

        doc = _old_document()
        rows = team_claim_rows({}, {"teams": ["Aces", "Bats"]}, document=doc)
        lines = [format_team_ownership_html(r) for r in rows]
        self.assertTrue(lines)
        for line in lines:
            self.assertNotIn("@", line)
        self.assertTrue(any("guest.person" in line for line in lines), lines)
        # Seat ownership is unchanged by the display rule.
        by_team = {r["team"]: r for r in rows}
        self.assertTrue(by_team["Bats"]["claimed"])
        self.assertTrue(by_team["Aces"]["is_host"])
        self.assertFalse(by_team["Bats"]["is_host"])

    def test_resume_lobby_rows(self) -> None:
        from live_draft_resume_lobby import reserved_team_owners, resume_lobby_rows

        doc = _old_document()
        owners = reserved_team_owners(doc)
        self.assertEqual(owners["Bats"]["display_name"], "guest.person")
        self.assertEqual(owners["Bats"]["participant_id"], "auth-guest-1")
        self.assertTrue(owners["Aces"]["is_commissioner"])
        rows = resume_lobby_rows({}, doc)
        self.assertEqual({r["team"] for r in rows}, {"Aces", "Bats"})
        self.assertNotIn("@", json.dumps(rows))
        doc.pop("resume_reserved_teams")
        self.assertNotIn("@", json.dumps(resume_lobby_rows({}, doc)))

    def test_loaded_old_documents_hold_no_address(self) -> None:
        from draft_room_shared_state import LocalFileSharedRoomStore
        from draft_room_supabase_store import row_to_document

        loaded = row_to_document({"room_code": "ABCDEF", "revision": 3, "status": "saved_for_later",
                                  "shared_room_json": _old_document()})
        self.assertNotIn("@", json.dumps(loaded))
        self.assertEqual(loaded["participants"]["auth-guest-1"]["assigned_team"], "Bats")
        self.assertEqual(loaded["participants"]["auth-guest-1"]["user_id"], "suite-guest-1")
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "ABCDEF.json").write_text(json.dumps(_old_document()), encoding="utf-8")
            local = LocalFileSharedRoomStore(root=Path(tmp)).load("ABCDEF")
        self.assertNotIn("@", json.dumps(local))
        self.assertEqual(local["participants"]["auth-host-1"]["assigned_team"], "Aces")


if __name__ == "__main__":
    unittest.main()
