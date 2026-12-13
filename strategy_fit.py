"""Does a player fit a saved Draft Strategy? One evaluation for AMI, candidate lists and the app's fit indicators.

Every hitter in the research window is scored once per strategy: the mean percentile in the strategy's categories (its
saved priorities count double, the queue's weak categories a little more), then the saved preferences and team targets
(``ami_assistant.strategy_objectives.adjust``). Requirements never change the score: a player who fails one is labelled
that way, whatever the score. Lists, single answers and indicators read the same table, so they cannot disagree.

The table covers the whole league. Who is rostered in a league, drafted on the Simulator board, or in another queue
does not matter here: a saved strategy is a plan for a draft that may not exist yet.

Cached by everything it depends on (strategy, its objectives and queue, research settings, dataset). It holds player
statistics and no account data; the key contains the strategy's own values, so a changed objective is a new key.
"""

from __future__ import annotations

import re
import unicodedata
from collections import OrderedDict
from dataclasses import dataclass, field
from threading import Lock
from typing import Any, Iterable, Mapping

import numpy as np

POSITIONS = ("C", "1B", "2B", "3B", "SS", "OF", "DH")
POSITION_NAMES = {"C": "catcher", "1B": "first base", "2B": "second base", "3B": "third base", "SS": "shortstop",
                  "OF": "outfield", "DH": "designated hitter"}
STRONG, MODERATE, PARTIAL, WEAK, FAILS, UNKNOWN = "strong", "moderate", "partial", "weak", "fails", "unknown"
VERDICTS = {STRONG: "Strong fit", MODERATE: "Moderate fit", PARTIAL: "Partial fit", WEAK: "Weak fit",
            FAILS: "Does not meet a requirement", UNKNOWN: "Not enough data"}
STRONG_PLACES = 60  # a strong fit is also among this many best players for the plan (72nd percentile in one category is not)
MIN_AB = 300  # fewer at-bats in the whole window say too little about a player
POSITION_BONUS = 8.0
_LABEL = {"BA": "AVG"}
_CACHE: "OrderedDict[tuple, Table]" = OrderedDict()
_LOCK = Lock()
_CACHE_MAX = 24


@dataclass
class Table:
    rows: dict[str, dict[str, Any]]            # player id → row (stats per season, fit, meets, …), best first
    cats: list[str] = field(default_factory=list)
    weights: dict[str, float] = field(default_factory=dict)
    source: str = ""
    window: tuple[int, int] = (0, 0)
    points: dict[str, float] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    pct: dict[str, dict[str, int]] = field(default_factory=dict)   # category → player id → better than % of regulars
    places: dict[str, int] = field(default_factory=dict)            # player id → place in the strategy's own queue
    ids: dict[str, str] = field(default_factory=dict)               # plain name → player id ("" when two players share it)


@dataclass
class Fit:
    verdict: str
    name: str
    score: int = 0
    failed: list[str] = field(default_factory=list)
    good: list[str] = field(default_factory=list)
    concerns: list[str] = field(default_factory=list)
    row: dict[str, Any] = field(default_factory=dict)
    in_queue: int = 0

    @property
    def label(self) -> str:
        return VERDICTS[self.verdict]

    @property
    def fits(self) -> bool:
        """Good enough for a ★ (never when a requirement is missed or the data is thin)."""
        return self.verdict in (STRONG, MODERATE)


def norm_position(pos: Any) -> str:
    p = str(pos or "").upper().strip()
    return "OF" if p in ("LF", "CF", "RF", "OF") else "DH" if p in ("DH", "UTIL", "DH/UTIL", "DH/P") else p if p in POSITIONS else ""


def positions_of(ds: Any, window: int) -> dict[str, tuple[str, ...]]:
    """player id → positions: where he mainly played in any season of the window, the latest first."""
    y = ds.yearly
    sub = y[(y["yearID"] > int(ds.latest_season) - int(window)) & (y["AB"] > 0)].sort_values("yearID", ascending=False)
    out: dict[str, list[str]] = {}
    for pid, pos, ab in zip(sub["playerID"], sub["primaryPos"] if "primaryPos" in sub else [""] * len(sub), sub["AB"]):
        p = norm_position(pos) or ("DH" if str(pos) == "P" and ab >= 300 else "")  # a two-way player bats as DH
        if p and p not in out.setdefault(pid, []):
            out[pid].append(p)
    for pid in sub["playerID"].unique():
        if not out.get(pid) and pid in ds.players.index and norm_position(ds.players.loc[pid, "position"]):
            out[pid] = [norm_position(ds.players.loc[pid, "position"])]
    return {k: tuple(v) for k, v in out.items()}


