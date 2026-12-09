"""Display time zone preference: resolution order, persistence per account, isolation, and display-only effect."""

from __future__ import annotations

import unittest
from types import SimpleNamespace

import display_timezone_pref as pref
from activity_time import (
    BROWSER_TIMEZONE_KEY,
    USER_TIMEZONE_KEY,
    capture_browser_timezone,
    display_timezone,
    format_display_compact,
    format_display_datetime,
    to_utc,
)

STAMP = "2026-12-09T13:06:00Z"  # 8:06 AM EST / 5:06 AM PST / 1:06 PM UTC


class PreferenceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.store: dict[str, dict] = {}
        pref.install_test_store(self.store)

    def tearDown(self) -> None:
        pref.install_test_store(None)

    def test_default_is_new_york_when_nothing_known(self) -> None:
        self.assertEqual(format_display_datetime(STAMP, {}), "Dec 9, 2026 · 8:06 AM EST")

    def test_browser_zone_used_when_no_preference(self) -> None:
        s: dict = {}
        capture_browser_timezone(SimpleNamespace(context=SimpleNamespace(timezone="America/Los_Angeles")), s)
        self.assertEqual(s[BROWSER_TIMEZONE_KEY], "America/Los_Angeles")
        self.assertEqual(format_display_datetime(STAMP, s), "Dec 9, 2026 · 5:06 AM PST")

    def test_invalid_browser_zone_ignored(self) -> None:
        s: dict = {}
        capture_browser_timezone(SimpleNamespace(context=SimpleNamespace(timezone="Mars/Olympus")), s)
        self.assertNotIn(BROWSER_TIMEZONE_KEY, s)
        capture_browser_timezone(SimpleNamespace(context=SimpleNamespace(timezone=None)), s)
        self.assertEqual(display_timezone(s).key, "America/New_York")

    def test_saved_preference_beats_browser(self) -> None:
        s = {BROWSER_TIMEZONE_KEY: "America/Los_Angeles"}
        self.assertEqual(pref.save_user_timezone(s, "UTC"), "session")
        self.assertEqual(format_display_datetime(STAMP, s), "Dec 9, 2026 · 1:06 PM UTC")
        pref.save_user_timezone(s, pref.AUTOMATIC)
        self.assertNotIn(USER_TIMEZONE_KEY, s)
        self.assertEqual(format_display_datetime(STAMP, s), "Dec 9, 2026 · 5:06 AM PST")

    def test_invalid_preference_is_not_saved(self) -> None:
        s = {"_suite_auth_user_id": "u1"}
        pref.save_user_timezone(s, "Not/AZone")
        self.assertNotIn(USER_TIMEZONE_KEY, s)
        self.assertEqual(self.store["u1"][USER_TIMEZONE_KEY], "")

    def test_signed_in_choice_persists_and_reloads_on_sign_in(self) -> None:
        s = {"_suite_auth_user_id": "u1"}
        pref.ensure_user_timezone_loaded(s)
        self.assertEqual(pref.save_user_timezone(s, "America/Chicago"), "saved")
        fresh = {"_suite_auth_user_id": "u1"}  # a new browser session / device after sign-in
        pref.ensure_user_timezone_loaded(fresh)
        self.assertEqual(fresh[USER_TIMEZONE_KEY], "America/Chicago")
        self.assertEqual(format_display_datetime(STAMP, fresh), "Dec 9, 2026 · 7:06 AM CST")

    def test_account_switch_and_sign_out_do_not_leak(self) -> None:
        self.store["u1"] = {USER_TIMEZONE_KEY: "UTC"}
        s = {"_suite_auth_user_id": "u1"}
        pref.ensure_user_timezone_loaded(s)
        self.assertEqual(s[USER_TIMEZONE_KEY], "UTC")
        s["_suite_auth_user_id"] = "u2"  # another account, nothing saved
        pref.ensure_user_timezone_loaded(s)
        self.assertNotIn(USER_TIMEZONE_KEY, s)
        s["_suite_auth_user_id"] = "u1"
        pref.ensure_user_timezone_loaded(s)
        s.pop("_suite_auth_user_id")  # signed out
        pref.ensure_user_timezone_loaded(s)
        self.assertNotIn(USER_TIMEZONE_KEY, s)

    def test_storage_failure_falls_back_quietly(self) -> None:
        class Broken(dict):
            def get(self, *_a, **_k):
                raise RuntimeError("down")

        pref.install_test_store(Broken())
        s = {"_suite_auth_user_id": "u1", BROWSER_TIMEZONE_KEY: "America/Denver"}
        pref.ensure_user_timezone_loaded(s)
        self.assertEqual(display_timezone(s).key, "America/Denver")
        self.assertFalse(s.get(pref.LOADED_FOR_KEY))  # retried later

    def test_changing_zone_never_changes_the_instant(self) -> None:
        ny, utc = {}, {USER_TIMEZONE_KEY: "UTC"}
        self.assertNotEqual(format_display_datetime(STAMP, ny), format_display_datetime(STAMP, utc))
        self.assertEqual(to_utc(STAMP).isoformat(), "2026-12-09T13:06:00+00:00")

    def test_each_viewer_sees_their_own_zone(self) -> None:
        managers = {
            "ny": {USER_TIMEZONE_KEY: "America/New_York"},
            "chi": {BROWSER_TIMEZONE_KEY: "America/Chicago"},
            "la": {USER_TIMEZONE_KEY: "America/Los_Angeles"},
            "utc": {USER_TIMEZONE_KEY: "UTC"},
        }
        now = "2026-12-09T20:00:00Z"
        got = {k: format_display_compact(STAMP, s, now=now) for k, s in managers.items()}
        self.assertEqual(got, {"ny": "8:06 AM", "chi": "7:06 AM", "la": "5:06 AM", "utc": "1:06 PM"})

    def test_render_shows_selector_and_caption(self) -> None:
        calls: list = []

        class FakeSt:
            def selectbox(self, label, options, **kw):
                calls.append(("select", label, list(options), kw["format_func"](options[0])))

            def caption(self, text):
                calls.append(("caption", text))

        s = {BROWSER_TIMEZONE_KEY: "America/Chicago"}
        pref.render_timezone_preference(FakeSt(), s)
        self.assertEqual(calls[0][1], "Time zone")
        self.assertIn("America/Los_Angeles", calls[0][2])
        self.assertEqual(calls[0][3], "Automatic (from this browser)")
        self.assertIn("America/Chicago (C", calls[1][1])


if __name__ == "__main__":
    unittest.main()
