"""One short basis line for every statistic shown to the user (Phase 3.1, Owner QA S1/S2/S11/S14/S15).

A number on a draft page and a number on a league page can disagree for honest reasons: one is a projection, the other
actual MLB statistics or the league's own earned results. Each comparison therefore names what it is:

    kind        projection | MLB statistics (today's roster) | earned (official league results)
    season      the projected season, the MLB season and "as of" date, or the finalized weeks
    settings    projection window and approach
    population  who it is compared with (league opponents, MLB regulars, the player pool)
    unit        per player or team total
"""
from __future__ import annotations

import functools
import os
from datetime import date
from typing import Any


@functools.lru_cache(maxsize=1)
def projection_season() -> int:
    """The season the draft projections are for: the year after the latest Lahman season in the repo."""
    try:
        from fantasy_position_eligibility import _lahman_latest_season

        latest = _lahman_latest_season(os.path.dirname(os.path.abspath(__file__)))
        return int(latest) + 1 if latest else date.today().year
    except Exception:
        return date.today().year


def stats_season(context: dict[str, Any] | None = None, today: date | None = None) -> int:
    """The MLB season a league's statistics come from: the league calendar's season, else the current season
    (January to March still shows the season just finished)."""
    try:
        from fantasy_season_ledger import get_season_ledger

        cal = (get_season_ledger(context) or {}).get("calendar") or {}
        if cal.get("season"):
            return int(cal["season"])
    except Exception:
        pass
    today = today or date.today()
    return today.year if today.month >= 4 else today.year - 1


def season_started(context: dict[str, Any] | None = None, today: date | None = None) -> bool:
    """True once the league's scoring has started (its calendar), else once the projected season's April arrives."""
    today = today or date.today()
    try:
        from fantasy_season_ledger import get_season_ledger

        start = ((get_season_ledger(context) or {}).get("calendar") or {}).get("scoring_start") or \
            ((get_season_ledger(context) or {}).get("calendar") or {}).get("first_day")
        if start:
            return today >= date.fromisoformat(str(start)[:10])
    except Exception:
        pass
    return today >= date(projection_season(), 4, 1)


def projection_basis(*, window: Any = None, approach: Any = None, population: str = "league opponents",
                     per_player: bool = True, started: bool = False) -> str:
    parts = [f"{projection_season()} projections"]
    if window:
        parts.append(f"{int(window)}-season window")
    if approach:
        parts.append(str(approach))
    parts.append(f"compared with {population}" + (" (per player)" if per_player else " (team totals)"))
    text = " · ".join(parts)
    return ("Pre-season projection (draft-time view) · " + text) if started else text


def mlb_stats_basis(season: int, *, as_of: str = "", roster: str = "full current roster",
                    population: str = "league teams") -> str:
    when = f"{int(season)} MLB statistics" + (f" as of {as_of}" if as_of else "")
    return f"{when} · {roster} · compared with {population} · not the league's official results"


def earned_basis(weeks: list[int] | tuple[int, ...]) -> str:
    if not weeks:
        return "Official league results · no week is final yet"
    return f"Official league results · finalized weeks {', '.join(str(w) for w in weeks)} · starters only"


def draft_projection_basis(session: Any, context: dict[str, Any] | None = None, *, population: str = "league opponents",
                           per_player: bool = True) -> str:
    """The basis line for a draft page's projected comparison, from the settings actually in use."""
    window = approach = None
    try:
        from fantasy_settings_context import effective_fantasy_settings

        eff = effective_fantasy_settings(session)
        window, approach = eff.projection_window, eff.projection_style
    except Exception:
        pass
    return projection_basis(window=window, approach=approach, population=population, per_player=per_player,
                            started=season_started(context))
