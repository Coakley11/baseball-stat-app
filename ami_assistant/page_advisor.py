"""Page-settings advice: "What min filters should I use?", "Should I use three or four seasons?",
"Is this enough data?", "Should I increase the trend weight?", "What should I change here?".

Owner testing 2026-12-07 (Trend Value, Lindor, last 4 seasons, OPS, strategy "Good balanced lineup"): AMI showed
that context but answered "What min filters should I use?" with generic Judge/Soto suggestions. Cause: no handler
answered questions about the *current page's settings* — the router only knew stat/player/draft/strategy intents.

This module is general, not a phrase list:

* a question is a settings question when it has an **advice cue** ("should I", "recommend", "is this enough",
  "what should I change") and refers to a **control concept of the current page** (minimums, sample, games,
  AB/PA, seasons/window, weights, sort) — or to "here / this page / these settings" generally;
* the answer is built from the page's **control contract** (``page_contract``: real labels, ranges, defaults,
  current values) and computed from the app's own data (how many hitters each threshold keeps, whether the
  selected player qualifies, the pool's batting-average spread), shaped by the **active strategy**
  (``strategy_context``);
* AMI never changes a setting: it says what to set and where.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any, Mapping

import pandas as pd

from ami_assistant.page_contract import CONTRACTS, RATE_STATS, PageContract, contract_for, current_values
from ami_assistant.strategy_context import StrategyProfile, strategy_profile

PAGE_SETTINGS = "page_settings"

_ADVICE = re.compile(
    r"\b(?:should\s+(?:i|we)|shall\s+i|would\s+you\s+(?:recommend|suggest|use|set|pick|choose)|do\s+you\s+(?:recommend|suggest)|"
    r"recommend\w*|suggest\w*|advi[cs]e|makes?\s+sense|best\s+(?:setting|settings|filter|filters|window|value|threshold|minimum)|"
    r"how\s+should\s+i\s+(?:set|configure|use|adjust|change)|how\s+(?:do|should)\s+i\s+set\s+(?:this|it|things)\s+up|"
    r"set\s+(?:this|it|things)\s+up|is\s+(?:this|that|it|\d+)\s+(?:enough|too)|enough\s+(?:data|games|seasons|years|"
    r"sample|at[- ]bats|plate\s+appearances)|too\s+(?:strict|loose|small|big|high|low|many|few|short|long|tight)|"
    r"larger|bigger|smaller|increase|decrease|raise|lower|bump|tighten|loosen|"
    r"what\s+(?:should|would)\s+(?:i|you)\s+change|change\s+(?:here|this|anything|something)|"
    r"what\s+(?:\w+\s+){0,3}(?:should|do)\s+i\s+(?:use|pick|choose|set|go\s+with))\b", re.I)

_TOPICS: dict[str, re.Pattern[str]] = {
    "min_games": re.compile(
        r"\b(?:min|mins|minimum|minimums|filters?|thresholds?|cut-?offs?|sample(?:\s+size)?|games(?:\s+played)?|"
        r"pa|plate\s+appearances?|ab|at[- ]?bats?|qualif\w*|enough\s+data|reliab\w*|noise|noisy|part[- ]?time\w*|"
        r"small\s+sample|larger\s+sample)\b", re.I),
    "window": re.compile(
        r"\b(?:seasons?|years?|window|look\s?back|how\s+far\s+back|time\s+(?:frame|period|window)|"
        r"(?:3|4|5|three|four|five)\s+or\s+(?:3|4|5|three|four|five))\b", re.I),
    "weights": re.compile(r"\b(?:weights?|weighting|blend|trend\s+score|current\s+score)\b", re.I),
    "sort": re.compile(r"\b(?:sort(?:\s+by)?|rank(?:ed)?\s+by|which\s+stat|what\s+stat)\b", re.I),
}
_GENERAL = re.compile(r"\b(?:here|this\s+page|this\s+screen|these\s+settings|settings?|set\s?up|"
                      r"set\s+(?:this|it|things|everything)\s+up|configur\w*|controls?|"
                      r"filters?|options)\b", re.I)
_RATE_WORDS = {"ba": "BA", "batting average": "BA", "average": "BA", "avg": "BA", "obp": "OBP", "slg": "SLG",
               "ops": "OPS"}
_PA = re.compile(r"\b(?:pa|plate\s+appearances?)\b", re.I)
_ENOUGH = re.compile(r"\b(?:enough|sample|reliab\w*|trust|noisy|noise)\b", re.I)
_SORT_FOR = {"power": "HR Δ", "speed": "SB Δ", "balanced": "OPS Δ", "young_value": "OPS Δ", "scarcity": "OPS Δ",
             "league_categories": "OPS Δ"}
_NUMWORD = {"three": 3, "four": 4, "five": 5, "3": 3, "4": 4, "5": 5}


@dataclass
class Advice:
    text: str
    topics: list[str]
    followups: list[str] = field(default_factory=list)
    used_context: list[str] = field(default_factory=list)


def detect_topics(question: str) -> list[str]:
    q = str(question or "")
    return [t for t, rx in _TOPICS.items() if rx.search(q)]


def is_settings_question(question: str, page: str) -> bool:
    """True for advice about the current page's own settings (only on pages with a control contract)."""
    contract = contract_for(page)
    if contract is None:
        return False
    q = str(question or "").strip()
    if not q or not _ADVICE.search(q):
        # "What min filters?" / "min PA?" — terse control questions are settings questions too.
        return bool(re.match(r"^\s*(?:what|which|how\s+many)\b", q, re.I)) and bool(
            re.search(r"\b(?:min|minimum|minimums|filters?|thresholds?|window)\b", q, re.I))
    topics = detect_topics(q)
    if topics:
        # "Which positions should I prioritize?" / "Should I draft him?" are not settings questions.
        if re.search(r"\b(?:draft|pick|take|prioriti[sz]e|target|add|drop|trade|start|bench|queue)\b", q, re.I) \
                and not re.search(r"\b(?:min|minimum|filter|window|weight|setting)\w*\b", q, re.I):
            return False
        return True
    return bool(_GENERAL.search(q))


