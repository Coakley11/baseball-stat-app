"""How a fantasy team's projected categories compare with the teams it plays against.

Counting categories are compared per player, so a team with fewer picks is not called weak for having fewer players;
rate categories (AVG, OBP, SLG, OPS, ERA, WHIP) are weighted by playing time. A category is a strength or a weakness only
when the difference from the other teams' average is large enough to matter; otherwise it is about even.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Mapping

import pandas as pd

WEAK, EVEN, STRONG = "weak", "even", "strong"
PRIORITY = {WEAK: "High", EVEN: "Medium", STRONG: "Low"}
RATE_GAP = {"AVG": 0.03, "BA": 0.03, "OBP": 0.025, "SLG": 0.035, "OPS": 0.03, "ERA": 0.05, "WHIP": 0.03}
COUNT_GAP = 0.08
EARLY = 3  # fewer players than this on the team: an early reading


@dataclass(frozen=True)
class Standing:
    label: str
    mine: float
    others: float       # average of the other teams
    place: int          # 1 = best
    teams: int
    level: str

    @property
    def rate(self) -> bool:
        return self.label.upper() in RATE_GAP

    def value(self, v: float) -> str:
        if not self.rate:
            return f"{v:.1f}"
        text = f"{v:.3f}" if self.label.upper() not in {"ERA", "WHIP"} else f"{v:.2f}"
        return text[1:] if text.startswith("0.") else text

    @property
    def sentence(self) -> str:
        per = "" if self.rate else " per player"
        return (f"{self.label} {self.value(self.mine)}{per} (other team{'s' if self.teams > 2 else ''} "
                f"{self.value(self.others)}; {self.place} of {self.teams})")


def split_teams(board: pd.DataFrame | None, pool: pd.DataFrame | None, my_team: str, *, name_col: str = "fullName",
                ) -> tuple[pd.DataFrame, dict[str, pd.DataFrame]]:
    """(my players, {other team: players}) with their projections from the pool. Matched by MLB id when both have it, else name."""
    if board is None or pool is None or board.empty or pool.empty or "Team" not in board or "Player" not in board:
        return pd.DataFrame(), {}
    work = pool.drop_duplicates(subset=[name_col])
    names = work[name_col].astype(str).str.strip()
    out = {}
    for team, rows in board.groupby(board["Team"].astype(str).str.strip()):
        wanted = set(rows["Player"].dropna().astype(str).str.strip())
        out[str(team)] = work[names.isin(wanted)]
    mine = out.pop(str(my_team).strip(), pd.DataFrame())
    return mine, {t: f for t, f in out.items() if t and not f.empty}


def _team_value(frame: pd.DataFrame, label: str) -> float | None:
    from draft_assistant_ranking import _roster_rate, category_column

    col = category_column(frame, label)
    if col is None:
        return None
    vals = pd.to_numeric(frame[col], errors="coerce")
    if not vals.notna().any():
        return None
    return _roster_rate(frame, col, label, 0.0) if label.upper() in RATE_GAP else float(vals.fillna(0).mean())


def standings(mine: pd.DataFrame | None, rivals: Mapping[str, pd.DataFrame] | None, labels: Iterable[str]) -> list[Standing]:
    """One entry per category that can be compared; empty without players on both sides."""
    from draft_assistant_ranking import category_is_lower_better

    if mine is None or mine.empty or not rivals:
        return []
    out = []
    for label in labels:
        me = _team_value(mine, label)
        them = [v for v in (_team_value(f, label) for f in rivals.values()) if v is not None]
        if me is None or not them:
            continue
        avg = sum(them) / len(them)
        lower = category_is_lower_better(label)
        edge = (me - avg) / abs(avg) if avg else (1.0 if me > 0 else 0.0)
        edge = -edge if lower else edge
        gap = RATE_GAP.get(str(label).upper(), COUNT_GAP)
        out.append(Standing(str(label), me, avg, 1 + sum(1 for v in them if (v < me if lower else v > me)), len(them) + 1,
                            WEAK if edge <= -gap else STRONG if edge >= gap else EVEN))
    return out


def points_per_player(frame: pd.DataFrame, weights: Mapping[str, float]) -> float | None:
    """Projected points per player under the league's own points settings."""
    from draft_assistant_ranking import category_column

    total, used = 0.0, False
    for stat, w in weights.items():
        col = category_column(frame, stat)
        if col is not None and str(stat).upper() not in RATE_GAP:
            total += float(pd.to_numeric(frame[col], errors="coerce").fillna(0).mean()) * float(w)
            used = True
    return total if used else None


def summary_lines(rows: list[Standing], *, players: int) -> list[str]:
    """Weaknesses first, then strengths, then what is even. Markdown."""
    by = {lv: [r for r in rows if r.level == lv] for lv in (WEAK, STRONG, EVEN)}
    out = []
    if by[WEAK]:
        out.append("🔻 **Weaker than the other teams:** " + " · ".join(r.sentence for r in by[WEAK]))
    if by[STRONG]:
        out.append("✅ **Stronger:** " + " · ".join(r.sentence for r in by[STRONG]))
    if by[EVEN]:
        out.append("➖ **About even:** " + ", ".join(r.label for r in by[EVEN]))
    if out and players < EARLY:
        out.append(f"_An early reading: your team has {players} player{'s' if players != 1 else ''}._")
    return out


def team_board(context: Mapping[str, Any] | None) -> pd.DataFrame:
    """Team/Player rows of a league context (official league, Live Draft or Simulator)."""
    from draft_assistant_board import board_from_league_context

    return board_from_league_context(dict(context)) if context else pd.DataFrame()
