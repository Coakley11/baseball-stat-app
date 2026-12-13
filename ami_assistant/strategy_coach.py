"""AMI A5: conversational Draft Strategy coach (deterministic, extensible, read-only until confirmed).

"I want to build a draft strategy focused on good power hitters." AMI recognises a *strategic objective*
(not a keyword list: each objective is a small catalogue entry of concepts, categories, trade-offs, page
recipes and candidate searches) and coaches the user through building a real strategy:

1. objective → recommended categories, trade-offs, follow-up questions;
2. which Baseball Explorer pages to use and exactly which filters / stats / settings;
3. candidates found with AMI's existing read-only tools on the app's own data (leaderboards over recent
   seasons, trend leaders, the valuation board), merged and explained; sleepers come from the Sleepers page;
4. organising them: "add the top five to my Power strategy" → an A4 ranking proposal; "save this finding"
   → an A3 proposal (defaulting to the strategy being built); "create it" → a new-strategy proposal;
5. the objective stays as **temporary coaching context** in this session (``COACH_KEY``) while the user moves
   between pages, so they never re-explain it. It is never saved; only confirmed proposals are.

Writes: none here. Every change goes through ``strategy_proposals`` (Save / Dismiss).
Free vs Pro: objectives, guidance and candidate research are ordinary research (Free). Creating, saving to
or editing a saved strategy uses the strategy store's own access check — the shared Pro gate when enforced.
"""

from __future__ import annotations

import re
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Callable, MutableMapping

COACH_KEY = "_ami_strategy_coach"
COACH_TTL_S = 6 * 3600


@dataclass(frozen=True)
class Objective:
    id: str
    name: str
    concepts: tuple[str, ...]          # words/phrases that signal this objective (scored, not exact matching)
    categories: tuple[str, ...]        # league categories to weight (Draft Strategy "Category priorities")
    approach: str                      # draft_strategy_store.APPROACHES
    leaderboard_stat: str = ""         # recent-seasons leaders for this stat
    trend_stats: tuple[str, ...] = ()  # improving players for these stats
    use_valuation: bool = True
    position: str = ""                 # optional position focus
    tradeoffs: tuple[str, ...] = ()
    pages: tuple[str, ...] = ()        # numbered research recipe lines
    questions: tuple[str, ...] = ()    # follow-ups AMI asks


_COMMON_PAGES = (
    "**Compare Players** → pick two or three shortlisted players, same seasons, and compare {stats} side by side "
    "(it includes drafted and rostered players).",
    "Save what you learn: ask me to “save this finding{strategy}”, or press **Save to strategy…** under an answer.",
)

