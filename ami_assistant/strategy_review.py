"""Questions about the selected Draft Strategy, answered from the strategy itself (owner testing 2026-12-07).

With "Good balanced lineup" selected, these used to get a strategy summary or the generic fallback:

    Does Lindor fit my strategy?              → fit: the player's percentiles in the strategy's categories
    What weaknesses does my strategy have?    → the queue's category profile: weakest / over-concentrated
    Am I focusing too much on power?          → same profile, answering the concentration question directly
    Who should I add / investigate next?      → players not in the queue who best fill the queue's weak categories
    Show me more candidates / Which player would help balance my lineup?   (same; "more" pages on)
    Who should I move higher?                 → queue rank vs fit rank: the biggest under-ranked players

Everything is read-only and computed from the app's season table: per-season averages over the last three seasons,
compared with everyday hitters (≥ 80 games a season). Categories are the strategy's own priorities (else its goal's,
else standard 5×5). Queue changes are only suggested — "Move X higher" goes through the confirmed A4 proposal.
Availability in a draft is not known here: answers say so.
"""

from __future__ import annotations

import re
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, Mapping

import pandas as pd

from ami_assistant.strategy_context import StrategyProfile, selected_strategy

STRATEGY_REVIEW = "strategy_review"
SEASONS = 3
REGULAR_G = 80
_CAT_STAT = {"AVG": "BA", "BA": "BA", "OBP": "OBP", "R": "R", "HR": "HR", "RBI": "RBI", "SB": "SB", "SLG": "SLG",
             "OPS": "OPS"}
_DEFAULT = ("R", "HR", "RBI", "SB", "BA")
_RATE = ("BA", "OBP", "SLG", "OPS")
_LABEL = {"BA": "AVG"}
_POWER = ("HR", "RBI", "SLG")
_WORD_CAT = {"power": _POWER, "home runs": ("HR",), "speed": ("SB",), "steals": ("SB",), "stolen bases": ("SB",),
             "average": ("BA",), "batting average": ("BA",), "avg": ("BA",), "on base": ("OBP",), "obp": ("OBP",),
             "runs": ("R",), "rbi": ("RBI",)}

FIT = re.compile(r"\b(?:does|do|would|will|is|are)\s+(?P<who>.+?)\s+(?:fit|suit|match|belong in|work (?:for|in|with))\s+"
                 r"(?:my|this|the)\s+(?:strategy|plan|build|lineup)\b|\bhow (?:well )?does\s+(?P<who2>.+?)\s+fit\b|"
                 r"\bis\s+(?P<who3>.+?)\s+a\s+(?:good|bad|great|poor)\s+fit\b", re.I)
WEAK = re.compile(r"\b(?:weakness(?:es)?|weak spots?|holes?|what am i missing|lacking|short on|gaps?)\b.*\b(?:strategy|plan|"
                  r"queue|lineup|build|team)\b|\b(?:strategy|plan|queue|lineup|build)\b.*\b(?:weakness(?:es)?|holes?|gaps?)\b",
                  re.I)
TOO_MUCH = re.compile(r"\b(?:too much|too many|too heavy|over[- ]?concentrat\w*|concentrat\w*|lopsided|balanced enough|"
                      r"focusing too much|relying too much)\b", re.I)
NEXT = re.compile(r"\bwho\s+(?:should|could|would)\s+i\s+(?:add|target|consider|investigate|research|look at|go after)"
                  r"(?:\s+next)?\b|\b(?:show|give|find)\s+(?:me\s+)?(?:some\s+|more\s+)?(?:candidates|targets|options|players)\b|"
                  r"\bmore candidates\b|\bwhich\s+players?\s+(?:would|could|should|might)\s+(?:help|improve|balance|fill)\b|"
                  r"\bwho\s+(?:would|could|might)\s+help\s+(?:balance|my|the)\b|\bwhich\s+players\s+should\s+i\s+prioriti[sz]e\b|"
                  r"\bwho\s+else\b|\bwho\s+should\s+i\s+investigate\b|"
                  # "Find five additional candidates" / "Give me three more options" (owner 2026-12-08)
                  r"\b(?:find|show|give|suggest|list)\s+(?:me\s+)?(?:\w+\s+){0,2}(?:additional|more|new|other|extra)\s+"
                  r"(?:candidates|targets|options|players|names)\b", re.I)
