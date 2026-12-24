"""Fantasy position eligibility from games actually played — one rule for every page.

Sources (no reputation guesses):

* Current season: MLB Stats API fielding splits (games by position, DH included).
* Prior season: Lahman ``Fielding.csv`` (games by position; no DH), matched to MLB players
  only by exact birth date + last name + first initial. Anything that does not match
  exactly gets no prior-season positions.
* The player's primary position from the hitting feed.

Rule: a hitter is eligible at a position with at least ``MIN_GAMES`` games there in the
current or the prior season, plus his primary position. LF/CF/RF count as OF. UTIL takes
any hitter (see ``fantasy_lineup_fill``). Players with no fielding data keep only their
primary position — conservative, never widened by guesswork.

Rows carry the result as ``Eligible Positions`` (e.g. ``"OF, DH"``).
"""

from __future__ import annotations

import functools
import re
import unicodedata
from typing import Any

MIN_GAMES = 10
ELIGIBLE_COL = "Eligible Positions"
HITTER_POSITIONS = ("C", "1B", "2B", "3B", "SS", "OF", "DH")
_ALIASES = {"LF": "OF", "CF": "OF", "RF": "OF", "UT": "DH", "UTIL": "DH", "TWP": "DH", "SP": "P", "RP": "P"}


def normalize_position(token: Any) -> str:
    text = str(token or "").strip().upper()
    text = re.sub(r"\d+$", "", text)  # FantasyPros-style OF1/SS2
    return _ALIASES.get(text, text)


def split_positions(raw: Any) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, (list, tuple, set)):
        parts = [str(x) for x in raw]
    else:
        text = str(raw)
        if text.strip().lower() in ("", "nan", "none"):
            return []
        parts = re.split(r"[,/|;]+", text)
    out: list[str] = []
    for part in parts:
        token = normalize_position(part)
        if token and token not in out:
            out.append(token)
    return out


def eligible_positions_from_row(row: Any) -> set[str]:
    """Eligible positions for a player row: the canonical column plus the primary position."""
    getter = row.get if hasattr(row, "get") else (lambda _k, _d=None: None)
    positions: set[str] = set()
    for col in (ELIGIBLE_COL, "eligible_positions", "positions", "Primary Position", "Position", "Pos"):
        try:
            val = getter(col)
        except Exception:
            val = None
        positions.update(split_positions(val))
    return {p for p in positions if p}


def positions_from_games(games_by_position: dict[str, float], *, min_games: int = MIN_GAMES) -> set[str]:
    out: set[str] = set()
    totals: dict[str, float] = {}
    for pos, games in (games_by_position or {}).items():
        token = normalize_position(pos)
        if token:
            totals[token] = totals.get(token, 0.0) + float(games or 0)
    for token, games in totals.items():
        if games >= min_games and token in HITTER_POSITIONS + ("P",):
            out.add(token)
    return out


def format_positions(positions: set[str] | list[str]) -> str:
    order = {p: i for i, p in enumerate(HITTER_POSITIONS + ("P",))}
    return ", ".join(sorted(set(positions), key=lambda p: (order.get(p, 99), p)))


# --- data sources ----------------------------------------------------------------------


def _fold(text: Any) -> str:
    raw = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z]", "", raw.lower())


def fetch_current_season_fielding(season: int, *, timeout: float = 12.0) -> dict[int, dict[str, Any]]:
    """MLBAM id -> {"games": {pos: G}, "birth_date": "YYYY-MM-DD", "name": str} from the MLB Stats API."""
    import requests

    params = {"stats": "season", "group": "fielding", "playerPool": "ALL", "season": int(season),
              "sportIds": 1, "limit": 8000, "hydrate": "person"}
    resp = requests.get("https://statsapi.mlb.com/api/v1/stats", params=params, timeout=timeout)
    resp.raise_for_status()
    out: dict[int, dict[str, Any]] = {}
    for split in (resp.json().get("stats") or [{}])[0].get("splits", []):
        person = split.get("player") or {}
        pid = person.get("id")
        pos = (split.get("position") or {}).get("abbreviation")
        if pid is None or not pos:
            continue
        entry = out.setdefault(int(pid), {"games": {}, "birth_date": str(person.get("birthDate") or ""),
                                          "name": str(person.get("fullName") or ""),
                                          "primary": str((person.get("primaryPosition") or {}).get("abbreviation") or "")})
        entry["games"][pos] = entry["games"].get(pos, 0) + int((split.get("stat") or {}).get("gamesPlayed") or 0)
    return out


