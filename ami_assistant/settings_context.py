"""The fantasy settings AMI should research with: the effective projection window and scoring format.

Owner testing 2026-12-08: the Draft Strategy page showed a 4-season projection window, but AMI recommended Trends
over "the last three seasons", a 3-season Valuation window and candidates from 2023–2025. Every AMI default window
now comes from here.

Source: ``fantasy_settings_context.effective_fantasy_settings`` (the Active League's saved settings, an explicitly
enabled temporary Simulator override, or a Live Draft in progress) when that module is present; otherwise the app's
shared draft settings (``shared_draft_context``) — the same values the draft pages show. Seasons always end at the
latest season **in the app's data** (never the calendar year). Read-only.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

DEFAULT_WINDOW = 3
# The app's documented default hitter point values (Lineup Management's "Points League" defaults,
# fantasy_lineup_scoring.py). Used only when a Points league has no saved point values — and always said so.
DEFAULT_POINTS = {"HR": 4.0, "SB": 2.0, "R": 1.0, "RBI": 1.0, "H": 1.0, "BB": 1.0}
STANDARD_CATEGORIES = {"5x5 roto": ("R", "HR", "RBI", "SB", "AVG"), "4x4 roto": ("R", "HR", "RBI", "SB"),
                       "obp roto": ("R", "HR", "RBI", "SB", "OBP"), "6x6 roto": ("R", "HR", "RBI", "SB", "AVG", "OBP")}


@dataclass(frozen=True)
class AmiSettings:
    window: int = DEFAULT_WINDOW
    source: str = "default"            # official | temporary | live | app | default
    label: str = ""                    # "Robbins League (Active League)"
    league: str = ""
    scoring_format: str = "5x5 Roto"
    is_points: bool = False
    categories: tuple[str, ...] = ("R", "HR", "RBI", "SB", "AVG")
    points: dict[str, float] = field(default_factory=dict)

    @property
    def from_league(self) -> bool:
        return self.source in ("official", "temporary", "live")

    def years(self, latest: int) -> tuple[int, int]:
        return max(1871, int(latest) - self.window + 1), int(latest)

    def window_phrase(self, latest: int) -> str:
        lo, hi = self.years(latest)
        return f"{self.window} seasons ({lo}–{hi})"

    def basis(self) -> str:
        """"Your Robbins League (Active League) uses a 5-season projection window" — why this window."""
        if self.source == "official":
            return f"Your league **{self.league}** uses a **{self.window}-season** projection window"
        if self.source == "temporary":
            return f"Your temporary Simulator mock draft uses a **{self.window}-season** projection window"
        if self.source == "live":
            return f"Your Live Draft uses a **{self.window}-season** projection window"
        if self.source == "app":
            return f"Your draft settings use a **{self.window}-season** projection window"
        return f"I'm using a **{self.window}-season** window"

    @property
    def points_are_default(self) -> bool:
        """A Points league with no saved point values: research uses ``DEFAULT_POINTS`` and says so."""
        return bool(self.is_points and not self.points)

    def research_points(self) -> dict[str, float]:
        """The point values to rank with in a Points league (saved values, else the documented defaults)."""
        if not self.is_points:
            return {}
        return dict(self.points) if self.points else dict(DEFAULT_POINTS)

    def scoring_phrase(self) -> str:
        if self.is_points and not self.points:
            pts = ", ".join(f"{k} {v:g}" for k, v in DEFAULT_POINTS.items())
            return (f"**{self.scoring_format}** scoring — no point values are saved, so I use the app's default "
                    f"hitter values ({pts})")
        if self.is_points:
            pts = ", ".join(f"{k} {v:g}" for k, v in list(self.points.items())[:6])
            return f"**{self.scoring_format}** scoring" + (f" ({pts})" if pts else "")
        return f"**{self.scoring_format}** ({', '.join(self.categories)})" if self.categories else f"**{self.scoring_format}**"


def _norm_window(value: Any) -> int:
    try:
        n = int(float(value))
    except (TypeError, ValueError):
        return DEFAULT_WINDOW
    return n if 1 <= n <= 10 else DEFAULT_WINDOW


def _app_window_set(session: Mapping[str, Any]) -> bool:
    """Has the user's draft setup actually chosen a window? (Not inferred from a research page's own selector.)"""
    blob = session.get("draft_shared_settings") if hasattr(session, "get") else None
    return bool((isinstance(blob, dict) and blob.get("lookback_window")) or session.get("room_window"))


def ami_settings(session: Mapping[str, Any] | None) -> AmiSettings:
    """The effective settings. ``source == "default"`` means nothing chose a window: callers keep their own
    goal-based defaults rather than treating a page's current selector as the user's setting."""
    if not session:
        return AmiSettings()
    out = _ami_settings(session)
    if out.source == "app" and not _app_window_set(session):
        return AmiSettings(window=DEFAULT_WINDOW, source="default", scoring_format=out.scoring_format,
                           is_points=out.is_points, categories=out.categories, points=out.points)
    return out


def _ami_settings(session: Mapping[str, Any]) -> AmiSettings:
    try:
        from fantasy_settings_context import effective_fantasy_settings

        e = effective_fantasy_settings(session)
        source = e.source if e.source != "app" else "app"
        return AmiSettings(window=_norm_window(e.projection_window), source=source, label=e.source_label,
                           league=e.league_name, scoring_format=e.scoring_format, is_points=e.is_points,
                           categories=tuple(e.categories), points=dict(e.points_weights))
    except ImportError:
        pass
    except Exception:
        return AmiSettings()
    try:
        from shared_draft_context import read_canonical_draft_settings

        cur = read_canonical_draft_settings(dict(session) if not isinstance(session, dict) else session)
    except Exception:
        return AmiSettings()
    fmt = str(cur.get("fantasy_format") or "5x5 Roto")
    points = "point" in fmt.lower()
    return AmiSettings(window=_norm_window(cur.get("lookback_window")), source="app", label="Your draft settings",
                       scoring_format=fmt, is_points=points,
                       categories=() if points else STANDARD_CATEGORIES.get(fmt.strip().lower(), ("R", "HR", "RBI", "SB", "AVG")))
