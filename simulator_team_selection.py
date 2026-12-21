"""Draft Room Simulator "Your Team": the Simulator's own choice, kept apart from account identity.

``room_your_team`` is the Simulator's "Your Team" selectbox key, but it is also the app-wide
canonical team (``global_fantasy_settings_state.GLOBAL_TEAM_KEY``) that account identity sync,
the Active League sync and Live Draft flows rewrite with the official league / live team. A
Simulator choice kept only there was overwritten on the next state apply.

The Simulator's choice therefore lives in ``SIMULATOR_TEAM_KEY``. Only Simulator actions write it
(the "Your Team" selectbox, a Simulator configuration that names its user team, the one-time
adoption of an older saved ``room_your_team``). It is put back into ``room_your_team`` just before
the Simulator selectbox renders, and it is read when the Simulator board is the fantasy context
(Draft Assistant Simulator override). It never feeds league ownership, membership, commissioner
rights or authorization, which keep their own authoritative sources.
"""

from __future__ import annotations

from typing import Any, Iterable

SIMULATOR_TEAM_KEY = "simulator_your_team"
ROOM_TEAM_KEY = "room_your_team"

_MIN_TEAMS = 2
_MAX_TEAMS = 16
_DEFAULT_TEAMS = 2


def _team_count(session: Any) -> int:
    try:
        count = int(session.get("room_team_count") or _DEFAULT_TEAMS)
    except (TypeError, ValueError):
        count = _DEFAULT_TEAMS
    return max(_MIN_TEAMS, min(_MAX_TEAMS, count))


def simulator_team_names(session: Any) -> list[str]:
    """Team names of the Simulator League setup, parsed the way the Simulator page parses them."""
    count = _team_count(session)
    text = session.get("room_team_names")
    if text is None:
        names = ["Daniel"] + [f"Team {i}" for i in range(2, count + 1)]
    else:
        names = [line.strip() for line in str(text).splitlines() if line.strip()]
    if len(names) < count:
        names += [f"Team {i}" for i in range(len(names) + 1, count + 1)]
    return names[:count]


def _clean(team_names: Iterable[Any] | None) -> list[str]:
    return [str(t).strip() for t in (team_names or []) if str(t).strip()]


def known_simulator_teams(session: Any) -> list[str]:
    """Teams on the Simulator board, else the League setup names when present; [] when unknown.

    Off the Simulator page Streamlit may have dropped the setup widgets' keys, so the board comes first.
    """
    try:
        from fantasy_context_source import _board_team_names, _simulator_board_table

        names = _board_team_names(_simulator_board_table(session))
        if names:
            return names
    except Exception:
        pass
    if session.get("room_team_names") is not None:
        return simulator_team_names(session)
    return []


def remember_simulator_team(session: Any, team: Any) -> str:
    """Record the user's Simulator team (a Simulator action, never identity sync)."""
    value = str(team or "").strip()
    if value:
        session[SIMULATOR_TEAM_KEY] = value
    return value


def selected_simulator_team(session: Any, team_names: Iterable[Any] | None = None) -> str:
    """The Simulator's chosen team when it is on the given (or current) Simulator teams; else "".

    Read-only. ``team_names`` may be the board's teams; an empty list means "not known".
    """
    chosen = str(session.get(SIMULATOR_TEAM_KEY) or "").strip()
    if not chosen:
        return ""
    names = _clean(team_names) if team_names is not None else known_simulator_teams(session)
    if names and chosen not in names:
        return ""
    return chosen


def resolve_simulator_team(session: Any, team_names: Iterable[Any]) -> tuple[str, str]:
    """Team the Simulator "Your Team" selectbox shows, and a note when the choice had to change.

    - the stored Simulator choice, when it is still one of ``team_names``;
    - no stored choice yet (older saved state, seeded sessions): ``room_your_team`` when it names a
      Simulator team, else the first Simulator team;
    - the stored choice is no longer in the setup (names or team count changed): the first Simulator
      team, with a note. Never the official league team unless it is itself a Simulator team.

    Keeps ``SIMULATOR_TEAM_KEY`` equal to the returned team.
    """
    names = _clean(team_names)
    if not names:
        return "", ""
    chosen = str(session.get(SIMULATOR_TEAM_KEY) or "").strip()
    if chosen in names:
        return chosen, ""
    if not chosen:
        legacy = str(session.get(ROOM_TEAM_KEY) or "").strip()
        team = legacy if legacy in names else names[0]
        session[SIMULATOR_TEAM_KEY] = team
        return team, ""
    team = names[0]
    session[SIMULATOR_TEAM_KEY] = team
    note = (
        f"Your Simulator team **{chosen}** is no longer in this League setup, "
        f"so the Simulator now uses **{team}**. Choose another team below if you like."
    )
    return team, note