# ------------------------------------------------------------------------------------------ data helpers

def window_pool(dataset: Any, window: int) -> tuple[pd.DataFrame, tuple[int, int]]:
    """Per-player totals over the last ``window`` seasons (hitters with AB > 0), as the page aggregates them."""
    latest = int(dataset.latest_season)
    lo = latest - int(window) + 1
    y = dataset.yearly
    sub = y[(y["yearID"] >= lo) & (y["yearID"] <= latest)]
    cols = [c for c in ("G", "AB", "H", "HR", "RBI", "R", "SB", "BB", "HBP", "SF", "2B", "3B") if c in sub.columns]
    agg = sub.groupby("playerID")[cols].sum(numeric_only=True)
    agg["seasons"] = sub.groupby("playerID")["yearID"].nunique()
    agg = agg[agg.get("AB", 0) > 0].copy()
    agg["BA"] = agg["H"] / agg["AB"]
    return agg, (lo, latest)


def _round(x: float, step: int) -> int:
    return int(step * round(float(x) / step))


def _fmt_rate(v: float) -> str:
    return f"{v:.3f}".lstrip("0")


@dataclass(frozen=True)
class Thresholds:
    min_games: int
    min_ab: int
    ba_floor: float | None
    profile: str            # "established" | "emerging"
    window: int


def suggest_thresholds(pool: pd.DataFrame, window: int, profile: StrategyProfile) -> Thresholds:
    """Concrete values for the page's own controls, scaled to the window.

    Established (default): about 80 games and 300 AB per season in the window — everyday or near-everyday
    hitters, so a 3–5 season trend is measured on real playing time. Emerging / young-value goals: about
    40 games and 150 AB per season, so breakouts with a short track record stay in view.
    A batting-average floor is suggested only when the strategy protects AVG (balanced builds, AVG floors):
    the median BA of the suggested pool, rounded down to .005.
    """
    emerging = profile.wants("young_value")
    per_g, per_ab = (40, 150) if emerging else (80, 300)
    min_g = _round(per_g * window, 10)
    min_ab = _round(per_ab * window, 50)
    ba_floor = None
    if profile.wants("balanced") or "BA" in profile.floors or "AVG" in profile.categories:
        kept = pool[(pool["G"] >= min_g) & (pool["AB"] >= min_ab)]
        if len(kept) >= 20:
            ba_floor = math.floor(float(kept["BA"].median()) * 200) / 200  # down to .005
        if "BA" in profile.floors:
            ba_floor = max(ba_floor or 0.0, float(profile.floors["BA"]))
    return Thresholds(min_g, min_ab, ba_floor, "emerging" if emerging else "established", window)