MOVE = re.compile(r"\bwho\s+should\s+i\s+(?:move|bump|push)\s+(?:higher|up)\b|\bwho(?:'s| is)\s+ranked\s+too\s+low\b|"
                  r"\bshould\s+i\s+re-?order\b|\bwho\s+(?:deserves|should be)\s+(?:higher|ranked higher)\b|"
                  r"\bwho\s+should\s+i\s+rank\s+(?:higher|up)\b", re.I)


@dataclass
class Review:
    text: str
    kind: str
    players: list[str] = field(default_factory=list)
    listed: list[str] = field(default_factory=list)
    followups: list[str] = field(default_factory=list)


def _categories(profile: StrategyProfile) -> tuple[list[str], str]:
    from ami_assistant.rank_between import _categories as cats

    out, source = cats(profile)
    st = _SETTINGS.get()
    # No strategy / goal categories: the league's own scoring categories, not a generic 5x5 (2026-12-08).
    if source.startswith("standard") and st is not None and st.from_league and st.categories and not st.is_points:
        mapped = [_CAT_STAT[c] for c in st.categories if c in _CAT_STAT]
        if mapped:
            return list(dict.fromkeys(mapped)), f"your league's categories ({st.scoring_format})"
    return out, source


# The research window for this request (2026-12-08): the effective projection window from settings_context, set by
# handle_strategy_review / the engine. A ContextVar, not a global: Streamlit serves sessions on separate threads.
_SETTINGS: ContextVar[Any] = ContextVar("ami_review_settings", default=None)


def use_settings(settings: Any) -> None:
    _SETTINGS.set(settings)


def _window_default() -> int:
    st = _SETTINGS.get()
    return int(getattr(st, "window", 0) or SEASONS)


def season_table(ds: Any, seasons: int | None = None) -> pd.DataFrame:
    """Per-season averages over the last ``seasons`` seasons (default: the effective projection window); rates from
    totals. Index: playerID."""
    from ami_assistant import candidate_ranking as cr

    # One table for every strategy answer. This module's own copy had no at-bats, so a strategy with a team AVG target
    # made "Does Judge fit my strategy?" fail and AMI fell back to a summary (owner 2026-12-10).
    return cr.season_table(ds, int(seasons or _window_default()))


def _regulars(tab: pd.DataFrame) -> pd.DataFrame:
    return tab[tab["G"] >= REGULAR_G]


DRAFTABLE = 150


def _draftable(tab: pd.DataFrame) -> pd.DataFrame:
    """The hitters a fantasy draft actually chooses among: the top ``DRAFTABLE`` everyday hitters by the sum of
    their category percentiles. A queue of stars compared with *all* regulars reads 95th percentile everywhere;
    against this pool its real gaps show."""
    reg = _regulars(tab)
    score = sum(reg[c].rank(pct=True) for c in _DEFAULT)
    return reg.loc[score.sort_values(ascending=False).index[:DRAFTABLE]]


def _ord(n: int) -> str:
    return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def _pct(reg: pd.DataFrame, cat: str, value: float) -> int:
    col = reg[cat].dropna()
    return int(round(100.0 * float((col < value).mean()))) if len(col) else 50


def _fmt(cat: str, v: float) -> str:
    return f"{v:.3f}".lstrip("0") if cat in _RATE else f"{v:.0f}"


def _resolve(ds: Any, name: str) -> str | None:
    from ami_assistant.players import RESOLVED, resolve_player

    res = resolve_player(ds, name)
    return res.player.player_id if res.status == RESOLVED and res.player else None


def queue_names(session: Mapping[str, Any]) -> list[str]:
    """The selected strategy's ranked queue (editor state: what the user sees, saved or not)."""
    sel = selected_strategy(session)
    if not sel:
        return []
    try:
        import draft_strategy_work as work

        rec = (session.get(work.WORK_KEY) or {}).get(sel["id"]) or {}
    except Exception:
        rec = (session.get("_draft_strategy_work") or {}).get(sel["id"]) or {}
    strategy = rec.get("strategy") if isinstance(rec, dict) else None
    queue = (strategy or {}).get("queue") or (strategy or {}).get("players") or []
    return [str(e.get("name") or "").strip() for e in queue if isinstance(e, dict) and e.get("name")]


