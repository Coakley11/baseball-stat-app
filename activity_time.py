"""
UTC-normalized activity timestamps and user-local display formatting.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from typing import Any
from zoneinfo import ZoneInfo

# ONE time standard (Music Practice Coach 2026-12-07, adopted by Baseball Explorer 2026-12-09): everything is stored,
# synced, ordered and compared in UTC; only what a person reads is shown in the user's own time zone —
# their saved preference, else the browser's zone, else America/New_York (EST / EDT by zoneinfo, never a fixed -4 / -5).
# Use the display_* / format_display_* helpers below; never format a stored timestamp directly.
# League scheduling (waiver processing, draft start) uses the LEAGUE's zone, never a viewer's; timers use server time.
DEFAULT_TIMEZONE_NAME = "America/New_York"
# The account's zone, when it has its own (the same on phone and computer: it belongs to the account, not the
# device). Read from the session only -- no cloud read here; the account hydration puts it there.
USER_TIMEZONE_KEY = "user_timezone"
# The browser's zone for this session (st.context.timezone), captured once per run by capture_browser_timezone().
BROWSER_TIMEZONE_KEY = "_browser_timezone"
DISPLAY_TIMEZONE = ZoneInfo(DEFAULT_TIMEZONE_NAME)
# Naive ISO strings from legacy writers are treated as UTC.
_LEGACY_NAIVE_IS_UTC = True


def utc_now_iso() -> str:
    """Return current UTC time as ISO-8601 with ``Z`` suffix."""
    return (
        datetime.now(timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


def normalize_timestamp_iso(ts: str | None) -> str:
    """Normalize any supported timestamp string to UTC ISO with ``Z``."""
    dt = parse_activity_timestamp(ts)
    if dt is None:
        return ""
    return utc_iso_from_datetime(dt)


def utc_iso_from_datetime(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    else:
        dt = dt.astimezone(timezone.utc)
    return dt.replace(microsecond=0).isoformat().replace("+00:00", "Z")


_ISO_FRACTION = re.compile(r"(\d{2}:\d{2}:\d{2})\.(\d+)")


def parse_activity_timestamp(ts: str | None) -> datetime | None:
    """
    Parse activity event timestamps to timezone-aware UTC.

    Supports ``Z``, numeric offsets, any number of fractional-second digits (Supabase drops trailing zeros:
    ``…:00.12345+00:00``) and legacy naive ISO strings (read as UTC). The old ``text[:26]`` cut lost the offset of
    ``…:00.123456-05:00`` (read as UTC: five hours off) and failed on ``…:00.12345+00:00`` (2026-12-07 audit).
    """
    raw = str(ts or "").strip()
    if not raw:
        return None
    text = raw.replace("Z", "+00:00").replace("z", "+00:00")
    # Exactly six fraction digits, whatever the writer sent; the offset after it is kept.
    text = _ISO_FRACTION.sub(lambda m: f"{m.group(1)}.{(m.group(2) + '000000')[:6]}", text, count=1)
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        if _LEGACY_NAIVE_IS_UTC:
            dt = dt.replace(tzinfo=timezone.utc)
        else:
            dt = dt.astimezone().replace(tzinfo=timezone.utc)
    else:
        dt = dt.astimezone(timezone.utc)
    return dt


def get_display_timezone() -> timezone:
    """Eastern Time for user-facing activity and Practice Analysis labels."""
    return DISPLAY_TIMEZONE  # type: ignore[return-value]


def format_eastern_time_label(dt: datetime) -> str:
    """Kept for older callers: the one display format -- e.g. 'June 29, 2026, 9:28 AM EDT'."""
    return format_display_datetime(dt)


def to_display_local(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(get_display_timezone())


def format_relative_time(dt: datetime, *, now: datetime | None = None) -> str:
    """
    Human-readable relative time in the user's local timezone.

    Just now · N min ago · N hour(s) ago · Yesterday · absolute date
    """
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    if now is None:
        now = datetime.now(timezone.utc)
    elif now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)

    local_dt = to_display_local(dt)
    local_now = to_display_local(now)
    delta = local_now - local_dt
    seconds = max(0, int(delta.total_seconds()))

    if seconds < 60:
        return "Just now"
    if seconds < 3600:
        mins = max(1, seconds // 60)
        return f"{mins} min ago" if mins == 1 else f"{mins} min ago"
    if seconds < 86400 and local_dt.date() == local_now.date():
        hours = max(1, seconds // 3600)
        return "1 hour ago" if hours == 1 else f"{hours} hours ago"
    if local_dt.date() == local_now.date() - timedelta(days=1):
        return "Yesterday"
    return local_dt.strftime("%b %d · %I:%M %p").replace(" 0", " ")


def format_activity_display_time(ts: str | None, *, now: datetime | None = None) -> str:
    """Format a stored timestamp for the activity feed."""
    dt = parse_activity_timestamp(ts)
    if dt is None:
        return str(ts or "")[:16]
    return format_relative_time(dt, now=now)


def sort_key_for_event(event: dict[str, Any]) -> datetime:
    """UTC sort key; invalid/missing timestamps sort oldest."""
    dt = parse_activity_timestamp(str(event.get("timestamp") or ""))
    if dt is None:
        return datetime.min.replace(tzinfo=timezone.utc)
    return dt


# ---- The shared display standard (2026-12-07) ----------------------------------------------------------------------
@lru_cache(maxsize=32)
def _zone(name: str) -> ZoneInfo | None:
    try:
        return ZoneInfo(name)
    except Exception:
        return None


def _current_session() -> Any:
    """The running Streamlit session's state (so display sites needn't pass it), else {} outside a page run."""
    try:
        from streamlit.runtime.scriptrunner import get_script_run_ctx

        if get_script_run_ctx(suppress_warning=True) is None:
            return {}
        import streamlit as st

        return st.session_state
    except Exception:
        return {}


def display_timezone(session: Any = None) -> ZoneInfo:
    """The viewer's display zone: their saved ``user_timezone`` preference when set and valid, else the browser's
    zone (captured each run), else America/New_York."""
    try:
        s = session if session is not None else _current_session()
        for key in (USER_TIMEZONE_KEY, BROWSER_TIMEZONE_KEY):
            name = str((s.get(key) if hasattr(s, "get") else "") or "").strip()
            if name:
                z = _zone(name)
                if z is not None:
                    return z
    except Exception:
        pass
    return DISPLAY_TIMEZONE


def to_utc(value: Any) -> datetime | None:
    """Any stored time as an aware UTC datetime, converted exactly once.

    * aware ``datetime``: the same instant in UTC (never re-read as local);
    * naive ``datetime`` / naive ISO text: legacy writers stored UTC, read as UTC;
    * ``int`` / ``float``: epoch seconds (or milliseconds when larger than 1e12);
    * ISO text with ``Z`` / offsets / any fraction length (:func:`parse_activity_timestamp`).
    A ``date`` alone is not a time: None.
    """
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        try:
            secs = float(value) / (1000.0 if float(value) > 1e12 else 1.0)
            return datetime.fromtimestamp(secs, tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    if isinstance(value, date):
        return None
    text = str(value).strip()
    try:
        if re.fullmatch(r"\d{9,13}(\.\d+)?", text):
            return to_utc(float(text))
    except ValueError:
        return None
    return parse_activity_timestamp(text)


def to_display(value: Any, session: Any = None) -> datetime | None:
    """A stored time in the account's display zone (None when it cannot be read)."""
    dt = to_utc(value)
    return dt.astimezone(display_timezone(session)) if dt is not None else None