def _count(pool: pd.DataFrame, min_g: float = 0, min_ab: float = 0, ba: float | None = None) -> int:
    m = (pool["G"] >= min_g) & (pool["AB"] >= min_ab)
    if ba:
        m &= pool["BA"] >= ba
    return int(m.sum())


def _subject(dataset: Any, session: Mapping[str, Any], page_players: tuple[str, ...]) -> tuple[str, str] | None:
    """(playerID, name) of the player on the page (first selected), resolved against the dataset."""
    if not page_players:
        return None
    try:
        from ami_assistant.players import RESOLVED, resolve_label

        res = resolve_label(dataset, page_players[0])
        if res.status == RESOLVED and res.player:
            return res.player.player_id, res.player.name
    except Exception:
        return None
    return None


# ------------------------------------------------------------------------------------------ answers

def _strategy_line(profile: StrategyProfile) -> str:
    if profile.has_strategy and profile.objective_names:
        how = "its goal" if profile.objective_source == "strategy" else "this session's coaching goal"
        return (f"Tuned for {profile.label()} — {how}, "
                f"{'inferred from its name and approach' if profile.objective_source == 'strategy' else 'set while coaching'}.")
    if profile.has_strategy:
        return f"Tuned for {profile.label()}."
    if profile.objective_names:
        return f"Tuned for {profile.label()}."
    return "General advice — select a Draft Strategy and I'll tune it to that strategy's goal."


def _min_filters_answer(contract: PageContract, now: dict[str, Any], ds: Any, profile: StrategyProfile,
                        subject: tuple[str, str] | None, question: str) -> Advice:
    window = int(now.get("window") or 3)
    pool, (lo, hi) = window_pool(ds, window)
    th = suggest_thresholds(pool, window, profile)
    cur_g = float(now.get("min_games") or 0)
    mins = now.get("stat_min") or {}
    cur_ab = float(mins.get("AB") or 0)
    cur_ba = mins.get("BA")
    scope = "window total" if contract.page in ("Trend Value", "Valuation") else "total"
    ab_label = "Min total AB (window)" if contract.stat_min_prefix == "trend" else "Min AB"
    ba_label = "Min window BA" if contract.stat_min_prefix == "trend" else "Min BA"

    head = (f"**Recommendation: raise the minimums to about {th.min_games} games and {th.min_ab:,} AB** "
            f"over your {window}-season window ({lo}–{hi})."
            if (cur_g < th.min_games or cur_ab < th.min_ab) else
            f"**Your minimums are already in a good range** for a {window}-season window ({lo}–{hi}).")
    rows = [
        "| Setting | Now | Suggested |",
        "|---|---|---|",
        f"| Minimum Games Played ({scope}) | {int(cur_g)} | **{th.min_games}** |",
        f"| {ab_label} | {int(cur_ab) if cur_ab else '0 (off)'} | **{th.min_ab:,}** |",
    ]
    if th.ba_floor:
        rows.append(f"| {ba_label} *(optional)* | {_fmt_rate(cur_ba) if cur_ba else 'off'} | "
                    f"{_fmt_rate(th.ba_floor)} |")
    n_now = _count(pool, cur_g, cur_ab, cur_ba)
    n_new = _count(pool, th.min_games, th.min_ab)
    why = [
        f"- **Minimum Games Played counts the whole window**, not each season: {int(cur_g)} games over "
        f"{window} seasons lets in part-timers whose trend line rests on a handful of games.",
        f"- {th.min_games} games / {th.min_ab:,} AB ≈ {th.min_games // window} games and {th.min_ab // window} AB a "
        f"season — {'everyday or near-everyday hitters' if th.profile == 'established' else 'regular or emerging bats, so short track records stay in view'}.",
        f"- In the app's data: **{n_now:,} hitters** pass your current minimums; **{n_new:,}** pass the suggested ones.",
    ]
    if th.ba_floor:
        n_ba = _count(pool, th.min_games, th.min_ab, th.ba_floor)
        why.append(f"- Protecting batting average: {_fmt_rate(th.ba_floor)} is the median BA of that pool, so the "
                   f"optional floor keeps the better half (**{n_ba:,} hitters**). Leave it off if you'd rather see "
                   "everyone and judge AVG yourself.")
    parts = [head, "\n".join(rows), "**Why**", "\n".join(why)]
    if _ENOUGH.search(question):
        if subject is not None and subject[0] in pool.index:
            r = pool.loc[subject[0]]
            solid = r["G"] >= th.min_games and r["AB"] >= th.min_ab
            short = (f"**Short answer: for {subject[1]}, {'yes' if solid else 'not quite'}** — {int(r['G'])} games and "
                     f"{int(r['AB']):,} AB over {lo}–{hi}. ")
        else:
            short = "**Short answer:** "
        short += (f"For the list, your current minimums ({int(cur_g)} games, {int(cur_ab) or 'no'} AB over {window} "
                  "seasons) " + ("let in part-timers — raise them as below." if cur_g < th.min_games or cur_ab < th.min_ab
                                 else "are already strict enough."))
        parts.insert(0, short)
    if subject is not None and subject[0] in pool.index:
        r = pool.loc[subject[0]]
        ok = r["G"] >= th.min_games and r["AB"] >= th.min_ab
        parts.append(f"**{subject[1]}**: {int(r['G'])} games, {int(r['AB']):,} AB, {_fmt_rate(r['BA'])} BA over "
                     f"{lo}–{hi} — {'clears' if ok else 'does not clear'} the suggested minimums.")
    if _PA.search(question):
        parts.append("There's no plate-appearance (PA) filter on this page; **AB** is the closest supported "
                     "minimum, alongside Minimum Games Played.")
    parts.append(f"_{_strategy_line(profile)}_")
    where = contract.control("min_games").where if contract.control("min_games") else "Explore more"
    parts.append(f"_Where: **{where}** → Minimum Games Played, and **Stat minimum filters** for AB/BA. "
                 f"I haven't changed anything. Data: app seasons {lo}–{hi}, hitters only._")
    follow = ["Should I use three or four seasons?", "Show me the best fits for my strategy",
              "Compare Francisco Lindor with similar players" if subject is None else
              f"How does {subject[1]} compare with similar players?"]
    return Advice("\n\n".join(parts), ["min_games"], follow[:3], ["page", "page_settings", "strategy"])