def _freeze(value: Any) -> Any:
    if isinstance(value, Mapping):
        return tuple(sorted((str(k), _freeze(v)) for k, v in value.items()))
    return tuple(_freeze(v) for v in value) if isinstance(value, (list, tuple, set)) else value


def table(ds: Any, profile: Any, queue: Iterable[str], *, settings: Any = None, team: tuple[list[str], str] | None = None) -> Table:
    """Every hitter's fit for this strategy, best first."""
    from ami_assistant import strategy_objectives as so

    queue = list(queue)
    window = int(getattr(settings, "window", 0) or 3)
    points = dict(settings.points) if settings is not None and settings.is_points and settings.points else {}
    obj = profile.saved_objectives or so.Objectives()
    team_players, team_label = team or (queue, so.TEAM_QUEUE)
    league_cats = tuple(getattr(settings, "categories", ()) or ()) if settings is not None and settings.from_league else ()
    key = (getattr(ds, "fingerprint", None) or id(ds.yearly), int(ds.latest_season), len(ds.yearly), window, _freeze(points), league_cats, profile.strategy_id,
           tuple(profile.categories), tuple(profile.objectives), _freeze(obj.to_prefs()), tuple(queue), tuple(team_players), team_label)
    with _LOCK:
        hit = _CACHE.get(key)
        if hit is not None:
            _CACHE.move_to_end(key)
            return hit
    built = _build(ds, profile, queue, obj, window, points, team_players, team_label, settings)
    with _LOCK:
        _CACHE[key] = built
        while len(_CACHE) > _CACHE_MAX:
            _CACHE.popitem(last=False)
    return built


def _build(ds: Any, profile: Any, queue: list[str], obj: Any, window: int, points: dict[str, float],
           team_players: list[str], team_label: str, settings: Any) -> Table:
    from ami_assistant import candidate_ranking as cr
    from ami_assistant import strategy_objectives as so
    from ami_assistant import strategy_review as sr

    sr.use_settings(settings)
    tab = cr.season_table(ds, window)
    reg = tab[tab["G"] >= cr.REGULAR_G]
    cats, source = sr._categories(profile)
    cats = sr._with_objective_cats(cats, profile)
    w = sr._weights(cats, profile)
    mine, _missing = sr._queue_profile(ds, queue, tab)
    if not mine.empty:  # the queue's weaker categories count a little more
        dpool = sr._draftable(tab)
        w = {c: w[c] * (1.0 + max(0.0, (50 - sr._pct(dpool, c, float(mine[c].mean()))) / 50.0)) for c in cats}
    ranked = cr.rank(ds, window=window, cats=cats, weights=w, points=points or None, limit=100_000, everyone=True)
    rows, notes = so.adjust(ranked.rows, obj, ds=ds, window=window, reg=reg, team_label=team_label,
                            queue_rows=sr._queue_rows(ds, team_players, tab))
    places = positions_of(ds, window)
    for r in rows:
        r["positions"] = places.get(r["player_id"], ())
        if obj.positions and set(obj.positions) & set(r["positions"]):
            r["fit"] += POSITION_BONUS
        r["failed"] = _failed(r, obj)
    rows.sort(key=lambda r: -float(r["fit"]))
    for i, r in enumerate(rows, 1):
        r["place"] = i
    pct: dict[str, dict[str, int]] = {}
    for c in ranked.cats:
        below = np.sort(reg[c].dropna().to_numpy(dtype=float))
        pct[c] = {r["player_id"]: min(99, int(round(100.0 * np.searchsorted(below, float(r[c])) / len(below)))) if len(below) else 50
                  for r in rows}
    in_queue: dict[str, int] = {}
    for i, n in enumerate(queue, 1):
        pid = sr._resolve(ds, n)
        if pid:
            in_queue.setdefault(pid, i)
    return Table({r["player_id"]: r for r in rows}, ranked.cats, w, source, ranked.window, ranked.points, notes, pct, in_queue, _ids(rows))


