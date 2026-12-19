"""The REAL streamlit_app.py with a cloud store configured and sign-in off.

The app starts (no refusal), shows the one-line notice, makes no request to the configured
cloud store and gives the visitor a private guest workspace. The store address is a
placeholder that cannot resolve. Boots the whole app once (~1-2 min).
"""

from __future__ import annotations

import os
import unittest
from pathlib import Path
from unittest import mock

from streamlit.testing.v1 import AppTest

import suite_storage_config as ssc

ROOT = Path(__file__).resolve().parents[1]
STORE_HOST = "cloud-store.example.invalid"


class SignInOffNoticeRealAppTests(unittest.TestCase):
    def test_notice_renders_and_cloud_store_is_not_used(self) -> None:
        sent: list[str] = []
        real_request = __import__("requests").sessions.Session.request

        def _guard(session, method, url, *a, **k):
            if STORE_HOST in str(url):
                sent.append(f"{method} {url}")
                raise ConnectionError("cloud store must not be used")
            return real_request(session, method, url, *a, **k)

        env = {
            k: v
            for k, v in os.environ.items()
            if k
            not in ("SUITE_AUTH_ENABLED", "SUITE_SUPABASE_URL", "SUITE_SUPABASE_KEY", "SUITE_USER_ID", "SUITE_USER_EMAIL")
        }
        cwd = os.getcwd()
        os.chdir(ROOT)
        try:
            with mock.patch.dict(os.environ, env, clear=True), mock.patch(
                "requests.sessions.Session.request", _guard
            ), mock.patch("supabase.create_client", side_effect=AssertionError("no client expected")):
                ssc.reset_cloud_config_cache()
                at = AppTest.from_file(str(ROOT / "streamlit_app.py"), default_timeout=600)
                at.secrets["suite_activity"] = {
                    "supabase_url": f"https://{STORE_HOST}",
                    "supabase_key": "placeholder",
                    "suite_user_id": "daniel",
                    "suite_user_email": "daniel.cohen11@example.com",
                }
                at.run()
            self.assertFalse(at.exception, [str(e.value)[:200] for e in at.exception])
            warnings = [w.value for w in at.warning]
            self.assertIn(ssc.CLOUD_IDENTITY_NOTICE, warnings)
            self.assertEqual(warnings.count(ssc.CLOUD_IDENTITY_NOTICE), 1)
            self.assertEqual(sent, [])
            ws = str(at.session_state["_suite_guest_workspace_id"])
            self.assertTrue(ws.startswith("guest_"), ws)
        finally:
            os.chdir(cwd)
            ssc.reset_cloud_config_cache()


if __name__ == "__main__":
    unittest.main()