def _fit_score(row: pd.Series, reg: pd.DataFrame, cats: list[str], weights: dict[str, float]) -> float:
    total = sum(weights.values()) or 1.0
    return sum(weights[c] * _pct(reg, c, float(row[c])) for c in cats) / total


def _weights(cats: list[str], profile: StrategyProfile) -> dict[str, float]:
    protect = profile.wants("balanced") or "BA" in profile.floors
    pri = {_OBJ_STAT.get(c, c) for c in (getattr(profile.saved_objectives, "prioritize", None) or [])}
    return {c: (2.0 if (c == "BA" and protect) or c in pri else 1.0) for c in cats}


_OBJ_STAT = {"AVG": "BA"}


def _with_objective_cats(cats: list[str], profile: StrategyProfile) -> list[str]:
    """The strategy's categories plus the ones its saved objectives prioritise or keep."""
    o = profile.saved_objectives
    if o is None:
        return cats
    extra = [_OBJ_STAT.get(c, c) for c in [*o.prioritize, *o.keep]]
    return list(dict.fromkeys([*cats, *[c for c in extra if c in _CAT_STAT.values() or c in ("BA", "OBP", "SLG",
                                                                                              "OPS")]]))


def objectives_line(profile: StrategyProfile) -> str:
    """Which objectives this answer used, and whether they are saved or temporary."""
    o = profile.saved_objectives
    if o is None and profile.floors_source != "coaching":
        return ""
    from ami_assistant import strategy_objectives as so

    bits = []
    if o is not None:
        bits.append(f"Using **{profile.name}**'s saved objectives: " + "; ".join(
            ln.replace("**", "") for ln in o.lines()))
    if profile.floors_source == "coaching" and profile.floors:
        temp = ", ".join(f"{'AVG' if k == 'BA' else k} ≥ {so.fmt_rate(v)}" for k, v in profile.floors.items())
        bits.append(f"This conversation's temporary condition ({temp}) is used instead of a saved requirement — "
                    "not saved.")
    return "_" + " ".join(bits) + "_"


def team_basis(session: Mapping[str, Any] | None) -> tuple[list[str], str]:
    """(players, label) a team target is measured on: the drafted roster during a live draft, else the queue."""
    from ami_assistant import strategy_objectives as so

    try:
        from ami_assistant.tools.draft import _snapshot

        snap, _proj = _snapshot(session or {})
        roster = [str(p) for p in (snap.get("user_roster") or []) if p]
        if roster and snap.get("live_source"):
            return roster, so.TEAM_DRAFTED
    except Exception:
        pass
    return queue_names(session or {}), so.TEAM_QUEUE


def _queue_rows(ds: Any, queue: list[str], tab: pd.DataFrame) -> list[dict[str, Any]]:
    mine, _missing = _queue_profile(ds, queue, tab)
    return [dict(r) for _pid, r in mine.iterrows()]


def _footer(tab: pd.DataFrame, source: str, extra: str = "") -> str:
    lo, hi = tab.attrs.get("window", (0, 0))
    st = _SETTINGS.get()
    basis = f" ({hi - lo + 1} seasons — {st.basis().replace('**', '')})" if st is not None and hi else ""
    return (f"_Weighted by {source}. Per-season averages {lo}–{hi}{basis}; percentiles among hitters with ≥ {REGULAR_G} "
            f"games a season. General MLB data — not your draft's availability.{(' ' + extra) if extra else ''}_")


# ------------------------------------------------------------------------------------------- answers

