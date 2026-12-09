"""One time standard for Baseball Explorer (Music's standard) (user, 2026-12-07): stored in UTC, shown in the account's zone
(America/New_York: EST / EDT by zoneinfo), e.g. "Dec 7, 2026 · 11:18 AM EST"."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

import activity_time as at

NY = ZoneInfo("America/New_York")


@pytest.mark.parametrize("stored,shown", [
    ("2026-12-07T16:18:00Z", "Dec 7, 2026 · 11:18 AM EST"),        # winter
    ("2026-07-04T15:18:00+00:00", "Jul 4, 2026 · 11:18 AM EDT"),        # summer
    ("2026-12-07T05:30:00Z", "Dec 7, 2026 · 12:30 AM EST"),         # just after midnight Eastern
    ("2026-12-08T04:59:00Z", "Dec 7, 2026 · 11:59 PM EST"),         # late night: still the 7th
    ("2026-03-08T06:59:00Z", "Mar 8, 2026 · 1:59 AM EST"),             # spring forward: last EST minute
    ("2026-03-08T07:00:00Z", "Mar 8, 2026 · 3:00 AM EDT"),             # ... the next minute is 3:00 EDT
    ("2026-11-01T05:30:00Z", "Nov 1, 2026 · 1:30 AM EDT"),          # fall back: first 1:30
    ("2026-11-01T06:30:00Z", "Nov 1, 2026 · 1:30 AM EST"),          # ... second 1:30
    ("2006-04-01T12:00:00Z", "Apr 1, 2006 · 7:00 AM EST"),             # historical: before 2007 DST began in April
    ("2006-04-02T12:00:00Z", "Apr 2, 2006 · 8:00 AM EDT"),
])
def test_winter_summer_midnight_dst_and_history(stored, shown):
    assert at.format_display_datetime(stored) == shown


@pytest.mark.parametrize("stored", [
    "2026-12-07T16:18:00.12345+00:00",     # Supabase drops trailing zeros (the old [:26] cut failed: None)
    "2026-12-07T11:18:00.123456-05:00",    # the old cut dropped this offset: five hours off
    "2026-12-07T16:18:00Z",
    "2026-12-07 16:18:00",                 # legacy naive = UTC
    "2026-12-07T16:18:00.1Z",
    1796660280,                            # epoch seconds
    1796660280000,                         # epoch milliseconds
    "1796660280",
])
def test_every_stored_form_reads_as_the_same_instant(stored):
    assert at.format_display_datetime(stored) == "Dec 7, 2026 · 11:18 AM EST"


def test_an_aware_time_is_never_converted_twice():
    eastern = datetime(2026, 12, 7, 11, 18, tzinfo=NY)          # already Eastern
    utc = datetime(2026, 12, 7, 16, 18, tzinfo=timezone.utc)
    naive_utc = datetime(2026, 12, 7, 16, 18)                    # legacy naive = UTC
    for v in (eastern, utc, naive_utc):
        assert at.format_display_datetime(v) == "Dec 7, 2026 · 11:18 AM EST"
    assert at.to_utc(eastern) == utc
    # The stored UTC form round-trips unchanged.
    assert at.normalize_timestamp_iso("2026-12-07T11:18:00-05:00") == "2026-12-07T16:18:00Z"


def test_late_night_activity_lands_on_the_eastern_date():
    assert at.display_date("2026-12-08T03:30:00Z") == date(2026, 12, 7)   # 10:30 PM EST on the 7th
    assert at.display_date("2026-07-05T03:30:00Z") == date(2026, 7, 4)    # 11:30 PM EDT on the 4th
    assert at.display_today(now=datetime(2026, 12, 8, 3, 30, tzinfo=timezone.utc)) == date(2026, 12, 7)
    assert at.display_today(now=datetime(2026, 12, 8, 5, 0, tzinfo=timezone.utc)) == date(2026, 12, 8)


def test_date_clock_and_name_stamp():
    assert at.format_display_date("2026-12-08T03:30:00Z") == "Dec 7, 2026"
    assert at.format_display_date(date(2026, 12, 7)) == "Dec 7, 2026"       # a date is shown as it is
    assert at.format_display_clock("2026-12-07T16:18:05Z") == "11:18 AM EST"
    assert at.format_display_clock("2026-12-07T16:18:05Z", seconds=True) == "11:18:05 AM EST"
    assert at.display_stamp("2026-12-08T03:30:00Z") == "2026-12-07 22:30"
    import re

    assert re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}", at.display_stamp())  # Multitrack's automatic-name shape


def test_unreadable_values_fall_back():
    for v in (None, "", "not a time", True, date(2026, 1, 1)):
        assert at.format_display_datetime(v, fallback="—") == "—"
    assert at.display_date("garbage") is None


def test_the_account_zone_is_the_single_answer_and_falls_back_to_new_york():
    assert at.display_timezone() == NY and at.display_timezone({}) == NY
    assert at.display_timezone({at.USER_TIMEZONE_KEY: "Europe/London"}) == ZoneInfo("Europe/London")
    assert at.display_timezone({"_browser_timezone": "America/Chicago"}) == ZoneInfo("America/Chicago")
    assert at.display_timezone({at.USER_TIMEZONE_KEY: "Not/AZone"}) == NY
    london = {at.USER_TIMEZONE_KEY: "Europe/London"}
    assert at.format_display_datetime("2026-12-07T16:18:00Z", london) == "Dec 7, 2026 · 4:18 PM GMT"


def test_no_fixed_offsets_in_the_standard():
    src = open(at.__file__, encoding="utf-8").read()
    assert "timedelta(hours=-5)" not in src and "timedelta(hours=-4)" not in src
    assert "UTC-5" not in src and "UTC-4" not in src


# ---- Baseball Explorer additions (owner 2026-12-09) --------------------------------------------------------------
def test_owner_example_format():
    assert at.format_display_datetime("2026-12-09T13:06:00Z") == "Dec 9, 2026 · 8:06 AM EST"


def test_preference_then_browser_then_new_york():
    stored = "2026-12-09T13:06:00Z"
    assert at.format_display_datetime(stored, {}) == "Dec 9, 2026 · 8:06 AM EST"
    assert at.format_display_datetime(stored, {"_browser_timezone": "America/Chicago"}) == "Dec 9, 2026 · 7:06 AM CST"
    assert at.format_display_datetime(stored, {"_browser_timezone": "America/Chicago",
                                               "user_timezone": "America/Los_Angeles"}) == "Dec 9, 2026 · 5:06 AM PST"
    assert at.format_display_datetime(stored, {"user_timezone": "Not/AZone"}) == "Dec 9, 2026 · 8:06 AM EST"


def test_compact_chat_times():
    now = "2026-12-09T20:00:00Z"
    assert at.format_display_compact("2026-12-09T13:06:00Z", {}, now=now) == "8:06 AM"
    assert at.format_display_compact("2026-12-08T13:06:00Z", {}, now=now) == "Yesterday · 8:06 AM"
    assert at.format_display_compact("2026-11-01T14:06:00Z", {}, now=now) == "Nov 1 · 9:06 AM"
    assert at.format_display_compact("2025-11-01T14:06:00Z", {}, now=now) == "Nov 1, 2025 · 10:06 AM EDT"
    # 11:30 PM Eastern on the 9th is "today" for a New York viewer but tomorrow in UTC
    assert at.format_display_compact("2026-12-10T04:30:00Z", {}, now="2026-12-10T04:45:00Z") == "11:30 PM"


def test_same_instant_for_every_viewer():
    stored = "2026-07-04T15:18:00Z"
    ny = at.to_display(stored, {})
    la = at.to_display(stored, {"user_timezone": "America/Los_Angeles"})
    assert ny == la  # one instant; only the shown clock differs
    assert at.to_utc(stored) == at.to_utc(at.to_display(stored, {}))  # converting a shown time back is not a 2nd shift


def test_browser_zone_capture_and_zone_label():
    class Ctx:
        timezone = "America/Denver"

    class St:
        context = Ctx()

    s: dict = {}
    at.capture_browser_timezone(St(), s)
    assert s["_browser_timezone"] == "America/Denver"
    Ctx.timezone = "Nonsense/Zone"
    at.capture_browser_timezone(St(), s)
    assert s["_browser_timezone"] == "America/Denver"  # an invalid zone is ignored
    assert at.zone_label({}, now="2026-07-01T00:00:00Z") == "America/New_York (EDT)"
