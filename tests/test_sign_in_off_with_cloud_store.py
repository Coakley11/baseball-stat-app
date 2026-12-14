"""Sign-in off with a cloud store configured: no admin, no workspace switching, no cloud use.

Without sign-in every visitor used to act as the account named in the settings
(``suite_user_id`` / ``suite_user_email``): admin, the full workspace picker, and that
account's cloud workspace. Now, when a cloud store is configured and sign-in is not enabled
(flag missing, false or mistyped), the cloud store is treated as off for the process and each
visitor gets a private guest workspace. Local runs without a cloud store keep the developer
behaviour, sign-in on is unchanged, and the old single-owner mode needs the exact opt-in
``[suite_activity] allow_shared_owner_identity_without_signin = true``.

Settings are given as in-memory Streamlit secrets with placeholder values; nothing is read
from disk and no request leaves the process.
"""

from __future__ import annotations

import logging
import os
import unittest
from unittest import mock

import suite_auth
import suite_storage_config as ssc
import suite_user
import suite_workspace
import suite_workspace_registry as reg

PLACEHOLDER_STORE = {"supabase_url": "https://cloud-store.example.invalid", "supabase_key": "placeholder"}
OWNER = {"suite_user_id": "daniel", "suite_user_email": "daniel.cohen11@yahoo.com"}
OPT_IN = "allow_shared_owner_identity_without_signin"
_ENV_KEYS = (
    "SUITE_AUTH_ENABLED",
    "SUITE_SUPABASE_URL",
    "SUITE_SUPABASE_KEY",
    "SUITE_SUPABASE_ANON_KEY",
    "SUITE_USER_ID",
    "SUITE_USER_EMAIL",
    "SUITE_USER_DISPLAY_NAME",
    "SUITE_WORKSPACE_ID",
)

# Sign-in flag values that must all count as "not enabled".
FLAG_NOT_ENABLED = {
    "missing": {},
    "false": {"suite_auth_enabled": False},
    "false_text": {"suite_auth_enabled": "false"},
    "zero": {"suite_auth_enabled": "0"},
    "misspelled_value": {"suite_auth_enabled": "ture"},
    "misspelled_key": {"suite_auth_enable": True},
}


class _QP(dict):
    pass


class FakeSt:
    def __init__(self, session=None):
        self.query_params = _QP()
        self.session_state = session if session is not None else {}
        self.warnings: list[str] = []

    def warning(self, text, *a, **k):
        self.warnings.append(str(text))


class _Deployment(unittest.TestCase):
    """Runs each test with the given in-memory settings and a fresh session."""

    def deploy(self, block: dict) -> dict:
        env = {k: v for k, v in os.environ.items() if k not in _ENV_KEYS}
        session: dict = {}
        for p in (
            mock.patch.dict(os.environ, env, clear=True),
            mock.patch("streamlit.secrets", {"suite_activity": dict(block)}),
            mock.patch("streamlit.session_state", session),
        ):
            p.start()
            self.addCleanup(p.stop)
        ssc.reset_cloud_config_cache()
        self.addCleanup(ssc.reset_cloud_config_cache)
        suite_user._resolve_account_user_id_cached.cache_clear()
        self.addCleanup(suite_user._resolve_account_user_id_cached.cache_clear)
        return session

    def old_single_owner_view(self, session: dict) -> dict:
        return {
            "admin": reg.is_admin_user(session_state=session),
            "admin_no_session": reg.is_admin_user(),
            "can_switch": reg.can_switch_workspaces(session_state=session),
            "owned": reg.list_owned_workspace_ids(session_state=session),
            "allowed": suite_auth.allowed_workspaces_for_session(session),
            "external_id": suite_auth.resolve_auth_external_id(session),
            "guest": suite_auth.is_anonymous_guest(session),
            "suite_user_id": suite_user.get_external_user_id(),
            "suite_user_email": suite_user.get_user_email(),
            "workspace": suite_workspace.resolve_workspace_id(st=FakeSt(session)),
        }


