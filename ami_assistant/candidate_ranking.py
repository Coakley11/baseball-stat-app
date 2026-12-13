"""One explainable candidate ranking for strategy research (owner testing 2026-12-08, Part 8).

The coach used to merge leaders from Leaderboards, Trends and Valuation and present the merged order as a ranking,
and it answered "strong HR and RBI without sacrificing batting average" mostly with OPS and improving-BA trends.
Here every eligible hitter is scored the same way:

* **Window** — the effective projection window (``settings_context``): per-season averages over those seasons,
  ending at the latest season in the app's data.
* **Rates are pooled** — AVG = total hits ÷ total at-bats over the window (OBP/SLG/OPS likewise), not an average
  of season averages. A floor such as AVG ≥ .260 is applied to that pooled value.
* **Score** — the mean percentile, among everyday hitters (≥ 80 games a season), of the categories that matter:
  the league's categories (or the strategy's / goal's), with requested categories weighted up. In a Points league
  with saved point values the score is fantasy points per season instead.
* **Reliability** — each player is labelled Established, Emerging, Part-time or Small sample from the seasons and
  games actually played, so a short breakout is never presented as equal to years of full-time production.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable

import numpy as np
import pandas as pd

REGULAR_G = 80
_RATE = ("BA", "OBP", "SLG", "OPS")
_LABEL = {"BA": "AVG"}
_CAT_STAT = {"AVG": "BA", "BA": "BA", "OBP": "OBP", "R": "R", "HR": "HR", "RBI": "RBI", "SB": "SB", "SLG": "SLG",
             "OPS": "OPS", "H": "H"}
_POINT_STATS = {"H": "H", "1B": "1B", "2B": "2B", "3B": "3B", "HR": "HR", "R": "R", "RBI": "RBI", "SB": "SB", "BB": "BB",
                "HBP": "HBP", "SO": "SO", "K": "SO", "CS": "CS", "TB": "TB"}


def season_table(ds: Any, seasons: int) -> pd.DataFrame:
    """Per-season averages over the last ``seasons`` seasons of the app's data; rates pooled from totals."""
    y = ds.yearly
    hi = int(ds.latest_season)
    lo = hi - int(seasons) + 1
    sub = y[y["yearID"] >= lo]
    cols = [c for c in ("G", "AB", "H", "HR", "RBI", "R", "SB", "BB", "HBP", "SF", "2B", "3B", "SO", "CS") if c in sub.columns]
    tot = sub.groupby("playerID")[cols].sum(numeric_only=True)
    n = sub.groupby("playerID")["yearID"].nunique()
    tot = tot[tot["AB"] > 0]
    n = n.loc[tot.index]
    out = pd.DataFrame(index=tot.index)
    for c in ("G", "AB", "H", "R", "HR", "RBI", "SB", "BB", "HBP", "2B", "3B", "SO", "CS"):
        if c in tot.columns:
            out[c] = tot[c] / n
    h, ab = tot["H"], tot["AB"]
    bb, hbp, sf = (tot[c] if c in tot.columns else 0 for c in ("BB", "HBP", "SF"))
    out["BA"] = h / ab
    out["OBP"] = (h + bb + hbp) / (ab + bb + hbp + sf).clip(lower=1)
    tb = h + (tot["2B"] if "2B" in tot.columns else 0) + 2 * (tot["3B"] if "3B" in tot.columns else 0) + 3 * tot["HR"]
    out["SLG"] = tb / ab
    out["OPS"] = out["OBP"] + out["SLG"]
    out["TB"] = tb / n
    out["1B"] = out["H"] - out.get("2B", 0) - out.get("3B", 0) - out["HR"]
    out["seasons"] = n
    out["total_AB"] = ab
    out["total_G"] = tot["G"]
    last = sub[sub["yearID"] == hi].groupby("playerID")["G"].sum()
    out["last_G"] = last.reindex(out.index).fillna(0)
    out["name"] = [ds.player_name(pid) for pid in out.index]
    out.attrs["window"] = (lo, hi)
    out.attrs["seasons"] = int(seasons)
    return out