OBJECTIVES: tuple[Objective, ...] = (
    Objective(
        "power", "Power hitting",
        ("power", "power hitter", "power hitters", "home run", "home runs", "homer", "homers", "hr", "slugging",
         "slg", "iso", "isolated power", "long ball", "pop", "thump", "sluggers", "slugger", "bombs", "barrel"),
        ("HR", "RBI", "R"), "best_available", "HR", ("HR", "SLG", "OPS"),
        tradeoffs=("Power bats often cost batting average and stolen bases: expect to make up SB later.",
                   "Elite power goes early; mid-round value is in improving SLG/ISO, not last year's HR total."),
        pages=("**Trends** → stat **HR**, then **SLG** and **OPS**, window **last 3 seasons**, direction **Improving** "
               "→ who is gaining power.",
               "**Valuation** → window **3 seasons**, sort by **Valuation Score**, turn **Available Players Only** on "
               "during a draft → undervalued power bats.",
               "**Fantasy Sleepers & Busts** → breakout bats (open it once so I can read its list).",
               *_COMMON_PAGES),
        questions=("Do you want to protect batting average, or accept a lower AVG for more HR?",
                   "Any positions you want the power from (e.g. 1B/OF), or anywhere?")),
    Objective(
        "speed", "Speed and stolen bases",
        ("speed", "speedy", "fast", "steal", "steals", "stolen base", "stolen bases", "sb", "base stealing",
         "running", "wheels", "legs"),
        ("SB", "R", "AVG"), "best_available", "SB", ("SB",),
        tradeoffs=("Speed specialists can be light on HR/RBI; pair them with a few power bats.",
                   "SB is the scarcest hitting category in many leagues: a few true burners go early."),
        pages=("**Trends** → stat **SB**, window **last 3 seasons**, **Improving** → rising base stealers.",
               "**Valuation** → window **3 seasons** → speed players the market undervalues.",
               *_COMMON_PAGES),
        questions=("Do you also want power from the same players, or are you happy to split the categories?",)),
    Objective(
        "balanced", "Balanced production without sacrificing batting average",
        ("balanced", "well rounded", "well-rounded", "all around", "batting average", "average", "avg", "contact",
         "on base", "obp", "safe floor", "without sacrificing", "five category", "5 category", "every category"),
        ("AVG", "OBP", "R", "RBI", "HR", "SB"), "balanced", "OPS", ("BA", "OBP"),
        tradeoffs=("Balanced builds rarely lead any one category; they win by avoiding holes.",
                   "High-AVG bats protect the ratio categories, so a few low-AVG sluggers stay affordable."),
        pages=("**Trends** → stats **BA** and **OBP**, window **last 3 seasons**, **Improving**.",
               "**Valuation** → window **3 seasons**, balanced weights (current 1.0, trend 1.0).",
               *_COMMON_PAGES),
        questions=("Which categories does your league score? I'll match them.",)),
    Objective(
        "young_value", "Undervalued young and improving players",
        ("young", "younger", "youth", "prospect", "prospects", "breakout", "breakouts", "upside", "undervalued",
         "value", "values", "cheap", "bargain", "sleeper", "sleepers", "late round", "late-round", "emerging",
         "rising", "improving"),
        ("HR", "R", "SB"), "value_based", "", ("OPS", "HR", "SB"),
        tradeoffs=("Young breakouts carry more risk: mix them with proven floors.",
                   "Value comes from players whose trend is ahead of their price, not from last season's line."),
        pages=("**Valuation** → window **3 seasons**, raise **Trend weight** above Current → improving, undervalued players.",
               "**Trends** → **OPS**, **HR**, **SB**, **Improving**, minimum games ~50.",
               "**Fantasy Sleepers & Busts** → the sleepers list for your draft context.",
               *_COMMON_PAGES),
        questions=("How much risk do you want: a couple of upside picks, or a whole upside build?",)),
    Objective(
        "scarcity", "Prioritising scarce positions early",
        ("scarce", "scarcity", "scarce position", "scarce positions", "positional scarcity", "premium position",
         "catcher early", "shortstop early", "position depth", "thin position", "thin positions"),
        ("HR", "R", "RBI"), "positional_scarcity", "OPS", ("OPS",), position="",
        tradeoffs=("Taking a scarce position early costs a little raw value now to avoid a big gap later.",
                   "It only pays off where the drop from the top tier to replacement level is steep."),
        pages=("**Draft Assistant** → **Positional depth**: see how fast each position thins out.",
               "**Leaderboards** → pick the position (e.g. **C** or **SS**), stat **OPS**, last 3 seasons.",
               *_COMMON_PAGES),
        questions=("Which positions are thin in your league: catcher, shortstop, second base?",)),
    Objective(
        "league_categories", "A strategy built around your league's scoring categories",
        ("my league's categories", "league categories", "scoring categories", "scoring settings", "categories my league",
         "league scoring", "our categories", "category league", "roto", "rotisserie", "head to head", "h2h"),
        (), "roster_aware", "OPS", ("OPS",),
        tradeoffs=("Weight each category by how hard it is to win in your league, not equally.",),
        pages=("**League settings / Draft Assistant** → check the scoring categories, then set them as this strategy's "
               "**Category priorities**.",
               "**Trends** and **Valuation** → research the categories you weight highest.",
               *_COMMON_PAGES),
        questions=("Tell me your league's categories (or open your league so I can read them).",)),
)
_BY_ID = {o.id: o for o in OBJECTIVES}

# A goal statement: wanting/building/focusing — not a question about an existing strategy.
_STRATEGIC = re.compile(
    r"\b(?:i\s+(?:want|would like|'d like|wanna|plan|am planning|need|am trying)|i'm\s+(?:trying|looking|planning)|"
    r"help me|let'?s|build|create|construct|design|put together|draft(?:ing)?\s+(?:a\s+team|for|around|toward|towards)|"
    r"focus(?:ed|ing)?\s+on|target(?:ing)?|prioriti[sz]e|go\s+(?:for|after)|looking\s+for|find\s+(?:me\s+)?(?:some\s+)?"
    r"(?:undervalued|young|cheap|value))\b", re.I)
_ABOUT_EXISTING = re.compile(r"^\s*(?:what|which|where|who|is|are|does|do|how\s+many|how\s+does|show)\b.*\bmy\b.*"
                             r"\b(?:strategy|plan)\b", re.I)
