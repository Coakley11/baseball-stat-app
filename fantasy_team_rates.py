"""Team rate stats and roto category points for fantasy standings.

* Team rates follow the usual roto rule: rebuild the rate from the summed parts, so a
  regular's 600 at-bats count more than a bench bat's 20. Team BA = ΣH / ΣAB,
  OBP = Σ(H+BB+HBP) / Σ(AB+BB+HBP+SF), SLG = ΣTB / ΣAB, OPS = OBP + SLG.
  When the parts are missing (e.g. an uploaded CSV with only BA), the plain mean of
  the players' rates is used instead.
* Roto points: with N teams the best team in a category gets N points and the worst 1.
  Tied teams split the points they cover — two teams tied for first in a 4-team
  league get (4 + 3) / 2 = 3.5 each.
"""

from __future__ import annotations

import pandas as pd


def _num(df: pd.DataFrame, col: str) -> pd.Series | None:
    if col not in df.columns:
        return None
    vals = pd.to_numeric(df[col], errors="coerce")
    return vals if vals.notna().any() else None


def _sum(df: pd.DataFrame, *cols: str) -> float | None:
    """Sum of the listed columns; None when any is missing. HBP/SF default to 0."""
    total = 0.0
    for col in cols:
        vals = _num(df, col)
        if vals is None:
            if col in ("HBP", "SF"):
                continue
            return None
        total += float(vals.fillna(0).sum())
    return total


def _from_components(df: pd.DataFrame, stat: str) -> float | None:
    ab = _sum(df, "AB")
    if stat == "BA":
        hits = _sum(df, "H")
        return hits / ab if hits is not None and ab else None
    if stat == "OBP":
        on_base = _sum(df, "H", "BB", "HBP")
        chances = _sum(df, "AB", "BB", "HBP", "SF")
        return on_base / chances if on_base is not None and chances else None
    if stat == "SLG":
        if _sum(df, "H", "2B", "3B", "HR") is None or not ab:
            return None
        total_bases = _sum(df, "H") + _sum(df, "2B") + 2 * _sum(df, "3B") + 3 * _sum(df, "HR")
        return total_bases / ab
    if stat == "OPS":
        obp, slg = _from_components(df, "OBP"), _from_components(df, "SLG")
        return obp + slg if obp is not None and slg is not None else None
    return None


def team_rate(df: pd.DataFrame, stat: str) -> float | None:
    """Team value for a rate stat (BA/AVG, OBP, SLG, OPS) from the players in ``df``."""
    stat = str(stat or "").strip().upper()
    if stat == "AVG":
        stat = "BA"
    if df is None or df.empty:
        return None
    value = _from_components(df, stat)
    if value is not None:
        return value
    vals = _num(df, stat)
    return float(vals.mean()) if vals is not None else None


def roto_points(values: pd.Series, *, higher_is_better: bool = True) -> pd.Series:
    """Roto points per team for one category; ties share the points they span."""
    return pd.to_numeric(values, errors="coerce").rank(ascending=higher_is_better, method="average")


# --- Phase 3.2: one rule for rates and missing data on every page -------------------------
#
# A rate is weighted by the playing time it is measured over: AVG and SLG by at-bats, OBP and OPS by plate
# appearances, ERA and WHIP by innings. With the components (H, AB, BB, HBP, SF ...) the rate is rebuilt from the sums
# (``team_rate``); with only per-player rates (projections) it is the playing-time-weighted mean. A player without
# data is left out of a rate and shown as "no data" for a counting stat, never counted as 0.

RATE_WEIGHT_BASIS = {"BA": "AB", "AVG": "AB", "SLG": "AB", "OBP": "PA", "OPS": "PA", "ERA": "IP", "WHIP": "IP"}
_WEIGHT_COLUMNS = {
    "AB": ("proj_AB", "AB", "proj_PA", "PA"),
    "PA": ("proj_PA", "PA", "proj_AB", "AB"),
    "IP": ("proj_IP", "IP"),
}


def is_rate_stat(stat: str) -> bool:
    return str(stat or "").strip().upper() in RATE_WEIGHT_BASIS


def weighted_rate(df: pd.DataFrame, value_col: str, stat: str) -> float | None:
    """Playing-time-weighted mean of ``value_col`` (AB for AVG/SLG, PA for OBP/OPS, IP for ERA/WHIP). Players without
    a value are left out. A plain mean only when no playing-time column exists. None when nobody has a value."""
    if df is None or getattr(df, "empty", True) or value_col not in df.columns:
        return None
    stat_u = str(stat or "").strip().upper() or str(value_col).replace("proj_", "").upper()
    if stat_u == "OPS":
        # Team OPS = team OBP + team SLG, never a weighted mean of the players' OPS: OBP weighted by PA (its
        # denominator) and SLG by AB (SLG x AB = total bases), so both are the team ratios.
        prefix = "proj_" if str(value_col).startswith("proj_") else ""
        obp_col, slg_col = f"{prefix}OBP", f"{prefix}SLG"
        if obp_col in df.columns and slg_col in df.columns:
            obp, slg = weighted_rate(df, obp_col, "OBP"), weighted_rate(df, slg_col, "SLG")
            if obp is not None and slg is not None:
                return obp + slg
    vals = pd.to_numeric(df[value_col], errors="coerce")
    if not vals.notna().any():
        return None
    basis = RATE_WEIGHT_BASIS.get(str(stat or "").strip().upper()) or RATE_WEIGHT_BASIS.get(
        str(value_col).replace("proj_", "").strip().upper(), "AB")
    for wcol in _WEIGHT_COLUMNS.get(basis, ()):
        if wcol in df.columns:
            w = pd.to_numeric(df[wcol], errors="coerce")
            ok = vals.notna() & w.notna() & (w > 0)
            if ok.any() and float(w[ok].sum()) > 0:
                return float((vals[ok] * w[ok]).sum() / w[ok].sum())
    return float(vals.dropna().mean())


def players_with_data(df: pd.DataFrame, cols: tuple[str, ...] = ("AB", "PA", "proj_AB", "proj_PA", "IP", "proj_IP")) -> int:
    """How many players in ``df`` have any playing-time data (the "n of m players with data" count)."""
    if df is None or getattr(df, "empty", True):
        return 0
    have = pd.Series(False, index=df.index)
    for col in cols:
        if col in df.columns:
            have |= pd.to_numeric(df[col], errors="coerce").notna()
    return int(have.sum())


def counting_total(df: pd.DataFrame, col: str) -> float | None:
    """Sum of a counting stat over the players that have it; None (no data) when nobody does."""
    vals = _num(df, col) if df is not None and not getattr(df, "empty", True) else None
    return float(vals.dropna().sum()) if vals is not None else None


def team_rate_detail(df: pd.DataFrame, stat: str) -> dict:
    """``team_rate`` plus how it was built: {"value", "approx", "with_data", "players"}.

    ``approx`` is True for OBP / OPS rebuilt without hit-by-pitch or sacrifice-fly data (both slightly understated)."""
    stat_u = str(stat or "").strip().upper()
    stat_u = "BA" if stat_u == "AVG" else stat_u
    value = team_rate(df, stat_u)
    approx = False
    if stat_u in ("OBP", "OPS") and df is not None and not df.empty and _sum(df, "AB") is not None:
        approx = _num(df, "HBP") is None or _num(df, "SF") is None
    return {"value": value, "approx": approx, "with_data": players_with_data(df),
            "players": 0 if df is None else int(len(df))}
