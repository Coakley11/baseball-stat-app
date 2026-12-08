"""Page control contract: what each research page lets the user set, as AMI may describe it.

One entry per control the page really draws (label, session key, supported values/range, default, where it is
and what it does), taken from the page code in ``streamlit_app.py``. AMI uses this to answer "what filters
should I use?", "should I use three or four seasons?", "is this enough data?" with the page's *actual*
controls and their *current* values — never invented settings — and never changes them itself.

Reading follows ``context.py``'s rule: only the keys named here are read (``session.get``), values are coerced
to plain numbers/short strings, nothing else in session state is touched.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

COUNT_STATS = ("R", "AB", "H", "2B", "3B", "HR", "RBI", "SB", "BB")
RATE_STATS = ("BA", "OBP", "SLG", "OPS")


@dataclass(frozen=True)
class Control:
    id: str                      # stable id used by the advisor ("window", "min_games", "stat_min", ...)
    label: str                   # exactly as the page shows it
    keys: tuple[str, ...]        # session keys (first present wins)
    kind: str                    # choice | number | range | multi | weights | stat_mins
    where: str = ""              # "top of the page", "Explore more", "Stat minimum filters" expander ...
    options: tuple[Any, ...] = ()
    lo: float | None = None
    hi: float | None = None
    default: Any = None
    meaning: str = ""
    pro: bool = False            # drawn as a Pro control (shown to Free with an upgrade note)


@dataclass(frozen=True)
class PageContract:
    page: str
    controls: tuple[Control, ...]
    stat_min_prefix: str = ""    # "<prefix>_<STAT>_min" keys of the "Stat minimum filters" expander
    stat_min_scope: str = ""     # how those minimums are counted on this page
    purpose: str = ""            # one line: what the page is for (advice framing)
    research_ops: tuple[str, ...] = field(default_factory=tuple)

    def control(self, cid: str) -> Control | None:
        return next((c for c in self.controls if c.id == cid), None)


_POSITIONS = Control("positions", "Fantasy Position", (), "multi", "top of the page",
                     meaning="limits the list to one or more fantasy positions (empty = all; LF/CF/RF count as OF)")

CONTRACTS: dict[str, PageContract] = {
    "Trend Value": PageContract(
        "Trend Value",
        (
            Control("window", "Trend Window (Years)", ("trend_lag",), "choice", "top of the page", (3, 4, 5), default=3,
                    meaning="how many recent seasons each player's trend (slope) is measured over"),
            Control("sort", "Sort By Trend Stat", ("trend_sort_col",), "choice", "top of the page",
                    ("R Δ", "H Δ", "2B Δ", "3B Δ", "HR Δ", "RBI Δ", "SB Δ", "BB Δ", "BA Δ", "OBP Δ", "SLG Δ", "OPS Δ"),
                    default="OPS Δ", meaning="which stat's change the list is ranked by"),
            Control("min_games", "Minimum Games Played", ("trend_min_g",), "number", "Explore more", lo=0, hi=800,
                    default=50, meaning="games played **combined across the whole trend window**, not per season"),
            Control(**{**_POSITIONS.__dict__, "keys": ("trend_position_filter",)}),
            Control("stat_min", "Stat minimum filters", (), "stat_mins", "Explore more → Stat minimum filters",
                    meaning="“Min total AB (window)”, “Min total HR (window)” … and “Min window BA/OBP/SLG/OPS”"),
        ),
        stat_min_prefix="trend",
        stat_min_scope="combined totals across the selected trend window (HR ≥ 100 means 100 HR over all those seasons); "
                       "rate minimums use the rate over the same window",
        purpose="finds players whose production is rising or falling over the last few seasons",
        research_ops=("sort by a stat's trend", "limit to positions", "open a player's trend chart"),
    ),
    "Valuation": PageContract(
        "Valuation",
        (
            Control("window", "Valuation Window (Years)", ("value_lag",), "choice", "top of the page", (3, 4, 5), default=3,
                    meaning="how many recent seasons current production and trend are measured over"),
            Control(**{**_POSITIONS.__dict__, "keys": ("value_position_filter",)}),
            Control("min_games", "Minimum Games Played", ("value_min_g",), "number", "Explore more", lo=0, hi=800,
                    default=50, meaning="games played **combined across the whole valuation window**"),
            Control("weights", "Weight: Current Score / Weight: Trend Score", ("value_w_current", "value_w_trend"),
                    "weights", "Explore more → Valuation blend weights · PRO", lo=0.0, hi=10.0, default=(1.0, 1.0),
                    meaning="how much current production vs. improvement counts in Valuation Score (1:1 = equal)",
                    pro=True),
            Control("stat_min", "Stat minimum filters", (), "stat_mins", "Explore more → Stat minimum filters",
                    meaning="“Min AB”, “Min HR” … and “Min BA/OBP/SLG/OPS”"),
        ),
        stat_min_prefix="value",
        stat_min_scope="totals over the selected valuation window",
        purpose="ranks hitters by a blend of current production and trend (Valuation Score)",
    ),
    "Leaderboards": PageContract(
        "Leaderboards",
        (
            Control("year_range", "Select Year Range", ("leaders_year_range_filter",), "range", "top of the page",
                    meaning="the seasons whose totals are ranked"),
            Control("sort", "Sort by", ("leaders_sort_stat_filter",), "choice", "top of the page", default="score",
                    meaning="the stat (or weighted score) the ranking uses"),
            Control("top_n", "Show Top N Players", ("leaders_top_n_filter",), "number", "Explore more", lo=5, hi=100,
                    default=25, meaning="how many players the full ranking lists"),
            Control("stat_min", "Stat minimum filters", (), "stat_mins", "Explore more → Stat minimum filters",
                    meaning="“Min AB” is set automatically to a qualified minimum when you rank by BA/OBP/SLG/OPS"),
        ),
        stat_min_prefix="leaders", stat_min_scope="totals over the selected years",
        purpose="ranks players by a stat or weighted score over chosen seasons",
    ),
    "Career Totals": PageContract(
        "Career Totals",
        (
            Control("year_range", "Year Range", ("career_year_range_filter",), "range", "top of the page",
                    meaning="the seasons counted into each player's totals"),
            Control("sort", "Sort by", ("career_sort_stat_filter",), "choice", "top of the page"),
            Control("stat_min", "Stat minimum filters", (), "stat_mins", "Explore more → Stat minimum filters",
                    meaning="“Min AB” is set automatically to a qualified minimum for rate stats"),
        ),
        stat_min_prefix="career", stat_min_scope="totals over the selected years",
        purpose="shows totals and rates over a span of seasons",
    ),
    "Historical Explorer": PageContract(
        "Historical Explorer",
        (
            Control("year_range", "Year Range", ("historical_year_range_filter",), "range", "top of the page",
                    meaning="the seasons shown (one row per player-season)"),
            Control("sort", "Sort by", ("historical_sort_stat_filter",), "choice", "top of the page"),
            Control("stat_min", "Stat minimum filters", (), "stat_mins", "Explore more → Stat minimum filters",
                    meaning="“Min AB” is set automatically to a qualified single-season minimum for rate stats"),
        ),
        stat_min_prefix="hist", stat_min_scope="single-season values",
        purpose="shows individual seasons, for spotting when and why a player's numbers changed",
    ),
    "Comparison Tool": PageContract(
        "Comparison Tool",
        (
            Control("players", "Players", ("compare_players",), "multi", "top of the page",
                    meaning="the players compared side by side"),
            Control("year_range", "Year range", ("compare_year_range",), "range", "top of the page",
                    meaning="the seasons each player is compared over (same seasons for everyone)"),
            Control("sort", "Stat", ("compare_stat",), "choice", "top of the page", meaning="the stat charted"),
        ),
        purpose="compares two or three players over the same seasons",
    ),
}


def contract_for(page: str) -> PageContract | None:
    return CONTRACTS.get(str(page or ""))


def _num(val: Any) -> float | None:
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def current_values(session: Mapping[str, Any] | None, contract: PageContract) -> dict[str, Any]:
    """{control id: current value or the page default}; stat minimums as {STAT: value} (non-zero only)."""
    session = session if session is not None else {}
    out: dict[str, Any] = {}
    for c in contract.controls:
        if c.kind == "stat_mins":
            mins = {}
            if contract.stat_min_prefix:
                for stat in COUNT_STATS + RATE_STATS:
                    v = _num(session.get(f"{contract.stat_min_prefix}_{stat}_min"))
                    if v:
                        mins[stat] = v
            out[c.id] = mins
            continue
        if c.kind == "weights":
            vals = tuple(_num(session.get(k)) for k in c.keys)
            out[c.id] = tuple(v if v is not None else d for v, d in zip(vals, c.default))
            continue
        raw = next((session.get(k) for k in c.keys if session.get(k) not in (None, "", [], ())), None)
        if c.kind == "number":
            v = _num(raw)
            out[c.id] = (int(v) if float(v).is_integer() else v) if v is not None else c.default
        elif c.kind == "choice" and c.options and isinstance(c.options[0], int):
            v = _num(raw)
            out[c.id] = int(v) if v is not None else c.default
        elif c.kind == "range":
            out[c.id] = tuple(int(x) for x in raw) if isinstance(raw, (list, tuple)) and len(raw) == 2 else None
        elif c.kind == "multi":
            out[c.id] = [str(x)[:40] for x in raw][:8] if isinstance(raw, (list, tuple)) else []
        else:
            out[c.id] = str(raw)[:40] if raw not in (None, "") else c.default
    return out