class SignInOffWithCloudStore(_Deployment):
    def assert_fails_closed(self, session: dict, label: str) -> None:
        self.assertFalse(reg.is_admin_user(session_state=session), label)
        self.assertFalse(reg.is_admin_user(), label)
        self.assertFalse(reg.is_admin_user(session_state=session, email="daniel.cohen11@yahoo.com"), label)
        self.assertFalse(reg.can_switch_workspaces(session_state=session), label)

        ext = suite_auth.resolve_auth_external_id(session)
        self.assertTrue(ext.startswith("guest_"), (label, ext))
        self.assertEqual(suite_auth.allowed_workspaces_for_session(session), (ext,), label)
        owned = reg.list_owned_workspace_ids(session_state=session)
        self.assertEqual(owned, (ext,), label)
        self.assertEqual(reg.list_owned_workspace_ids(), (), label)
        self.assertFalse(reg.workspace_access_allowed("daniel", session_state=session), label)
        self.assertTrue(suite_auth.is_anonymous_guest(session), label)

        workspace = suite_workspace.resolve_workspace_id(st=FakeSt(session))
        self.assertEqual(workspace, ext, label)
        # No owner account key: neither the configured id/email nor a cloud account row.
        self.assertEqual(suite_user.get_external_user_id(), ext, label)
        self.assertEqual(suite_user.get_user_email(), "", label)
        self.assertEqual(suite_user.get_account_user_id(), "", label)
        self.assertFalse(ssc.cloud_storage_enabled(), label)
        self.assertIsNone(ssc.get_cloud_config(), label)

    def test_flag_missing_false_or_mistyped_fails_closed(self):
        for label, flag in FLAG_NOT_ENABLED.items():
            with self.subTest(flag=label):
                session = self.deploy({**PLACEHOLDER_STORE, **OWNER, **flag})
                self.assertFalse(suite_auth.is_auth_enabled(), label)
                self.assert_fails_closed(session, label)

    def test_store_in_environment_fails_closed(self):
        session = self.deploy(dict(OWNER))
        os.environ["SUITE_SUPABASE_URL"] = PLACEHOLDER_STORE["supabase_url"]
        os.environ["SUITE_SUPABASE_KEY"] = PLACEHOLDER_STORE["supabase_key"]
        ssc.reset_cloud_config_cache()
        self.assert_fails_closed(session, "env")

    def test_auth_disabled_with_cloud_store_is_not_admin(self):
        # Security review proof AuthDisabledFailOpen, inverted: sign-in off, the configured
        # email is an admin's, and a cloud store is configured.
        visitor = self.deploy({**PLACEHOLDER_STORE, **OWNER})
        self.assertFalse(reg.is_admin_user(session_state=visitor))
        self.assertFalse(reg.can_switch_workspaces(session_state=visitor))
        visitor["app_developer_mode"] = True
        visitor["_suite_developer_mode_user"] = True
        self.assertFalse(suite_workspace.can_show_developer_tools(st=FakeSt(visitor)))

    def test_visitors_get_separate_guest_workspaces(self):
        self.deploy({**PLACEHOLDER_STORE, **OWNER})
        a, b = {}, {}
        self.assertNotEqual(suite_auth.resolve_auth_external_id(a), suite_auth.resolve_auth_external_id(b))

    def test_no_cloud_read_write_or_client(self):
        import suite_storage_supabase as store

        self.deploy({**PLACEHOLDER_STORE, **OWNER})
        store.reset_supabase_client_cache()
        sent: list[str] = []

        def _record(_self, method, url, *a, **k):
            sent.append(f"{method} {url}")
            raise AssertionError("no request expected")

        with mock.patch("requests.sessions.Session.request", _record), mock.patch(
            "supabase.create_client", side_effect=AssertionError("no client expected")
        ) as create, mock.patch.object(
            store, "ensure_user_row", side_effect=AssertionError("no account row expected")
        ):
            self.assertFalse(store.ping())
            with self.assertRaises(RuntimeError):
                store._request("GET", "suite_users", params={"select": "id"})
            with self.assertRaises(RuntimeError):
                store.get_supabase_client()
            self.assertEqual(suite_user.get_account_user_id(), "")
            self.assertEqual(suite_user.account_mode(), "local")
            self.assertTrue(suite_user._resolve_account_user_id_cached("daniel", "x").startswith("local:"))
            create.assert_not_called()
        self.assertEqual(sent, [])

    def test_notice_and_one_log_line(self):
        session = self.deploy({**PLACEHOLDER_STORE, **OWNER})
        st = FakeSt(session)
        with mock.patch.object(ssc, "_logged_states", set()), self.assertLogs(
            "suite_storage_config", level="WARNING"
        ) as logs:
            for _ in range(5):
                ssc.cloud_identity_misconfigured()
            self.assertTrue(suite_auth.render_cloud_identity_notice(st))
        self.assertEqual(st.warnings, [ssc.CLOUD_IDENTITY_NOTICE])
        self.assertEqual(
            ssc.CLOUD_IDENTITY_NOTICE, "Cloud saving is off: sign-in is not configured for this deployment."
        )
        self.assertEqual(len(logs.records), 1)
        self.assertNotIn(PLACEHOLDER_STORE["supabase_url"], logs.output[0])

    def test_failed_store_check_counts_as_configured(self):
        session = self.deploy(dict(OWNER))  # no store in the settings, but the check fails
        with mock.patch.object(ssc, "_from_streamlit_secrets", side_effect=RuntimeError("unreadable")):
            ssc.reset_cloud_config_cache()
            self.assertFalse(reg.is_admin_user(session_state=session))
            self.assertFalse(reg.is_admin_user())
            self.assertFalse(reg.can_switch_workspaces(session_state=session))
            self.assertTrue(suite_auth.resolve_auth_external_id(session).startswith("guest_"))
            self.assertFalse(ssc.cloud_storage_enabled())