_FOLLOW = {
    "candidates": re.compile(r"\b(?:candidates?|who\s+(?:fits|else)|show me (?:some|more|other)|"
                             r"find (?:me )?(?:players|candidates|more)|more players|options|targets)\b", re.I),
    "add": re.compile(r"\badd\s+(?:the\s+)?(?:top\s+)?(?P<n>\d{1,2}|five|four|three|two|ten|these|them|those|all)\b", re.I),
    "create": re.compile(r"\b(?:create|make|start|set up|build)\s+(?:it|the strategy|that strategy|a new strategy|"
                         r"(?:a|my)\s+(?:new\s+)?strategy(?:\s+(?:called|named)\s+(?P<name>[\w&+.' -]{2,40}))?)", re.I),
    "stop": re.compile(r"\b(?:stop|end|cancel|reset)\s+(?:the\s+)?(?:coaching|coach|strategy builder|plan)\b", re.I),
    "status": re.compile(r"\b(?:where (?:are|were) we|what(?:'s| is) (?:the|my) (?:plan|objective)|recap)\b", re.I),
}
_WORDNUM = {"two": 2, "three": 3, "four": 4, "five": 5, "ten": 10}


def _low(text: str) -> str:
    return " " + re.sub(r"[^a-z0-9#' ]+", " ", str(text or "").lower()) + " "


def score_objectives(text: str) -> list[tuple[float, Objective]]:
    """Objectives ranked by concept evidence (multi-word phrases count more; each concept counted once)."""
    low = _low(text)
    out = []
    for obj in OBJECTIVES:
        score = 0.0
        for c in obj.concepts:
            if f" {c} " in low:
                score += 1.0 + 0.5 * c.count(" ")
        if score:
            out.append((score, obj))
    return sorted(out, key=lambda t: -t[0])


def detect_objective(question: str) -> list[Objective]:
    """The objective(s) a strategic request states; [] for ordinary questions ("who hit the most HR in 2024?")."""
    q = str(question or "")
    if not _STRATEGIC.search(q) or _ABOUT_EXISTING.search(q):
        return []
    if re.search(r"\b(?:19|20)\d{2}\b", q) and not re.search(r"\bstrategy|build|draft\b", q, re.I):
        return []  # a season-specific stat question
    ranked = score_objectives(q)
    if not ranked:
        return []
    best = ranked[0][0]
    return [o for s, o in ranked if s >= best * 0.6][:2]


# --- session coaching context (temporary, never saved) --------------------------------------------------


@dataclass
class CoachState:
    objectives: list[str] = field(default_factory=list)
    strategy_name: str = ""          # the strategy being built (named by the user or created)
    candidates: list[dict[str, Any]] = field(default_factory=list)
    shown: int = 0
    asked: list[str] = field(default_factory=list)
    started_at: float = 0.0
    page: str = ""
    floors: dict[str, float] = field(default_factory=dict)  # A6: "without sacrificing OPS" → {"OPS": 0.800}

    def objective_names(self) -> str:
        return " + ".join(_BY_ID[i].name for i in self.objectives if i in _BY_ID)


def load_coach(session: MutableMapping[str, Any]) -> CoachState | None:
    raw = session.get(COACH_KEY)
    if not isinstance(raw, dict):
        return None
    try:
        st = CoachState(**{k: raw[k] for k in CoachState.__dataclass_fields__ if k in raw})
    except TypeError:
        return None
    if not st.objectives or time.time() - float(st.started_at or 0) > COACH_TTL_S:
        session.pop(COACH_KEY, None)
        return None
    return st


def save_coach(session: MutableMapping[str, Any], st: CoachState) -> None:
    session[COACH_KEY] = asdict(st)


def is_coach_add_request(session: MutableMapping[str, Any], question: str) -> bool:
    """"Add the top five / these / them" while coaching with candidates (handled by the coach)."""
    st = load_coach(session)
    return bool(st and st.candidates and _FOLLOW["add"].search(str(question or "")))


def coach_strategy_hint(session: MutableMapping[str, Any]) -> str:
    """The strategy being built, for "save this finding" requests that name none."""
    st = load_coach(session)
    return st.strategy_name if st else ""


def coach_summary(session: MutableMapping[str, Any]) -> str:
    st = load_coach(session)
    if not st:
        return ""
    target = f" → {st.strategy_name}" if st.strategy_name else ""
    return f"Coaching: {st.objective_names()}{target} (temporary — only what you confirm is saved)"


# --- candidates from the app's own data (read-only tools) -------------------------------------------------

Call = Callable[[str, dict[str, Any]], Any]


# --- A6: rate-stat floors ("power, but don't sacrifice OPS") ---------------------------------------------

FLOOR_DEFAULTS = {"OPS": 0.800, "OBP": 0.340, "BA": 0.260, "SLG": 0.470}
_FLOOR_WORDS = {"ops": "OPS", "obp": "OBP", "on base": "OBP", "on-base": "OBP", "on base percentage": "OBP",
                "on-base percentage": "OBP", "batting average": "BA", "average": "BA", "avg": "BA", "ba": "BA",
                "slugging": "SLG", "slg": "SLG"}
