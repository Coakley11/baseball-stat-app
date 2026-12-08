"""Category research: "Find strong RBI producers with a minimum .260 batting average" (owner Scenario E, 2026-12-08).

Cloud QA 2026-12-08: these questions fell through to the generic "I can answer from the app's data…" reply because
only the strategy coach (an objective such as "build a balanced strategy") and leaderboards (one stat, one period)
handled category questions. This answers them directly with the same explainable ranking the coach uses
(``candidate_ranking``): the categories the user names, floors on pooled rates, the effective projection window,
reliability labels, and the method. Read-only.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Mapping

_FINDER = re.compile(
    r"\b(?:find|show|list|give me|get me|who are|who're|which (?:players|hitters|bats)|looking for|identify|search for|"
    r"recommend|suggest)\b", re.I)  # "I want power hitters …" is a coaching objective (strategy_coach)
_PLAYERS = re.compile(r"\b(?:players?|hitters?|bats|producers?|guys|options|candidates|sluggers|targets|contributors)\b",
                      re.I)
_RELIABLE = re.compile(r"\b(?:reliable|established|proven|consistent|safe|steady)\b", re.I)
_EMERGING = re.compile(r"\b(?:emerging|breakout|rising|young|up-and-coming|improving)\b", re.I)
_YEAR = re.compile(r"\b(?:18|19|20)\d\d\b")
# Floors written number-first: "minimum .260 batting average", "at least a .260 average", ".270 or better AVG".
_STAT = r"(?P<stat>batting average|average|avg|ba|on[- ]base(?: percentage)?|obp|slugging|slg|ops)"
_FLOOR_NUM_FIRST = re.compile(
    rf"\b(?:minimum|min\.?|at least|no lower than|not below|above|over)\s+(?:an?\s+|of\s+)?(?P<v>0?\.\d{{3}}|1\.\d{{3}})"
    rf"\s+{_STAT}\b|(?P<v2>0?\.\d{{3}})\s*(?:\+|or (?:better|higher|above)|minimum)\s+{_STAT.replace('?P<stat>', '?P<stat2>')}\b",
    re.I)
_STAT_KEY = {"batting average": "BA", "average": "BA", "avg": "BA", "ba": "BA", "on base": "OBP", "on-base": "OBP",
             "on base percentage": "OBP", "on-base percentage": "OBP", "obp": "OBP", "slugging": "SLG", "slg": "SLG",
             "ops": "OPS"}


def floors_in(question: str) -> dict[str, float]:
    from ami_assistant.strategy_coach import detect_floors

    out = dict(detect_floors(question))
    for m in _FLOOR_NUM_FIRST.finditer(str(question or "")):
        stat = (m.group("stat") or m.group("stat2") or "").lower().replace("-", " ")
        key = _STAT_KEY.get(stat) or _STAT_KEY.get(stat.replace(" ", "-"))
        val = m.group("v") or m.group("v2")
        if key and val:
            out[key] = float(val)
    return out


def is_category_research(question: str) -> bool:
    from ami_assistant.strategy_coach import asked_categories

    q = str(question or "")
    if _YEAR.search(q):
        return False  # "who led in RBI in 2024" is a leaderboard question
    cats = [c for c in asked_categories(q) if c != "BA"] or asked_categories(q)
    return bool(cats and _FINDER.search(q) and _PLAYERS.search(q))


@dataclass
class Research:
    text: str
    listed: list[str] = field(default_factory=list)
    followups: list[str] = field(default_factory=list)


def answer(question: str, *, dataset: Any, session: Mapping[str, Any] | None, exclude_ids: tuple[str, ...] = ()
           ) -> Research | None:
    if dataset is None or not is_category_research(question):
        return None
    from ami_assistant import candidate_ranking as cr
    from ami_assistant.settings_context import ami_settings
    from ami_assistant.strategy_coach import asked_categories

    q = str(question or "")
    settings = ami_settings(session)
    floors = floors_in(q)
    asked = [cr._CAT_STAT.get(c, c) for c in asked_categories(q)]
    if re.search(r"\bpower\b|\bsluggers?\b|\bhome[- ]run hitters?\b", q, re.I):
        asked = list(dict.fromkeys(["HR", "RBI"] + asked))  # "power hitters" = HR and RBI
    balanced = bool(re.search(r"\bbalanced\b|\ball[- ]around\b|\bwell[- ]rounded\b", q, re.I))
    # The named categories decide the ranking; a floor stat is a condition, not a ranking category, unless it is
    # the only thing asked ("highest batting average hitters").
    floor_stats = {cr._CAT_STAT.get(k, k) for k in floors}
    cats = [c for c in asked if c not in floor_stats] or asked
    if balanced:
        cats = list(dict.fromkeys(cats + ["R", "HR", "RBI", "SB", "BA"]))
    weights = {c: (2.0 if c in asked and balanced else 1.0) for c in cats}
    points = settings.points if settings.is_points and settings.points and balanced else None
    limit = 8
    ranked = cr.rank(dataset, window=settings.window, cats=cats, weights=weights, floors=floors or None, points=points,
                     limit=40 if (_RELIABLE.search(q) or _EMERGING.search(q)) else limit, exclude_ids=exclude_ids)
    rows = ranked.rows
    focus = ""
    if _RELIABLE.search(q):
        rows, focus = [r for r in rows if r["type"] == "Established"][:limit], "established players only"
    elif _EMERGING.search(q):
        rows, focus = [r for r in rows if r["type"] in ("Emerging", "Small sample")][:limit], "emerging players only"
    ranked.rows = rows
    if not rows:
        return Research("No hitters in the app's data meet all of that over "
                        f"{settings.window_phrase(int(dataset.latest_season))}. Try a lower minimum or fewer categories.")
    shown = [cr._LABEL.get(c, c) for c in cats if c in asked] or [cr._LABEL.get(c, c) for c in cats]
    label = shown[0] if len(shown) == 1 else ", ".join(shown[:-1]) + " and " + shown[-1]
    cond = ", ".join(f"{cr._LABEL.get(k, k)} ≥ {cr.fmt('BA', v)}" for k, v in floors.items())
    lo, hi = ranked.window
    head = (f"**{'Balanced' if balanced else 'Strong'} {label} {'production' if balanced else 'producers'}"
            + (f" with {cond}" if cond else "") + f"** — per season, {lo}–{hi}"
            + (f" ({focus})" if focus else "") + ":")
    parts = [head, cr.lines(ranked)]
    if floors and not re.search(r"\.\d{3}", q):
        parts.append("_You didn't give a number, so I used " + ", ".join(
            f"{cr._LABEL.get(k, k)} ≥ {cr.fmt('BA', v)}" for k, v in floors.items())
            + " (about an average everyday hitter). Say e.g. “minimum .270” to change it._")
    if ranked.removed:
        lim = {cr._LABEL.get(k, k): v for k, v in floors.items()}
        parts.append("Just below your minimum: " + ", ".join(
            f"{n} ({stat} {cr.fmt_below(v, lim.get(stat, 0.0))})" for n, stat, v in ranked.removed[:4]) + ".")
    source = "the categories you named" + (" (counted double) plus the standard five" if balanced else "")
    if re.search(r"\bteam\b", q, re.I) and "BA" in floor_stats:
        parts.append("_Team batting average is total hits ÷ total at-bats across your whole lineup, so one hitter "
                     "below the mark can be offset by others above it. Here each player must meet the minimum on his "
                     "own — a conservative way to protect the team's average._")
    parts.append(cr.method_note(ranked, source=source, basis=settings.basis().replace("**", ""), floors=floors or None))
    names = [r["name"] for r in rows]
    follow = ["Which of these fit my strategy?", f"Compare {names[0]} and {names[1]}" if len(names) > 1 else
              f"How has {names[0]}'s production changed?", f"Add {names[0]} to my strategy"]
    return Research("\n\n".join(parts), names, follow)