def _window_answer(contract: PageContract, now: dict[str, Any], ds: Any, profile: StrategyProfile,
                   subject: tuple[str, str] | None, question: str, settings: Any = None) -> Advice:
    ctl = contract.control("window")
    options = list(ctl.options) if ctl else [3, 4, 5]
    asked = [n for w, n in _NUMWORD.items() if re.search(rf"\b{w}\b", question, re.I)]
    asked = sorted(set(a for a in asked if a in options)) or options
    current = int(now.get("window") or (ctl.default if ctl else 3))
    emerging = profile.wants("young_value")
    rec = min(asked) if emerging else (4 if 4 in asked else max(a for a in asked if a <= 4) if any(a <= 4 for a in asked) else min(asked))
    league_w = _effective(settings, contract) if settings is not None else 0
    if league_w and league_w in asked:
        rec = league_w  # the projection window the user's league / draft settings use is the baseline
    rows = ["| Window | Seasons | Hitters with ≥ 80 G a season | Played every season |", "|---|---|---|---|"]
    for w in asked:
        pool, (lo, hi) = window_pool(ds, w)
        regular = pool[(pool["G"] >= 80 * w)]
        every = int((regular["seasons"] >= w).sum())
        rows.append(f"| {w} seasons{' (now)' if w == current else ''} | {lo}–{hi} | {len(regular):,} | {every:,} |")
    why = []
    if league_w:
        why.append(f"- {settings.basis()}" + (" — I use that as the baseline." if league_w == rec else
                   f"; you asked about {', '.join(map(str, asked))} seasons, so here is how those compare."))
    if emerging:
        why.append("- **Shorter windows catch risers sooner**: a young player's breakout dominates a 3-season slope "
                   "instead of being averaged against years when he barely played.")
    else:
        why.append("- **Four seasons steadies the trend**: a slope through four points is far less sensitive to one "
                   "hot or injured season than through three, which matters when you're protecting a floor.")
        why.append("- Five seasons reaches back far enough to include a different version of many players "
                   "(age, role, park) — useful for veterans, misleading for players under ~28.")
    why.append("- Shorter windows react faster but include more noise; check a player on both before you rank him.")
    parts = [f"**Recommendation: use {rec} seasons** ({'Trend' if contract.page == 'Trend Value' else 'Valuation'} "
             f"Window offers {', '.join(map(str, options))}).", "\n".join(rows), "**Why**", "\n".join(why)]
    if subject is not None:
        seasons = []
        for w in asked:
            pool, (lo, hi) = window_pool(ds, w)
            if subject[0] in pool.index:
                r = pool.loc[subject[0]]
                seasons.append(f"{w} seasons: {int(r['seasons'])} played, {int(r['G'])} G, {_fmt_rate(r['BA'])} BA")
        if seasons:
            parts.append(f"**{subject[1]}** — " + "; ".join(seasons) + ".")
    parts.append(f"_{_strategy_line(profile)}_")
    parts.append(f"_Where: the **{ctl.label if ctl else 'window'}** selector at the top of the page. "
                 "I haven't changed it._")
    follow = ["What min filters should I use?", "Who is improving the most in this window?",
              "Show me the best fits for my strategy"]
    return Advice("\n\n".join(parts), ["window"], follow, ["page", "page_settings", "strategy"])