def adopt_saved_simulator_team(session: Any, state: dict[str, Any] | None) -> str:
    """One-time migration on restore: keep an older save's Simulator choice.

    Saves made before ``SIMULATOR_TEAM_KEY`` existed carry the choice only in ``room_your_team``,
    which identity sync rewrites right after the restore. Adopt it first, and only when it names
    one of the restored Simulator teams.
    """
    if not isinstance(state, dict) or str(session.get(SIMULATOR_TEAM_KEY) or "").strip():
        return ""
    names = known_simulator_teams(session)
    if not names:
        return ""
    candidates = [state.get(ROOM_TEAM_KEY)]
    blob = state.get("draft_room_state")
    if isinstance(blob, dict):
        candidates.append(blob.get(ROOM_TEAM_KEY))
    for raw in candidates:
        team = str(raw or "").strip()
        if team and team in names:
            session[SIMULATOR_TEAM_KEY] = team
            return team
    return ""


# ── The Simulator's own League setup ─────────────────────────────────────────────────────────────
#
# Draft Room Simulator League setup lives in widget keys. Streamlit drops a widget's key at the end
# of every run that does not draw that widget, so on any other page the team names, team count and
# rounds vanished: the setup then fell back to its defaults ("Daniel", "Team 2", 2 teams) on the way
# back, the account copy was saved without them, and a refresh or sign-in had nothing to restore.
# ``SIMULATOR_SETUP_KEY`` records the teams the user last set in League setup, so the Active League's
# size (fantasy_settings_context.sync_league_defaults) leaves a user-built setup alone. (Which board
# is current — a Live Draft's or the user's — is simulator_board_history's superseded-Live-Draft rule.)

SIMULATOR_PAGE = "Draft Room Simulator"
SIMULATOR_SETUP_KEY = "simulator_setup_teams"
SETUP_WIDGET_KEYS = ("room_team_names", "room_team_count", "room_rounds")
SETUP_CHOICE_KEYS = ("room_format", "room_window")
SETUP_SHOWN_KEY = "_simulator_setup_fields_shown"


def keep_simulator_setup_off_page(session: Any, active_page: Any) -> None:
    """Keep League setup values through other pages, and send them to the browser again when the fields return.

    Re-storing a widget's value through Session State does both. Off the Simulator it turns the value into a plain
    session value, which Streamlit keeps. When the fields are about to be drawn again (back from another page, or a
    new session after a refresh or sign-in) it makes Streamlit send the value with the new field: without this the
    field is drawn empty although the server holds the names, and the empty value is then sent back and saved over
    them (QA 2026-12-21). Must run before the widgets are created.
    """
    on_page = str(active_page or "") == SIMULATOR_PAGE
    if not on_page:
        session.pop(SETUP_SHOWN_KEY, None)  # the fields are gone: send their values again when they return
    elif session.get(SETUP_SHOWN_KEY):
        return  # the fields are on screen and own their values
    for key in SETUP_WIDGET_KEYS + (SETUP_CHOICE_KEYS if on_page else ()):
        if key in session:
            session[key] = session[key]


def mark_simulator_setup_shown(session: Any) -> None:
    """Called once the League setup fields have been created."""
    session[SETUP_SHOWN_KEY] = True


def _typed_names(session: Any) -> list[str]:
    return [line.strip() for line in str(session.get("room_team_names") or "").splitlines() if line.strip()]


def remember_simulator_setup(session: Any) -> list[str]:
    """The user changed League setup on the Simulator (a Simulator action, never a sync).

    Blank team names are not a setup: they would record the "Team 1".."Team N" fill-ins over the
    names the user typed (QA 2026-12-13 found exactly that in the account copy), so the record is
    left as it is until names are present.
    """
    if not _typed_names(session):
        return _clean(session.get(SIMULATOR_SETUP_KEY) or [])
    teams = simulator_team_names(session)
    session[SIMULATOR_SETUP_KEY] = list(teams)
    return teams


def restore_blank_setup_names(session: Any) -> bool:
    """Before League setup renders: blank or missing team names come back from the recorded setup.

    The account copy and every restore path carry ``room_team_names``; when it nevertheless arrives
    blank (QA 2026-12-13: '' after a refresh, so Your Team fell to "Team 1"), the teams the user last
    set are used instead of "Team 1".."Team N". The team count is left as it is (its widget has rendered).
    """
    if _typed_names(session):
        return False
    recorded = _clean(session.get(SIMULATOR_SETUP_KEY) or [])
    if not recorded:
        return False
    session["room_team_names"] = "\n".join(recorded)
    return True


def user_simulator_setup(session: Any) -> list[str]:
    """Teams of the League setup the user built, while that setup is still the Simulator's; else []."""
    marked = _clean(session.get(SIMULATOR_SETUP_KEY) or [])
    if not marked or session.get("room_team_names") is None:
        return []
    return marked if simulator_team_names(session) == marked else []