def fit(ds: Any, profile: StrategyProfile, who: str, queue: list[str],
        team: tuple[list[str], str] | None = None) -> Review | None:
    """A direct verdict on one player, from the evaluation the candidate lists and the app's indicators use."""
    import strategy_fit as sf

    pid = _resolve(ds, who)
    if pid is None:
        return None
    f = sf.evaluate(ds, profile, queue, pid, settings=_SETTINGS.get(), team=team)
    plan = profile.name or "your strategy"
    if f.verdict == sf.UNKNOWN:
        return Review(f"**{f.name}: not enough data to judge the fit with {plan}** — {f.concerns[0]} in the app's data.", "fit",
                      players=[f.name], followups=["Who else should I add?", "What weaknesses does my strategy have?"])
    tab = season_table(ds)
    lead = {sf.STRONG: f"**Yes — {f.name} is a strong fit for {plan}.**",
            sf.MODERATE: f"**Mostly — {f.name} is a moderate fit for {plan}.**",
            sf.PARTIAL: f"**Partly — {f.name} is only a partial fit for {plan}.**",
            sf.WEAK: f"**No — {f.name} is a weak fit for {plan}.**",
            sf.FAILS: f"**No — {f.name} does not meet a requirement of {plan}**: " + "; ".join(f.failed) + "."}[f.verdict]
    parts = [lead]
    if f.good:
        parts += ["**What helps**", "\n".join(f"- {_cap(g)}" for g in f.good[:5])]
    if f.concerns:
        parts += ["**What to watch**", "\n".join(f"- {_cap(c)}" for c in f.concerns[:4])]
    target = _team_effect(ds, profile, f.row, queue, tab, team)
    if target:
        parts.append(target)
    if f.in_queue:
        parts.append(f"Already **#{f.in_queue} of {len(queue)}** in {plan}.")
    score = f"Fit {f.score}/100" + (" before requirements" if f.failed else "")
    lo, hi = tab.attrs["window"]
    parts.append(f"_{score}. Per season, {lo}–{hi}; compared with hitters who play at least {REGULAR_G} games a season._")
    places = [sf.POSITION_NAMES[p] for p in (f.row.get("positions") or ())[:1]]
    follow = ([] if f.in_queue or f.failed else [f"Add {f.name} to my strategy"])
    follow += [f"Compare {f.name} with similar players", f"Who else fits my strategy at {places[0]}?" if places else "Who else should I add?"]
    return Review("\n\n".join(parts), "fit", players=[f.name], followups=follow)


def _cap(text: str) -> str:
    return text[:1].upper() + text[1:]


def _team_effect(ds: Any, profile: StrategyProfile, row: Mapping[str, Any], queue: list[str], tab: pd.DataFrame,
                 team: tuple[list[str], str] | None) -> str:
    """What the player does to a saved team batting-average target (a team target never rules a player out)."""
    from ami_assistant import strategy_objectives as so

    o = profile.saved_objectives
    if o is None or "AVG" not in o.team_targets or not row:
        return ""
    players, label = team or (queue, so.TEAM_QUEUE)
    mine = [r for r in _queue_rows(ds, players, tab) if str(r.get("name")) != str(row.get("name"))]
    h = sum(float(r["BA"]) * float(r["AB"]) for r in mine)
    ab = sum(float(r["AB"]) for r in mine)
    if not ab:
        return ""
    after = (h + float(row["BA"]) * float(row["AB"])) / (ab + float(row["AB"]))
    what = "your drafted team" if label == so.TEAM_DRAFTED else "your queued players together"
    return (f"Team AVG target {so.fmt_rate(o.team_targets['AVG'])}: {what} {'are' if 'players' in what else 'is'} at "
            f"{so.fmt_rate(h / ab)}; with {row['name']}, {so.fmt_rate(after)}.")


def _queue_profile(ds: Any, queue: list[str], tab: pd.DataFrame) -> tuple[pd.DataFrame, list[str]]:
    rows, missing = [], []
    for n in queue:
        pid = _resolve(ds, n)
        if pid is not None and pid in tab.index:
            rows.append(pid)
        else:
            missing.append(n)
    return tab.loc[rows], missing


