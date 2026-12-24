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


def _id_text(value: Any) -> str:
    text = str(value if value is not None else "").strip()
    if not text or text.lower() in ("nan", "none", "<na>"):
        return ""
    return text[:-2] if text.endswith(".0") else text


def split_teams_detail(board: pd.DataFrame | None, pool: pd.DataFrame | None, my_team: str, *,
                       name_col: str = "fullName") -> tuple[pd.DataFrame, dict[str, pd.DataFrame], dict[str, list[str]]]:
    """(my players, {other team: players}, {team: board players with no projection}).

    Phase 3.2: a board player is matched by MLB id, then by playerID, then by a name only one pool player has (the two
    Max Muncys are told apart by id, never merged by name). A player who cannot be matched is listed, not dropped
    silently and not counted as 0."""
    empty: tuple[pd.DataFrame, dict[str, pd.DataFrame], dict[str, list[str]]] = (pd.DataFrame(), {}, {})
    if board is None or pool is None or board.empty or pool.empty or "Team" not in board or "Player" not in board:
        return empty
    from player_name_normalization import normalize_player_name_for_merge

    work = pool.reset_index(drop=True)
    by_mlbam: dict[str, int] = {}
    by_pid: dict[str, int] = {}
    if "MLBAM ID" in work.columns:
        for i, v in enumerate(work["MLBAM ID"]):
            if _id_text(v):
                by_mlbam.setdefault(_id_text(v), i)
    if "playerID" in work.columns:
        for i, v in enumerate(work["playerID"]):
            if _id_text(v) and not _id_text(v).isdigit():
                by_pid.setdefault(_id_text(v), i)
    keys = work[name_col].astype(str).map(normalize_player_name_for_merge) if name_col in work.columns else pd.Series([], dtype=str)
    counts = keys.value_counts()
    by_key = {k: i for i, k in enumerate(keys) if k and int(counts.get(k, 0)) == 1}
    out: dict[str, pd.DataFrame] = {}
    missing: dict[str, list[str]] = {}
    for team, rows in board.groupby(board["Team"].astype(str).str.strip()):
        picked: list[int] = []
        for rec in rows.to_dict("records"):
            idx = None
            for col in ("MLBAM ID", "mlbam_id"):
                if idx is None and _id_text(rec.get(col)) in by_mlbam:
                    idx = by_mlbam[_id_text(rec.get(col))]
            for col in ("playerID", "player_id"):
                if idx is None and _id_text(rec.get(col)) in by_pid:
                    idx = by_pid[_id_text(rec.get(col))]
            if idx is None:
                idx = by_key.get(normalize_player_name_for_merge(str(rec.get("Player") or "")))
            if idx is None:
                name = str(rec.get("Player") or "").strip()
                if name:
                    missing.setdefault(str(team), []).append(name)
            elif idx not in picked:
                picked.append(idx)
        out[str(team)] = work.iloc[picked]
    mine = out.pop(str(my_team).strip(), pd.DataFrame())
    return mine, {t: f for t, f in out.items() if t and not f.empty}, missing


def split_teams(board: pd.DataFrame | None, pool: pd.DataFrame | None, my_team: str, *, name_col: str = "fullName",
                ) -> tuple[pd.DataFrame, dict[str, pd.DataFrame]]:
    """(my players, {other team: players}) with their projections from the pool (see ``split_teams_detail``)."""
    mine, others, _missing = split_teams_detail(board, pool, my_team, name_col=name_col)
    return mine, others


def _team_value(frame: pd.DataFrame, label: str) -> float | None:
    from draft_assistant_ranking import _roster_rate, category_column

    col = category_column(frame, label)
    if col is None:
        return None
    vals = pd.to_numeric(frame[col], errors="coerce")
    if not vals.notna().any():
        return None
    # Counting stats per player over the players with a projection (a player without one is "no data", not 0).
    return _roster_rate(frame, col, label, 0.0) if label.upper() in RATE_GAP else float(vals.dropna().mean())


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
            vals = pd.to_numeric(frame[col], errors="coerce").dropna()
            if vals.empty:
                continue
            total += float(vals.mean()) * float(w)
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