def reliability(row: pd.Series, window: int) -> str:
    seasons, g = int(row["seasons"]), float(row["G"])
    if float(row["total_AB"]) < 600 or (seasons == 1 and window > 1):
        return "Small sample"
    if seasons >= min(window, 3) and g >= 120:
        return "Established"
    if float(row["last_G"]) >= 110:
        return "Emerging"
    return "Part-time"


@dataclass
class Ranked:
    rows: list[dict[str, Any]] = field(default_factory=list)
    removed: list[tuple[str, str, float]] = field(default_factory=list)
    window: tuple[int, int] = (0, 0)
    cats: list[str] = field(default_factory=list)
    weights: dict[str, float] = field(default_factory=dict)
    points: dict[str, float] = field(default_factory=dict)
    pool_size: int = 0


def _share_below(reference: pd.Series, values: pd.Series) -> pd.Series:
    """For each value, the percentage of ``reference`` strictly below it."""
    ref = reference.to_numpy(dtype=float)
    order = np.sort(ref[~np.isnan(ref)])
    return pd.Series(np.searchsorted(order, values.to_numpy(dtype=float), side="left") * 100.0 / max(len(ref), 1), index=values.index)


def rank(ds: Any, *, window: int, cats: Iterable[str], weights: dict[str, float] | None = None,
         exclude_ids: Iterable[str] = (), floors: dict[str, float] | None = None, points: dict[str, float] | None = None,
         offset: int = 0, limit: int = 6, positions: Iterable[str] = (), everyone: bool = False) -> Ranked:
    tab = season_table(ds, window)
    reg = tab[tab["G"] >= REGULAR_G]
    stats = [_CAT_STAT.get(c, c) for c in cats if _CAT_STAT.get(c, c) in tab.columns]
    stats = list(dict.fromkeys(stats)) or ["R", "HR", "RBI", "SB", "BA"]
    w = {c: float((weights or {}).get(c, 1.0)) for c in stats}
    excluded = set(exclude_ids)
    # Candidates: everyday hitters, plus anyone with a full-time latest season (an emerging player has fewer seasons).
    # ``everyone``: also part-time players, so a question about one of them can be answered (strategy_fit).
    pool = tab[~tab.index.isin(excluded) & (everyone | (tab["G"] >= REGULAR_G) | (tab["last_G"] >= 110))].copy()
    if positions:
        pos = ds.players["position"].reindex(pool.index).fillna("")
        pool = pool[pos.isin(list(positions))]
    removed: list[tuple[str, str, float]] = []
    for stat, floor in (floors or {}).items():
        col = _CAT_STAT.get(stat, stat)
        if col in pool.columns:
            low = pool[pool[col] < floor]
            removed += [(str(r["name"]), _LABEL.get(col, col), float(r[col])) for _p, r in
                        low.sort_values(col, ascending=False).head(8).iterrows()]
            pool = pool[pool[col] >= floor]
    pts = {k.upper(): float(v) for k, v in (points or {}).items() if _POINT_STATS.get(k.upper()) in tab.columns}
    if pts:
        pool["points"] = sum(v * pool[_POINT_STATS[k]] for k, v in pts.items())
        ref = sum(v * reg[_POINT_STATS[k]] for k, v in pts.items())
        pool["fit"] = _share_below(ref, pool["points"])
    else:
        total = sum(w.values()) or 1.0
        pool["fit"] = sum(w[c] * _share_below(reg[c], pool[c]) for c in stats) / total
    pool["type"] = [reliability(r, window) for _p, r in pool.iterrows()]
    top = pool.sort_values("fit", ascending=False).iloc[offset:offset + limit]
    rows = []
    for pid, r in top.iterrows():
        pos = str(ds.players.loc[pid, "position"]) if pid in ds.players.index else ""
        if pos == "P" and float(r["AB"]) >= 300:
            pos = "DH/P"  # a two-way player batting every day
        rows.append({"player_id": pid, "name": str(r["name"]), "position": "" if pos == "nan" else pos,
                     "fit": float(r["fit"]), "type": r["type"], "seasons": int(r["seasons"]), "G": float(r["G"]),
                     "AB": float(r["AB"]), "points": float(r["points"]) if "points" in r else None,
                     **{c: float(r[c]) for c in ("BA", "HR", "RBI", "R", "SB", "OBP", "SLG", "OPS")}})
    return Ranked(rows, removed, tab.attrs["window"], stats, w, pts, len(pool))


