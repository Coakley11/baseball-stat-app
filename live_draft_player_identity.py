"""Which pool rows are already drafted — by stable ID first, by name only when the ID cannot say (QA 2026-11-29).

A Solo draft starts on a fast market pool (FantasyPros spellings such as "Bobby Witt Jr.", synthetic all-digit
playerIDs) and later swaps in the projection pool (Lahman spellings such as "Bobby Witt", IDs like "wittbo02").
Excluding drafted players by exact ID or exact lowercase name then let "Bobby Witt" be drafted again after
"Bobby Witt Jr." went earlier. The opposite also happened: the unconditional exact-name fallback hid the
Athletics' Max Muncy (muncyma02) once the Dodgers' Max Muncy (muncyma01) was drafted.

Rule: a board row whose playerID exists in the pool excludes exactly that ID. A board row without a usable ID
(missing, synthetic digits, or not in this pool) falls back to its exact name, then to the normalized name
(accents, punctuation and Jr./Sr./II/III removed) when that normalized name is unique in the pool.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any

import pandas as pd


def normalized_player_key(name: Any) -> str:
    if name is None or (isinstance(name, float) and pd.isna(name)):
        return ""
    text = str(name).replace("(Batter)", "").replace("(Pitcher)", "")
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    text = re.sub(r"[^A-Za-z0-9 ]+", " ", text)
    text = re.sub(r"\b(jr|sr|ii|iii|iv|v)\b", "", text, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", text).strip().lower()


def is_synthetic_player_id(pid: Any) -> bool:
    """Fast market pools number their rows ("0", "17", …): not a stable player identity."""
    text = str(pid or "").strip()
    return not text or text.isdigit()


def _row_name(row: dict[str, Any]) -> str:
    return str(row.get("fullName") or row.get("Player") or row.get("player_name") or "").strip()


def drafted_pool_mask(pool: pd.DataFrame, board: list[Any] | None, extra_ids: set[str] | None = None) -> pd.Series:
    """Boolean Series over ``pool``: True for rows already drafted."""
    mask = pd.Series(False, index=pool.index)
    if pool is None or pool.empty:
        return mask
    name_col = "fullName" if "fullName" in pool.columns else ("Player" if "Player" in pool.columns else None)
    ids = pool["playerID"].astype(str).str.strip() if "playerID" in pool.columns else None
    pool_ids = set(ids) if ids is not None else set()
    names = pool[name_col].astype(str).str.strip().str.lower() if name_col else None
    keys = pool[name_col].map(normalized_player_key) if name_col else None
    key_counts = keys.value_counts() if keys is not None else None

    by_id: set[str] = set()
    by_name: set[str] = set()
    by_key: set[str] = set()
    for pid in extra_ids or set():
        p = str(pid or "").strip()
        if p and not is_synthetic_player_id(p) and p in pool_ids:
            by_id.add(p)
    for row in board or []:
        if not isinstance(row, dict):
            continue
        pid = str(row.get("playerID") or row.get("player_id") or "").strip()
        name = _row_name(row)
        if pid and pid in pool_ids and not is_synthetic_player_id(pid):
            by_id.add(pid)
            continue
        if pid and pid in pool_ids and is_synthetic_player_id(pid) and name:
            # Same fast pool still loaded: the synthetic ID is valid only together with the same name.
            by_name.add(name.lower())
            continue
        if name:
            by_name.add(name.lower())
            key = normalized_player_key(name)
            if key and key_counts is not None and int(key_counts.get(key, 0)) == 1:
                by_key.add(key)
    if ids is not None and by_id:
        mask |= ids.isin(by_id)
    if names is not None and by_name:
        mask |= names.isin(by_name)
    if keys is not None and by_key:
        mask |= keys.isin(by_key)
    return mask


_LABEL_TEAM_COLS = ("MLB Team", "FantasyPros Team", "Team")


def candidate_labels(pool: pd.DataFrame) -> pd.Series:
    """Display label per pool row for name pickers: the name, or "Name (Team)" when another row shares the name, so
    each choice is one player (the Dodgers' and the Athletics' Max Muncy). Aligned with ``pool.index``."""
    if pool is None or getattr(pool, "empty", True):
        return pd.Series([], dtype=object)
    name_col = "fullName" if "fullName" in pool.columns else ("Player" if "Player" in pool.columns else None)
    if name_col is None:
        return pd.Series([""] * len(pool), index=pool.index, dtype=object)
    names = pool[name_col].fillna("").astype(str).str.strip()
    dup = names.duplicated(keep=False) & names.ne("")
    if not dup.any():
        return names
    team_col = next((c for c in _LABEL_TEAM_COLS if c in pool.columns), None)
    teams = pool[team_col].fillna("").astype(str).str.strip() if team_col else pd.Series("", index=pool.index)
    ids = pool["playerID"].astype(str).str.strip() if "playerID" in pool.columns else pd.Series("", index=pool.index)
    labels = names.copy()
    for idx in names.index[dup]:
        team = teams.at[idx]
        if team and team.lower() != "nan":
            labels.at[idx] = f"{names.at[idx]} ({team})"
    # Still not unique (no team, or the same team): add the ID.
    still = labels.duplicated(keep=False) & dup
    for idx in labels.index[still]:
        labels.at[idx] = f"{labels.at[idx]} · {ids.at[idx]}"
    return labels


def resolve_candidate_label(pool: pd.DataFrame, label: Any) -> tuple[str, str]:
    """(player name, playerID) for a label from ``candidate_labels`` (or a plain name). ("", "") when unknown."""
    text = str(label or "").strip()
    if not text or pool is None or getattr(pool, "empty", True):
        return text, ""
    name_col = "fullName" if "fullName" in pool.columns else ("Player" if "Player" in pool.columns else None)
    if name_col is None:
        return text, ""
    labels = candidate_labels(pool)
    hit = labels.index[labels.eq(text)]
    if len(hit) == 0:
        hit = pool.index[pool[name_col].fillna("").astype(str).str.strip().eq(text)]
    if len(hit) == 0:
        return text, ""
    row = pool.loc[hit[0]]
    pid = str(row.get("playerID") or row.get("player_id") or "").strip() if hasattr(row, "get") else ""
    return str(row.get(name_col) or text).strip(), pid