@functools.lru_cache(maxsize=4)
def prior_season_lahman_positions(season: int, base_dir: str = ".") -> dict[tuple[str, str, str], dict[str, float]]:
    """(birth_date, folded last name, first initial) -> {pos: games} for ``season`` from Lahman."""
    import os

    import pandas as pd

    fielding_path = os.path.join(base_dir, "Fielding.csv")
    people_path = os.path.join(base_dir, "People.csv")
    if not (os.path.exists(fielding_path) and os.path.exists(people_path)):
        return {}
    fielding = pd.read_csv(fielding_path, usecols=["playerID", "yearID", "POS", "G"], low_memory=False)
    fielding = fielding[fielding["yearID"] == int(season)]
    if fielding.empty:
        return {}
    people = pd.read_csv(people_path, usecols=["playerID", "nameFirst", "nameLast", "birthYear", "birthMonth", "birthDay"],
                         low_memory=False)
    people = people[people["playerID"].isin(set(fielding["playerID"]))].dropna(subset=["birthYear", "birthMonth", "birthDay"])
    keys: dict[str, tuple[str, str, str]] = {}
    for _, p in people.iterrows():
        birth = f"{int(p['birthYear']):04d}-{int(p['birthMonth']):02d}-{int(p['birthDay']):02d}"
        keys[str(p["playerID"])] = (birth, _fold(p["nameLast"]), _fold(p["nameFirst"])[:1])
    out: dict[tuple[str, str, str], dict[str, float]] = {}
    for pid, grp in fielding.groupby("playerID"):
        key = keys.get(str(pid))
        if key is None:
            continue
        games = out.setdefault(key, {})
        for pos, g in grp.groupby("POS")["G"].sum().items():
            games[str(pos)] = games.get(str(pos), 0) + float(g)
    return out


def _person_key(name: str, birth_date: str) -> tuple[str, str, str] | None:
    parts = str(name or "").split()
    if not parts or not birth_date:
        return None
    suffixes = {"jr", "sr", "ii", "iii", "iv"}
    last_parts = [p for p in parts[1:] if _fold(p) not in suffixes] or parts[-1:]
    return (str(birth_date)[:10], _fold(" ".join(last_parts)), _fold(parts[0])[:1])


def build_eligibility_map(
    season: int,
    *,
    current: dict[int, dict[str, Any]] | None = None,
    prior: dict[tuple[str, str, str], dict[str, float]] | None = None,
    min_games: int = MIN_GAMES,
) -> dict[int, set[str]]:
    """MLBAM id -> eligible positions (current-season or prior-season games)."""
    out: dict[int, set[str]] = {}
    for pid, info in (current or {}).items():
        positions = positions_from_games(info.get("games") or {}, min_games=min_games)
        key = _person_key(info.get("name", ""), info.get("birth_date", ""))
        if key and prior and key in prior:
            positions |= positions_from_games(prior[key], min_games=min_games)
        if positions:
            out[int(pid)] = positions
    return out


_CACHE: dict[int, tuple[float, dict[int, set[str]]]] = {}
_CACHE_TTL_S = 6 * 3600
_FIELDING_CACHE: dict[int, tuple[float, dict[int, dict[str, Any]]]] = {}
_FIELDING_RETRY_S = 10 * 60


def current_season_fielding(season: int) -> dict[int, dict[str, Any]]:
    """Cached MLB fielding feed for ``season``; a failed fetch is retried only after a few minutes ({} meanwhile)."""
    import time

    hit = _FIELDING_CACHE.get(int(season))
    now = time.time()
    if hit and now - hit[0] < (_CACHE_TTL_S if hit[1] else _FIELDING_RETRY_S):
        return hit[1]
    try:
        current = fetch_current_season_fielding(int(season))
    except Exception:
        current = {}
    _FIELDING_CACHE[int(season)] = (now, current)
    return current


def eligibility_for_season(season: int, *, base_dir: str = "") -> dict[int, set[str]]:
    """Cached eligibility map for season (MLB current-season games + Lahman prior season).

    Network or file problems return what is available (possibly {}); callers then fall back
    to primary positions only.
    """
    import os
    import time

    base_dir = base_dir or os.path.dirname(os.path.abspath(__file__))
    hit = _CACHE.get(int(season))
    if hit and time.time() - hit[0] < _CACHE_TTL_S:
        return hit[1]
    current = current_season_fielding(int(season))
    try:
        prior = prior_season_lahman_positions(int(season) - 1, base_dir=base_dir)
    except Exception:
        prior = {}
    result = build_eligibility_map(int(season), current=current, prior=prior)
    if result:
        _CACHE[int(season)] = (time.time(), result)
    return result