def plain_name(name: Any) -> str:
    """Lower case, no accents, no punctuation, no "Jr.", no trailing "(…)": the spelling differences between data sources."""
    text = unicodedata.normalize("NFKD", re.sub(r"\s*\([^)]*\)\s*$", "", str(name or "")))
    words = re.sub(r"[^a-z ]", "", "".join(c for c in text if not unicodedata.combining(c)).lower().replace("-", " ")).split()
    return " ".join(words[:-1] if len(words) > 2 and words[-1] in ("jr", "sr", "ii", "iii", "iv") else words)


def _ids(rows: list[dict[str, Any]]) -> dict[str, str]:
    by_name: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        by_name.setdefault(plain_name(r["name"]), []).append(r)
    out = {}
    for key, same in by_name.items():
        known = [r for r in same if float(r["AB"]) * int(r["seasons"]) >= MIN_AB] if len(same) > 1 else same
        out[key] = known[0]["player_id"] if len(known) == 1 else ""  # two established players with one name: never guess
    return out


def _failed(r: Mapping[str, Any], obj: Any) -> list[str]:
    """The saved requirements this player misses, in words."""
    from ami_assistant import strategy_objectives as so
    from ami_assistant.candidate_ranking import fmt_below

    out = []
    for k, need in obj.requirements.items():
        have = float(r.get(so._STAT_COL.get(k, k)) or 0)
        if have < need:
            out.append(f"{have:.0f} games a season (you require {need:g})" if k == "G" else
                       f"{fmt_below(have, need)} {k} (you require {so.fmt_rate(need)})")
    if obj.eligible and not set(obj.eligible) & set(r.get("positions") or ()):
        here = "/".join(r.get("positions") or ()) or "no known position"
        out.append(f"plays {here} (this strategy allows {', '.join(obj.eligible)})")
    return out


def percentile(ds: Any, window: int, stat: str, value: float) -> int:
    """Better than this % of regulars, for a stat that may not be one of the strategy's categories."""
    from ami_assistant import candidate_ranking as cr

    tab = cr.season_table(ds, window)
    col = tab.loc[tab["G"] >= cr.REGULAR_G, stat].dropna()
    return min(99, int(round(100.0 * float((col < value).mean())))) if len(col) else 50


def shown_stats(t: Table, obj: Any) -> list[str]:
    """The columns that matter to this strategy, its own priorities first."""
    col = {"AVG": "BA"}
    wanted = [col.get(c, c) for c in [*obj.prioritize, *obj.improving, *obj.keep]] if obj is not None else []
    return list(dict.fromkeys([*[c for c in wanted if c in t.cats], *t.cats]))


def standout(ds: Any, profile: Any, queue: Iterable[str], r: Mapping[str, Any], *, settings: Any = None, team: Any = None) -> str:
    """What sets this player apart, in a few words with numbers: his best category for the plan, a wanted improvement, a
    wanted position or durability, and the main thing to watch. (Naming every strong category made all reasons alike.)"""
    from ami_assistant import strategy_objectives as so

    f = evaluate(ds, profile, queue, r["player_id"], settings=settings, team=team)
    t = table(ds, profile, queue, settings=settings, team=team)
    obj = profile.saved_objectives or so.Objectives()
    pct = {c: t.pct[c].get(r["player_id"], 0) for c in t.cats}
    wanted = {{"AVG": "BA"}.get(c, c) for c in obj.prioritize}
    best = max(pct, key=lambda c: (pct[c] + (6 if c in wanted else 0), c in wanted))

    def word(c: str) -> str:
        value = so.fmt_rate(float(r[c])) if c in so._RATE_COLS else f"{float(r[c]):.0f}"
        return f"{'elite' if pct[c] >= 95 else 'strong' if pct[c] >= 70 else 'solid'} {_LABEL.get(c, c)} ({value})"

    bits = [word(best)]
    rising = [(s, d) for s, d in (r.get("trends") or {}).items() if d >= (0.008 if s in so.RATE else 3)]
    if rising:
        s, d = rising[0]
        bits.append(f"{s} improving (+{so.fmt_rate(d) if s in so.RATE else f'{d:.0f}'})")
    place = next((p for p in obj.positions if p in (r.get("positions") or ())), "")
    if place:
        bits.append(f"a position you want ({place})")
    if len(bits) < 2:
        second = max((c for c in t.cats if c != best and not {c, best} <= {"OBP", "SLG", "OPS"}), key=lambda c: pct[c], default="")
        if second and pct[second] >= 70:
            bits.append(word(second))
    if float(r["G"]) >= 152:
        bits.append(f"plays every day ({float(r['G']):.0f} games)")
    watch = re.sub(r", and you prefer.*", "", f.concerns[0]).replace("a priority, but ", "") if f.concerns else ""
    watch = re.sub(r", better than only [^)]*| from the first to the latest season", "", watch)
    return "; ".join(bits[:3]) + (f". Watch: {watch}" if watch else "")