class SharedOwnerOptIn(_Deployment):
    # What the single-owner mode gave every visitor before this change (no cloud store needed
    # to see it: the cloud store does not change these answers).
    OLD = {
        "admin": True,
        "admin_no_session": True,
        "can_switch": True,
        "owned": ("daniel", "ariel", "guest", "test_user"),
        "allowed": ("daniel", "ariel", "guest", "test_user"),
        "external_id": "daniel",
        "guest": False,
        "suite_user_id": "daniel",
        "suite_user_email": "daniel.cohen11@yahoo.com",
        "workspace": "daniel",
    }

    def test_opt_in_restores_single_owner_mode(self):
        session = self.deploy({**PLACEHOLDER_STORE, **OWNER, OPT_IN: True})
        with mock.patch("suite_workspace._PERSISTED_FILE", suite_workspace._PERSISTED_FILE.with_name("_absent_.json")):
            self.assertEqual(self.old_single_owner_view(session), self.OLD)
        self.assertTrue(ssc.cloud_storage_enabled())
        self.assertFalse(suite_auth.render_cloud_identity_notice(FakeSt(session)))

    def test_opt_in_is_logged(self):
        self.deploy({**PLACEHOLDER_STORE, **OWNER, OPT_IN: True})
        with mock.patch.object(ssc, "_logged_states", set()), self.assertLogs(
            "suite_storage_config", level="WARNING"
        ) as logs:
            ssc.cloud_identity_misconfigured()
            ssc.cloud_identity_misconfigured()
        self.assertEqual(len(logs.records), 1)
        self.assertIn("SHARED OWNER MODE", logs.output[0])

    def test_misspelled_or_non_boolean_opt_in_is_ignored(self):
        for label, extra in {
            "misspelled": {"allow_shared_owner_identity_without_sign_in": True},
            "text_true": {OPT_IN: "true"},
            "one": {OPT_IN: 1},
            "false": {OPT_IN: False},
        }.items():
            with self.subTest(opt_in=label):
                session = self.deploy({**PLACEHOLDER_STORE, **OWNER, **extra})
                self.assertFalse(reg.is_admin_user(session_state=session), label)
                self.assertFalse(reg.can_switch_workspaces(session_state=session), label)
                self.assertTrue(suite_auth.resolve_auth_external_id(session).startswith("guest_"), label)
                self.assertFalse(ssc.cloud_storage_enabled(), label)