def attach_eligible_positions(df: Any, eligibility: dict[int, set[str]], *, id_col: str = "MLBAM ID") -> Any:
    """Add ``Eligible Positions`` to a stats frame (primary position always included)."""
    if df is None or getattr(df, "empty", True):
        return df
    out = df.copy()
    values: list[str] = []
    for _, row in out.iterrows():
        positions = set(split_positions(row.get("Primary Position")))
        try:
            pid = int(float(row.get(id_col)))
        except (TypeError, ValueError):
            pid = None
        if pid is not None:
            positions |= eligibility.get(pid, set())
        values.append(format_positions(positions))
    out[ELIGIBLE_COL] = values
    return out


# --- draft pool (Lahman players) ---------------------------------------------------------
#
# The draft pool is keyed by Lahman playerID ("tatisfe02", named "Fernando Tatis"); lineup and waiver rows by MLBAM id
# ("Fernando Tatis Jr.", 665487). Both now get their positions from the same rule above: current-season MLB games
# plus prior-season Lahman games plus the MLB primary position. A Lahman player is linked to his MLB record only by an
# exact, unique (birth date, last name without suffix, first initial) match, the same key the lineup side already uses
# for the prior season. A player with no current-season MLB record keeps his prior-season games, else his primary.


@functools.lru_cache(maxsize=4)
def _lahman_prior_games_by_player(season: int, base_dir: str) -> dict[str, dict[str, float]]:
    import os

    import pandas as pd

    path = os.path.join(base_dir, "Fielding.csv")
    if not os.path.exists(path):
        return {}
    fielding = pd.read_csv(path, usecols=["playerID", "yearID", "POS", "G"], low_memory=False)
    fielding = fielding[fielding["yearID"] == int(season)]
    out: dict[str, dict[str, float]] = {}
    for (pid, pos), g in fielding.groupby(["playerID", "POS"])["G"].sum().items():
        out.setdefault(str(pid), {})[str(pos)] = float(g)
    return out


@functools.lru_cache(maxsize=2)
def _lahman_person_keys(base_dir: str) -> dict[str, tuple[str, str, str]]:
    import os

    import pandas as pd

    path = os.path.join(base_dir, "People.csv")
    if not os.path.exists(path):
        return {}
    people = pd.read_csv(path, usecols=["playerID", "nameFirst", "nameLast", "birthYear", "birthMonth", "birthDay"],
                         low_memory=False).dropna(subset=["birthYear", "birthMonth", "birthDay"])
    out: dict[str, tuple[str, str, str]] = {}
    for p in people.itertuples(index=False):
        birth = f"{int(p.birthYear):04d}-{int(p.birthMonth):02d}-{int(p.birthDay):02d}"
        out[str(p.playerID)] = (birth, _fold(p.nameLast), _fold(p.nameFirst)[:1])
    return out


def link_lahman_to_mlbam(
    player_ids: Any,
    current: dict[int, dict[str, Any]],
    person_keys: dict[str, tuple[str, str, str]],
) -> dict[str, int]:
    """Lahman playerID -> MLBAM id, only where the person key is unique on both sides."""
    mlb_by_key: dict[tuple[str, str, str], list[int]] = {}
    for mid, info in (current or {}).items():
        key = _person_key(info.get("name", ""), info.get("birth_date", ""))
        if key:
            mlb_by_key.setdefault(key, []).append(int(mid))
    lahman_count: dict[tuple[str, str, str], int] = {}
    for key in person_keys.values():
        lahman_count[key] = lahman_count.get(key, 0) + 1
    out: dict[str, int] = {}
    for pid in player_ids or []:
        key = person_keys.get(str(pid))
        if key is None or lahman_count.get(key, 0) != 1:
            continue
        hits = mlb_by_key.get(key) or []
        if len(hits) == 1:
            out[str(pid)] = hits[0]
    return out


def _hitting_primary(raw: Any) -> str:
    token = normalize_position(raw)
    return token if token in HITTER_POSITIONS + ("P",) else ""