def _clock(local: datetime) -> str:
    return f"{local.hour % 12 or 12}:{local.minute:02d} {'AM' if local.hour < 12 else 'PM'}"


def format_display_datetime(value: Any, session: Any = None, *, fallback: str = "") -> str:
    """'Dec 9, 2026 · 8:06 AM EST' (EDT in summer) for a stored time; ``fallback`` when unreadable."""
    local = to_display(value, session)
    if local is None:
        return fallback
    return f"{local.strftime('%b')} {local.day}, {local.year} · {_clock(local)} {local.strftime('%Z')}"


def format_display_compact(value: Any, session: Any = None, *, now: Any = None, fallback: str = "") -> str:
    """Chat-style: '8:06 AM' today, 'Yesterday · 8:06 AM', 'Dec 9 · 8:06 AM' this year, else the full form —
    all in the viewer's zone (the full time is available via format_display_datetime for a tooltip)."""
    local = to_display(value, session)
    if local is None:
        return fallback
    today = display_today(session, now=now)
    if local.date() == today:
        return _clock(local)
    if (today - local.date()).days == 1:
        return f"Yesterday · {_clock(local)}"
    if local.year == today.year:
        return f"{local.strftime('%b')} {local.day} · {_clock(local)}"
    return format_display_datetime(value, session, fallback=fallback)