def fmt(stat: str, v: float) -> str:
    return f"{v:.3f}".lstrip("0") if stat in _RATE else f"{v:.0f}"


def fmt_below(v: float, floor: float) -> str:
    """A value just under a floor, with enough digits to show it is under (.2597, not ".260")."""
    for digits in (3, 4, 5, 6):
        text = f"{v:.{digits}f}"
        if float(text) < floor:
            return text.lstrip("0")
    return f"{v:.6f}".lstrip("0")


def lines(ranked: Ranked, *, start: int = 1) -> str:
    """One readable line per player (phone-friendly; a wide table doesn't fit the AMI panel):
    "1. **Juan Soto** — OF · .285 AVG · 38 HR · 105 RBI · 118 R · 12 SB · 155 G/season · Established · fit 92"."""
    shown = list(dict.fromkeys([c for c in ranked.cats if c in ("BA", "HR", "RBI", "R", "SB", "OBP", "SLG", "OPS")] +
                               ["BA", "HR", "RBI", "R", "SB"]))[:7]
    out = []
    for i, r in enumerate(ranked.rows, start=start):
        score = (f"{r['points']:.0f} pts/season" if ranked.points and r.get("points") is not None
                 else f"fit {r['fit']:.0f}")
        stats = " · ".join(f"{fmt(c, r[c])} {_LABEL.get(c, c)}" for c in shown)
        seasons = f"{r['seasons']} season{'s' if r['seasons'] != 1 else ''}"
        out.append(f"{i}. **{r['name']}** — {(r['position'] + ' · ') if r['position'] else ''}{stats} · "
                   f"{r['G']:.0f} G/season, {seasons} · _{r['type']}_ · {score}")
    return "\n".join(out)


def method_note(ranked: Ranked, *, source: str, basis: str = "", floors: dict[str, float] | None = None) -> str:
    lo, hi = ranked.window
    n = ranked.window[1] - ranked.window[0] + 1
    parts = [f"_How this is ranked: per-season averages over **{lo}–{hi}** ({n} seasons"
             + (f" — {basis}" if basis else "") + ")."]
    if ranked.points:
        parts.append("Score = fantasy points per season with your league's point values ("
                     + ", ".join(f"{k} {v:g}" for k, v in ranked.points.items()) + ").")
    else:
        doubled = [_LABEL.get(c, c) for c, v in ranked.weights.items() if v > 1]
        parts.append(f"Fit = average percentile among everyday hitters (≥ {REGULAR_G} games a season) in "
                     + ", ".join(_LABEL.get(c, c) for c in ranked.cats) + f", weighted by {source}"
                     + (f"; {', '.join(doubled)} count{'s' if len(doubled) == 1 else ''} double." if doubled else "."))
    parts.append("AVG/OBP/SLG are pooled: total hits ÷ total at-bats across the window, not an average of seasons.")
    if floors:
        rule = " and ".join(f"{_LABEL.get(_CAT_STAT.get(k, k), k)} ≥ {fmt('BA', v)}" for k, v in floors.items())
        parts.append(f"Your condition **{rule}** is applied to each player's pooled value for the window (an individual "
                     "floor, not a team average).")
    parts.append("Type: Established = full-time most of the window; Emerging = full-time in "
                 f"{hi} but fewer seasons; Small sample = under 600 at-bats or one season — averages cover only the "
                 "seasons played. General MLB data — not your draft's availability._")
    return " ".join(parts)