def lahman_player_eligibility(
    season: int,
    player_ids: Any,
    *,
    current: dict[int, dict[str, Any]] | None = None,
    prior_games: dict[str, dict[str, float]] | None = None,
    person_keys: dict[str, tuple[str, str, str]] | None = None,
    fallback_primary: dict[str, str] | None = None,
    min_games: int = MIN_GAMES,
    base_dir: str = "",
) -> dict[str, dict[str, Any]]:
    """Lahman playerID -> {"positions": set, "primary": str, "mlbam": int | None, "source": str}.

    ``primary`` is the MLB primary position when the player has a current-season record, else the position he played
    most in the prior season, else ``fallback_primary`` (his career primary position).
    """
    import os

    base_dir = base_dir or os.path.dirname(os.path.abspath(__file__))
    ids = [str(p) for p in (player_ids or []) if str(p or "").strip()]
    if current is None:
        current = current_season_fielding(int(season))
    if prior_games is None:
        try:
            prior_games = _lahman_prior_games_by_player(int(season) - 1, base_dir)
        except Exception:
            prior_games = {}
    if person_keys is None:
        try:
            person_keys = _lahman_person_keys(base_dir)
        except Exception:
            person_keys = {}
    links = link_lahman_to_mlbam(ids, current or {}, person_keys or {})
    out: dict[str, dict[str, Any]] = {}
    for pid in ids:
        prior = (prior_games or {}).get(pid) or {}
        positions = positions_from_games(prior, min_games=min_games)
        mlbam = links.get(pid)
        primary = ""
        source = f"prior season {int(season) - 1}" if positions else ""
        if mlbam is not None:
            info = (current or {}).get(mlbam) or {}
            positions |= positions_from_games(info.get("games") or {}, min_games=min_games)
            primary = _hitting_primary(info.get("primary"))
            source = f"season {int(season)} and {int(season) - 1}"
        if not primary and prior:
            totals: dict[str, float] = {}
            for pos, g in prior.items():
                tok = normalize_position(pos)
                if tok:
                    totals[tok] = totals.get(tok, 0.0) + float(g or 0)
            if totals:
                primary = _hitting_primary(max(totals.items(), key=lambda kv: kv[1])[0])
        if not primary:
            primary = _hitting_primary((fallback_primary or {}).get(pid))
            if primary and not positions:
                source = "career primary position"
        if primary:
            positions.add(primary)
        out[pid] = {"positions": positions, "primary": primary, "mlbam": mlbam, "source": source}
    return out


def attach_pool_eligibility(pool: Any, season: int, **kwargs: Any) -> Any:
    """Give a Lahman-keyed draft pool the canonical ``Eligible Positions``, ``Primary Position`` and ``MLBAM ID``.

    Rows the rule knows nothing about keep their columns unchanged.
    """
    if pool is None or getattr(pool, "empty", True) or "playerID" not in pool.columns:
        return pool
    out = pool.copy()
    fallback = {}
    if "Primary Position" in out.columns:
        fallback = {str(p): str(v) for p, v in zip(out["playerID"], out["Primary Position"])}
    info = lahman_player_eligibility(int(season), list(out["playerID"].astype(str)), fallback_primary=fallback, **kwargs)
    elig: list[Any] = []
    prim: list[Any] = []
    mlbam: list[Any] = []
    has_elig = ELIGIBLE_COL in out.columns
    has_mlbam = "MLBAM ID" in out.columns
    for idx, pid in zip(out.index, out["playerID"].astype(str)):
        rec = info.get(pid) or {}
        positions = rec.get("positions") or set()
        existing = out.at[idx, ELIGIBLE_COL] if has_elig else None
        elig.append(format_positions(positions) if positions else existing)
        prim.append(rec.get("primary") or (out.at[idx, "Primary Position"] if "Primary Position" in out.columns else ""))
        existing_mlbam = out.at[idx, "MLBAM ID"] if has_mlbam else None
        mlbam.append(rec.get("mlbam") if rec.get("mlbam") is not None else existing_mlbam)
    out[ELIGIBLE_COL] = elig
    out["Primary Position"] = prim
    out["MLBAM ID"] = mlbam
    out[SOURCE_COL] = [(info.get(pid) or {}).get("source") or "" for pid in out["playerID"].astype(str)]
    return out


# --- one reader for every page ------------------------------------------------------------
#
# Every page asks "where can this player play?" through ``player_positions``. It reads the rule above (``Eligible
# Positions``) plus the player's primary position. Market position lists (``FantasyPros Position``, ``ADP Position``)
# are a different rule and are never read. Rows saved before the rule existed (no ``Eligible Positions`` key at all)
# keep their saved primary position. An empty list means eligibility is unavailable: the player has no basis for
# any lineup slot (UTIL included; he can be benched) and pages show "Unavailable" rather than a guessed position.