def weaknesses(ds: Any, profile: StrategyProfile, queue: list[str], question: str, *,
               label: str = "queue") -> Review:
    """``label``: "queue" (the strategy's ranked queue) or "drafted team" (in a live draft: the players picked)."""
    tab = season_table(ds)
    reg = _draftable(tab)
    cats, source = _categories(profile)
    every = list(dict.fromkeys(cats + [c for c in _DEFAULT if c not in cats]))
    mine, missing = _queue_profile(ds, queue, tab)
    if mine.empty:
        return Review(f"Your {label} has no players I can find in the app's data yet — add a few players and "
                      "ask again.", "weak")
    avg = {c: float(mine[c].mean()) for c in every}
    pct = {c: _pct(reg, c, avg[c]) for c in every}
    asked = [c for word, cs in _WORD_CAT.items() if re.search(rf"\b{re.escape(word)}\b", question, re.I) for c in cs]
    asked = [c for c in dict.fromkeys(asked) if c in every]
    weakest = sorted(every, key=lambda c: pct[c])[:2]
    strongest = sorted(every, key=lambda c: -pct[c])[:2]
    rows = [f"| Category | Your {label} (avg per player) | Percentile |", "|---|---|---|"] + [
        f"| {_LABEL.get(c, c)}{' ✱' if c in cats else ''} | {_fmt(c, avg[c])} | {pct[c]} |" for c in every]
    spread = max(pct.values()) - min(pct.values())
    if TOO_MUCH.search(question) and asked:
        level = max(pct[c] for c in asked)
        too_much = level - min(pct.values()) >= 35
        what = ", ".join(_LABEL.get(c, c) for c in asked)
        lead = (f"**Yes — you're leaning heavily on {what}**: your {label} is at the {_ord(level)} percentile there but "
                f"only the {_ord(min(pct.values()))} in {_LABEL.get(weakest[0], weakest[0])}."
                if too_much else
                f"**No — {what} is not over-weighted**: your {label} is fairly even across categories "
                f"({_ord(min(pct.values()))}–{_ord(max(pct.values()))} percentile).")
    elif TOO_MUCH.search(question):
        top, low_c = strongest[0], weakest[0]
        spread_ = pct[top] - pct[low_c]
        lead = (f"**Yes — your {label} is concentrated in {_LABEL.get(top, top)}** ({_ord(pct[top])} percentile) and thin "
                f"in {_LABEL.get(low_c, low_c)} ({_ord(pct[low_c])})." if spread_ >= 35 else
                f"**No — your {label} is balanced**: every category sits between the {_ord(min(pct.values()))} and "
                f"{_ord(max(pct.values()))} percentile; the most is {_LABEL.get(top, top)}, the least "
                f"{_LABEL.get(low_c, low_c)}.")
    else:
        lead = (f"**Biggest gap: {_LABEL.get(weakest[0], weakest[0])}** ({_ord(pct[weakest[0]])} percentile), then "
                f"{_LABEL.get(weakest[1], weakest[1])} ({_ord(pct[weakest[1]])}). Strongest: "
                f"{', '.join(_LABEL.get(c, c) for c in strongest)}.")
    parts = [lead, "\n".join(rows), "**What to do**",
             f"- Target players strong in {_LABEL.get(weakest[0], weakest[0])}"
             + (f" and {_LABEL.get(weakest[1], weakest[1])}" if pct[weakest[1]] < 45 else "")
             + " — ask “Who should I add next?”.",
             f"- {'Balanced overall' if spread < 30 else 'Uneven'}: the spread between your best and worst category is "
             f"{spread} percentile points."]
    if missing:
        parts.append(f"Not counted (not found in the app's data): {', '.join(missing[:5])}.")
    o = profile.saved_objectives
    if o is not None and (o.team_targets or o.requirements):
        from ami_assistant import strategy_objectives as so

        lines = []
        rows_ = [dict(r) for _p, r in mine.iterrows()]
        for cat, target in o.team_targets.items():
            if cat == "AVG":
                h = sum(float(r.get("BA") or 0) * float(r.get("AB") or 0) for r in rows_)
                ab = sum(float(r.get("AB") or 0) for r in rows_)
                now = h / ab if ab else 0.0
                lines.append(f"- Batting average of {so.team_phrase(so.TEAM_DRAFTED if label != 'queue' else so.TEAM_QUEUE)}"
                             f": **{so.fmt_rate(now)}** vs your target **{so.fmt_rate(target)}** "
                             f"({'met' if now >= target else 'short by ' + so.fmt_rate(target - now)}) — total hits ÷ "
                             "total at-bats.")
            elif cat in ("R", "HR", "RBI", "SB"):
                tot = sum(float(r.get(cat) or 0) for r in rows_)
                lines.append(f"- Team {cat} **{tot:.0f}** per season vs your target **{target:g}**.")
        for k, v in o.requirements.items():
            col = _OBJ_STAT.get(k, k)
            below = [str(r.get("name")) for r in rows_ if float(r.get(col) or 0) < v]
            if below:
                lines.append(f"- Queued players below your requirement {k} ≥ {so.fmt_rate(v) if k != 'G' else v}: "
                             f"{', '.join(below[:5])}.")
        if lines:
            parts += ["**Your saved objectives**", "\n".join(lines)]
    parts.append(_footer(tab, source, f"✱ = your strategy's categories. {len(mine)} {'queued' if label == 'queue' else 'drafted'} players, compared with the "
                                      f"top {DRAFTABLE} draftable hitters."))
    return Review("\n\n".join(parts), "weak", followups=["Who should I add next?", "Who should I move higher?",
                                                        "Which player would help balance my lineup?"])


