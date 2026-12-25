"""Season calendar setup and scoring-period labels for the Lineup page."""

from __future__ import annotations

import action_icons as _icons

from datetime import date, timedelta
from typing import Any

from fantasy_season_ledger import (
    PERIOD_ACTIVE,
    PERIOD_FINALIZED,
    PERIOD_LOCKED,
    PERIOD_UPCOMING,
    configure_season_calendar,
    get_period,
    get_season_ledger,
    league_today,
    list_periods,
    period_date_label,
    period_status,
)

STATUS_LABELS = {
    PERIOD_UPCOMING: "Upcoming",
    PERIOD_ACTIVE: "In progress",
    PERIOD_LOCKED: "Ended — awaiting finalization",
    PERIOD_FINALIZED: "Final",
}


def period_option_label(context: dict[str, Any] | None, number: int) -> str:
    """'Week 3 · Apr 20 – Apr 26, 2026 · Final' — or 'Week 3' for a legacy league."""
    period = get_period(context, number)
    if not period:
        return f"Week {int(number)}"
    parts = [str(period.get("label") or f"Week {int(number)}"), period_date_label(period)]
    parts.append(STATUS_LABELS.get(period_status(period), ""))
    return " · ".join(p for p in parts if p)


def period_week_options(context: dict[str, Any] | None) -> list[int] | None:
    periods = list_periods(context)
    return [int(p["number"]) for p in periods] if periods else None


def _default_first_day() -> date:
    today = league_today()
    return today - timedelta(days=today.weekday())  # Monday of this week


_CALENDAR_PUBLISH_CHECKED_KEY = "_season_calendar_publish_checked"


def publish_unshared_calendar(session: dict[str, Any], context: dict[str, Any] | None, *, force: bool = False) -> bool:
    """Make sure the shared league record has this commissioner's season calendar (D2, manual acceptance 2026-12-24).

    Calendars created before this fix lived only in the commissioner's copy, so the commissioner's page publishes a
    missing one once per league and session. Uses the existing ledger publish (merge, revision check, write
    authorization), so it never overwrites finalized weeks and does nothing for leagues that are not shared."""
    if not isinstance(context, dict) or not list_periods(context):
        return False
    try:
        from fantasy_league_identity import resolve_canonical_league_id
        from fantasy_shared_league_store import load_shared_league, push_season_ledger_to_shared
    except ImportError:
        return False
    league_id = str(resolve_canonical_league_id(context) or "")
    if not league_id:
        return False
    checked = session.setdefault(_CALENDAR_PUBLISH_CHECKED_KEY, {}) if isinstance(session, dict) else {}
    if not force and isinstance(checked, dict) and checked.get(league_id):
        return False
    try:
        shared = load_shared_league(league_id)
        if not isinstance(shared, dict):
            return False  # not a shared league
        if not force and ((shared.get("season_ledger") or {}).get("periods")):
            if isinstance(checked, dict):
                checked[league_id] = True
            return False
        saved = push_season_ledger_to_shared(session, context)
    except Exception:
        return False
    if isinstance(checked, dict) and saved:
        checked[league_id] = True
    return bool(saved)


def render_season_calendar_setup(
    st: Any, session: dict[str, Any], context: dict[str, Any], *, is_commissioner: bool, panel: Any = None
) -> bool:
    """Commissioner sets the scoring periods once. Returns True when the league has a calendar.

    ``panel``: the page's Commissioner Tools panel; the setup then renders there as a section
    (expanders can't nest) instead of in its own expander."""
    if get_season_ledger(context) and list_periods(context):
        if is_commissioner:
            publish_unshared_calendar(session, context)
        return True
    if not is_commissioner:
        st.info(
            "The commissioner has not set this league's season calendar yet. Lineups still save, "
            "but official weekly results start once the calendar exists."
        )
        return False
    title = "Set the season calendar (official weekly scoring)"
    with (panel if panel is not None else st.expander(title, expanded=False)):
        if panel is not None:
            st.markdown(f"**{title}**")
        st.caption(
            "Official standings add up finalized scoring periods. Each period has fixed dates; "
            "a finalized period never changes, even after later drops or trades."
        )
        # A form: editing the date must not rerun the page (which folded the expander away).
        with st.form("season_calendar_form", border=False):
            first_day = st.date_input("First day of Week 1", value=_default_first_day(), key="season_calendar_first_day")
            count = st.number_input("Number of weeks", min_value=1, max_value=30, value=26, step=1, key="season_calendar_count")
            past_ok = st.checkbox(
                "Week 1 may start before today (scores games already played)",
                value=False,
                key="season_calendar_past_start",
                help="Scoring starts on Week 1's first day: games before it never count. A past first day scores "
                     "games already played, so it must be chosen on purpose.",
            )
            submitted = st.form_submit_button("Create season calendar", type="primary", icon=_icons.CALENDAR)
        if submitted:
            ok, err = configure_season_calendar(context, first_day=first_day, period_count=int(count),
                                                allow_past_start=bool(past_ok))
            if not ok:
                st.error(err)
                return False
            try:
                from fantasy_league_context import upsert_league_context

                upsert_league_context(session, context)
            except Exception:
                pass
            # D2: the calendar is league data every manager reads from the shared record; publish it now, not at the
            # commissioner's first lineup save or finalize.
            publish_unshared_calendar(session, context, force=True)
            try:
                import streamlit as _st
                from baseball_persistent_state import force_save_baseball_state

                force_save_baseball_state(_st, reason="season_calendar_created")
            except Exception:
                pass
            st.rerun()
    return False


def period_editability(
    context: dict[str, Any] | None,
    number: int,
    *,
    lineup_locked: bool,
    is_commissioner: bool,
) -> tuple[bool, str]:
    """(locked, message) for a team's lineup in a scoring period.

    A saved lineup stays locked (existing rule). An unsaved lineup is editable before the
    period starts; after that only the commissioner may set it, marked as set after the lock.
    """
    period = get_period(context, number)
    if not period:
        return lineup_locked, ""
    label = str(period.get("label") or f"Week {int(number)}")
    status = period_status(period)
    if status == PERIOD_FINALIZED:
        return True, f"{label} is final. Its results can no longer change."
    if lineup_locked:
        return True, f"{label} lineup is saved and locked."
    if status == PERIOD_UPCOMING:
        return False, f"Set your {label} lineup before it starts on {period.get('start')}."
    if is_commissioner and status == PERIOD_LOCKED:
        return False, (
            f"{label} has ended. As commissioner you can still correct this lineup before the week is finalized; "
            "the correction needs a reason, which is kept with the week."
        )
    if is_commissioner:
        return False, (
            f"{label} has started. As commissioner you can still set this lineup; "
            "it will be recorded as set after the lock."
        )
    return True, f"{label} has started, so lineups are locked. Ask the commissioner to set a missing lineup."