UNAVAILABLE_LABEL = "Unavailable"
SOURCE_COL = "Eligibility Source"
_LEGACY_POSITION_COLS = ("Primary Position", "Position", "Pos", "Positions", "Eligibility", "positions", "eligible_positions")


def _row_get(row: Any, col: str) -> Any:
    try:
        if hasattr(row, "get"):
            return row.get(col)
    except Exception:
        return None
    return None


def _has_key(row: Any, col: str) -> bool:
    try:
        if hasattr(row, "index") and not isinstance(row, dict):
            return col in row.index
        return col in row
    except Exception:
        return False


def player_primary_position(row: Any) -> str:
    """The player's primary position ("" when unavailable)."""
    for col in ("Primary Position", "Position", "Pos"):
        tokens = split_positions(_row_get(row, col))
        tokens = [t for t in tokens if t in HITTER_POSITIONS + ("P",)]
        if tokens:
            return tokens[0]
    return ""


def player_positions(row: Any) -> list[str]:
    """Every eligible position of a player row, primary first ([] when unavailable)."""
    primary = player_primary_position(row)
    found: list[str] = []
    if _has_key(row, ELIGIBLE_COL):
        found = split_positions(_row_get(row, ELIGIBLE_COL))
        if not found and not primary:
            found = split_positions(_row_get(row, "eligible_positions")) or split_positions(_row_get(row, "positions"))
    else:
        for col in _LEGACY_POSITION_COLS:
            found.extend(split_positions(_row_get(row, col)))
    tokens = [t for t in found if t in HITTER_POSITIONS + ("P",)]
    if primary:
        tokens = [primary] + tokens
    out: list[str] = []
    for token in tokens:
        if token not in out:
            out.append(token)
    return out


def positions_label(row: Any) -> str:
    """Display text: "2B, OF", or "Unavailable"."""
    tokens = player_positions(row)
    return format_positions(tokens) if tokens else UNAVAILABLE_LABEL


def positions_column(df: Any) -> Any:
    """``player_positions`` for every row of a frame (a Series of lists)."""
    import pandas as pd

    if df is None or getattr(df, "empty", True):
        return pd.Series([], dtype=object)
    cols = [c for c in (ELIGIBLE_COL,) + _LEGACY_POSITION_COLS if c in df.columns]
    records = df[cols].to_dict("records") if cols else [{} for _ in range(len(df))]
    return pd.Series([player_positions(rec) for rec in records], index=df.index, dtype=object)


def can_play(tokens: Any, position: Any) -> bool:
    """True when a player with ``tokens`` (from ``player_positions``) can fill ``position``.

    UTIL / DH take any hitter with a known hitting position (DH included); a player whose eligibility is unavailable
    has no basis for any lineup slot and can only be benched. P takes pitchers; OF takes OF; every other position
    needs that exact position.
    """
    slot = str(position or "").strip().upper()
    slot = {"LF": "OF", "CF": "OF", "RF": "OF", "SP": "P", "RP": "P"}.get(slot, slot)
    toks = [normalize_position(t) for t in (tokens or [])]
    if slot in ("UTIL", "DH"):
        return any(t != "P" for t in toks)
    if slot in ("BN", "BENCH", "IL"):
        return True
    if slot == "MI":
        return bool({"2B", "SS"} & set(toks))
    if slot == "CI":
        return bool({"1B", "3B"} & set(toks))
    return slot in toks


FLEX_SLOTS = frozenset({"UTIL", "DH", "BN", "BENCH", "IL"})


def specific_positions(positions: Any) -> list[str]:
    """Positions that only some players can fill (drops UTIL / DH / bench slots any hitter takes)."""
    return [str(p).strip().upper() for p in (positions or []) if str(p or "").strip().upper() not in FLEX_SLOTS]


def can_fill_any(tokens: Any, positions: Any) -> bool:
    return any(can_play(tokens, p) for p in (positions or []))


# --- the fast market pool ------------------------------------------------------------------
#
# A Solo draft starts on the FantasyPros market list before the projection pool is ready. Those rows used to get the
# first FantasyPros position, so a player's eligibility changed when the projection pool arrived. Now each market name
# is linked to the same Lahman player the projection pool uses (its normalized-name key, among recent hitters, exactly
# as the projection pool merges the market list) and gets the same rule with the same inputs. A name with no unique
# link uses the current-season MLB record alone; a name with neither is marked unavailable.