def candidates(ds: Any, profile: StrategyProfile, queue: list[str], *, offset: int = 0, limit: int = 6,
               team: tuple[list[str], str] | None = None, positions: tuple[str, ...] = ()) -> Review:
    """New players for the strategy: never one already in its queue or one who misses a saved requirement; nobody is
    left out because a league, the Simulator board or another list has him. Numbered from 1 unless it continues a list."""
    import strategy_fit as sf
    from ami_assistant import candidate_ranking as cr

    st = _SETTINGS.get()
    t = sf.table(ds, profile, queue, settings=st, team=team)
    rows = sf.candidates(ds, profile, queue, settings=st, team=team, positions=positions, offset=offset, limit=limit)
    plan = profile.name or "your strategy"
    if not rows:
        return Review("I've shown every candidate that meets your strategy's requirements" +
                      (f" at {', '.join(positions)}" if positions else "") + ".", "next")
    lead = (f"**Additional candidates for {plan}** — continuing the list (best fit first)." if offset else
            f"**New players for {plan}** — best fit first.")
    shown = [cr._LABEL.get(c, c) for c in sf.shown_stats(t, profile.saved_objectives)][:5]
    lines = []
    for i, r in enumerate(rows, start=offset + 1):
        lines.append(f"{i}. **{r['name']}** — {'/'.join(r['positions']) or r['position']} · "
                     + " · ".join(f"{cr.fmt({'AVG': 'BA'}.get(c, c), r[{'AVG': 'BA'}.get(c, c)])} {c}" for c in shown)
                     + (f" · {r['points']:.0f} pts/season" if t.points and r.get("points") is not None else "")
                     + f" — {reason(ds, profile, queue, r, team)}")
    parts = [lead, "\n".join(lines)]
    skipped = [r for r in t.rows.values() if r["failed"] and float(r["G"]) >= 80][:3]
    if skipped and not offset:
        parts.append("Left out by your requirements: " + "; ".join(f"{r['name']}, {r['failed'][0].split(' (')[0]}" for r in skipped) + ".")
    if st is not None and st.is_points and not st.points:
        parts.append(f"_Your league is **{st.scoring_format}** but has no saved point values, so I ranked by the standard "
                     "hitting categories._")
    parts.append(_pool_note(profile, t, st))
    names = [r["name"] for r in rows]
    return Review("\n\n".join(parts), "next", listed=names,
                  followups=["Show me more candidates", f"Does {names[0]} fit my strategy?",
                             "How can I research these players?"])


def _pool_note(profile: StrategyProfile, t: Any, st: Any) -> str:
    """Where the list comes from, in one line."""
    lo, hi = t.window
    basis = f"your league's {hi - lo + 1}-season window" if st is not None and st.source == "official" else f"{hi - lo + 1} seasons"
    return (f"_From all MLB hitters, {lo}–{hi} ({basis}), ranked by {profile.name or 'your strategy'}'s objectives. Players in "
            "your league, on the Simulator board or in other lists are included: this plans a future draft._")


def reason(ds: Any, profile: StrategyProfile, queue: list[str], r: Mapping[str, Any], team: Any = None) -> str:
    """Why this player, in a few words."""
    import strategy_fit as sf

    return sf.standout(ds, profile, queue, r, settings=_SETTINGS.get(), team=team)


