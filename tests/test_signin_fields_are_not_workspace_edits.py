"""Typing an email and password must not count as workspace work.

QA 2026-12-10: a sign-in restore kept the login form's typed values as "edits made this run", which marked the session as
holding unsaved changes; every sign-in then rewrote the whole account (860 KB for a QA account with saved drafts) and put
the password back into session state. A real edit on the same run must still survive the restore.
"""

from __future__ import annotations

import unittest

from streamlit.testing.v1 import AppTest


def _script() -> None:
    import streamlit as st

    import workspace_merge as wm

    st.text_input("Email", key="suite_auth_login_email")
    st.text_input("Password", type="password", key="suite_auth_login_password")
    st.text_input("New password", type="password", key="suite_auth_recovery_pw1")
    st.text_input("Team name", key="fantasy_team_name")
    st.session_state["_edits_seen"] = sorted(wm.widget_edits_this_run())


class SignInFieldsAreNotWorkspaceEdits(unittest.TestCase):
    def _run(self, **values: str) -> list[str]:
        at = AppTest.from_function(_script, default_timeout=30)
        at.run()
        for key, value in values.items():
            at.text_input(key=key).set_value(value)
        at.run()
        self.assertFalse(at.exception, at.exception)
        return list(at.session_state["_edits_seen"])

    def test_typed_credentials_are_not_edits(self) -> None:
        seen = self._run(suite_auth_login_email="qa@example.com", suite_auth_login_password="not-a-real-password",
                         suite_auth_recovery_pw1="also-not-real")
        self.assertEqual(seen, [])

    def test_a_real_edit_on_the_same_run_is_still_kept(self) -> None:
        seen = self._run(suite_auth_login_email="qa@example.com", suite_auth_login_password="not-a-real-password",
                         fantasy_team_name="Sluggers")
        self.assertEqual(seen, ["fantasy_team_name"])


if __name__ == "__main__":
    unittest.main()