_RECENT_WINDOW = 3


@functools.lru_cache(maxsize=2)
def _lahman_latest_season(base_dir: str) -> int:
    import os

    import pandas as pd

    path = os.path.join(base_dir, "Batting.csv")
    if not os.path.exists(path):
        return 0
    years = pd.read_csv(path, usecols=["yearID"], low_memory=False)["yearID"]
    return int(pd.to_numeric(years, errors="coerce").max() or 0)


@functools.lru_cache(maxsize=2)
def _lahman_recent_hitter_keys(last_season: int, base_dir: str) -> dict[str, tuple[str, ...]]:
    """Normalized name -> Lahman playerIDs of hitters in the projection pool's window (30+ G and 75+ AB)."""
    import os

    import pandas as pd

    from player_name_normalization import normalize_player_name_for_merge

    bat_path = os.path.join(base_dir, "Batting.csv")
    people_path = os.path.join(base_dir, "People.csv")
    if not (os.path.exists(bat_path) and os.path.exists(people_path)):
        return {}
    bat = pd.read_csv(bat_path, usecols=["playerID", "yearID", "G", "AB"], low_memory=False)
    bat = bat[pd.to_numeric(bat["yearID"], errors="coerce").between(last_season - _RECENT_WINDOW + 1, last_season)]
    totals = bat.groupby("playerID")[["G", "AB"]].sum()
    ids = set(totals[(totals["G"] >= 30) & (totals["AB"] >= 75)].index.astype(str))
    people = pd.read_csv(people_path, usecols=["playerID", "nameFirst", "nameLast"], low_memory=False)
    people = people[people["playerID"].astype(str).isin(ids)]
    out: dict[str, list[str]] = {}
    for p in people.itertuples(index=False):
        name = f"{str(p.nameFirst or '').strip()} {str(p.nameLast or '').strip()}".strip()
        key = normalize_player_name_for_merge(name)
        if key:
            out.setdefault(key, []).append(str(p.playerID))
    return {k: tuple(v) for k, v in out.items()}


@functools.lru_cache(maxsize=2)
def _lahman_career_primary(base_dir: str) -> dict[str, str]:
    """Lahman playerID -> career primary position (most career games; LF/CF/RF as OF), like ``careerPrimaryPos``."""
    import os

    import pandas as pd

    path = os.path.join(base_dir, "Fielding.csv")
    if not os.path.exists(path):
        return {}
    fielding = pd.read_csv(path, usecols=["playerID", "POS", "G"], low_memory=False)
    fielding["POS"] = fielding["POS"].replace({"LF": "OF", "CF": "OF", "RF": "OF"})
    fielding = fielding[fielding["POS"].isin(["C", "1B", "2B", "3B", "SS", "OF", "P", "DH"])]
    games = fielding.groupby(["playerID", "POS"], as_index=False)["G"].sum()
    games = games.sort_values(["playerID", "G", "POS"], ascending=[True, False, True]).drop_duplicates("playerID")
    return {str(p): str(pos) for p, pos in zip(games["playerID"], games["POS"])}


# Lahman team codes -> the abbreviations market lists use, and market aliases -> one spelling. Used only to tell apart
# two recent hitters who share a name (the Dodgers' and the Athletics' Max Muncy).
_LAHMAN_TEAM_ABBR = {"CHA": "CWS", "CHN": "CHC", "KCA": "KC", "LAN": "LAD", "NYA": "NYY", "NYN": "NYM", "SDN": "SD",
                     "SFN": "SF", "SLN": "STL", "TBA": "TB", "WAS": "WSH", "OAK": "ATH", "FLO": "MIA", "ANA": "LAA",
                     "CAL": "LAA", "MON": "WSH"}
_MARKET_TEAM_ALIASES = {"AZ": "ARI", "CHW": "CWS", "KCR": "KC", "SDP": "SD", "SFG": "SF", "TBR": "TB", "WSN": "WSH",
                        "WAS": "WSH", "OAK": "ATH", "LV": "ATH", "FA": ""}


def normalize_team_abbr(raw: Any) -> str:
    text = str(raw or "").strip().upper()
    if not text or text in ("NAN", "NONE"):
        return ""
    return _MARKET_TEAM_ALIASES.get(text, _LAHMAN_TEAM_ABBR.get(text, text))