_FLOOR_STAT = r"(?:ops|obp|on[- ]base(?: percentage)?|batting average|average|avg|slugging|slg)"
_FLOOR_RE = re.compile(
    rf"\b(?:without|not|n't|never|no|won't|wont|don't|dont|doesn't|shouldn't|can't)\b[\w\s']{{0,24}}?\b(?:sacrific\w*|hurt\w*|los\w*|giv\w* up|tank\w*|kill\w*|cost\w*|drop\w*)"
    rf"(?:\s+(?:my|our|the|much|any|too|a lot of|team|team's))*\s+(?P<a>{_FLOOR_STAT})\b"
    rf"|\b(?:keep|protect|maintain|preserve|hold)\w*(?:\s+(?:a|an|my|our|the|good|high|strong|solid|decent))*\s+(?P<b>{_FLOOR_STAT})\b"
    rf"|\b(?:not|n't|without)\s+(?:at\s+)?(?:the\s+)?(?:cost|expense)\s+of\s+(?:my\s+|our\s+|the\s+)?(?P<d>{_FLOOR_STAT})\b"
    rf"|\b(?P<c>{_FLOOR_STAT})\s*(?:of\s+)?(?:at least|above|over|>=?|≥|no lower than|not below)\s*(?P<v>0?\.\d{{3}}|1\.\d{{3}})",
    re.I)


def detect_floors(question: str) -> dict[str, float]:
    """{"OPS": 0.800} for "power hitters but not at the cost of OPS" / "OPS of at least .820"."""
    out: dict[str, float] = {}
    for m in _FLOOR_RE.finditer(str(question or "")):
        word = (m.group("a") or m.group("b") or m.group("c") or m.group("d") or "").lower()
        stat = _FLOOR_WORDS.get(word) or _FLOOR_WORDS.get(word.replace("-", " "))
        if not stat:
            continue
        out[stat] = float(m.group("v")) if m.group("v") else FLOOR_DEFAULTS[stat]
    return out


def apply_floors(cands: list[dict[str, Any]], floors: dict[str, float], dataset: Any
                 ) -> tuple[list[dict[str, Any]], list[tuple[str, str, float]]]:
    """Keep candidates whose per-season average (last 3 seasons) meets every floor; report who was removed."""
    if not floors:
        return cands, []
    from ami_assistant.tools.draft_board import profile

    kept, removed = [], []
    for c in cands:
        prof = profile(dataset, c["name"]) or {}
        miss = next(((stat, prof.get(stat)) for stat, floor in floors.items()
                     if prof.get(stat) is None or prof.get(stat) < floor), None)
        if miss is None:
            vals = [f"{stat} {prof[stat]:.3f}".replace("0.", ".", 1) for stat in floors]
            kept.append({**c, "why": list(dict.fromkeys([c["why"][0]] + vals + c["why"][1:])) if c["why"] else vals})
        else:
            removed.append((c["name"], miss[0], miss[1] if miss[1] is not None else float("nan")))
    return kept, removed


def floors_paragraph(floors: dict[str, float], removed: list[tuple[str, str, float]], window: str) -> str:
    rule = " and ".join(f"{stat} ≥ {floor:.3f}".replace("0.", ".", 1) for stat, floor in floors.items())
    text = (f"**Your condition:** {rule} — each player's pooled value over {window} (total hits ÷ total at-bats for "
            "AVG), an individual floor rather than a team average. Candidates below are filtered to it.")
    shown = [r for r in removed if r[2] == r[2]][:5]
    if shown:
        from ami_assistant.candidate_ranking import fmt_below

        lim = {("AVG" if k == "BA" else k): v for k, v in floors.items()}
        text += " Left out: " + ", ".join(f"{n} ({stat} {fmt_below(v, lim.get(stat, 0.0))})" for n, stat, v in shown) + "."
    return text


_ASKED_CATS = (("home runs", "HR"), ("homers", "HR"), ("hr", "HR"), ("rbi", "RBI"), ("runs batted in", "RBI"),
               ("stolen bases", "SB"), ("steals", "SB"), ("sb", "SB"), ("batting average", "BA"), ("average", "BA"),
               ("avg", "BA"), ("runs", "R"), ("on-base", "OBP"), ("obp", "OBP"), ("slugging", "SLG"), ("ops", "OPS"))


def asked_categories(question: str) -> list[str]:
    """Categories the user names ("strong HR and RBI production") — weighted up in the ranking."""
    low = f" {str(question or '').lower()} "
    out = []
    for word, cat in _ASKED_CATS:
        if re.search(rf"(?<![a-z]){re.escape(word)}(?![a-z])", low) and cat not in out:
            out.append(cat)
    return out


