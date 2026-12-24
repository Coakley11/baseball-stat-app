"""One player identity for every join between player lists (Phase 2).

The app's player lists spell players differently: Lahman ("Fernando Tatis", playerID tatisfe02), FantasyPros and the
MLB Stats API ("Fernando Tatis Jr.", MLBAM 665487). Exact-name joins dropped such players from rosters, positions and
projections. Every roster or exclusion join uses this module instead.

Rule, per reference (a name, or a dict carrying ``playerID`` / ``MLBAM ID`` and a name), first hit wins:

1. ``playerID`` present in the pool (not a synthetic all-digit fast-pool number) -> that row;
2. ``MLBAM ID`` present in the pool -> that row;
3. exact name (case and surrounding spaces ignored), when exactly one pool row has it;
4. normalized name (accents, punctuation and Jr./Sr./II/III removed), when exactly one pool row has it.

A name that two pool rows share (the two Max Muncys) is ambiguous and matches nothing unless an id settles it, so
one player is never counted twice or taken for another.
"""
from __future__ import annotations

from typing import Any, Iterable

import pandas as pd

from live_draft_player_identity import is_synthetic_player_id, normalized_player_key

MLBAM_COL = "MLBAM ID"
_ID_KEYS = ("playerID", "player_id")
_MLBAM_KEYS = (MLBAM_COL, "mlbam_id", "mlbamId")
_NAME_KEYS = ("fullName", "Player", "player_name", "name")


def _clean(value: Any) -> str:
    if value is None:
        return ""
    try:
        if pd.isna(value):
            return ""
    except (TypeError, ValueError):
        pass
    text = str(value).strip()
    return "" if text.lower() in ("nan", "none") else text


def _mlbam_text(value: Any) -> str:
    text = _clean(value)
    if not text:
        return ""
    try:
        return str(int(float(text)))
    except (TypeError, ValueError):
        return ""


def _ref_parts(ref: Any) -> tuple[str, str, str]:
    """(playerID, MLBAM id, name) of a reference."""
    if isinstance(ref, dict):
        pid = next((_clean(ref.get(k)) for k in _ID_KEYS if _clean(ref.get(k))), "")
        mlbam = next((_mlbam_text(ref.get(k)) for k in _MLBAM_KEYS if _mlbam_text(ref.get(k))), "")
        name = next((_clean(ref.get(k)) for k in _NAME_KEYS if _clean(ref.get(k))), "")
        return pid, mlbam, name
    return "", "", _clean(ref)


def _name_col(pool: pd.DataFrame, name_col: str | None) -> str | None:
    if name_col and name_col in pool.columns:
        return name_col
    for col in ("fullName", "Player", "player_name"):
        if col in pool.columns:
            return col
    return None


class PlayerIndex:
    """Lookup of pool rows by id, exact name and normalized name."""

    def __init__(self, pool: pd.DataFrame, *, name_col: str | None = "fullName") -> None:
        self.pool = pool
        self.by_id: dict[str, Any] = {}
        self.by_mlbam: dict[str, Any] = {}
        self.by_name: dict[str, list[Any]] = {}
        self.by_key: dict[str, list[Any]] = {}
        if pool is None or getattr(pool, "empty", True):
            return
        col = _name_col(pool, name_col)
        ids = pool["playerID"] if "playerID" in pool.columns else None
        mlbams = pool[MLBAM_COL] if MLBAM_COL in pool.columns else None
        for idx in pool.index:
            if ids is not None:
                pid = _clean(ids.at[idx])
                if pid and not is_synthetic_player_id(pid):
                    self.by_id.setdefault(pid, idx)
            if mlbams is not None:
                mid = _mlbam_text(mlbams.at[idx])
                if mid:
                    self.by_mlbam.setdefault(mid, idx)
            if col is not None:
                name = _clean(pool.at[idx, col])
                if name:
                    self.by_name.setdefault(name.lower(), []).append(idx)
                    key = normalized_player_key(name)
                    if key:
                        self.by_key.setdefault(key, []).append(idx)

    def resolve(self, ref: Any) -> Any | None:
        """Pool index for one reference, or None when it is unknown or ambiguous."""
        pid, mlbam, name = _ref_parts(ref)
        if pid and pid in self.by_id:
            return self.by_id[pid]
        if mlbam and mlbam in self.by_mlbam:
            return self.by_mlbam[mlbam]
        if not name:
            return None
        exact = self.by_name.get(name.lower()) or []
        if len(exact) == 1:
            return exact[0]
        if len(exact) > 1:
            return None
        keyed = self.by_key.get(normalized_player_key(name)) or []
        return keyed[0] if len(keyed) == 1 else None


def resolve_player_rows(pool: pd.DataFrame, refs: Iterable[Any] | None, *, name_col: str | None = "fullName") -> list[Any | None]:
    """Pool index per reference (None when unknown or ambiguous), in the order given."""
    index = PlayerIndex(pool, name_col=name_col)
    return [index.resolve(ref) for ref in (refs or [])]


def player_rows_mask(pool: pd.DataFrame, refs: Iterable[Any] | None, *, name_col: str | None = "fullName") -> pd.Series:
    """True for the pool rows the references identify (each reference at most one row)."""
    if pool is None:
        return pd.Series(dtype=bool)
    mask = pd.Series(False, index=pool.index)
    if pool.empty:
        return mask
    hits = [idx for idx in resolve_player_rows(pool, refs, name_col=name_col) if idx is not None]
    if hits:
        mask.loc[list(dict.fromkeys(hits))] = True
    return mask


def roster_rows(pool: pd.DataFrame, refs: Iterable[Any] | None, *, name_col: str | None = "fullName") -> pd.DataFrame:
    """The pool rows for a roster (each roster player at most once; unknown or ambiguous names are left out)."""
    if pool is None or pool.empty:
        return pd.DataFrame() if pool is None else pool.copy()
    return pool.loc[player_rows_mask(pool, refs, name_col=name_col)].copy()


def taken_rows_mask(pool: pd.DataFrame, refs: Iterable[Any] | None, *, name_col: str | None = "fullName") -> pd.Series:
    """True for pool rows that are taken (drafted or owned): for excluding players from what is available.

    Unlike ``player_rows_mask`` an exact name shared by two rows marks both, so an ambiguous taken name can never leave
    a taken player available; a spelling difference (Jr., accents) still finds the one row it names.
    """
    if pool is None:
        return pd.Series(dtype=bool)
    mask = pd.Series(False, index=pool.index)
    if pool.empty:
        return mask
    index = PlayerIndex(pool, name_col=name_col)
    hits: list[Any] = []
    for ref in refs or []:
        pid, mlbam, name = _ref_parts(ref)
        if pid and pid in index.by_id:
            hits.append(index.by_id[pid])
            continue
        if mlbam and mlbam in index.by_mlbam:
            hits.append(index.by_mlbam[mlbam])
            continue
        if not name:
            continue
        exact = index.by_name.get(name.lower()) or []
        if exact:
            hits.extend(exact)
            continue
        keyed = index.by_key.get(normalized_player_key(name)) or []
        if len(keyed) == 1:
            hits.append(keyed[0])
    if hits:
        mask.loc[list(dict.fromkeys(hits))] = True
    return mask


def clean_text(value: Any) -> str:
    """A stored text value, with NaN / None / "nan" / "None" as empty (never written as text)."""
    return _clean(value)