@functools.lru_cache(maxsize=2)
def _lahman_season_teams(season: int, base_dir: str) -> dict[str, frozenset[str]]:
    """Lahman playerID -> the team abbreviations he batted for in ``season``."""
    import os

    import pandas as pd

    path = os.path.join(base_dir, "Batting.csv")
    if not os.path.exists(path):
        return {}
    bat = pd.read_csv(path, usecols=["playerID", "yearID", "teamID"], low_memory=False)
    bat = bat[pd.to_numeric(bat["yearID"], errors="coerce") == int(season)]
    out: dict[str, set[str]] = {}
    for p in bat.itertuples(index=False):
        out.setdefault(str(p.playerID), set()).add(normalize_team_abbr(p.teamID))
    return {k: frozenset(v) for k, v in out.items()}


def _link_market_name(name: str, team: str, name_keys: dict[str, tuple[str, ...]], season_teams: dict) -> str:
    """The one Lahman hitter a market row names: a unique name, or a shared name settled by last season's team."""
    from player_name_normalization import normalize_player_name_for_merge

    ids = (name_keys or {}).get(normalize_player_name_for_merge(name)) or ()
    if len(ids) == 1:
        return ids[0]
    team = normalize_team_abbr(team)
    if len(ids) > 1 and team:
        hits = [pid for pid in ids if team in (season_teams.get(pid) or ())]
        if len(hits) == 1:
            return hits[0]
    return ""


def market_rows_eligibility(
    names: Any,
    teams: Any = None,
    *,
    season: int | None = None,
    current: dict[int, dict[str, Any]] | None = None,
    name_keys: dict[str, tuple[str, ...]] | None = None,
    career_primary: dict[str, str] | None = None,
    base_dir: str = "",
    **kwargs: Any,
) -> list[dict[str, Any]]:
    """One record per market row (same order as ``names``), like ``market_player_eligibility`` but a shared name is
    settled by the row's MLB team when exactly one of the recent hitters with that name played for it last season."""
    import os

    base_dir = base_dir or os.path.dirname(os.path.abspath(__file__))
    if season is None:
        latest = _lahman_latest_season(base_dir)
        season = latest + 1 if latest else 0
    season = int(season or 0)
    if current is None:
        current = current_season_fielding(season) if season else {}
    if name_keys is None:
        try:
            name_keys = _lahman_recent_hitter_keys(season - 1, base_dir)
        except Exception:
            name_keys = {}
    try:
        season_teams = _lahman_season_teams(season - 1, base_dir)
    except Exception:
        season_teams = {}
    names = [str(n or "").strip() for n in (names or [])]
    teams = list(teams) if teams is not None else [""] * len(names)
    linked = [_link_market_name(n, t, name_keys or {}, season_teams) for n, t in zip(names, teams)]
    by_name = market_player_eligibility(names, season=season, current=current, name_keys=name_keys,
                                        career_primary=career_primary, base_dir=base_dir, **kwargs)
    pending = sorted({pid for pid, n in zip(linked, names) if pid and not (by_name.get(n) or {}).get("lahman_id")})
    extra: dict[str, dict[str, Any]] = {}
    if pending:
        if career_primary is None:
            try:
                career_primary = _lahman_career_primary(base_dir)
            except Exception:
                career_primary = {}
        extra = lahman_player_eligibility(season, pending, current=current or {},
                                          fallback_primary={p: (career_primary or {}).get(p) or "DH" for p in pending},
                                          base_dir=base_dir, **kwargs)
    out: list[dict[str, Any]] = []
    for name, pid in zip(names, linked):
        rec = by_name.get(name) or {}
        if pid and not rec.get("lahman_id") and pid in extra:
            rec = dict(extra[pid])
            rec["lahman_id"] = pid
        out.append(dict(rec))
    return out