def ranked_candidates(objs: list[Objective], question: str, dataset: Any, settings: Any,
                      floors: dict[str, float], *, limit: int = 12, exclude_ids: tuple[str, ...] = ()) -> tuple[list[dict[str, Any]], list[tuple[str, str, float]], str]:
    """Candidates from ``candidate_ranking``: the goal's categories (plus the ones the user named, counted double),
    the league's point values in a Points league, floors on pooled rates, reliability labels."""
    from ami_assistant import candidate_ranking as cr

    asked = asked_categories(question)
    goal = [cr._CAT_STAT.get(c, c) for c in _categories(objs)]
    league = [cr._CAT_STAT.get(c, c) for c in getattr(settings, "categories", ()) or ()]
    cats = list(dict.fromkeys(asked + goal + ([] if goal else league)))
    weights = {c: (2.0 if c in asked else 1.0) for c in cats}
    points = (settings.research_points() or None) if hasattr(settings, "research_points") else (
        settings.points if getattr(settings, "is_points", False) and getattr(settings, "points", None) else None)
    positions = [o.position for o in objs if getattr(o, "position", "")]
    ranked = cr.rank(dataset, window=settings.window, cats=cats, weights=weights, floors=floors or None, points=points,
                     limit=limit, positions=positions, exclude_ids=exclude_ids)
    rows = cr.lines(ranked).splitlines()
    cands = [{"name": r["name"], "player_id": r["player_id"], "score": r["fit"],
              "why": [line.split(" — ", 1)[1] if " — " in line else line]} for r, line in zip(ranked.rows, rows)]
    source = ("the categories you asked about (counted double) and the goal's" if asked else "the goal's categories")
    method = cr.method_note(ranked, source=source, basis=settings.basis().replace("**", ""), floors=floors or None)
    if getattr(settings, "points_are_default", False):
        # No saved point values: say these are the app's documented defaults, never "your league's".
        method = method.replace("with your league's point values", "with the app's default hitter point values "
                                "(no point values are saved for your scoring)")
    return cands, ranked.removed, method


def find_candidates(objs: list[Objective], call: Call, latest: int, limit: int = 12) -> tuple[list[dict[str, Any]], list[str]]:
    """Merge recent-seasons leaders, improving players and the valuation board into ranked candidates."""
    pts: dict[str, dict[str, Any]] = {}
    sources: list[str] = []
    window = [max(latest - 2, 1871), latest]

    def bump(name: str, pid: str, points: float, why: str) -> None:
        if not name:
            return
        row = pts.setdefault(pid or name, {"name": name, "player_id": pid, "score": 0.0, "why": []})
        row["score"] += points
        if why not in row["why"]:
            row["why"].append(why)

    for obj in objs:
        if obj.leaderboard_stat:
            res = call("get_leaderboard", {"stat": obj.leaderboard_stat, "year_range": window, "top_n": 15,
                                           "min_ab": 600, **({"position": obj.position} if obj.position else {})})
            rows = (res.data or {}).get("rows") or [] if getattr(res, "ok", False) else []
            if rows:
                sources.append(f"{obj.leaderboard_stat} leaders {window[0]}–{window[1]} (Leaderboards)")
            for r in rows:
                bump(str(r.get("player") or ""), str(r.get("player_id") or ""), 16 - int(r.get("rank") or 15),
                     f"{obj.leaderboard_stat} {r.get(obj.leaderboard_stat, '')} over {window[0]}–{window[1]}")
        for stat in obj.trend_stats:
            res = call("get_trend_leaders", {"stat": stat, "direction": "up", "top_n": 10})
            rows = (res.data or {}).get("rows") or [] if getattr(res, "ok", False) else []
            if rows:
                sources.append(f"improving {stat} (Trends)")
            for i, r in enumerate(rows):
                bump(str(r.get("player") or ""), str(r.get("player_id") or ""), 8 - min(i, 7),
                     f"{stat} improving (+{r.get('slope_per_season')}/season)")
        if obj.use_valuation:
            res = call("get_player_valuation", {"top_n": 15})
            rows = (res.data or {}).get("top") or [] if getattr(res, "ok", False) else []
            if rows and "Valuation Score (Valuation)" not in sources:
                sources.append("Valuation Score (Valuation)")
            for r in rows:
                key = str(r.get("player_id") or "") or str(r.get("player") or "")
                if key in pts:  # a boost for players the objective already found, never a candidate by itself
                    bump(str(r.get("player") or ""), str(r.get("player_id") or ""),
                         (float(r.get("valuation_score") or 0)) / 12,
                         f"Valuation Score {round(float(r.get('valuation_score') or 0))}")
    ranked = sorted(pts.values(), key=lambda r: -r["score"])[:limit]
    return ranked, sources