def evaluate(ds: Any, profile: Any, queue: Iterable[str], player_id: str, *, settings: Any = None,
             team: tuple[list[str], str] | None = None) -> Fit:
    """One player against the strategy: verdict, the requirements missed, what helps and what to watch."""
    from ami_assistant import strategy_objectives as so

    queue = list(queue)
    t = table(ds, profile, queue, settings=settings, team=team)
    name = ds.player_name(player_id)
    r = t.rows.get(player_id)
    if r is None or float(r["AB"]) * int(r["seasons"]) < MIN_AB:
        lo, hi = t.window
        return Fit(UNKNOWN, name, concerns=[f"fewer than {MIN_AB} at-bats in {lo}–{hi}"], row=r or {})
    obj = profile.saved_objectives or so.Objectives()
    good: list[str] = []
    concerns: list[str] = []
    for c in t.cats:
        p = t.pct[c][player_id]
        label, value = _LABEL.get(c, c), so.fmt_rate(r[c]) if c in so._RATE_COLS else f"{r[c]:.0f}"
        wanted = label in obj.prioritize
        if p >= 70:
            good.append(f"{'a priority: ' if wanted else ''}strong {label} ({value}, better than {p}% of regulars)")
        elif p < (40 if wanted else 25):
            concerns.append(f"{'a priority, but ' if wanted else ''}low {label} ({value}, better than only {p}% of regulars)")
    for stat, change in (r.get("trends") or {}).items():
        amount = f"{'+' if change >= 0 else '−'}{so.fmt_rate(abs(change)) if stat in so.RATE else f'{abs(change):.0f}'}"
        enough = abs(change) >= (0.008 if stat in so.RATE else 3)
        if enough:
            (good if change > 0 else concerns).append(f"{stat} {'improving' if change > 0 else 'declining'} ({amount} from the first to the latest season)")
        else:
            concerns.append(f"{stat} flat ({amount}), and you prefer improving {stat}")
    places = r.get("positions") or ()
    hit = [p for p in obj.positions if p in places]
    if hit:
        good.append(f"plays {POSITION_NAMES[hit[0]]}, a position you prioritize")
    g = float(r["G"])
    if g >= 140:
        good.append(f"plays almost every day ({g:.0f} games a season)")
    elif g < 120:
        concerns.append(f"{g:.0f} games a season")
    if r.get("type") in ("Small sample", "Emerging", "Part-time"):
        concerns.append({"Small sample": "a small sample", "Emerging": "only recently a full-time player",
                         "Part-time": "not a full-time player"}[r["type"]])
    score = int(round(max(0.0, min(100.0, float(r["fit"])))))
    missed_priority = any(c.startswith("a priority, but") for c in concerns)
    verdict = (FAILS if r["failed"] else STRONG if score >= 70 and r["place"] <= STRONG_PLACES and not missed_priority else
               MODERATE if score >= 55 and not missed_priority else PARTIAL if score >= 40 else WEAK)
    return Fit(verdict, name, score, list(r["failed"]), good, concerns, r, t.places.get(player_id, 0))


def candidates(ds: Any, profile: Any, queue: Iterable[str], *, settings: Any = None, positions: Iterable[str] = (),
               exclude: Iterable[str] = (), offset: int = 0, limit: int = 6,
               team: tuple[list[str], str] | None = None) -> list[dict[str, Any]]:
    """The best players for this strategy who are not in its own queue and meet its requirements. ``positions``: only
    for this question; the saved position rules are not changed. Nobody is left out because a league, the Simulator
    board, the Global Queue or another strategy has him."""
    t = table(ds, profile, queue, settings=settings, team=team)
    taken = set(t.places) | set(exclude)
    want = {norm_position(p) for p in positions} - {""}
    rows = [r for pid, r in t.rows.items() if pid not in taken and not r["failed"]
            and (not want or want & set(r["positions"])) and (float(r["G"]) >= 80 or r["type"] == "Emerging")
            and float(r["AB"]) * int(r["seasons"]) >= MIN_AB]
    return rows[offset:offset + limit]