def zone_label(session: Any = None, *, now: Any = None) -> str:
    """'America/New_York (EST)' — which zone times are shown in (for captions and settings)."""
    z = display_timezone(session)
    base = to_utc(now) if now is not None else datetime.now(timezone.utc)
    return f"{getattr(z, 'key', str(z))} ({base.astimezone(z).strftime('%Z')})"


def capture_browser_timezone(st: Any, session: Any) -> None:
    """Remember the browser's IANA zone for this session (Streamlit's st.context.timezone, when the browser sends it).
    Never overrides the user's saved preference — display_timezone() prefers that."""
    try:
        name = str(getattr(getattr(st, "context", None), "timezone", "") or "").strip()
    except Exception:
        name = ""
    if name and _zone(name) is not None and session.get(BROWSER_TIMEZONE_KEY) != name:
        try:
            session[BROWSER_TIMEZONE_KEY] = name
        except Exception:
            pass


_BARE_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")


def _bare_day(value: Any) -> date | None:
    """A stored calendar day ('2026-12-07', no time) is already a day: never read it as UTC midnight (that would
    show the day before in the Americas)."""
    if isinstance(value, str) and _BARE_DAY.fullmatch(value.strip()):
        try:
            return date.fromisoformat(value.strip())
        except ValueError:
            return None
    return None


def format_display_date(value: Any, session: Any = None, *, fallback: str = "") -> str:
    """'Dec 9, 2026' -- the viewer's calendar date of a stored time (a ``date`` or a bare 'YYYY-MM-DD' day is shown
    as it is)."""
    value = _bare_day(value) or value
    if isinstance(value, date) and not isinstance(value, datetime):
        return f"{value.strftime('%b')} {value.day}, {value.year}"
    local = to_display(value, session)
    if local is None:
        return fallback
    return f"{local.strftime('%b')} {local.day}, {local.year}"


def format_display_clock(value: Any, session: Any = None, *, seconds: bool = False, fallback: str = "") -> str:
    """'11:18 AM EST' (or '11:18:05 AM EST') -- for developer ledgers and same-day lists."""
    local = to_display(value, session)
    if local is None:
        return fallback
    base = _clock(local)
    if seconds:
        base = base.replace(" ", f":{local.second:02d} ", 1)
    return f"{base} {local.strftime('%Z')}"


def display_date(value: Any, session: Any = None) -> date | None:
    """The account's calendar date of a stored time: late-night practice counts on the day it happened there.

    A bare 'YYYY-MM-DD' day is returned as that day."""
    day = _bare_day(value)
    if day is not None:
        return day
    local = to_display(value, session)
    return local.date() if local is not None else None


def display_today(session: Any = None, *, now: datetime | None = None) -> date:
    """Today in the account's zone (never the server's clock, which is UTC on Cloud)."""
    base = to_utc(now) if now is not None else datetime.now(timezone.utc)
    return base.astimezone(display_timezone(session)).date()


def display_stamp(value: Any = None, session: Any = None) -> str:
    """'2026-12-07 11:18' in the account's zone: for generated names (recordings, uploads) and file names --
    sortable, no commas, and the shape Multitrack's automatic-name check already recognises."""
    local = to_display(value if value is not None else datetime.now(timezone.utc), session)
    return local.strftime("%Y-%m-%d %H:%M") if local is not None else ""