# --- answers ----------------------------------------------------------------------------------------------


def _categories(objs: list[Objective]) -> list[str]:
    return list(dict.fromkeys(c for o in objs for c in o.categories))


def _intake_answer(objs: list[Objective], st: CoachState, cands: list[dict[str, Any]], sources: list[str],
                   strategy_note: str, window: int = 3, league_known: bool = False, scoring: str = "",
                   points_league: bool = False) -> str:
    cats = _categories(objs)
    lead = objs[0]
    stats = ", ".join(dict.fromkeys(s for o in objs for s in o.trend_stats)) or "the key stats"
    parts = [f"**Goal: {st.objective_names()}.**"]
    if cats:
        parts.append(f"**Categories to weight:** {', '.join(cats)}." + (" (Plus SLG/OPS as tie-breakers.)" if lead.id == "power" else ""))
    trade = [t for o in objs for t in o.tradeoffs][:3]
    if points_league:
        trade = [("In a Points league every stat converts to points: rank by points per season, then by reliable "
                  "playing time." if t.startswith("Weight each category") else t) for t in trade]
    if trade:
        parts.append("**Trade-offs:**\n" + "\n".join(f"- {t}" for t in trade))
    steps = list(dict.fromkeys(p for o in objs for p in o.pages))
    if points_league:  # a Points league has point values, not categories to weight (2026-12-08)
        steps = [("**League settings / Draft Assistant** → check your league's point values; players are ranked by "
                  "points per season." if "check the scoring categories" in p else p) for p in steps]
    def _windowed(text: str) -> str:  # the pages' window = the effective projection window (2026-12-08)
        return (text.replace("last 3 seasons", f"last {window} seasons").replace("**3 seasons**", f"**{window} seasons**"))

    parts.append("**How to research it here:**\n" + "\n".join(
        f"{i}. {_windowed(p.format(stats=stats, strategy=(' to my ' + st.strategy_name + ' strategy') if st.strategy_name else ''))}"
        for i, p in enumerate(steps, 1)))
    if cands:
        head = ("**Candidates from the app's data** (" + "; ".join(sources[:3]) + "):") if sources else \
            "**Candidates from the app's data** (ranked as explained below):"
        parts.append(head + "\n" + "\n".join(
            f"{i}. **{c['name']}** — {', '.join(c['why'][:2])}" for i, c in enumerate(cands[:6], 1)))
    else:
        parts.append("I couldn't pull candidates from the data right now; the pages above will list them.")
    parts.append(strategy_note)
    # Never ask which categories the league scores when its settings already say (2026-12-08).
    qs = [q for o in objs for q in o.questions if not (league_known and "categories does your league" in q)]
    if league_known and not points_league:
        qs = [("If your league scores different categories, tell me and I'll re-rank." if
               q.startswith("Tell me your league's categories") else q) for q in qs]
    if points_league:
        qs = [("Tell me your league's point values if they differ from the defaults above." if "categor" in q else q)
              for q in qs]
    qs = list(dict.fromkeys(qs))[:2]
    if (league_known or points_league) and scoring:
        parts.append(f"**Scoring I'm using:** {scoring}.")
    if qs:
        parts.append("**To refine it:** " + " ".join(qs))
    parts.append("Say “show me more candidates”, “add the top five”, or ask about any player as you research — "
                 "I'll keep this goal in mind across pages until you say “stop coaching”.")
    return "\n\n".join(parts)


_FLOOR_LABEL = {"AVG": "batting average", "BA": "batting average", "OBP": "on-base percentage", "SLG": "slugging",
                "OPS": "OPS"}


def _fmt_floor(stat: str, value: Any) -> str:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return str(value)
    return f"{v:.3f}".lstrip("0") if v < 1 else f"{v:g}"