def market_player_eligibility(
    names: Any,
    *,
    season: int | None = None,
    current: dict[int, dict[str, Any]] | None = None,
    name_keys: dict[str, tuple[str, ...]] | None = None,
    career_primary: dict[str, str] | None = None,
    base_dir: str = "",
    **kwargs: Any,
) -> dict[str, dict[str, Any]]:
    """Market name -> {"positions", "primary", "mlbam", "lahman_id", "source"} (positions empty = unavailable)."""
    import os

    from player_name_normalization import normalize_player_name_for_merge

    base_dir = base_dir or os.path.dirname(os.path.abspath(__file__))
    if season is None:
        latest = _lahman_latest_season(base_dir)
        season = latest + 1 if latest else 0
    season = int(season or 0)
    if current is None:
        current = current_season_fielding(season) if season else {}
    if name_keys is None:
        try:
            name_keys = _lahman_recent_hitter_keys(season - 1, base_dir)
        except Exception:
            name_keys = {}
    if career_primary is None:
        try:
            career_primary = _lahman_career_primary(base_dir)
        except Exception:
            career_primary = {}
    names = [str(n or "").strip() for n in (names or [])]
    linked: dict[str, str] = {}
    for name in names:
        ids = (name_keys or {}).get(normalize_player_name_for_merge(name)) or ()
        if len(ids) == 1:
            linked[name] = ids[0]
    lahman_ids = sorted(set(linked.values()))
    fallback = {pid: (career_primary or {}).get(pid) or "DH" for pid in lahman_ids}
    lahman = lahman_player_eligibility(season, lahman_ids, current=current or {}, fallback_primary=fallback,
                                       base_dir=base_dir, **kwargs) if lahman_ids else {}
    mlb_by_key: dict[str, list[int]] = {}
    for mid, info in (current or {}).items():
        key = normalize_player_name_for_merge(info.get("name", ""))
        if key:
            mlb_by_key.setdefault(key, []).append(int(mid))
    min_games = int(kwargs.get("min_games", MIN_GAMES))
    out: dict[str, dict[str, Any]] = {}
    for name in names:
        pid = linked.get(name)
        if pid and pid in lahman:
            rec = dict(lahman[pid])
            rec["lahman_id"] = pid
            out[name] = rec
            continue
        hits = mlb_by_key.get(normalize_player_name_for_merge(name)) or []
        if len(hits) == 1:
            info = (current or {}).get(hits[0]) or {}
            positions = positions_from_games(info.get("games") or {}, min_games=min_games)
            primary = _hitting_primary(info.get("primary"))
            if primary:
                positions.add(primary)
            out[name] = {"positions": positions, "primary": primary, "mlbam": hits[0], "lahman_id": "",
                         "source": f"season {season}" if positions else ""}
            continue
        out[name] = {"positions": set(), "primary": "", "mlbam": None, "lahman_id": "", "source": "unavailable"}
    return out


MARKET_TEAM_COLS = ("FantasyPros Team", "MLB Team", "TEAM", "Team")
LAHMAN_ID_COL = "Lahman ID"


def attach_market_eligibility(df: Any, *, name_col: str = "fullName", **kwargs: Any) -> Any:
    """Give a market-only pool the canonical ``Eligible Positions``, ``Primary Position``, ``MLBAM ID``,
    ``Eligibility Source`` and ``Lahman ID`` (the projection pool's playerID; "" when the row is not linked).
    Unresolved players get empty positions and source "unavailable"."""
    if df is None or getattr(df, "empty", True) or name_col not in df.columns:
        return df
    out = df.copy()
    team_col = next((c for c in MARKET_TEAM_COLS if c in out.columns), "")
    teams = list(out[team_col]) if team_col else None
    rows = market_rows_eligibility(list(out[name_col].astype(str)), teams, **kwargs)
    elig: list[str] = []
    prim: list[str] = []
    mlbam: list[Any] = []
    source: list[str] = []
    lahman: list[str] = []
    for name, rec in zip(out[name_col].astype(str), rows):
        lahman.append(str(rec.get("lahman_id") or ""))
        positions = rec.get("positions") or set()
        if "shohei ohtani" in name.lower():
            # Same two-way rule as the projection pool.
            elig.append("DH/UTIL/P")
            prim.append("DH")
        else:
            elig.append(format_positions(positions) if positions else "")
            prim.append(rec.get("primary") or "")
        mlbam.append(rec.get("mlbam"))
        source.append(rec.get("source") or ("unavailable" if not positions else ""))
    out[ELIGIBLE_COL] = elig
    out["Primary Position"] = prim
    out["MLBAM ID"] = mlbam
    out[SOURCE_COL] = source
    out[LAHMAN_ID_COL] = lahman
    return out


def eligible_mask(df: Any, position: Any) -> Any:
    """Boolean Series: rows eligible at ``position`` (games-played rule; every eligible position counts)."""
    import pandas as pd

    if df is None or getattr(df, "empty", True):
        return pd.Series([], dtype=bool)
    return positions_column(df).map(lambda toks: can_play(toks, position)).astype(bool)