def _weights_answer(contract: PageContract, now: dict[str, Any], profile: StrategyProfile) -> Advice:
    if contract.page != "Valuation":
        return Advice("**There's no weight setting on this page.** The current-vs-trend weights are on "
                      "**Valuation** → Explore more → **Valuation blend weights · PRO** (Weight: Current Score and "
                      "Weight: Trend Score, 0–10, default 1:1).", ["weights"], ["What min filters should I use?"],
                      ["page_settings"])
    cur, trend = now.get("weights") or (1.0, 1.0)
    if profile.wants("young_value"):
        rec, why = (1.0, 2.0), "your goal is improving / undervalued players, so trend should count about twice as much"
    elif profile.wants("balanced") or profile.floors:
        rec, why = (1.5, 1.0), ("a balanced build that protects batting average wants proven current production "
                                "to lead, with trend as the tie-breaker")
    else:
        rec, why = (1.0, 1.0), "with no strong lean in your goal, equal weights rank on both evenly"
    head = (f"**Recommendation: Current {rec[0]:g} : Trend {rec[1]:g}**" +
            (" — keep your current weights." if (cur, trend) == rec else f" (now {cur:g} : {trend:g})."))
    parts = [head, f"**Why** — {why}.",
             "- Weights apply to each player's rank among the players shown, so only the **ratio** matters "
             "(2 : 1 behaves like 1 : 0.5).",
             f"_{_strategy_line(profile)}_",
             "_Where: Explore more → **Valuation blend weights · PRO**. I haven't changed anything._"]
    return Advice("\n\n".join(parts), ["weights"], ["What min filters should I use?", "Should I use three or four seasons?"],
                  ["page_settings", "strategy"])


def _general_answer(contract: PageContract, now: dict[str, Any], profile: StrategyProfile) -> Advice:
    lines = []
    for c in contract.controls:
        val = now.get(c.id)
        if c.kind == "stat_mins":
            shown = ", ".join(f"{k} ≥ {(_fmt_rate(v) if k in RATE_STATS else int(v))}" for k, v in (val or {}).items()) or "none set"
        elif c.kind == "range":
            shown = f"{val[0]}–{val[1]}" if val else "page default"
        elif c.kind == "multi":
            shown = ", ".join(val) if val else ("all" if c.id == "positions" else "none")
        elif c.kind == "weights":
            shown = f"{val[0]:g} : {val[1]:g}" if val else "1 : 1"
        else:
            shown = str(val if val not in (None, "") else c.default)
        lines.append(f"- **{c.label}** ({c.where}{', Pro' if c.pro else ''}): {shown} — {c.meaning}")
    parts = [f"**What you can set on {contract.page}** — it {contract.purpose}.", "\n".join(lines)]
    if contract.page in ("Trend Value", "Valuation"):
        parts.append("Ask “What min filters should I use?” or “Should I use three or four seasons?” and I'll "
                     "suggest values for your strategy.")
    else:
        parts.append("When you rank by BA, OBP, SLG or OPS the page sets **Min AB** to a qualified minimum "
                     "automatically; keep it unless you're deliberately looking at part-timers.")
    parts.append(f"_{_strategy_line(profile)}_")
    return Advice("\n\n".join(parts), ["general"], ["What min filters should I use?"], ["page", "page_settings"])