def _strategy_note(session: MutableMapping[str, Any], st: CoachState) -> str:
    from ami_assistant.tools import strategy as ts

    rows, failure = ts._live(session, "strategy_coach")
    if failure is not None:
        return ("**Saving it as a Draft Strategy** needs saved strategies: " + str(failure.message or "") +
                " The research guidance above works either way.")
    if not st.strategy_name:
        import draft_strategy_work as work

        chosen_id = work.selected_id(session, {str(r.get("id")) for r in rows or []})
        selected = next((r for r in rows or [] if str(r.get("id")) == chosen_id), None)
        if selected is not None:
            st.strategy_name = str(selected.get("name") or "")
            save_coach(session, st)
    if st.strategy_name:
        hits, _ = ts.match_strategy(st.strategy_name, rows or [])
        if hits:
            # Owner testing 2026-12-08: "I'll build into your … strategy (nothing is saved until you confirm)" was
            # unclear. Say what is only remembered for this conversation and what a confirmed save would change.
            name = hits[0].get("name")
            floors = getattr(st, "floors", None) or {}
            floor_txt = ", ".join(f"{_FLOOR_LABEL.get(k, k)} of at least {_fmt_floor(k, v)}" for k, v in floors.items())
            temp = ("**For this research (temporary — not saved):** I'm using this goal" +
                    (f" and your {floor_txt} requirement" if floor_txt else "") + " while we keep researching.")
            save = (f"**To save to {name}:** say “add the top five to my queue” and I'll show the exact change to "
                    f"**{name}**'s ranked queue for you to confirm, or “save these category priorities to {name}”.")
            limit = (f" A minimum like {floor_txt} can't be stored as a strategy setting yet — it stays part of this "
                     "conversation only." if floor_txt else "")
            return temp + "\n\n" + save + limit
        return (f"You don't have a strategy called “{st.strategy_name}” yet — say “create it” and I'll propose it "
                "with these category priorities.")
    return ("Want a strategy for this? Say “create a strategy called Power Hitters” (any name) and I'll propose it "
            "with these category priorities, or name one of yours (“…into my Power strategy”).")


def draft_section(objs: list[Objective], st: CoachState, call: Call, session: MutableMapping[str, Any]) -> str:
    """During a draft: pick, open positions, category needs, and the goal's candidates still available."""
    ctx = call("get_active_draft_context", {})
    data = (ctx.data or {}) if getattr(ctx, "ok", False) else {}
    if not data.get("current_pick"):
        return ""
    recs = call("get_draft_recommendations", {"limit": 40})
    rows = ((recs.data or {}).get("recommendations") or []) if getattr(recs, "ok", False) else []
    available = {str(r.get("player") or ""): r for r in rows if r.get("player")}
    fits = [c for c in st.candidates if c["name"] in available][:5]
    parts = [f"**This draft (pick {data.get('current_pick')}):** open positions "
             f"{', '.join(data.get('needed_positions') or []) or 'none'}; categories to strengthen "
             f"{', '.join(data.get('category_needs') or []) or 'none flagged'}."]
    if fits:
        parts.append("Available now and fitting this goal: " + "; ".join(
            f"**{c['name']}** ({available[c['name']].get('Primary Position') or '?'}, Player Grade "
            f"{available[c['name']].get('Player Grade', '—')})" for c in fits) + ".")
    else:
        parts.append("None of the goal's top candidates is in Draft Assistant's available list right now; "
                     "use **Draft Assistant** with your category priorities set to these categories.")
    try:
        from ami_assistant.tools import strategy as ts

        res = call("get_my_strategy", {"name": st.strategy_name}) if st.strategy_name else None
        view = ((res.data or {}).get("unsaved") or (res.data or {}).get("saved")) if res is not None and res.ok else None
        entries = (view or {}).get("entries")
        if entries:
            nxt = [e["name"] for e in entries if e.get("name") in available][:3]
            if nxt:
                parts.append(f"From your **{st.strategy_name}** ranking, still available: " + ", ".join(nxt) + ".")
    except Exception:
        pass
    return "\n\n".join(parts)


def _named_strategy(question: str) -> str:
    from ami_assistant.strategy_proposals import strategy_hint

    m = re.search(r"\b(?:called|named)\s+[\"“']?(?P<n>[\w&+.' -]{2,40}?)[\"”']?(?:\s*$|[.,!?])", question, re.I)
    if m:
        return m.group("n").strip()
    m = re.search(r"\b(?:into|in|to|for)\s+(?:my|our)\s+[\"“']?(?P<n>[\w&+.' -]{2,40}?)[\"”']?\s+(?:draft\s+)?"
                  r"(?:strategy|plan)\b", question, re.I)
    return m.group("n").strip() if m else ""


