"""Simulated Next Pick: the user's current roster plus one proposed player, category by category.

Pure computation (no Streamlit). Callers hand in plain data:

- the current roster of the team the authoritative fantasy context selected
  (``roster_players_from_league_context`` reads it from a league context dict),
- the projection pool (a DataFrame with one row per player),
- the categories to score (``resolve_scoring_categories`` reads them from the league context).

Aggregation rules:

- Counting stats are summed over the players that have a value.
- Rate stats are combined through their denominators, never averaged:
  AVG and SLG are AB-weighted (equivalently H/AB and TB/AB), OBP and OPS are PA-weighted
  (OBP falls back to (H+BB+HBP)/(AB+BB+HBP+SF) components), ERA is 9*ER/IP (IP-weighted),
  WHIP is (BB+H)/IP (IP-weighted).
- A player who is not in the projection pool, or a stat the pool does not carry, is reported
  and never counted as zero. A category whose data or weights are missing is marked
  "insufficient data" instead of being estimated.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable

import pandas as pd

DEFAULT_HITTING_CATEGORIES: tuple[str, ...] = ("HR", "RBI", "R", "SB", "AVG", "OPS")
DEFAULT_PITCHING_CATEGORIES: tuple[str, ...] = ()

STATUS_COMPLETE = "complete"
STATUS_PARTIAL = "partial"
STATUS_INSUFFICIENT = "insufficient data"

SOURCE_NOT_SPECIFIED = "source not specified"
UNKNOWN_POSITION = "Unknown"

HITTING = "hitting"
PITCHING = "pitching"

_PITCHER_TOKENS = frozenset({"P", "SP", "RP"})
_NON_POSITION_SLOTS = frozenset({"BN", "BENCH", "IL", "DL", "NA", "IR", "RES", "RESERVE", "MINORS"})

_CATEGORY_ALIASES = {
    "BA": "AVG",
    "S": "SV",
    "SAVES": "SV",
    "SO": "K",
    "KS": "K",
    "STRIKEOUTS": "K",
    "WINS": "W",
    "HOLDS": "HLD",
    "RUNS": "R",
    "STOLEN BASES": "SB",
    "HOME RUNS": "HR",
}


@dataclass(frozen=True)
class StatSpec:
    """How one category is read from the pool and combined across a roster."""

    key: str
    group: str
    kind: str  # "count" | "rate"
    count_cols: tuple[str, ...] = ()
    # (rate column, weight column) pairs in order of preference; the first pair the pool has wins.
    rate_pairs: tuple[tuple[str, str], ...] = ()
    weight_label: str = ""
    # (numerator columns, denominator columns) fallbacks when no rate/weight pair exists.
    components: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...] = ()
    multiplier: float = 1.0
    lower_is_better: bool = False


def _count(key: str, group: str, *extra: str) -> StatSpec:
    cols = (f"proj_{key}",) + tuple(f"proj_{e}" for e in extra) + (key,) + tuple(extra)
    return StatSpec(key=key, group=group, kind="count", count_cols=cols)


STAT_SPECS: dict[str, StatSpec] = {
    # Hitting counting stats.
    **{k: _count(k, HITTING) for k in ("R", "HR", "RBI", "SB", "H", "BB", "2B", "3B", "TB", "XBH", "CS")},
    # Hitting rate stats.
    "AVG": StatSpec(
        key="AVG", group=HITTING, kind="rate",
        rate_pairs=(("proj_BA", "proj_AB"), ("proj_AVG", "proj_AB"), ("BA", "AB"), ("AVG", "AB")),
        weight_label="AB-weighted",
        components=((("proj_H",), ("proj_AB",)), (("H",), ("AB",))),
    ),
    "OBP": StatSpec(
        key="OBP", group=HITTING, kind="rate",
        rate_pairs=(("proj_OBP", "proj_PA"), ("OBP", "PA")),
        weight_label="PA-weighted",
        components=(
            (("proj_H", "proj_BB", "proj_HBP"), ("proj_AB", "proj_BB", "proj_HBP", "proj_SF")),
            (("H", "BB", "HBP"), ("AB", "BB", "HBP", "SF")),
        ),
    ),
    "SLG": StatSpec(
        key="SLG", group=HITTING, kind="rate",
        rate_pairs=(("proj_SLG", "proj_AB"), ("SLG", "AB")),
        weight_label="AB-weighted",
        components=((("proj_TB",), ("proj_AB",)), (("TB",), ("AB",))),
    ),
    "OPS": StatSpec(
        key="OPS", group=HITTING, kind="rate",
        rate_pairs=(("proj_OPS", "proj_PA"), ("proj_OPS", "proj_AB"), ("OPS", "PA"), ("OPS", "AB")),
        weight_label="PA-weighted",
    ),
    # Pitching counting stats.
    "W": _count("W", PITCHING),
    "SV": _count("SV", PITCHING, "S"),
    "K": StatSpec(key="K", group=PITCHING, kind="count",
                  # Never the hitters' SO column: batter strikeouts are not pitching K.
                  count_cols=("proj_K", "proj_pitch_K", "proj_pitch_SO", "K", "pitch_K", "pitch_SO")),
    "QS": _count("QS", PITCHING),
    "HLD": _count("HLD", PITCHING),
    "IP": _count("IP", PITCHING),
    "L": _count("L", PITCHING),
    # Pitching rate stats.
    "ERA": StatSpec(
        key="ERA", group=PITCHING, kind="rate",
        rate_pairs=(("proj_ERA", "proj_IP"), ("ERA", "IP")),
        weight_label="IP-weighted",
        components=((("proj_ER",), ("proj_IP",)), (("ER",), ("IP",))),
        multiplier=9.0,
        lower_is_better=True,
    ),
    "WHIP": StatSpec(
        key="WHIP", group=PITCHING, kind="rate",
        rate_pairs=(("proj_WHIP", "proj_IP"), ("WHIP", "IP")),
        weight_label="IP-weighted",
        components=(
            (("proj_BB_allowed", "proj_H_allowed"), ("proj_IP",)),
            (("BB_allowed", "H_allowed"), ("IP",)),
        ),
        lower_is_better=True,
    ),
}

PITCHING_CATEGORY_KEYS = frozenset(k for k, s in STAT_SPECS.items() if s.group == PITCHING)


def normalize_category(token: Any) -> str:
    text = str(token or "").strip().upper()
    return _CATEGORY_ALIASES.get(text, text)


# ── Small helpers ────────────────────────────────────────────────────────────


def _clean_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and math.isnan(value):
        return ""
    if isinstance(value, (list, tuple, set)):
        parts = [_clean_text(v) for v in value]
        return "/".join(p for p in parts if p)
    text = str(value).strip()
    return "" if text.lower() in ("nan", "none", "null", "<na>") else text


def _num(value: Any) -> float | None:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(out) or math.isinf(out):
        return None
    return out


def _default_normalize(name: Any) -> str:
    try:
        from player_name_normalization import normalize_player_name_for_merge

        return normalize_player_name_for_merge(name)
    except Exception:
        return " ".join(str(name or "").strip().lower().split())


def _pool_name_col(pool: pd.DataFrame, name_col: str | None) -> str | None:
    if name_col and name_col in pool.columns:
        return name_col
    for col in ("fullName", "Player", "player_name", "Name", "PlayerName"):
        if col in pool.columns:
            return col
    return None


_ID_COLS = ("player_id", "playerID", "mlbam_id", "MLBAMID", "key_mlbam", "playerId")


# ── Roster and category inputs from a league context ─────────────────────────


def roster_players_from_league_context(
    context: dict[str, Any] | None,
    team_name: str | None = None,
) -> tuple[str, list[dict[str, Any]]]:
    """(team, players) for the context's selected team (``my_team_name`` unless one is given).

    Each player is ``{"player_name", "positions", "player_id", "slot", "source_row"}``.
    """
    if not isinstance(context, dict):
        return "", []
    rosters = context.get("league_rosters") or {}
    team = str(team_name or context.get("my_team_name") or "").strip()
    if not team or not isinstance(rosters, dict):
        return team, []
    entry = rosters.get(team)
    if not isinstance(entry, dict):
        for key, val in rosters.items():
            if isinstance(val, dict) and str(val.get("team_name") or key).strip() == team:
                entry = val
                break
    if not isinstance(entry, dict):
        return team, []
    players: list[dict[str, Any]] = []
    for raw in entry.get("players") or []:
        if not isinstance(raw, dict):
            continue
        src = raw.get("source_row") if isinstance(raw.get("source_row"), dict) else {}
        name = _clean_text(raw.get("player_name") or raw.get("fullName") or raw.get("Player")
                           or src.get("fullName") or src.get("Player"))
        if not name:
            continue
        slot = ""
        for key in ("slot", "roster_slot", "lineup_slot", "Slot", "Roster Slot", "Lineup Slot"):
            slot = _clean_text(raw.get(key)) or _clean_text(src.get(key))
            if slot:
                break
        players.append({
            "player_name": name,
            "positions": raw.get("positions") or [],
            "player_id": _clean_text(raw.get("player_id")),
            "slot": slot,
            "source_row": dict(src),
        })
    return team, players


def player_owner_in_context(context: dict[str, Any] | None, player_name: str, normalize_name=None) -> str:
    """Fantasy team that already rosters ``player_name`` in the context ('' when nobody)."""
    if not isinstance(context, dict):
        return ""
    norm = normalize_name or _default_normalize
    want = norm(player_name)
    if not want:
        return ""
    for key, entry in (context.get("league_rosters") or {}).items():
        if not isinstance(entry, dict):
            continue
        for p in entry.get("players") or []:
            if isinstance(p, dict) and norm(p.get("player_name") or "") == want:
                return str(entry.get("team_name") or key).strip()
    return ""


def resolve_scoring_categories(
    context: dict[str, Any] | None,
    *,
    format_categories_fn: Callable[[dict[str, Any]], Iterable[str]] | None = None,
) -> tuple[tuple[str, ...], tuple[str, ...], str]:
    """(hitting categories, pitching categories, label of where they came from)."""
    if not isinstance(context, dict):
        return DEFAULT_HITTING_CATEGORIES, DEFAULT_PITCHING_CATEGORIES, (
            "Default categories (no league scoring settings available)"
        )
    settings = context.get("scoring_settings") if isinstance(context.get("scoring_settings"), dict) else {}
    meta = context.get("metadata") if isinstance(context.get("metadata"), dict) else {}

    def _norm_list(raw: Any) -> list[str]:
        if not isinstance(raw, (list, tuple)):
            return []
        out: list[str] = []
        for item in raw:
            tok = normalize_category(item)
            if tok and tok not in out:
                out.append(tok)
        return out

    hit = _norm_list(settings.get("hitter_categories"))
    pitch = (
        _norm_list(settings.get("pitcher_categories"))
        or _norm_list(settings.get("pitching_categories"))
        or _norm_list(meta.get("pitching_categories"))
    )
    if hit or pitch:
        # Anything listed under hitters that is really a pitching stat is scored with the pitchers.
        moved = [c for c in hit if c in PITCHING_CATEGORY_KEYS]
        hit = [c for c in hit if c not in PITCHING_CATEGORY_KEYS]
        pitch = list(dict.fromkeys(pitch + moved))
        return tuple(hit), tuple(pitch), "League scoring settings"

    fmt = str(context.get("fantasy_format") or "").strip()
    if fmt:
        cats: list[str] = []
        try:
            if format_categories_fn is None:
                from fantasy_waiver_wire import waiver_categories_for_context as format_categories_fn  # type: ignore[no-redef]
            cats = [normalize_category(c) for c in format_categories_fn(context)]
        except Exception:
            cats = []
        if cats:
            cats = list(dict.fromkeys(cats))
            hit = [c for c in cats if c not in PITCHING_CATEGORY_KEYS]
            pitch = [c for c in cats if c in PITCHING_CATEGORY_KEYS]
            return tuple(hit), tuple(pitch), f"League format standard categories ({fmt})"
    return DEFAULT_HITTING_CATEGORIES, DEFAULT_PITCHING_CATEGORIES, (
        "Default categories (league scoring settings not specified)"
    )


def describe_projection_source(
    pool: pd.DataFrame | None,
    *,
    source: str | None = None,
    horizon: str | None = None,
) -> tuple[str, str]:
    """(source, horizon) from explicit values, then pool metadata, else 'source not specified'."""
    attrs = getattr(pool, "attrs", {}) or {}
    src = _clean_text(source) or _clean_text(attrs.get("projection_source"))
    hzn = _clean_text(horizon) or _clean_text(attrs.get("projection_horizon"))
    if not src and isinstance(pool, pd.DataFrame) and "Projection Source" in pool.columns:
        vals = sorted({_clean_text(v) for v in pool["Projection Source"].tolist()} - {""})
        if vals:
            src = ", ".join(vals)
    if not hzn and isinstance(pool, pd.DataFrame):
        cols = {str(c).lower() for c in pool.columns}
        if any(c.startswith("ros_") or "rest_of_season" in c for c in cols):
            hzn = "Rest of season"
    return src or SOURCE_NOT_SPECIFIED, hzn or "Projection horizon not specified"


# ── Result objects ───────────────────────────────────────────────────────────


@dataclass
class RosterRow:
    player: str
    position: str
    position_source: str
    matched: bool
    is_candidate: bool = False


@dataclass
class CategoryImpact:
    category: str
    group: str
    kind: str
    current: float | None
    player: float | None
    resulting: float | None
    change: float | None
    status: str
    method: str
    lower_is_better: bool = False
    missing_players: list[str] = field(default_factory=list)
    note: str = ""


@dataclass
class SimulatedPickResult:
    team: str
    candidate: str
    roster: list[RosterRow]
    categories: list[CategoryImpact]
    category_source: str
    projection_source: str
    projection_horizon: str
    unmatched_players: list[str]
    candidate_matched: bool
    candidate_row: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)

    @property
    def has_insufficient_data(self) -> bool:
        return any(c.status != STATUS_COMPLETE for c in self.categories)

    def missing_stats(self) -> dict[str, list[str]]:
        """Category -> players missing that stat (or the reason when the whole stat is missing)."""
        out: dict[str, list[str]] = {}
        for c in self.categories:
            if c.status == STATUS_COMPLETE:
                continue
            out[c.category] = list(c.missing_players) or ([c.note] if c.note else [])
        return out

    def current_roster_frame(self) -> pd.DataFrame:
        rows = [r for r in self.roster if not r.is_candidate]
        return _roster_rows_frame(rows)

    def roster_frame(self) -> pd.DataFrame:
        return _roster_rows_frame(self.roster)

    def impact_frame(self) -> pd.DataFrame:
        rows = []
        for c in self.categories:
            rows.append({
                "Category": c.category,
                "Group": c.group.title(),
                "Current team": c.current,
                "Proposed player": c.player,
                "Resulting team": c.resulting,
                "Change": c.change,
                "Status": c.status,
                "Method": c.method,
            })
        return pd.DataFrame(rows, columns=[
            "Category", "Group", "Current team", "Proposed player", "Resulting team", "Change", "Status", "Method",
        ])


def _roster_rows_frame(rows: list[RosterRow]) -> pd.DataFrame:
    return pd.DataFrame(
        [{
            "Position": r.position,
            "Player": r.player + (" (Simulated Next Pick)" if r.is_candidate else ""),
            "Projection": "matched" if r.matched else "not found in projections",
        } for r in rows],
        columns=["Position", "Player", "Projection"],
    )


# ── Matching and positions ───────────────────────────────────────────────────


class _PoolIndex:
    def __init__(self, pool: pd.DataFrame | None, name_col: str | None, normalize_name):
        self.pool = pool if isinstance(pool, pd.DataFrame) else pd.DataFrame()
        self.norm = normalize_name
        self.by_name: dict[str, int] = {}
        self.by_id: dict[str, int] = {}
        col = _pool_name_col(self.pool, name_col) if not self.pool.empty else None
        if col is not None:
            for pos, val in enumerate(self.pool[col].tolist()):
                key = self.norm(val)
                if key and key not in self.by_name:
                    self.by_name[key] = pos
        for id_col in _ID_COLS:
            if id_col in self.pool.columns:
                for pos, val in enumerate(self.pool[id_col].tolist()):
                    key = _clean_text(val)
                    if key and key not in self.by_id:
                        self.by_id[key] = pos

    def find(self, name: str, player_id: str = "") -> dict[str, Any] | None:
        pos = None
        if player_id and player_id in self.by_id:
            pos = self.by_id[player_id]
        if pos is None:
            pos = self.by_name.get(self.norm(name))
        if pos is None:
            return None
        return self.pool.iloc[pos].to_dict()


_POSITION_FIELDS = (
    ("Primary Position", "Primary Position"),
    ("primaryPos", "primaryPos"),
    ("Position", "Position"),
    ("position", "Position"),
    ("Pos", "Position"),
    ("positions", "eligible positions"),
    ("Eligible Positions", "eligible positions"),
    ("eligible_positions", "eligible positions"),
    ("careerPrimaryPos", "career primary position"),
)


def best_position(roster_player: dict[str, Any] | None, pool_row: dict[str, Any] | None) -> tuple[str, str]:
    """(position text, where it came from); never blank — 'Unknown' when nothing is known."""
    rp = roster_player or {}
    src = rp.get("source_row") if isinstance(rp.get("source_row"), dict) else {}
    league_positions = _clean_text(rp.get("positions"))
    if league_positions:
        return league_positions, "league roster"
    for field_name, label in _POSITION_FIELDS:
        for origin, record in (("league roster", src), ("projection pool", pool_row or {})):
            val = _clean_text(record.get(field_name)) if isinstance(record, dict) else ""
            if val:
                return val, f"{label} ({origin})"
    slot = _clean_text(rp.get("slot"))
    if slot and slot.upper() not in _NON_POSITION_SLOTS:
        return slot, "roster slot"
    return UNKNOWN_POSITION, "unknown"


def _position_tokens(position: str) -> set[str]:
    raw = str(position or "").replace(",", "/").replace(";", "/").split("/")
    return {t.strip().upper() for t in raw if t.strip()}


# ── Category math ────────────────────────────────────────────────────────────


def _choose_method(spec: StatSpec, columns: set[str]) -> tuple[str, Any, str]:
    """('count', col, label) | ('rate', (rate, weight), label) | ('components', (num, den), label) | ('', None, reason)."""
    if spec.kind == "count":
        for col in spec.count_cols:
            if col in columns:
                basis = "projected" if col.startswith("proj_") else "pool column"
                return "count", col, f"sum of {basis} {col}"
        return "", None, f"the projection source has no {spec.key} column"
    for rate_col, weight_col in spec.rate_pairs:
        if rate_col in columns and weight_col in columns:
            return "rate", (rate_col, weight_col), f"{spec.weight_label} ({rate_col} x {weight_col})"
    for num_cols, den_cols in spec.components:
        if all(c in columns for c in num_cols + den_cols):
            formula = f"{'9*' if spec.multiplier == 9 else ''}({'+'.join(num_cols)})/({'+'.join(den_cols)})"
            return "components", (num_cols, den_cols), f"from components {formula}"
    rate_present = [r for r, _w in spec.rate_pairs if r in columns]
    if rate_present:
        return "", None, (
            f"{spec.key} weights are missing ({spec.weight_label.replace('-weighted', '')} not in the projection "
            "source), so it cannot be combined across players"
        )
    return "", None, f"the projection source has no {spec.key} data"


def _player_term(row: dict[str, Any] | None, spec: StatSpec, method: str, cols: Any):
    """Count value, or (numerator, denominator) for rates; None when the player lacks the data."""
    if row is None:
        return None
    if method == "count":
        return _num(row.get(cols))
    if method == "rate":
        rate_col, weight_col = cols
        rate, weight = _num(row.get(rate_col)), _num(row.get(weight_col))
        if rate is None or weight is None or weight <= 0:
            return None
        return rate * weight / spec.multiplier, weight
    if method == "components":
        num_cols, den_cols = cols
        nums = [_num(row.get(c)) for c in num_cols]
        dens = [_num(row.get(c)) for c in den_cols]
        if any(v is None for v in nums + dens):
            return None
        den = sum(dens)
        if den <= 0:
            return None
        return sum(nums), den
    return None


def _rate_value(num: float, den: float, spec: StatSpec) -> float | None:
    return spec.multiplier * num / den if den > 0 else None


@dataclass
class _Member:
    name: str
    row: dict[str, Any] | None
    groups: frozenset[str]


def _groups_for(position: str, row: dict[str, Any] | None) -> frozenset[str]:
    tokens = _position_tokens(position) if position != UNKNOWN_POSITION else set()
    if tokens:
        pitch = bool(tokens & _PITCHER_TOKENS)
        hit = bool(tokens - _PITCHER_TOKENS)
        out = set()
        if hit:
            out.add(HITTING)
        if pitch:
            out.add(PITCHING)
        return frozenset(out)
    if row is None:
        # Unmatched with no position: it could count anywhere, so it is missing everywhere.
        return frozenset({HITTING, PITCHING})
    ip = _num(row.get("proj_IP")) or _num(row.get("IP"))
    ab = _num(row.get("proj_AB")) or _num(row.get("AB")) or _num(row.get("proj_PA")) or _num(row.get("PA"))
    if ip and not ab:
        return frozenset({PITCHING})
    return frozenset({HITTING})


def _category_impact(
    cat: str,
    spec: StatSpec | None,
    roster: list[_Member],
    candidate: _Member,
    columns: set[str],
) -> CategoryImpact:
    if spec is None:
        return CategoryImpact(cat, "other", "", None, None, None, None, STATUS_INSUFFICIENT,
                              "not supported", note=f"{cat} is not a category this simulation can compute")
    method, cols, label = _choose_method(spec, columns)
    if not method:
        return CategoryImpact(cat, spec.group, spec.kind, None, None, None, None, STATUS_INSUFFICIENT,
                              "unavailable", spec.lower_is_better, note=label)

    relevant = [m for m in roster if spec.group in m.groups]
    missing: list[str] = []
    terms = []
    for m in relevant:
        t = _player_term(m.row, spec, method, cols)
        if t is None:
            missing.append(m.name)
        else:
            terms.append(t)

    notes: list[str] = []
    cand_relevant = spec.group in candidate.groups
    cand_term = _player_term(candidate.row, spec, method, cols) if cand_relevant else None

    if spec.kind == "count":
        current = float(sum(terms)) if (terms or not relevant) else None
        if not relevant:
            notes.append(f"no current {spec.group} players")
        player = cand_term if cand_relevant else None
    else:
        num = sum(t[0] for t in terms)
        den = sum(t[1] for t in terms)
        current = _rate_value(num, den, spec) if terms else None
        if not relevant:
            notes.append(f"no current {spec.group} players")
        player = _rate_value(cand_term[0], cand_term[1], spec) if cand_term is not None else None

    status = STATUS_COMPLETE
    if missing:
        status = STATUS_PARTIAL if terms else STATUS_INSUFFICIENT
        notes.append("current total excludes players without data: " + ", ".join(missing))
    if cand_relevant and cand_term is None:
        status = STATUS_INSUFFICIENT
        notes.append(f"no {spec.key} projection for {candidate.name}")

    if not cand_relevant:
        resulting = current
        change = 0.0 if current is not None else None
        notes.append(f"{candidate.name} does not contribute to {spec.group}")
    elif cand_term is None:
        resulting = None
        change = None
    elif spec.kind == "count":
        resulting = (current + cand_term) if current is not None else None
        change = cand_term if current is not None else None
    else:
        num_after = sum(t[0] for t in terms) + cand_term[0]
        den_after = sum(t[1] for t in terms) + cand_term[1]
        if current is None and relevant:
            resulting = None  # the current team rate is unknown, so the combined one is too
        else:
            resulting = _rate_value(num_after, den_after, spec)
        change = (resulting - current) if (resulting is not None and current is not None) else None

    return CategoryImpact(
        category=cat, group=spec.group, kind=spec.kind, current=current, player=player,
        resulting=resulting, change=change, status=status, method=label,
        lower_is_better=spec.lower_is_better, missing_players=missing, note="; ".join(notes),
    )


def compute_simulated_next_pick(
    *,
    team_name: str,
    roster_players: list[dict[str, Any]],
    candidate_name: str,
    projection_pool: pd.DataFrame | None,
    hitting_categories: Iterable[str] | None = None,
    pitching_categories: Iterable[str] | None = None,
    category_source: str = "",
    projection_source: str | None = None,
    projection_horizon: str | None = None,
    name_col: str | None = None,
    normalize_name: Callable[[Any], str] | None = None,
) -> SimulatedPickResult:
    """Current roster + proposed player, per category, with every gap reported."""
    norm = normalize_name or _default_normalize
    pool = projection_pool if isinstance(projection_pool, pd.DataFrame) else pd.DataFrame()
    index = _PoolIndex(pool, name_col, norm)
    columns = {str(c) for c in pool.columns}
    candidate_name = str(candidate_name or "").strip()
    cand_key = norm(candidate_name)

    roster_rows: list[RosterRow] = []
    members: list[_Member] = []
    unmatched: list[str] = []
    warnings: list[str] = []
    seen: set[str] = set()
    candidate_on_roster = False
    for rp in roster_players or []:
        name = _clean_text(rp.get("player_name") or rp.get("Player") or rp.get("fullName"))
        if not name:
            continue
        key = norm(name)
        if key in seen:
            continue
        seen.add(key)
        if key and key == cand_key:
            candidate_on_roster = True
        row = index.find(name, _clean_text(rp.get("player_id")))
        position, pos_src = best_position(rp, row)
        roster_rows.append(RosterRow(name, position, pos_src, row is not None))
        members.append(_Member(name, row, _groups_for(position, row)))
        if row is None:
            unmatched.append(name)

    cand_row = index.find(candidate_name) if candidate_name else None
    cand_pos, cand_pos_src = best_position({}, cand_row)
    candidate = _Member(candidate_name, cand_row, _groups_for(cand_pos, cand_row))
    if candidate_on_roster:
        warnings.append(f"{candidate_name} is already on {team_name}; nothing is added.")
        candidate = _Member(candidate_name, None, frozenset())
    else:
        roster_rows.append(RosterRow(candidate_name, cand_pos, cand_pos_src, cand_row is not None, is_candidate=True))
        if cand_row is None:
            warnings.append(f"{candidate_name} was not found in the projection source.")

    if pool.empty:
        warnings.append("No projection data is loaded, so no category can be computed.")
    if unmatched:
        warnings.append("Not found in projections (not counted as zero): " + ", ".join(unmatched))

    cats: list[str] = []
    for c in list(hitting_categories if hitting_categories is not None else DEFAULT_HITTING_CATEGORIES) + list(
        pitching_categories if pitching_categories is not None else DEFAULT_PITCHING_CATEGORIES
    ):
        tok = normalize_category(c)
        if tok and tok not in cats:
            cats.append(tok)
    impacts = [_category_impact(c, STAT_SPECS.get(c), members, candidate, columns) for c in cats]
    if any(i.status == STATUS_INSUFFICIENT for i in impacts):
        warnings.append("Some categories have insufficient data: "
                        + ", ".join(i.category for i in impacts if i.status == STATUS_INSUFFICIENT))

    src, hzn = describe_projection_source(pool, source=projection_source, horizon=projection_horizon)
    return SimulatedPickResult(
        team=str(team_name or "").strip(),
        candidate=candidate_name,
        roster=roster_rows,
        categories=impacts,
        category_source=category_source or "Default categories",
        projection_source=src,
        projection_horizon=hzn,
        unmatched_players=unmatched,
        candidate_matched=cand_row is not None,
        candidate_row=dict(cand_row or {}),
        warnings=warnings,
    )


def format_category_value(category: str, value: Any) -> str:
    v = _num(value)
    if v is None:
        return "—"
    cat = normalize_category(category)
    if cat in ("AVG", "OBP", "SLG", "OPS"):
        return f"{v:.3f}"
    if cat in ("ERA", "WHIP"):
        return f"{v:.2f}"
    return f"{v:.0f}" if abs(v - round(v)) < 1e-9 else f"{v:.1f}"


def format_change(category: str, value: Any) -> str:
    v = _num(value)
    if v is None:
        return "—"
    text = format_category_value(category, abs(v))
    if v > 0:
        return "+" + text
    if v < 0:
        return "-" + text
    return text