def _effective(settings: Any, contract: PageContract) -> int:
    """The effective projection window, fitted to this page's window options."""
    ctl = contract.control("window")
    options = list(ctl.options) if ctl and ctl.options else [3, 4, 5]
    w = int(getattr(settings, "window", 0) or 3)
    return w if w in options else min(options, key=lambda o: abs(o - w))


def _setup_answer(contract: PageContract, now: dict[str, Any], ds: Any, profile: StrategyProfile,
                  subject: tuple[str, str] | None, settings: Any = None) -> Advice:
    """“What settings would you recommend?” on Trend Value / Valuation: every setting at once, concretely."""
    emerging = profile.wants("young_value")
    window = _effective(settings, contract) if settings is not None else (3 if emerging else 4)
    pool, (lo, hi) = window_pool(ds, window)
    th = suggest_thresholds(pool, window, profile)
    lead = next((o for o in profile.objectives if o in _SORT_FOR), "")
    rows = ["| Setting | Now | Suggested |", "|---|---|---|",
            f"| {contract.control('window').label} | {now.get('window')} | **{window}** |",
            f"| Minimum Games Played (window total) | {now.get('min_games')} | **{th.min_games}** |",
            f"| Stat minimum filters → {'Min total AB (window)' if contract.stat_min_prefix == 'trend' else 'Min AB'} | "
            f"{int((now.get('stat_min') or {}).get('AB') or 0) or 'off'} | **{th.min_ab:,}** |"]
    if th.ba_floor:
        rows.append(f"| Stat minimum filters → {'Min window BA' if contract.stat_min_prefix == 'trend' else 'Min BA'} "
                    f"*(optional)* | {'set' if (now.get('stat_min') or {}).get('BA') else 'off'} | {_fmt_rate(th.ba_floor)} |")
    if contract.control("sort") is not None and lead:
        rows.append(f"| {contract.control('sort').label} | {now.get('sort')} | {_SORT_FOR[lead]}"
                    f"{' (then BA Δ)' if lead == 'balanced' else ''} |")
    if contract.control("weights") is not None:
        w = _weights_answer(contract, now, profile).text.split("**")[1].replace("Recommendation: ", "")
        rows.append(f"| Valuation blend weights · PRO | {now['weights'][0]:g} : {now['weights'][1]:g} | {w} |")
    basis = (f"- {window} seasons: {settings.basis()} — I use that as the baseline." if settings is not None else
             f"- {window} seasons: {'reacts quickly to breakouts' if emerging else 'a steadier trend, less swayed by one season'}.")
    why = [basis + (" Comparing the most recent two seasons separately can also help spot improving players."
                    if settings is not None and emerging and window > 2 else ""),
           f"- {th.min_games} games / {th.min_ab:,} AB over {lo}–{hi} keeps **{_count(pool, th.min_games, th.min_ab):,}** "
           f"{'regular or emerging' if emerging else 'everyday'} hitters (window totals, not per season)."]
    if th.ba_floor:
        why.append(f"- The optional {_fmt_rate(th.ba_floor)} BA floor is that pool's median — it enforces “without "
                   "sacrificing batting average”.")
    parts = [f"**Recommended setup for {contract.page}**", "\n".join(rows), "**Why**", "\n".join(why),
             f"_{_strategy_line(profile)}_", "_I haven't changed anything — these are the page's own controls._"]
    return Advice("\n\n".join(parts), ["setup"], ["Is this enough data?", "Show me the best fits for my strategy"],
                  ["page", "page_settings", "strategy"])


NO_FILTER_PAGES = ("Draft Strategy Assistant", "Home", "Saved Draft Library")
# "What projection window should I use?" / "How many seasons should I use?" / "What lookback window …?"
# (owner 2026-12-08 follow-up: on Draft Strategy these fell to the projections notice or "Which player?").
_WINDOW_ASKED = re.compile(
    r"\b(?:(?:projection|look\s?back|lookback|research|trend|data)\s+window|window\s+(?:size|length)|"
    r"how\s+many\s+(?:seasons?|years?)|how\s+far\s+back|(?:2|3|4|5|two|three|four|five)\s+or\s+"
    r"(?:2|3|4|5|two|three|four|five)\s+(?:seasons?|years?))\b", re.I)