def move_higher(ds: Any, profile: StrategyProfile, queue: list[str]) -> Review:
    tab = season_table(ds)
    reg = _regulars(tab)
    cats, source = _categories(profile)
    cats = _with_objective_cats(cats, profile)
    w = _weights(cats, profile)
    scored = []
    for i, n in enumerate(queue, 1):
        pid = _resolve(ds, n)
        if pid is not None and pid in tab.index:
            scored.append((n, i, _fit_score(tab.loc[pid], reg, cats, w)))
    if len(scored) < 2:
        return Review("I need at least two players in your queue that I can find in the app's data.", "move")
    by_fit = sorted(scored, key=lambda t: -t[2])
    fit_rank = {n: k for k, (n, _i, _s) in enumerate(by_fit, 1)}
    gaps = sorted(((n, i, fit_rank[n], s) for n, i, s in scored), key=lambda t: t[2] - t[1])
    up = [g for g in gaps if g[1] - g[2] >= 2][:2]
    rows = ["| Player | Queue rank | Fit rank | Fit |", "|---|---|---|---|"] + [
        f"| {n} | {i} | {fit_rank[n]} | {s:.0f} |" for n, i, s in scored]
    if up:
        lead = (f"**Move {up[0][0]} higher** — #{up[0][1]} in your queue but #{up[0][2]} for fit."
                + (f" Also consider {up[1][0]} (#{up[1][1]} → fit #{up[1][2]})." if len(up) > 1 else ""))
    else:
        lead = "**Your queue already follows the fit order closely** — no player is more than one place too low."
    parts = [lead, "\n".join(rows), _footer(tab, source, "Queue changes are only proposed: you confirm them.")]
    if objectives_line(profile):
        parts.insert(2, objectives_line(profile))
    follow = [f"Move {up[0][0]} higher in my queue"] if up else []
    return Review("\n\n".join(parts), "move", players=[up[0][0]] if up else [],
                  followups=follow + ["What weaknesses does my strategy have?", "Who should I add next?"])


def handle_strategy_review(session: Mapping[str, Any], question: str, *, dataset: Any, profile: StrategyProfile,
                           page: str = "") -> Review | None:
    """Answer a question about the selected strategy, or None (not such a question / no strategy selected)."""
    if not profile.has_strategy or dataset is None:
        return None
    q = str(question or "").strip()
    try:
        from ami_assistant.settings_context import ami_settings

        use_settings(ami_settings(session))
    except Exception:
        use_settings(None)
    queue = queue_names(session)
    m = FIT.search(q)
    if m:
        who = (m.group("who") or m.group("who2") or m.group("who3") or "").strip(" ?.")
        if who and who.lower() not in ("it", "this", "that", "they", "them"):
            return fit(dataset, profile, who, queue, team=team_basis(session))
    if MOVE.search(q):
        return move_higher(dataset, profile, queue)
    if WEAK.search(q) or (TOO_MUCH.search(q) and re.search(r"\b(?:i|my|me)\b", q, re.I)):
        # During a draft, "Am I becoming too concentrated…?" is about the team drafted so far (cloud QA 2026-12-08).
        try:
            from ami_assistant.tools.draft import _snapshot

            snap, _proj = _snapshot(session)
        except Exception:
            snap = {}
        roster = [str(p) for p in (snap.get("user_roster") or []) if p]
        if roster and (snap.get("live_source") or re.search(r"\b(?:becoming|so far|drafted|my team|my roster)\b", q, re.I)):
            return weaknesses(dataset, profile, roster, q, label="drafted team")
        return weaknesses(dataset, profile, queue, q)
    if NEXT.search(q) and not re.search(r"\bavailable\b", q, re.I):
        # "more / additional / other" = the next ones; "five" = five (cloud QA objectives-1: "Find five additional
        # candidates" repeated the first six).
        # A new question starts at 1. Only the engine, which knows a list was just shown, continues one (owner 2026-12-10:
        # "Who else should I add?" as a first question was numbered from 7).
        offset = 0
        nm = re.search(r"\b(two|three|four|five|six|seven|eight|nine|ten|[2-9]|10)\b", q, re.I)
        words = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10}
        limit = (words.get(nm.group(1).lower()) or int(nm.group(1))) if nm else 6
        return candidates(dataset, profile, queue, offset=offset, limit=limit, team=team_basis(session))
    # "Which available players fit my strategy?" with no draft open: availability is unknown — say so, then
    # give the best fits overall. (During a draft the draft coach answers from the live board instead.)
    try:  # the live room counts as an open draft on the Live Draft Room page (cloud QA 2026-12-08)
        from ami_assistant.tools.draft import _snapshot

        draft_open = bool(_snapshot(session)[0])
    except Exception:
        draft_open = bool(session.get("_ami_draft_snapshot"))
    if AVAILABLE_FIT.search(q) and not draft_open:
        r = candidates(dataset, profile, queue)
        r.text = ("**No draft is open in this session, so I can't tell who is still available.** These are the best "
                  "fits for your strategy among all hitters — open your draft and ask again for available-only "
                  "picks.\n\n" + r.text)
        return r
    return None


AVAILABLE_FIT = re.compile(r"\bavailable\b.*\b(?:fit|suit|match|help)\w*\b|\bwhich\s+available\b", re.I)