def handle_coach(session: MutableMapping[str, Any], question: str, *, dataset: Any, call: Call,
                 page: str = "") -> str | None:
    """A5 entry point: a strategic objective, or a coaching follow-up while coaching is active. None otherwise."""
    q = str(question or "").strip()
    st = load_coach(session)
    if st is not None and _FOLLOW["stop"].search(q):
        session.pop(COACH_KEY, None)
        return "Okay — coaching stopped. Nothing was saved except what you confirmed."
    # While coaching, a "create a strategy called Speed Demons" is a follow-up, not a new objective
    # (its name may well contain an objective word).
    objs = [] if (st is not None and _FOLLOW["create"].search(q)) else detect_objective(q)
    if objs:
        floors = detect_floors(q)
        st = CoachState(objectives=[o.id for o in objs], strategy_name=_named_strategy(q), started_at=time.time(),
                        page=page, floors=floors)
        latest = int(getattr(dataset, "latest_season", 0) or time.gmtime().tm_year)
        from ami_assistant.settings_context import ami_settings

        settings = ami_settings(session)
        removed: list[tuple[str, str, float]] = []
        method = ""
        if dataset is not None and getattr(dataset, "yearly", None) is not None:
            # One explainable ranking over the effective window (2026-12-08), not leaders merged from three lists.
            # Players already in the selected strategy aren't recommended again (by identity: accents, "Jr.").
            from ami_assistant.strategy_review import _resolve, queue_names

            queued = tuple(pid for pid in (_resolve(dataset, n) for n in queue_names(session)) if pid)
            cands, removed, method = ranked_candidates(objs, q, dataset, settings, floors, limit=12, exclude_ids=queued)
            if queued:
                method += " _Players already in your strategy's queue are left out._"
            sources = []
        else:
            cands, sources = find_candidates(objs, call, latest, limit=30 if floors else 12)
            if floors:
                cands, removed = apply_floors(cands, floors, dataset)
                cands = cands[:12]
        st.candidates, st.shown = cands, min(6, len(cands))
        save_coach(session, st)
        note = _strategy_note(session, st)
        answer = _intake_answer(objs, st, cands, sources, note, window=settings.window,
                                # Known from the league or the user's own draft settings — never asked again.
                                league_known=bool(settings.source != "default" and (settings.categories or settings.points)),
                                scoring=settings.scoring_phrase(), points_league=bool(settings.is_points))
        if floors:
            lo, hi = settings.years(latest)
            para = floors_paragraph(floors, removed, f"{lo}–{hi}")
            marker = "**Candidates from the app's data**"
            answer = answer.replace(marker, para + "\n\n" + marker, 1) if marker in answer else answer + "\n\n" + para
        if method:
            answer = answer + "\n\n" + method
        drafting = draft_section(objs, st, call, session)
        # A6 (Part 2-A): say whether this is general or tailored to the user's draft.
        scope = ("_Tailored to your open draft: “In your draft” below uses its pick, open positions and who's still "
                 "available._" if drafting else
                 "_General advice: these candidates come from MLB data, not your league. Open your draft (or ask "
                 "during it) for advice tailored to your roster and who's still available._")
        return answer + ("\n\n" + drafting if drafting else "") + "\n\n" + scope
    if st is None:
        return None
    objs = [_BY_ID[i] for i in st.objectives if i in _BY_ID]
    if _FOLLOW["status"].search(q):
        return (f"We're building: **{st.objective_names()}**" + (f" into **{st.strategy_name}**" if st.strategy_name else "")
                + f". Categories: {', '.join(_categories(objs)) or 'your league’s'}. "
                + (f"Candidates so far: {', '.join(c['name'] for c in st.candidates[:st.shown])}." if st.candidates else ""))
    m = _FOLLOW["create"].search(q)
    if m:
        name = (m.group("name") or "").strip() or st.strategy_name or objs[0].name.split(" ")[0] + " Strategy"
        from ami_assistant.strategy_proposals import propose_create_strategy

        st.strategy_name = name
        save_coach(session, st)
        return propose_create_strategy(session, name, approach=objs[0].approach, categories=_categories(objs),
                                       note=f"Built with AMI: {st.objective_names()}")
    m = _FOLLOW["add"].search(q)
    if m and st.candidates:
        word = m.group("n").lower()
        n = _WORDNUM.get(word) or (int(word) if word.isdigit() else st.shown or 5)
        names = [c["name"] for c in st.candidates[:max(1, min(n, len(st.candidates)))]]
        target = _named_strategy(q) or st.strategy_name
        from ami_assistant.strategy_proposals import handle_save_request

        req = f"Add {', '.join(names)} to my {target} strategy" if target else f"Add {', '.join(names)} to my strategy"
        return handle_save_request(session, req, dataset=dataset)
    if _FOLLOW["candidates"].search(q) and st.candidates:
        start, end = st.shown, min(st.shown + 6, len(st.candidates))
        if start >= end:
            return ("That's every candidate I found in the data for this goal. Use **Trends** and **Valuation** "
                    "(steps above) to widen the search, or ask about specific players.")
        st.shown = end
        save_coach(session, st)
        return "More candidates for **" + st.objective_names() + "** (same ranking):\n" + "\n".join(
            f"{i}. **{c['name']}** — {', '.join(c['why'][:2])}" for i, c in enumerate(st.candidates[start:end], start + 1))
    return None