def _draft_window_answer(ds: Any, profile: StrategyProfile, settings: Any, question: str) -> Advice:
    """The projection window for draft research, from the effective settings (pages without a window selector)."""
    from ami_assistant.settings_context import DEFAULT_WINDOW

    current = int(getattr(settings, "window", 0) or DEFAULT_WINDOW)
    emerging = profile.wants("young_value")
    asked = sorted({n for w, n in _NUMWORD.items() if re.search(rf"\b{w}\b", question, re.I)} |
                   {n for w, n in (("2", 2), ("two", 2)) if re.search(rf"\b{w}\b", question, re.I)})
    options = asked or sorted({2, 3, 4, 5} | {current})
    known = settings is not None and getattr(settings, "source", "default") != "default"
    rec = current if known else (3 if emerging else 4)
    if asked and rec not in asked:
        rec = min(asked) if emerging else (4 if 4 in asked else max(asked))
    rows = ["| Window | Seasons | Hitters with ≥ 80 G a season | Played every season |", "|---|---|---|---|"]
    for w in options:
        pool, (lo, hi) = window_pool(ds, w)
        regular = pool[(pool["G"] >= 80 * w)]
        every = int((regular["seasons"] >= w).sum())
        rows.append(f"| {w} seasons{' (yours)' if known and w == current else ''} | {lo}–{hi} | {len(regular):,} | "
                    f"{every:,} |")
    lo, hi = window_pool(ds, rec)[1]
    why = []
    if known:
        why.append(f"- {settings.basis()} — research, recommendations and AMI's answers use **{lo}–{hi}**, the "
                   f"latest {rec} seasons in the app's data." + ("" if rec == current else ""))
    else:
        why.append(f"- No projection window is set in your draft settings, so this is the general recommendation "
                   f"({lo}–{hi}, the latest {rec} seasons in the app's data).")
    if emerging:
        why.append("- **Shorter windows catch risers sooner**: a young player's breakout isn't averaged against years "
                   "when he barely played.")
    else:
        why.append("- **Three or four seasons** balances current roles against one-season noise; four is steadier "
                   "when you're protecting a floor such as batting average.")
    why.append("- Five or more seasons includes a different version of many players (age, role, park) — useful for "
               "veterans, misleading for younger hitters.")
    where = ("_Where: **Projection window** in your draft settings (Draft Strategy → Settings, or the Simulator "
             "setup). I haven't changed it._")
    head = (f"**Your projection window: {current} seasons ({window_pool(ds, current)[1][0]}–{hi}).**" if known
            and rec == current else f"**Recommendation: {rec} seasons ({lo}–{hi}).**")
    parts = [head, "\n".join(rows), "**Why**", "\n".join(why), f"_{_strategy_line(profile)}_", where]
    return Advice("\n\n".join(parts), ["window"], ["Who else should I add?", "What min filters should I use?"],
                  ["page_settings", "strategy"])
_FILTERS_ASKED = re.compile(r"\b(?:filters?|minimums?|min|thresholds?|settings?)\b", re.I)


