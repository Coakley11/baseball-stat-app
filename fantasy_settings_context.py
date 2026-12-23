"""Effective fantasy settings: one answer to "which projection window, scoring format and league setup apply now?".

Owner requirement (2026-12-08): selecting a league as the Active League in Saved Draft Library makes its settings the
defaults throughout Baseball Explorer (Draft Strategy, Draft Assistant, Draft Room Simulator setup, Trends / Trend
Value, Valuation, Sleepers, AMI …). A Simulator override may temporarily replace them; switching it off returns to
the league. The Live Draft Room keeps its own authoritative draft state.

This module does not add another priority chain. *Which* league or board applies comes from
``fantasy_context_source.resolve_fantasy_context_source`` (Live Draft in progress → explicit temporary override →
saved Active League → generic). This module reads that source's **settings** and says where each value came from:

* ``official``  — the Active League's saved configuration (never written here)
* ``temporary`` — an explicitly enabled Simulator (or completed Live Draft) override
* ``live``      — the Live Draft in progress (its room configuration)
* ``app``       — no league value: the app's shared draft settings / defaults

``sync_league_defaults`` copies the official league's window, projection style and format into the app's canonical
draft settings (``shared_draft_context``) once per league switch, so every page that mirrors those settings starts
from the league's values. A page changed afterwards is an independent research-page override; it stays until the
league (or the override state) changes, or the user presses "Use … league settings" (``restore_league_defaults``).
Saved strategies and draft records are never touched.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Mapping, MutableMapping

APPLIED_KEY = "_fantasy_settings_applied_for"     # fingerprint of the league settings last copied to the pages
SOURCE_OFFICIAL, SOURCE_TEMPORARY, SOURCE_LIVE, SOURCE_APP = "official", "temporary", "live", "app"

STANDARD_CATEGORIES = {
    "5x5 roto": ("R", "HR", "RBI", "SB", "AVG"),
    "4x4 roto": ("R", "HR", "RBI", "SB"),
    "obp roto": ("R", "HR", "RBI", "SB", "OBP"),
    "6x6 roto": ("R", "HR", "RBI", "SB", "AVG", "OBP"),
}


@dataclass
class FantasySettings:
    source: str = SOURCE_APP                 # official | temporary | live | app
    source_label: str = "App settings"       # "Robbins League (Active League)", "Simulator mock draft (temporary)"
    league_id: str = ""
    league_name: str = ""
    team_name: str = ""
    projection_window: int = 3
    projection_style: str = "Balanced"
    scoring_format: str = "5x5 Roto"
    scoring_type: str = "roto"               # roto | points
    categories: tuple[str, ...] = ()
    points_weights: dict[str, float] = field(default_factory=dict)
    team_count: int | None = None
    rounds: int | None = None
    roster_slots: dict[str, int] = field(default_factory=dict)
    origin: dict[str, str] = field(default_factory=dict)   # field -> official | temporary | live | app | standard
    official_league_name: str = ""          # the Active League even while a temporary override applies

    @property
    def is_points(self) -> bool:
        return self.scoring_type == "points"

    @property
    def is_temporary(self) -> bool:
        return self.source == SOURCE_TEMPORARY

    def as_dict(self) -> dict[str, Any]:
        out = asdict(self)
        out["categories"] = list(self.categories)
        return out

    def summary(self) -> str:
        """"Robbins League (Active League): 5-season window · Points" — for captions and AMI."""
        fmt = self.scoring_format + (" scoring" if self.is_points else "")
        return f"{self.source_label}: {self.projection_window}-season window · {fmt} · {self.projection_style} projections"


def _int(value: Any) -> int | None:
    try:
        n = int(float(value))
    except (TypeError, ValueError):
        return None
    return n if n > 0 else None


def _scoring_type(fmt: str, explicit: Any = None) -> str:
    text = f"{explicit or ''} {fmt or ''}".lower()
    return "points" if "point" in text else "roto"


def _categories(fmt: str, scoring: Mapping[str, Any]) -> tuple[tuple[str, ...], str]:
    cats = scoring.get("hitter_categories") if isinstance(scoring, Mapping) else None
    if isinstance(cats, (list, tuple)) and cats:
        return tuple(str(c).upper() for c in cats if str(c).strip())[:12], "league"
    std = STANDARD_CATEGORIES.get(str(fmt or "").strip().lower())
    if std:
        return std, "standard"
    return (), ""


def _points(scoring: Mapping[str, Any]) -> dict[str, float]:
    raw = scoring.get("points_weights") if isinstance(scoring, Mapping) else None
    out: dict[str, float] = {}
    if isinstance(raw, Mapping):
        for k, v in raw.items():
            try:
                out[str(k).upper()[:10]] = float(v)
            except (TypeError, ValueError):
                continue
    return out


def _league_display_name(ctx: Mapping[str, Any] | dict[str, Any]) -> str:
    try:
        from fantasy_league_context import league_display_name

        return league_display_name(dict(ctx))
    except ImportError:
        return str(ctx.get("league_name") or ctx.get("display_name") or "").strip()


def _context_values(ctx: Mapping[str, Any]) -> dict[str, Any]:
    """The settings a league context record carries (missing ones are None)."""
    scoring = ctx.get("scoring_settings") if isinstance(ctx.get("scoring_settings"), Mapping) else {}
    roster = ctx.get("roster_settings") if isinstance(ctx.get("roster_settings"), Mapping) else {}
    lineup = roster.get("live_draft_lineup_config") if isinstance(roster.get("live_draft_lineup_config"), Mapping) else {}
    fmt = str(ctx.get("fantasy_format") or scoring.get("scoring_type") or "").strip()
    window = _int(scoring.get("projection_window") if scoring.get("projection_window") is not None
                  else scoring.get("lookback_window"))
    slots = roster.get("roster_slots") if isinstance(roster.get("roster_slots"), Mapping) else {}
    teams = _int(lineup.get("team_count"))
    if teams is None and isinstance(ctx.get("league_rosters"), Mapping):
        teams = len(ctx["league_rosters"]) or None
    return {
        "projection_window": window,
        "projection_style": str(scoring.get("projection_style") or "").strip() or None,
        "scoring_format": fmt or None,
        "scoring_type_raw": scoring.get("scoring_type"),
        "scoring": scoring,
        "team_count": teams,
        "rounds": _int(lineup.get("draft_rounds") or lineup.get("roster_size")),
        "roster_slots": {str(k): int(v) for k, v in slots.items() if _int(v)},
        "league_name": _league_display_name(ctx),
        "league_id": str(ctx.get("league_context_id") or "").strip(),
        "team_name": str(ctx.get("my_team_name") or "").strip(),
    }


LIVE_DRAFT_PAGES = frozenset({"Live Draft Room"})


def _official_context(session: Mapping[str, Any]) -> dict[str, Any] | None:
    try:
        from fantasy_context_source import get_effective_fantasy_context

        ctx = get_effective_fantasy_context(session, respect_source_priority=False)  # type: ignore[arg-type]
    except Exception:
        return None
    return ctx if isinstance(ctx, dict) else None


def effective_fantasy_settings(session: Mapping[str, Any]) -> FantasySettings:
    """The settings that apply now, each with its origin. Read-only: the helpers it calls may create missing stores
    (e.g. an empty league-context store), so they work on a shallow copy — reading settings never writes the session
    (AMI's read-only guarantee; per-file QA 2026-12-09)."""
    from shared_draft_context import read_canonical_draft_settings

    session = dict(session)
    app = read_canonical_draft_settings(session)
    out = FantasySettings(projection_window=int(app.get("lookback_window") or 3),
                          projection_style=str(app.get("projection_style") or "Balanced"),
                          scoring_format=str(app.get("fantasy_format") or "5x5 Roto"))
    out.origin = {"projection_window": SOURCE_APP, "projection_style": SOURCE_APP, "scoring_format": SOURCE_APP}
    official = _official_context(session)
    if official is not None:
        out.official_league_name = _context_values(official)["league_name"]

    kind = ""
    try:
        from fantasy_context_source import (
            SOURCE_ACTIVE_DRAFT,
            SOURCE_LIVE_DRAFT,
            SOURCE_SIMULATOR_BOARD,
            get_effective_fantasy_context,
            resolve_fantasy_context_source,
        )

        src = resolve_fantasy_context_source(session)  # type: ignore[arg-type]
        kind = src.kind
        ctx = get_effective_fantasy_context(session) if kind != "generic" else None  # type: ignore[arg-type]
    except Exception:
        ctx, SOURCE_ACTIVE_DRAFT, SOURCE_LIVE_DRAFT, SOURCE_SIMULATOR_BOARD = None, "active_draft", "live_draft", "simulator_board"

    # A Live Draft in progress sets the settings on the Live Draft page itself; everywhere else the Active League
    # chosen in Saved Draft Library does (cloud QA 2026-12-08: an unfinished Solo draft left running for days
    # overrode the Active League on Draft Strategy, the research pages and AMI).
    if kind == SOURCE_LIVE_DRAFT and official is not None and str(session.get("active_page") or "") not in LIVE_DRAFT_PAGES:
        kind, ctx = SOURCE_ACTIVE_DRAFT, official

    if kind == SOURCE_ACTIVE_DRAFT and isinstance(ctx, dict):
        out.source, origin = SOURCE_OFFICIAL, SOURCE_OFFICIAL
    elif kind == SOURCE_SIMULATOR_BOARD:
        out.source, origin = SOURCE_TEMPORARY, SOURCE_TEMPORARY
    elif kind == SOURCE_LIVE_DRAFT:
        out.source, origin = SOURCE_LIVE, SOURCE_LIVE
    else:
        ctx, origin = None, SOURCE_APP

    if isinstance(ctx, dict):
        v = _context_values(ctx)
        out.league_id, out.league_name, out.team_name = v["league_id"], v["league_name"], v["team_name"]
        if out.source == SOURCE_TEMPORARY:
            # The simulator's own settings are the app's shared settings (its setup writes them).
            v["projection_window"] = v["projection_window"] or out.projection_window
            v["scoring_format"] = v["scoring_format"] or out.scoring_format
            v["team_count"] = v["team_count"] or _int(session.get("room_team_count"))
            v["rounds"] = v["rounds"] or _int(session.get("room_rounds"))
        if v.get("scoring_format"):
            from shared_draft_context import _normalize_format

            v["scoring_format"] = _normalize_format(v["scoring_format"])  # "Points" → the app's "Points League"
        for key in ("projection_window", "projection_style", "scoring_format", "team_count", "rounds"):
            if v.get(key):
                setattr(out, key, v[key])
                out.origin[key] = origin
        if v["roster_slots"]:
            out.roster_slots, out.origin["roster_slots"] = v["roster_slots"], origin
        out.scoring_type = _scoring_type(out.scoring_format, v.get("scoring_type_raw"))
        out.categories, cat_origin = _categories(out.scoring_format, v["scoring"])
        out.origin["categories"] = origin if cat_origin == "league" else cat_origin
        out.points_weights = _points(v["scoring"])
        if out.points_weights:
            out.origin["points_weights"] = origin
    else:
        out.scoring_type = _scoring_type(out.scoring_format)
        out.categories, out.origin["categories"] = _categories(out.scoring_format, {})
        out.team_count = _int(session.get("room_team_count"))
        out.rounds = _int(session.get("room_rounds"))

    if out.source == SOURCE_OFFICIAL:
        out.source_label = f"{out.league_name or 'Active League'} (Active League)"
    elif out.source == SOURCE_TEMPORARY:
        out.source_label = "Simulator mock draft (temporary — not saved to " + (
            f"{out.official_league_name})" if out.official_league_name else "any league)")
    elif out.source == SOURCE_LIVE:
        out.source_label = f"Live Draft in progress ({out.league_name or 'Live Draft'})"
    else:
        out.source_label = "App settings (no Active League)"
    return out


def _fingerprint(s: FantasySettings) -> str:
    # Categories and point values too: an official settings change re-applies the league's defaults (2026-12-08).
    return "|".join(str(x) for x in (s.source, s.league_id, s.projection_window, s.projection_style, s.scoring_format,
                                     s.team_count, s.rounds, ",".join(s.categories),
                                     ",".join(f"{k}:{v:g}" for k, v in sorted(s.points_weights.items()))))


def _applied(session: Mapping[str, Any]) -> str:
    """The league settings fingerprint last copied to the pages. Kept inside the shared settings blob, which the app
    already persists (workspace + cloud), so a refresh, sign-in or restart doesn't re-apply the league over a
    research-page choice the user made on purpose."""
    from shared_draft_context import CANONICAL_SETTINGS_KEY

    blob = session.get(CANONICAL_SETTINGS_KEY)
    if isinstance(blob, dict) and blob.get("applied_league"):
        return str(blob["applied_league"])
    return str(session.get(APPLIED_KEY) or "")


def _mark(session: MutableMapping[str, Any], fp: str) -> None:
    from shared_draft_context import CANONICAL_SETTINGS_KEY

    blob = session.get(CANONICAL_SETTINGS_KEY)
    session[CANONICAL_SETTINGS_KEY] = {**(blob if isinstance(blob, dict) else {}), "applied_league": fp}
    session[APPLIED_KEY] = fp


def sync_league_defaults(session: MutableMapping[str, Any], *, force: bool = False, source_page: str = "") -> bool:
    """Copy the official Active League's settings to the app's shared draft settings once per league switch.

    Only for the official league (a temporary Simulator override uses its own setup; a Live Draft its room). Returns
    True when settings were written. Never writes the league record, strategies or drafts."""
    s = effective_fantasy_settings(session)
    fp = _fingerprint(s)
    if s.source != SOURCE_OFFICIAL:
        if _applied(session) != fp:
            _mark(session, fp)  # coming back to the league later re-applies its values
        return False
    if not force and _applied(session) == fp:
        return False
    from shared_draft_context import write_canonical_draft_settings

    kwargs: dict[str, Any] = {}
    if s.origin.get("projection_window") == SOURCE_OFFICIAL:
        kwargs["lookback_window"] = s.projection_window
    if s.origin.get("projection_style") == SOURCE_OFFICIAL:
        kwargs["projection_style"] = s.projection_style
    if s.origin.get("scoring_format") == SOURCE_OFFICIAL:
        kwargs["fantasy_format"] = s.scoring_format
    if kwargs:
        write_canonical_draft_settings(session, source_page=source_page or "Active League",
                                       reason=f"active league {s.league_name or s.league_id}", **kwargs)
        # Pages that mirror the shared settings (Trend Value, Valuation, Sleepers, Draft Assistant …) pick them up
        # on their next render; analytics lookbacks follow the window too.
        try:
            from shared_draft_context import LOOKBACK_ANALYTICS_ALIASES

            if "lookback_window" in kwargs:
                for alias in LOOKBACK_ANALYTICS_ALIASES:
                    session[alias] = int(kwargs["lookback_window"])
        except ImportError:
            pass
    # The Draft Room Simulator's setup starts from the league's size unless a simulator draft is under way.
    # Not over a League setup the user built on the Simulator (simulator_team_selection).
    if not _simulator_draft_in_progress(session) and not _user_simulator_setup(session):
        if s.origin.get("team_count") == SOURCE_OFFICIAL and s.team_count:
            session["room_team_count"] = int(s.team_count)
        if s.origin.get("rounds") == SOURCE_OFFICIAL and s.rounds:
            session["room_rounds"] = int(s.rounds)
    _mark(session, fp)
    return True


def restore_league_defaults(session: MutableMapping[str, Any], *, source_page: str = "") -> bool:
    """"Use the Active League's settings": re-apply them over any research-page overrides."""
    return sync_league_defaults(session, force=True, source_page=source_page)


def differs_from_league(session: Mapping[str, Any]) -> list[str]:
    """Shared settings that no longer match the official league (page overrides), as readable phrases."""
    s = effective_fantasy_settings(session)
    if s.source != SOURCE_OFFICIAL:
        return []
    from shared_draft_context import read_canonical_draft_settings

    cur = read_canonical_draft_settings(dict(session) if not isinstance(session, dict) else session)
    out = []
    if s.origin.get("projection_window") == SOURCE_OFFICIAL and int(cur.get("lookback_window") or 0) != s.projection_window:
        out.append(f"projection window {cur.get('lookback_window')} (league: {s.projection_window})")
    if s.origin.get("scoring_format") == SOURCE_OFFICIAL and str(cur.get("fantasy_format")) != s.scoring_format:
        out.append(f"format {cur.get('fantasy_format')} (league: {s.scoring_format})")
    if s.origin.get("projection_style") == SOURCE_OFFICIAL:
        from league_official_settings import STYLES, normalize_style

        league_style = normalize_style(s.projection_style)
        # Only an approach the app can apply counts; an unknown stored value was never applied, so it is no override.
        if league_style in STYLES and normalize_style(cur.get("projection_style")) != league_style:
            out.append(f"projection approach {cur.get('projection_style')} (league: {s.projection_style})")
    return out


def _simulator_draft_in_progress(session: Mapping[str, Any]) -> bool:
    """A Draft Room Simulator board with picks: its setup is in use, so the league size isn't pushed into it."""
    try:
        from fantasy_context_source import _simulator_board_pick_count

        return _simulator_board_pick_count(session) > 0  # type: ignore[arg-type]
    except Exception:
        return False


def _user_simulator_setup(session: Mapping[str, Any]) -> bool:
    """The user built the Simulator's League setup themselves: the Active League's size never replaces it."""
    try:
        from simulator_team_selection import user_simulator_setup

        return bool(user_simulator_setup(session))
    except ImportError:
        return False
