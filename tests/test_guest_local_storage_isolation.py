"""Two signed-out visitors on a misconfigured deployment never share local files.

Sign-in is off while a cloud store is configured, so every visitor is a guest. Each guest
may only touch its own folder or its own private temporary folder. The shared files in
``data/`` (default and owner workspaces, the active-workspace pointer, the device id, the
shared app-state file, shared rooms and pools, diagnostics) are never read or written.
Everything runs against a throw-away data folder and in-memory settings: no network.
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import baseball_persistent_state as bps
import draft_room_shared_state as drs
import draft_strategy_store as dss
import suite_activity_client as sac
import suite_auth
import suite_guest_storage as sgs
import suite_storage_config as ssc
import suite_user
import suite_user_persistence as sup
import suite_workspace as sw
import suite_workspace_registry as reg

STORE = {"supabase_url": "https://cloud-store.example.invalid", "supabase_key": "placeholder"}
OWNER = {"suite_user_id": "daniel", "suite_user_email": "daniel.cohen11@example.com"}
_ENV = ("SUITE_AUTH_ENABLED", "SUITE_SUPABASE_URL", "SUITE_SUPABASE_KEY", "SUITE_SUPABASE_ANON_KEY",
        "SUITE_USER_ID", "SUITE_USER_EMAIL", "SUITE_WORKSPACE_ID", "BASEBALL_WORKSPACE_ID", "BASEBALL_DEVICE_ID",
        "BASEBALL_SHARED_DRAFT_ROOM_BACKEND")
SEEDED = {
    "suite_active_workspace.json": '{"workspace_id": "ariel"}',
    "baseball_device_id.txt": "ownerdevice01",
    "app_state.json": '{"baseball": {"owner_secret": 1}}',
    "workspaces/daniel/baseball_user_state.json": '{"state": {"owner_board": 1}}',
    "baseball_user_state.json": '{"state": {"owner_legacy": 1}}',
    "draft_rooms/OWNER1.json": '{"room_code": "OWNER1"}',
}


class _Q(dict):
    pass


class _St:
    def __init__(self, session):
        self.session_state = session
        self.query_params = _Q()
        self.warnings = []

    def warning(self, text, *a, **k):
        self.warnings.append(str(text))


class GuestLocalStorageIsolation(unittest.TestCase):
    def setUp(self):
        self.data = Path(tempfile.mkdtemp(prefix="guest_iso_"))
        self.addCleanup(shutil.rmtree, self.data, True)
        for rel, text in SEEDED.items():
            p = self.data / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding="utf-8")
        self.seed_snapshot = self.snapshot()
        self.session = {}
        env = {k: v for k, v in os.environ.items() if k not in _ENV}
        for p in (
            mock.patch.dict(os.environ, env, clear=True),
            mock.patch("streamlit.secrets", {"suite_activity": {**STORE, **OWNER}}),
            mock.patch("streamlit.session_state", self.session),
            mock.patch("streamlit.runtime.scriptrunner.get_script_run_ctx", return_value=object()),
            mock.patch.object(sw, "DATA_DIR", self.data),
            mock.patch.object(sw, "_PERSISTED_FILE", self.data / "suite_active_workspace.json"),
            mock.patch.object(sup, "DATA_DIR", self.data),
            mock.patch.object(sup, "_LEGACY_COMBINED_FILE", self.data / "app_state.json"),
            mock.patch.object(bps, "DATA_DIR", self.data),
            mock.patch.object(bps, "_DEVICE_ID_FILE", self.data / "baseball_device_id.txt"),
            mock.patch.object(sac, "LOCAL_FALLBACK_DIR", self.data),
            mock.patch.object(sgs, "_APP_DATA", self.data),
            mock.patch.object(drs, "DATA_DIR", self.data / "draft_rooms"),
            mock.patch.object(drs, "_LOCAL_STORE", None),
            mock.patch.object(reg, "REGISTRY_FILE", self.data / "workspaces" / "_ownership_registry.json"),
            mock.patch.object(reg, "ACTIVE_DIR", self.data / "workspaces" / "_active"),
            mock.patch.object(sgs.tempfile, "gettempdir", return_value=str(self.data / "_tmp")),
        ):
            p.start()
            self.addCleanup(p.stop)
        ssc.reset_cloud_config_cache()
        self.addCleanup(ssc.reset_cloud_config_cache)
        suite_user._resolve_account_user_id_cached.cache_clear()

    def snapshot(self) -> dict[str, str]:
        out = {}
        for p in self.data.rglob("*"):
            rel = p.relative_to(self.data).as_posix()
            if p.is_file() and not rel.startswith("_tmp/") and not rel.startswith("workspaces/guest_") and "__guest_" not in rel:
                out[rel] = p.read_text(encoding="utf-8")
        return out

    def visit(self, session):
        """Switch the active browser session (what Streamlit does between visitors)."""
        return mock.patch("streamlit.session_state", session)

    def activity(self, who: str):
        sup_state = {"board": [f"{who}-pick"], "prefs": {"who": who}}
        sup.save_user_state("baseball", sup_state)  # refused for a guest: never written
        sac.save_local_app_state("baseball", {"who": who})
        sac._fallback_append("baseball", "event", "page", {"workspace_id": "daniel", "who": who}, who)
        bps._get_device_id(_St(self.session_for(who)))
        sgs.probe_dir().joinpath("probe.json").write_text(who, encoding="utf-8")
        drs.get_local_shared_room_store().save({"room_code": f"ROOM{who.upper()}", "owner": who})

    def session_for(self, who):
        return self.sessions[who]

    maxDiff = None

    def test_two_guests_share_nothing_and_touch_no_shared_file(self):
        self.sessions = {"a": {}, "b": {}}
        for who in ("a", "b"):
            with self.visit(self.sessions[who]):
                self.assertTrue(suite_auth.is_anonymous_guest())
                self.activity(who)
        # Shared and owner files are byte-for-byte unchanged and nothing new appeared outside
        # the guests' own folders and private temporary folders.
        self.assertEqual(self.snapshot(), self.seed_snapshot)

        a_ws = suite_auth.guest_workspace_id(self.sessions["a"])
        b_ws = suite_auth.guest_workspace_id(self.sessions["b"])
        self.assertNotEqual(a_ws, b_ws)
        names = {p.name for p in self.data.glob("*__guest_*_activity_fallback.json")}
        self.assertEqual(names, {f"baseball__{a_ws}_activity_fallback.json", f"baseball__{b_ws}_activity_fallback.json"})
        for ws in (a_ws, b_ws):
            self.assertTrue(ws.startswith("guest_") and ws not in ("guest", "guest_unscoped"))

        with self.visit(self.sessions["a"]):
            a_rooms = drs.get_local_shared_room_store().root
            a_ids = {bps._get_device_id(_St(self.sessions["a"]))}
            self.assertTrue(drs.get_local_shared_room_store().exists("ROOMA"))
            self.assertFalse(drs.get_local_shared_room_store().exists("ROOMB"))
            self.assertFalse(drs.get_local_shared_room_store().exists("OWNER1"))
            self.assertEqual(sac.load_local_app_state("baseball"), {})
            self.assertEqual(sup.load_user_state("baseball")[0], {})
        with self.visit(self.sessions["b"]):
            b_rooms = drs.get_local_shared_room_store().root
            self.assertFalse(drs.get_local_shared_room_store().exists("ROOMA"))
            self.assertTrue(drs.get_local_shared_room_store().exists("ROOMB"))
            self.assertNotIn(bps._get_device_id(_St(self.sessions["b"])), a_ids | {"ownerdevice01"})
        self.assertNotEqual(a_rooms, b_rooms)
        for root in (a_rooms, b_rooms):
            self.assertIn("_tmp", root.parts)
        self.assertNotEqual(a_rooms.parent.name, b_rooms.parent.name)

    def test_strategies_and_preferences_are_not_saved_or_listed_for_a_guest(self):
        a, b = {}, {}
        with self.visit(a):
            with self.assertRaises(dss.StrategyError):
                dss.list_strategies(a)
            with self.assertRaises(dss.StrategyError):
                dss.save_strategy(a, "mine")
            self.assertFalse(sup.save_user_state("baseball", {"prefs": {"x": 1}}))
            self.assertFalse(sup.reset_user_state("baseball", workspace_id="daniel"))
            self.assertEqual(sup._load_raw("baseball", "daniel"), ({}, None, None))
        with self.visit(b):
            with self.assertRaises(dss.StrategyError):
                dss.list_strategies(b)
            self.assertEqual(sup._load_raw("baseball"), ({}, None, None))
        self.assertEqual(self.snapshot(), self.seed_snapshot)

    def test_default_and_owner_folders_never_become_a_guest_folder(self):
        s = {}
        with self.visit(s):
            own = suite_auth.guest_workspace_id(s)
            for requested in ("", None, "daniel", "ariel", "guest", "test_user", "default", "guest_other"):
                self.assertEqual(sw.resolve_workspace_id(st=_St(s), explicit=requested or None), own)
                self.assertEqual(sw.workspace_dir(requested), self.data / "workspaces" / own)
            self.assertEqual(sw.load_persisted_workspace_id(session_state=s), own)
            self.assertEqual(sw.normalize_workspace_id(""), "daniel")  # the helper is unchanged; guests never use it
            self.assertFalse(sw.persist_active_workspace_id("daniel", session_state=s) is False)
            self.assertFalse(reg.persist_active_workspace_for_account("daniel", session_state=s))
        self.assertEqual(self.snapshot(), self.seed_snapshot)

    def test_query_parameter_cannot_select_another_folder_or_a_preset(self):
        s = {}
        st = _St(s)
        for wanted in ("daniel", "ariel", "guest", "test_user", "guest_0123456789abcdef", "../daniel"):
            st.query_params = _Q({"suite_workspace": wanted})
            with self.visit(s):
                sw.init_suite_workspace(st)
                own = suite_auth.guest_workspace_id(s)
                self.assertEqual(sw.get_active_workspace_id(st), own, wanted)
                self.assertEqual(sw.workspace_dir(wanted), self.data / "workspaces" / own, wanted)
                self.assertEqual(sw.resolve_workspace_id(st=st, explicit=wanted), own, wanted)
        self.assertEqual(self.snapshot(), self.seed_snapshot)

    def test_token_is_random_and_not_from_the_url(self):
        s1, s2 = {}, {}
        s1["suite_workspace"] = s2["suite_workspace"] = "daniel"
        d1 = sgs.guest_temp_dir(s1)
        d2 = sgs.guest_temp_dir(s2)
        self.assertNotEqual(d1, d2)
        self.assertEqual(d1, sgs.guest_temp_dir(s1))
        self.assertGreaterEqual(len(d1.name), 32)
        self.assertNotIn("daniel", d1.name)

    def test_background_thread_without_session_gets_a_private_folder(self):
        with mock.patch.object(sgs, "_session", return_value=None):
            a = sgs.guest_temp_dir(None)
            b = sgs.guest_temp_dir(None)
        self.assertTrue(a.name.startswith("nosession_"))
        self.assertNotEqual(a, b)

    def test_banner_shows_new_wording_once(self):
        s = {}
        st = _St(s)
        with self.visit(s):
            self.assertTrue(suite_auth.render_cloud_identity_notice(st))
        self.assertEqual(len(st.warnings), 1)
        self.assertEqual(
            st.warnings[0],
            "Cloud saving is off: sign-in is not configured. Work in this tab is temporary and will be "
            "lost when the tab closes or the server restarts.",
        )

    def test_normal_local_run_keeps_shared_files(self):
        # No cloud store: the developer run still uses data/ (guest isolation must not leak in).
        with mock.patch("streamlit.secrets", {"suite_activity": dict(OWNER)}):
            ssc.reset_cloud_config_cache()
            self.assertFalse(sgs.guest_session({}))
            self.assertEqual(sgs.probe_dir({}), self.data / "tb_probe")
            self.assertEqual(sgs.rooms_dir({}), self.data / "draft_rooms")
            self.assertEqual(bps._get_device_id(_St({})), "ownerdevice01")
            ssc.reset_cloud_config_cache()


if __name__ == "__main__":
    unittest.main()


def test_disk_scan_fallback_never_reads_shared_dir_for_guest():
    import json
    import tempfile
    from pathlib import Path
    from unittest.mock import patch

    import draft_room_participant_state as drps

    class _NoRoot:
        pass

    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / "ABCDEF.json").write_text(
            json.dumps({"status": "in_progress", "participants": [{"participant_id": "p1"}]}),
            encoding="utf-8",
        )
        with patch("draft_room_shared_state.get_local_shared_room_store", return_value=_NoRoot()), patch(
            "draft_room_shared_state.shared_room_backend_name", return_value="local_file"
        ), patch("draft_room_shared_state.DATA_DIR", Path(tmp)), patch(
            "suite_guest_storage.guest_session", return_value=True
        ):
            out = drps._reattach_from_local_disk_participant_scan(
                {}, participant_id="p1", authoritative_reattach=lambda *a, **k: "ABCDEF"
            )
    assert out == ""