def advise(question: str, *, session: Mapping[str, Any] | None, page: str, dataset: Any,
           page_players: tuple[str, ...] = ()) -> Advice | None:
    contract = contract_for(page)
    if contract is None and dataset is not None and _WINDOW_ASKED.search(str(question or "")) \
            and _ADVICE.search(str(question or "")):
        from ami_assistant.settings_context import ami_settings

        return _draft_window_answer(dataset, strategy_profile(session), ami_settings(session), str(question))
    if contract is None:
        # "What filters should I use?" on a page without filters (Draft Strategy): say so, and give the research
        # setup for the selected strategy on the page where those filters are (Trends).
        if (page in NO_FILTER_PAGES and dataset is not None and _ADVICE.search(str(question or ""))
                and _FILTERS_ASKED.search(str(question or ""))):
            trend = CONTRACTS["Trend Value"]
            from ami_assistant.settings_context import ami_settings

            eff = ami_settings(session)
            adv = _setup_answer(trend, current_values({}, trend), dataset, strategy_profile(session), None,
                                eff if eff.source != "default" else None)
            adv.text = (f"**There are no stat filters on {page.replace(' Assistant', '')}** — they're on the research "
                        "pages. Here's how I'd set up **Trends** for your strategy:\n\n" +
                        adv.text.replace("**Recommended setup for Trend Value**\n\n", "", 1))
            return adv
        return None
    if not is_settings_question(question, page):
        return None
    now = current_values(session, contract)
    profile = strategy_profile(session)
    from ami_assistant.settings_context import ami_settings

    settings = ami_settings(session)
    if settings.source == "default":
        settings = None  # no league / draft window chosen: the goal-based advice stands
    subject = _subject(dataset, session or {}, page_players) if dataset is not None else None
    topics = detect_topics(question)
    has_window = contract.control("window") is not None
    if "weights" in topics:
        return _weights_answer(contract, now, profile)
    if "window" in topics and has_window and dataset is not None and (
            "min_games" not in topics or re.search(r"\b(?:three|four|five|3|4|5)\s+or\b", question, re.I)):
        return _window_answer(contract, now, dataset, profile, subject, question, settings)
    if "min_games" in topics and contract.control("min_games") is not None and dataset is not None:
        return _min_filters_answer(contract, now, dataset, profile, subject, question)
    if (not topics and has_window and contract.control("min_games") is not None and dataset is not None
            and _ADVICE.search(question)):
        return _setup_answer(contract, now, dataset, profile, subject, settings)
    if contract.control("year_range") is not None and dataset is not None and _ADVICE.search(question):
        return _ranking_setup_answer(contract, now, dataset, profile, settings)
    return _general_answer(contract, now, profile)


_NUM_WORD = {2: "two", 3: "three", 4: "four", 5: "five", 6: "six"}

_LEAD_STAT = {"power": "HR", "speed": "SB", "balanced": "OPS", "young_value": "OPS", "scarcity": "OPS",
              "league_categories": "OPS"}


def _ranking_setup_answer(contract: PageContract, now: dict[str, Any], ds: Any, profile: StrategyProfile,
                          settings: Any = None) -> Advice:
    """Leaderboards / Career Totals / Historical Explorer: concrete settings for draft research (evaluation
    2026-12-07: these answered with the control list only)."""
    latest = int(ds.latest_season)
    n = int(getattr(settings, "window", 0) or 3)
    lo = latest - n + 1
    lead = next((_LEAD_STAT[o] for o in profile.objectives if o in _LEAD_STAT), "OPS")
    yr = now.get("year_range")
    sort_now = now.get("sort") or "page default"
    rows = ["| Setting | Now | Suggested |", "|---|---|---|",
            f"| {contract.control('year_range').label} | {f'{yr[0]}–{yr[1]}' if yr else 'page default'} | "
            f"**{lo}–{latest}** |",
            f"| {contract.control('sort').label if contract.control('sort') else 'Sort by'} | {sort_now} | **{lead}**"
            + (" (then BA)" if lead == "OPS" and profile.wants("balanced") else "") + " |"]
    if contract.control("top_n") is not None:
        rows.append(f"| {contract.control('top_n').label} | {now.get('top_n')} | **50** |")
    rows.append("| Stat minimum filters → Min AB | automatic for rate stats | **keep automatic** |")
    single = contract.page == "Historical Explorer"
    why = [(f"- {lo}–{latest}: {settings.basis()} (the latest {n} seasons in the app's data)." if settings is not None
            else f"- The last three seasons ({lo}–{latest}) reflect current roles and skills; older seasons describe a "
                 "different version of many players."),
           f"- {lead} is the clearest single measure for {profile.label() or 'a general draft'}.",
           "- Ranking by BA/OBP/SLG/OPS sets Min AB to a qualified minimum automatically, so part-time hitters with a "
           "few great weeks don't top the list" + (" (one full season's worth on this page, since rows are single "
           "seasons)." if single else ".")]
    if contract.control("top_n") is not None:
        why.append("- 50 rows shows the depth of the position or category, not just the stars.")
    parts = [f"**Recommended setup for {contract.page}**", "\n".join(rows), "**Why**", "\n".join(why),
             f"_{_strategy_line(profile)}_", "_I haven't changed anything — these are the page's own controls._"]
    return Advice("\n\n".join(parts), ["setup"], [f"Who led in OPS over the last {_NUM_WORD.get(n, n)} seasons?",
                                                  "Show me the best fits for my strategy"],
                  ["page", "page_settings", "strategy"])
