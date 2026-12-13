"""Saved research objectives for a Draft Strategy (owner 2026-12-08, design/strategy-objectives 553fdd2).

Three different kinds, evaluated differently:

* **Requirements** (hard) — a player who fails one is not recommended: a minimum pooled AVG/OBP/SLG/OPS over the
  research window (total hits ÷ total at-bats, not an average of seasons), a minimum of games per season.
* **Preferences** (soft) — change the ranking, never exclude: categories to prioritise (counted double), categories
  to keep at a reasonable level (players far below the typical regular in them rank lower), prefer improving players
  in a stat, prefer established playing time, avoid concentrating the build in one category.
* **Team targets** — properties of the strategy's queue as a whole: a team batting average (team hits ÷ team at-bats
  over the queued players), a per-season team total (e.g. stolen bases), balanced production. A team AVG target
  never excludes an individual player below it; candidates are ranked by how much they move the team toward it.

Every condition is applied to **historical** per-season production over the effective research window (the app's
data runs through the latest completed season); none is a projection.

Storage: flat keys in the strategy's existing ``preferences`` (draft_strategy_v2.set_preferences: scalars or short
lists) — no storage change. Saved only through a confirmed AMI proposal or the Draft Strategy page; temporary
conversation conditions are never saved silently.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping

CATS = ("R", "HR", "RBI", "SB", "AVG", "OBP", "SLG", "OPS")
RATE = ("AVG", "OBP", "SLG", "OPS")
COUNT = ("R", "HR", "RBI", "SB")
_STAT_COL = {"AVG": "BA"}  # candidate_ranking's season table calls batting average "BA"
_LABEL = {"AVG": "batting average", "OBP": "on-base percentage", "SLG": "slugging", "OPS": "OPS", "HR": "home runs",
          "RBI": "RBI", "R": "runs", "SB": "stolen bases", "G": "games per season"}

PREF_KEYS = ("obj_require", "obj_prioritize", "obj_keep", "obj_improving", "obj_reliable", "obj_balance",
             "obj_team", "obj_positions", "obj_eligible", "obj_updated")
_RATE_COLS = ("BA", "OBP", "SLG", "OPS")


@dataclass
class Objectives:
    requirements: dict[str, float] = field(default_factory=dict)   # {"AVG": .260, "G": 120}
    prioritize: list[str] = field(default_factory=list)
    keep: list[str] = field(default_factory=list)
    improving: list[str] = field(default_factory=list)
    reliable: bool = False
    balance: bool = False
    team_targets: dict[str, float] = field(default_factory=dict)   # {"AVG": .270, "SB": 120}
    team_balance: bool = False
    positions: list[str] = field(default_factory=list)   # wanted: these rank higher, others stay
    eligible: list[str] = field(default_factory=list)    # allowed: only players who qualify at one of them

    def empty(self) -> bool:
        return not (self.requirements or self.prioritize or self.keep or self.improving or self.reliable
                    or self.balance or self.team_targets or self.team_balance or self.positions or self.eligible)

    def merged(self, other: "Objectives") -> "Objectives":
        """``other`` (newer) on top of this: named values replace, lists are unioned."""
        def union(a: list[str], b: list[str]) -> list[str]:
            return list(dict.fromkeys([*a, *b]))
        return Objectives({**self.requirements, **other.requirements}, union(self.prioritize, other.prioritize),
                          union(self.keep, other.keep), union(self.improving, other.improving),
                          self.reliable or other.reliable, self.balance or other.balance,
                          {**self.team_targets, **other.team_targets}, self.team_balance or other.team_balance,
                          union(self.positions, other.positions), list(other.eligible or self.eligible))

    # ------------------------------------------------------------------------------------------------ storage
    def to_prefs(self) -> dict[str, Any]:
        """Preference values for ``set_preferences`` (None removes a key, so an edit can clear a condition)."""
        req = [f"{k}>={v:g}" for k, v in self.requirements.items()]
        team = [f"{k}>={v:g}" for k, v in self.team_targets.items()] + (["balance"] if self.team_balance else [])
        return {"obj_require": req or None, "obj_prioritize": list(self.prioritize) or None,
                "obj_keep": list(self.keep) or None, "obj_improving": list(self.improving) or None,
                "obj_reliable": True if self.reliable else None, "obj_balance": True if self.balance else None,
                "obj_team": team or None, "obj_positions": list(self.positions) or None,
                "obj_eligible": list(self.eligible) or None}

    @classmethod
    def from_prefs(cls, prefs: Mapping[str, Any] | None) -> "Objectives":
        p = prefs if isinstance(prefs, Mapping) else {}

        def pairs(values: Any) -> dict[str, float]:
            out: dict[str, float] = {}
            for item in values if isinstance(values, (list, tuple)) else []:
                m = re.match(r"^\s*([A-Z]{1,4})\s*>=\s*([0-9.]+)\s*$", str(item))
                if m:
                    out[m.group(1)] = float(m.group(2))
            return out

        def cats(values: Any) -> list[str]:
            return [str(c).upper() for c in values if str(c).upper() in CATS] if isinstance(values, (list, tuple)) else []

        def places(values: Any) -> list[str]:
            from strategy_fit import POSITIONS, norm_position

            found = {norm_position(v) for v in values} if isinstance(values, (list, tuple)) else set()
            return [x for x in POSITIONS if x in found]

        team_raw = p.get("obj_team") if isinstance(p.get("obj_team"), (list, tuple)) else []
        return cls(pairs(p.get("obj_require")), cats(p.get("obj_prioritize")), cats(p.get("obj_keep")),
                   cats(p.get("obj_improving")), bool(p.get("obj_reliable")), bool(p.get("obj_balance")),
                   pairs([t for t in team_raw if t != "balance"]), "balance" in team_raw,
                   places(p.get("obj_positions")), places(p.get("obj_eligible")))

    # --------------------------------------------------------------------------------------------- describing
    def groups(self, window: int = 0) -> list[tuple[str, list[str]]]:
        """The saved objectives in short groups, without the method behind them (``lines`` has that)."""
        out = [
            ("Requirements", [f"Minimum games per season: {v:g}" if k == "G" else f"Minimum individual {k}: {fmt_rate(v)}"
                              for k, v in self.requirements.items()]
             + ([f"Positions allowed: {', '.join(self.eligible)}"] if self.eligible else [])),
            ("Priorities", list(self.prioritize) + [f"Improving {c} production" for c in self.improving]
             + ([f"Positions: {', '.join(self.positions)}"] if self.positions else [])
             + (["Reliable playing time"] if self.reliable else [])),
            ("Maintain reasonable production", list(self.keep)),
            ("Team objectives", [f"Target {k}: {fmt_rate(v) if k in RATE else f'{v:g}'}" for k, v in self.team_targets.items()]
             + (["Balanced category production"] if self.team_balance or self.balance else [])),
            ("Research settings", [f"{window}-season window"] if window else []),
        ]
        return [(title, items) for title, items in out if items]

    def lines(self, window_phrase: str = "") -> list[str]:
        """One plain line per condition, each saying what it applies to."""
        basis = f" over {window_phrase}" if window_phrase else ""
        out = []
        for k, v in self.requirements.items():
            if k == "G":
                out.append(f"**Requirement** (each player, historical): at least **{v:g} games per season**{basis}.")
            else:
                out.append(f"**Requirement** (each player, historical{basis}): pooled {_LABEL.get(k, k)} of at least "
                           f"**{fmt_rate(v)}** — players below it aren't recommended.")
        if self.eligible:
            out.append(f"**Requirement**: only players eligible at **{', '.join(self.eligible)}** (one of them is enough).")
        if self.positions:
            out.append(f"**Preference**: positions to prioritize: **{', '.join(self.positions)}** (others stay possible).")
        if self.prioritize:
            out.append(f"**Preference**: prioritize **{', '.join(self.prioritize)}** (they count double in rankings).")
        if self.keep:
            out.append(f"**Preference**: keep **{', '.join(self.keep)}** at a reasonable level (players far below a "
                       "typical regular there rank lower; nobody is excluded).")
        if self.improving:
            out.append(f"**Preference**: favour players whose **{', '.join(self.improving)}** has been improving "
                       "(first to latest season in the window).")
        if self.reliable:
            out.append("**Preference**: established players with reliable playing time rank higher.")
        if self.balance:
            out.append("**Preference**: avoid concentrating in one category (balanced players rank higher).")
        for k, v in self.team_targets.items():
            if k in RATE:
                out.append(f"**Team target**: team {_LABEL.get(k, k)} of **{fmt_rate(v)}** — the queue's total hits ÷ "
                           "total at-bats; it doesn't exclude any single player.")
            else:
                out.append(f"**Team target**: at least **{v:g} {_LABEL.get(k, k)}** per season from the queue.")
        if self.team_balance:
            out.append("**Team target**: balanced production across categories (the queue's weakest category gets "
                       "extra weight).")
        return out


def fmt_rate(v: float) -> str:
    return f"{v:.3f}".lstrip("0")


# ------------------------------------------------------------------------------------------------- parsing
_CAT_WORDS: list[tuple[str, str]] = [
    (r"home\s*runs?|homers?|\bhr\b|power", "HR"), (r"\brbis?\b|runs?\s+batted\s+in", "RBI"),
    (r"stolen\s+bases?|steals?|\bsb\b|speed", "SB"), (r"\bruns?\b(?!\s+batted)|\br\b", "R"),
    (r"batting\s+average|\bavg\b|\bba\b|average", "AVG"), (r"on[- ]base(?:\s+percentage)?|\bobp\b", "OBP"),
    (r"slugging|\bslg\b", "SLG"), (r"\bops\b", "OPS"),
]
_RATE_NUM = r"(?:0?\.\d{3}|\.\d{2,3})"
_TEAM = re.compile(r"\bteam(?:'s)?\s+(?:batting\s+average|avg|ba|on[- ]base(?:\s+percentage)?|obp|slugging|slg|ops)\b",
                   re.I)


def _cats_in(text: str) -> list[str]:
    out = []
    for pat, cat in _CAT_WORDS:
        if re.search(pat, text, re.I) and cat not in out:
            out.append(cat)
        text = re.sub(pat, " ", text, flags=re.I)  # the "runs" of "home runs" are not runs scored
    return out


def _rate_cat(text: str) -> str:
    return next((c for c in ("OBP", "SLG", "OPS") if re.search(dict((v, p) for p, v in _CAT_WORDS)[c], text, re.I)),
                "AVG")


def _num(s: str) -> float:
    v = float(s if not s.startswith(".") else "0" + s)
    return v


_KINDS = [("only", r"\bonly\b|\ballow(?:s|ed)?\b|\beligible\b"), ("keep", r"\b(?:maintain|keep|reasonable|without\s+sacrificing)\b"),
          ("improving", r"\bimprov"), ("prioritize", r"\b(?:prioriti[sz]e|focus\s+on|emphasi[sz]e|favou?r|prefer)\b")]
_POSITION_WORDS = (r"\b(?:first|second|third)[\s-]*base(?:man|men)?\b|\bshort[\s-]*stops?\b|\bcatchers?\b|\bout[\s-]*field(?:ers?)?\b|"
                   r"\bdesignated hitters?\b|\b(?:[123]B|SS|DH)\b|(?-i:\bOF\b)")


def _positions(text: str) -> list[str]:
    from ami_assistant.research_coach import positions_in

    return positions_in(text)


def parse(text: str) -> Objectives:
    """The objectives a sentence states (only what it says; nothing inferred)."""
    q = " " + str(text or "") + " "
    o = Objectives()
    clauses = [c for c in re.split(r"[;,]|\band\b(?=\s+(?:only|keep|maintain|prioriti|prefer|avoid|target|build|"
                                     r"focus|want|exclude|require|favou?r|no\b))|\.\s", q, flags=re.I) if c.strip()]
    said = ""  # what the clause before was about: "keep HR, R, SB and OPS" is one list
    for c in clauses:
        low = c.lower()
        if re.search(r"\bbalanced?\b", low) and "team" in low:
            o.team_balance = True
        kind = next((k for k, pat in _KINDS if re.search(pat, low)), "")
        places = _positions(c)
        # Positions: allowed ("only consider …") or wanted ("prioritize shortstops"). A bare list continues the one before.
        if places and (kind in ("only", "prioritize") or (not kind and said in ("only", "prioritize"))):
            field_ = o.eligible if (kind or said) == "only" else o.positions
            field_ += [p for p in places if p not in field_]
            said = kind or said
            if not _cats_in(re.sub(_POSITION_WORDS, " ", c, flags=re.I)):
                continue
        elif not kind and said in ("prioritize", "keep", "improving") and _cats_in(c) and not re.search(_RATE_NUM + r"|\bgames\b|\bteam\b", low):
            goes = getattr(o, said)
            goes += [x for x in _cats_in(c) if x not in goes]
            continue
        said = kind or said
        # Team targets first: "a team batting average of .270" is never an individual floor.
        tm = _TEAM.search(c)
        if tm:
            n = re.search(_RATE_NUM, c)
            if n:
                o.team_targets[_rate_cat(tm.group(0))] = _num(n.group(0))
                continue
        tcount = re.search(r"\bteam\b.*?(\d{2,3})\s+(stolen\s+bases?|steals|home\s*runs?|homers|rbis?|runs)\b", low)
        if tcount:
            o.team_targets[_cats_in(tcount.group(2))[0]] = float(tcount.group(1))
            continue
        if re.search(r"\bbalanced?\s+(?:production|team|across|lineup\s+across)|balanced\s+across", low) and "team" in low:
            o.team_balance = True
        # Requirements: an individual minimum with a number.
        n = re.search(_RATE_NUM, c)
        g = re.search(r"\b(?:at\s+least|minimum(?:\s+of)?|min\.?)\s+(\d{2,3})\s+games\b", low)
        if g:
            o.requirements["G"] = float(g.group(1))
        if n and re.search(r"\b(?:at\s+least|minimum|min\.?|only\s+(?:consider|players|include|want)|no\s+one\s+"
                           r"(?:below|under)|not\s+below|above|over|of\s+at\s+least|>=|≥|requires?|floor)\b", low):
            o.requirements[_rate_cat(c)] = _num(n.group(0))
            continue
        if g:
            continue
        if re.search(r"\b(?:prioriti[sz]e|focus\s+on|emphasi[sz]e|favou?r|weight\s+(?:toward|on))\b", low):
            o.prioritize += [x for x in _cats_in(re.sub(r".*?\b(?:prioriti[sz]e|focus\s+on|emphasi[sz]e|favou?r|weight\s+"
                                                        r"(?:toward|on))\b", "", c, flags=re.I)) if x not in o.prioritize]
            if re.search(r"improv", low):
                o.improving += [x for x in _cats_in(c) if x not in o.improving] or ["OPS"]
            continue
        if re.search(r"\b(?:maintain|keep|reasonable|without\s+sacrificing|enough|not\s+(?:lose|give\s+up)|"
                     r"don'?t\s+(?:lose|sacrifice))\b", low) and _cats_in(c):
            o.keep += [x for x in _cats_in(c) if x not in o.keep]
            continue
        if re.search(r"\bimprov(?:ing|ed|ement)\b", low):
            o.improving += [x for x in _cats_in(c) if x not in o.improving] or ["OPS"]
            continue
        if re.search(r"\b(?:established|reliable\s+playing\s+time|everyday|regular\s+playing\s+time|full[- ]time)\b", low):
            o.reliable = True
            continue
        if re.search(r"\b(?:avoid|not)\s+(?:excessive\s+)?(?:concentrat|too\s+(?:much|dependent)|over[- ]?reliance)", low) \
                or (re.search(r"\bbalanced?\b", low) and "team" not in low):
            o.balance = True
    order = {p: i for i, p in enumerate(("C", "1B", "2B", "3B", "SS", "OF", "DH"))}
    o.eligible.sort(key=order.get)
    o.positions.sort(key=order.get)
    # Prioritised categories aren't also "keep" ones.
    o.keep = [k for k in o.keep if k not in o.prioritize]
    return o


_OBJECTIVE_WORDS = re.compile(
    r"\b(?:prioriti[sz]e|only\s+consider|at\s+least|minimum|maintain|reasonable|keep|target|improving|established|"
    r"reliable\s+playing\s+time|avoid|balanced|team\s+(?:batting\s+)?average|without\s+sacrificing)\b", re.I)
_SAVE_INTENT = re.compile(
    r"\b(?:i\s+want\s+(?:my|the|this)\b|i'?d\s+like\s+(?:my|the|this)\b|(?:make|set|have|let)\s+(?:my|the|this)\b|"
    r"\b(?:should|to)\s+(?:prioriti[sz]e|only\s+consider|maintain|keep|target|favou?r|prefer)|save\s+(?:these|those|"
    r"the|my|this)\s+(?:objectives?|conditions?|preferences?|requirements?|filters?|targets?)|"
    r"(?:add|update|change)\s+(?:the\s+)?(?:objectives?|requirements?|targets?)\b)", re.I)


def is_objectives_request(text: str) -> bool:
    """A statement of objectives FOR a saved strategy ("I want my Good balanced lineup strategy to prioritize …"),
    as opposed to a research question with temporary conditions."""
    t = str(text or "")
    return bool(_SAVE_INTENT.search(t) and re.search(r"\b(?:strateg(?:y|ies)|plan)\b", t, re.I)
                and (_OBJECTIVE_WORDS.search(t) or re.search(r"\bsave\s+(?:these|those|the)\s+(?:objectives?|"
                                                             r"conditions?|requirements?)", t, re.I)))


# ------------------------------------------------------------------------------------------------- ranking
TEAM_QUEUE, TEAM_DRAFTED = "queue", "drafted team"


def team_phrase(label: str) -> str:
    """What a team figure is computed over. A ranked queue is a list of possible targets, not a roster (owner
    2026-12-09), so its figure is hypothetical; during a draft the drafted roster is the real team."""
    if label == TEAM_DRAFTED:
        return "your drafted team"
    return "your queue if every queued player ended up on one team (a queue lists targets, not a roster)"


def adjust(pool_rows: list[dict[str, Any]], o: Objectives, *, ds: Any = None, window: int = 3,
           queue_rows: Iterable[dict[str, Any]] = (), reg: Any = None,
           team_label: str = TEAM_QUEUE) -> tuple[list[dict[str, Any]], list[str]]:
    """Re-rank candidate rows (candidate_ranking rows: per-season stats, ``fit``, ``type``) by the soft preferences and
    team targets. Requirements are applied before (as floors). Returns (rows sorted by adjusted fit, notes)."""
    notes: list[str] = []
    rows = [dict(r) for r in pool_rows]
    queue = list(queue_rows)
    # Team rate targets: total hits ÷ total at-bats over the queue, per season.
    team_h = sum(float(q.get("BA") or 0) * float(q.get("AB") or 0) for q in queue)
    team_ab = sum(float(q.get("AB") or 0) for q in queue)
    for cat, target in o.team_targets.items():
        col = _STAT_COL.get(cat, cat)
        if cat in RATE and cat == "AVG":
            now = team_h / team_ab if team_ab else 0.0
            if queue:
                notes.append(f"Batting average of {team_phrase(team_label)}: **{fmt_rate(now)}** (total hits ÷ total "
                             f"at-bats, {len(queue)} players) — target **{fmt_rate(target)}**.")
            for r in rows:
                ab = float(r.get("AB") or 0)
                new = (team_h + float(r.get("BA") or 0) * ab) / (team_ab + ab) if (team_ab + ab) else 0.0
                r["team_after"] = new
                if now < target:
                    r["fit"] += max(-15.0, min(15.0, (new - now) * 3000))  # +.005 team AVG ≈ +15
        elif cat in COUNT:
            total = sum(float(q.get(col) or 0) for q in queue)
            if queue:
                notes.append(f"{_LABEL.get(cat, cat).capitalize()} per season for {team_phrase(team_label)}: "
                             f"**{total:.0f}** — target **{target:g}**.")
            if total < target:
                gap = target - total
                for r in rows:
                    r["fit"] += min(12.0, 12.0 * float(r.get(col) or 0) / max(gap, 1.0))
    if reg is not None and len(reg):
        for cat in o.keep:
            col = _STAT_COL.get(cat, cat)
            if col in reg.columns:
                low = float(reg[col].quantile(0.25))
                for r in rows:
                    if float(r.get(col) or 0) < low:
                        r["fit"] -= 12.0
                        r.setdefault("flags", []).append(f"low {cat}")
    if o.reliable:
        for r in rows:
            r["fit"] -= {"Established": 0, "Emerging": 4, "Part-time": 12, "Small sample": 20}.get(r.get("type"), 8)
    if o.improving and ds is not None:
        for stat in o.improving:  # every one the user asked for, sharing the same total weight
            trend = improvement(ds, [r["player_id"] for r in rows], stat, window)
            for r in rows:
                d = trend.get(r["player_id"])
                if d is not None:
                    r["trend"] = r.get("trend", d)
                    r["trends"] = {**r.get("trends", {}), stat: d}
                    r["fit"] += max(-8.0, min(8.0, d * (400 if stat in RATE else 0.4))) / len(o.improving)
    if o.balance and reg is not None and len(reg):
        import numpy as np

        order = {c: np.sort(reg[c].dropna().to_numpy(dtype=float)) for c in
                 (_STAT_COL.get(x, x) for x in ("R", "HR", "RBI", "SB", "AVG")) if c in reg.columns}
        for r in rows:
            pcts = [float(np.searchsorted(v, float(r.get(c) or 0), side="left")) * 100 / len(reg) for c, v in order.items()]
            if pcts:
                r["fit"] -= max(0.0, (max(pcts) - min(pcts)) - 60) / 4  # a one-category specialist ranks lower
    rows.sort(key=lambda r: -float(r["fit"]))
    return rows, notes


def improvement(ds: Any, player_ids: Iterable[str], stat: str, window: int) -> dict[str, float]:
    """First-to-latest season change in ``stat`` inside the window (seasons with ≥ 200 AB)."""
    import pandas as pd

    y = getattr(ds, "yearly", None)
    if y is None:
        return {}
    latest = int(getattr(ds, "latest_season", 0) or y["yearID"].max())
    ids = set(player_ids)
    part = y[(y["playerID"].isin(ids)) & (y["yearID"] >= latest - window + 1)].copy()
    part = part[pd.to_numeric(part.get("AB"), errors="coerce").fillna(0) >= 200]
    out: dict[str, float] = {}
    for pid, g in part.groupby("playerID"):
        g = g.sort_values("yearID")
        if len(g) < 2:
            continue
        def val(row: Any) -> float:
            ab = float(row.get("AB") or 0)
            if stat == "AVG":
                return float(row.get("H") or 0) / ab if ab else 0.0
            return float(row.get(_STAT_COL.get(stat, stat)) or 0)
        out[str(pid)] = val(g.iloc[-1]) - val(g.iloc[0])
    return out


def saved_for(session: Mapping[str, Any] | None, strategy_id: str = "") -> Objectives:
    """The objectives saved on the selected strategy (``draft_strategy_work.selected_id``) or ``strategy_id``, from the
    stored strategy."""
    if not session:
        return Objectives()
    sid = str(strategy_id or "")
    try:
        import draft_strategy_work as work

        recs = session.get(work.WORK_KEY)
        sid = strategy_id or work.selected_id(session)
        rec = recs.get(sid) if isinstance(recs, dict) and sid else None
        strategy = rec.get("strategy") if isinstance(rec, dict) else None
        if isinstance(rec, dict) and rec.get("dirty") and not rec.get("new"):
            import draft_strategy_v2 as v2

            strategy = v2.get_strategy_v2(session, sid)  # unsaved edits don't count as saved objectives
    except Exception:
        strategy = None
    if strategy is None and sid:
        # Not open in the editor yet (e.g. right after a refresh, before Draft Strategy loads it): the saved strategy
        # itself, through the per-session read cache. Without this the panel's "Strategy objectives" section only
        # appeared once the editor had opened the strategy (browser QA 2026-12-11, ami-abc-5 H2).
        try:
            import draft_strategy_v2 as v2

            strategy = v2.get_strategy_v2(session, sid)
        except Exception:
            strategy = None
    prefs = strategy.get("preferences") if isinstance(strategy, dict) else None
    return Objectives.from_prefs(prefs)