class LocalRunWithoutCloudStore(_Deployment):
    def test_local_developer_mode_unchanged(self):
        session = self.deploy(dict(OWNER))
        with mock.patch("suite_workspace._PERSISTED_FILE", suite_workspace._PERSISTED_FILE.with_name("_absent_.json")):
            self.assertEqual(self.old_single_owner_view(session), SharedOwnerOptIn.OLD)
        self.assertFalse(ssc.cloud_storage_enabled())
        st = FakeSt(session)
        self.assertFalse(suite_auth.render_cloud_identity_notice(st))
        self.assertEqual(st.warnings, [])

    def test_local_non_admin_settings_stay_non_admin(self):
        session = self.deploy({"suite_user_id": "ariel", "suite_user_email": "ariel@example.com"})
        self.assertFalse(reg.is_admin_user(session_state=session))
        self.assertTrue(reg.can_switch_workspaces(session_state=session))


class _Users:
    EXISTING = {"daniel": "daniel.cohen11@yahoo.com", "coakley11": "coakley11@aol.com"}

    def __init__(self):
        self.rows = {k: (f"uuid-{k}", v) for k, v in self.EXISTING.items()}

    def find(self, *, external_id="", email=""):
        out = []
        for ext, (uid, mail) in self.rows.items():
            if (external_id and ext == external_id) or (email and not external_id and mail.lower() == email.lower()):
                out.append({"id": uid, "external_id": ext, "email": mail})
        return out

    def ensure(self, ext, *, email="", display_name=""):
        self.rows.setdefault(ext, (f"uuid-{ext}", email))
        return self.rows[ext][0]


class SignInOn(_Deployment):
    def setUp(self):
        self.session = self.deploy({**PLACEHOLDER_STORE, **OWNER, "suite_auth_enabled": True})
        users = _Users()
        for p in (
            mock.patch("suite_storage_supabase.find_user_rows", side_effect=users.find),
            mock.patch("suite_storage_supabase.ensure_user_row", side_effect=users.ensure),
            mock.patch("suite_storage_supabase._request", side_effect=AssertionError("network")),
            mock.patch("suite_auth._configured_profile_emails", return_value={}),
        ):
            p.start()
            self.addCleanup(p.stop)

    def sign_in(self, email, uid):
        s: dict = {}
        suite_auth._apply_authenticated_user(
            s, {"id": uid, "email": email}, tokens={"access_token": "a", "refresh_token": "r"}
        )
        return s

    def test_cloud_store_stays_on_and_no_notice(self):
        self.assertTrue(suite_auth.is_auth_enabled())
        self.assertTrue(ssc.cloud_storage_enabled())
        self.assertFalse(ssc.cloud_identity_misconfigured())
        self.assertFalse(suite_auth.render_cloud_identity_notice(FakeSt(self.session)))

    def test_admin_only_by_existing_rule(self):
        admin = self.sign_in("coakley11@aol.com", "auth-coakley")
        self.assertTrue(reg.is_admin_user(session_state=admin))
        self.assertTrue(reg.can_switch_workspaces(session_state=admin))
        member = self.sign_in("member@example.com", "auth-member")
        self.assertFalse(reg.is_admin_user(session_state=member))
        self.assertFalse(reg.can_switch_workspaces(session_state=member))
        lookalike = self.sign_in("coakley11@example.com", "auth-lookalike")
        self.assertFalse(reg.is_admin_user(session_state=lookalike))

    def test_signed_out_visitor_is_a_guest(self):
        visitor: dict = {}
        self.assertTrue(suite_auth.is_anonymous_guest(visitor))
        self.assertFalse(reg.is_admin_user(session_state=visitor))
        self.assertFalse(reg.can_switch_workspaces(session_state=visitor))
        self.assertTrue(suite_workspace.resolve_workspace_id(st=FakeSt(visitor)).startswith("guest_"))


if __name__ == "__main__":
    unittest.main()
