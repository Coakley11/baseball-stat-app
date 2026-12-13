"""AMI as a Draft Strategy research coach (owner testing 2026-12-10).

A question is read for what it *asks* after the name of the saved strategy has been taken out of it. The strategy is the
subject; it never decides the kind of question ("Good balanced lineup" used to turn research questions into weekly-lineup
help, and naming a strategy turned most questions into reading its queue). One question may ask for several things:

    recommend   new players, for all the positions asked, each with the reason he fits
    guide       how to research them in this app: the real pages and controls, with the strategy's own settings
    fit         does this player fit? (strategy_fit, as everywhere in the app)
    decide      two players (named, or selected on the page): what separates them for this strategy
    look_next   the next thing worth checking about the players under discussion
    trend       "his RBI look like they're improving": checked against the actual seasons

Left to the other handlers: reading or changing a queue and notes, drafting, waivers, trades, weekly lineups.
Read-only: nothing here writes a strategy.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, MutableMapping

from ami_assistant.strategy_context import StrategyProfile, strategy_profile

INTENT = "strategy_review"  # the family the conversation layer already continues
PER_POSITION, MANY = 3, 6

_POS = [
    ("C", r"\bcatchers?\b|\bcatching\b"),
    ("1B", r"\bfirst[\s-]*base(?:man|men|mans)?\b|\b1B\b"),
    ("2B", r"\bsecond[\s-]*base(?:man|men)?\b|\b2B\b"),
    ("3B", r"\bthird[\s-]*base(?:man|men)?\b|\b3B\b"),
    ("SS", r"\bshort[\s-]*stops?\b|\bSS\b"),
    ("OF", r"\bout[\s-]*field(?:ers?)?\b|\b(?:left|center|centre|right)[\s-]*field(?:ers?)?\b|(?-i:\bOFs?\b)"),  # capitals only: "which of these" is no outfielder
    ("DH", r"\bdesignated hitters?\b|\bDHs?\b"),
]
_STAT = [
    ("RBI", r"\brbis?\b|runs? batted in|run production"),
    ("HR", r"\bhome[\s-]*runs?\b|\bhomers?\b|\bhrs?\b|\bpower\b"),
    ("SB", r"\bstolen bases?\b|\bsteals?\b|\bsb\b|\bspeed\b"),
    ("AVG", r"\bbatting average\b|\bavg\b|\bba\b|\baverage\b"),
    ("OPS", r"\bops\b"),
    ("OBP", r"\bon[\s-]base(?: percentage)?\b|\bobp\b"),
    ("R", r"\bruns\b(?! batted)"),
]
# Other kinds of work, judged without the strategy's name.
_OTHER_WORK = re.compile(
    r"\b(?:waiver\w*|free agents?|trades?|trading|weekly|this week|start(?:ing)? (?:lineup|slot)|bench|"
    r"set (?:my|a|the) (?:\w+ )?lineup|who should i start|on the clock|my next pick|draft (?:next|now|him|her)|who should i draft|"
    r"available|drop|global queue|save|note|notes|settings?|setup|weights?|filters?|should i rank|rank (?:higher|up|first))\b", re.I)
_EDIT = re.compile(r"^\s*(?:please\s+|ok(?:ay)?,?\s+|yes,?\s+)?(?:add|put|move|remove|pin|unpin|rank|insert|delete|take)\b", re.I)
_CONTENTS = re.compile(
    r"\b(?:who|what|which)(?: players)?(?:'s| is| are| do i have)?\b[^?.]*\b(?:in|on|already in|currently in) "
    r"(?:my|the|this) (?:strategy|queue|list)\b"
    r"|\b(?:show|list|read|open|display)\b (?:me )?(?:my|the|this) (?:(?:ranked |draft )*(?:strategy|queue|list)|players in)\b", re.I)
_RECOMMEND = re.compile(
    r"\b(?:suggest\w*|recommend\w*|candidates?|targets?|options?|ideas?|who else|anyone else|someone else|other|another|more|"
    r"additional|new|any|good choices?|good fits?|should i (?:add|target|consider|research|look at|go after|investigate))\b"
    r"|\bwho (?:should|could|would) (?:i|help)\b|\bwh(?:ich|at) (?:\w+ ){0,2}(?:should|would|could|might|help|fits?)\b"
    r"|\b(?:find|give|get|show) me\b", re.I)
_PLAYERISH = re.compile(
    r"\b(?:players?|hitters?|bats?|guys?|candidates?|targets?|names?|choices?|who|someone|anyone|suggest\w*|recommend\w*|options?)\b", re.I)
_HOW = re.compile(
    r"\bhow (?:can|could|do|should|would|to)\b|\bwhere (?:\w+ ){0,3}(?:can|could|do|should|else)\b|\bwhat (?:other |else )?(?:pages?|tools?|parts?)\b|"
    r"\bwhich (?:other )?(?:pages?|tools?)\b|\bteach\b|\bshow me how\b|\bhow i (?:can|could|should)\b|"
    r"\bhelp me (?:research|search|find|decide|figure|look)\b", re.I)
_RESEARCH = re.compile(
    r"\b(?:research\w*|search\w*|look(?:ing)? (?:up|into|for|at)|investigat\w*|find\w*|decid\w*|choos\w*|compar\w*|evaluat\w*|"
    r"check\w*|stud(?:y|ying)|analy[sz]\w*|pages?|tools?|the app|throughout|narrow)\b", re.I)
_FIT = re.compile(
    r"\b(?:fits?|suits?|match(?:es)?|belongs?|good (?:for|pick|choice|target|addition)|right for|makes? sense|"
    r"work (?:for|in|with)|worth adding|worth a spot)\b", re.I)
_FIT_ASK = re.compile(r"^\s*(?:and |so |but )?(?:what about |how about )|\b(?:does|do|would|will|is|are|should|could|can|how (?:well|good))\b", re.I)
_DECIDE = re.compile(
    r"\b(?:which (?:one|of (?:them|these|those|the two)|player|is)|who(?:'s| is| looks| seems)?)\b[^?]*\b(?:better|best|prefer|choose|"
    r"pick|stronger|higher|fits?)\b|\bhow (?:can|do|should|could) i (?:decide|choose|pick|tell)\b|"
    r"\b(?:similar|close|the same)\b[^.?]*\b(?:stat\w*|numbers|players?)\b|\bdecide between\b", re.I)
_LOOK_NEXT = re.compile(
    r"\bwhat (?:should|could|can|else should|would) i (?:look at|check|compare|do|research|investigate|study)(?: next| now| then)?\b|"
    r"\bwhat(?:'s| is)? next\b|\bnext step\b|\banything else (?:i should|to) (?:check|look)\b", re.I)
_TREND = re.compile(
    r"\b(?:improv\w*|declin\w*|ris(?:es?|ing)|go(?:es|ing) (?:up|down)|trend\w*|gett?ing (?:better|worse)|drop(?:s|ping|ped)|increas\w*|"
    r"decreas\w*|fall(?:s|ing)?)\b", re.I)
_THINK = re.compile(r"\bwhat do you (?:think|make of)\b|\b(?:looks?|seems?|appears?)\b|\bright\?|\bagree\b", re.I)
_MORE = re.compile(r"\b(?:more|additional|others?|another|else|next (?:ones|few|six|three))\b", re.I)
_NUM = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10}


@dataclass
class Ask:
    """What one question asks for."""
    wants: list[str] = field(default_factory=list)
    positions: list[str] = field(default_factory=list)
    stats: list[str] = field(default_factory=list)
    names: list[str] = field(default_factory=list)
    count: int = 0
    more: bool = False
    text: str = ""          # the question with the strategy's name replaced by "my strategy"
    about_strategy: bool = False


@dataclass
class Coached:
    text: str
    kind: str
    listed: list[str] = field(default_factory=list)
    players: list[str] = field(default_factory=list)
    pair: bool = False
    focus: str = ""
    followups: list[str] = field(default_factory=list)


def positions_in(text: str) -> list[str]:
    return [p for p, pat in _POS if re.search(pat, text, re.I)]


def stats_in(text: str) -> list[str]:
    return [s for s, pat in _STAT if re.search(pat, text, re.I)]


def mask_name(question: str, name: str) -> str:
    """The question without the strategy's own words: "my Good balanced lineup draft strategy" → "my strategy"."""
    words = [re.escape(w) for w in str(name or "").split()]
    if not words:
        return question
    pat = (r"(?:\b(?:my|the|this|our|a)\s+)?[\"“”']?\b" + r"[\s-]+".join(words)
           + r"\b[\"“”']?(?:\s+(?:draft\s+)?(?:strategy|plan|queue|list))?")
    return re.sub(r"\s+", " ", re.sub(pat, " my strategy ", question, flags=re.I)).strip()


def understand(question: str, *, strategy_name: str = "", names: list[str] | tuple[str, ...] = (),
               page_players: tuple[str, ...] = (), after_list: bool = False) -> Ask:
    """Pure: the same words always mean the same thing. Empty ``wants`` = not a question for the coach."""
    q = mask_name(question, strategy_name)
    ask = Ask(text=q, positions=positions_in(q), stats=stats_in(q), names=list(names), more=bool(_MORE.search(q)))
    ask.about_strategy = bool(re.search(r"\b(?:strategy|plan|draft queue|my queue)\b", q, re.I))
    m = re.search(r"\b(two|three|four|five|six|seven|eight|nine|ten|[2-9]|10)\b(?!\s*(?:seasons?|years?|basem|games|players have))", q, re.I)
    ask.count = (_NUM.get(m.group(1).lower()) or int(m.group(1))) if m else 0
    if _EDIT.match(q) or (_CONTENTS.search(q) and not _HOW.search(q)) or _OTHER_WORK.search(q):
        return ask
    body = re.sub(r"\bmy strategy\b", " ", q, flags=re.I)
    if len(ask.names) == 1 and _FIT.search(body) and _FIT_ASK.search(q) and not ask.positions:
        ask.wants.append("fit")
        return ask
    if len(ask.names) == 1 and _TREND.search(body) and _THINK.search(q):
        ask.wants.append("trend")
        return ask
    if (len(ask.names) == 2 or (not ask.names and len(page_players) == 2)) and _DECIDE.search(q):
        ask.wants.append("decide")
        return ask
    if _LOOK_NEXT.search(q) and not ask.positions:
        ask.wants.append("look_next")
        return ask
    guide = bool(_HOW.search(q) and _RESEARCH.search(q))
    new = bool(_RECOMMEND.search(body) and (_PLAYERISH.search(body) or ask.positions))
    if after_list and re.match(r"^\s*(?:(?:show|give|find) me |any )?(?:some )?(?:\w+ )?(?:more|others?|another|additional|anyone else|who else)\b", q, re.I):
        new = True
    # "How can I find good players?" asks how; "suggest some, and tell me how to search" asks for both.
    asked_for = re.search(r"\b(?:suggest\w*|recommend\w*|give me|who (?:else|should))\b", q, re.I)
    if new and not ask.names and (not guide or asked_for):
        ask.wants.append("recommend")
    if guide:
        ask.wants.append("guide")
    return ask


# ------------------------------------------------------------------------------------------------ which strategy

SELECTED_KEY = "selected_draft_strategy_id"  # saved with the account (draft_strategy_work.SELECTED_KEY)


class _View:
    """The session as seen when another saved strategy is the subject: reads only, the selection and the editor are untouched."""

    def __init__(self, session: Any, extra: dict[str, Any]) -> None:
        self._s, self._x = session, extra

    def get(self, key: str, default: Any = None) -> Any:
        return self._x[key] if key in self._x else self._s.get(key, default)

    def __contains__(self, key: object) -> bool:
        return key in self._x or key in self._s

    def __getitem__(self, key: str) -> Any:
        return self._x[key] if key in self._x else self._s[key]

    def __bool__(self) -> bool:
        return True


def subject_strategy(session: Any, question: str = "") -> tuple[Any, str]:
    """(session view, strategy name): the strategy named in the question, else the account's selected one (open in the
    editor or not; the editor's open strategy only when none is selected), else its only one. Opening another strategy
    in the editor does not change it (owner 2026-12-13)."""
    import draft_strategy_v2 as v2
    import draft_strategy_work as work
    from ami_assistant import strategy_intent as si

    recs = session.get(work.WORK_KEY) if isinstance(session.get(work.WORK_KEY), dict) else {}
    strategies, _why = si._strategies(session)
    if not strategies:
        selected = work.selected_id(session)
        return session, str(((recs.get(selected) or {}).get("strategy") or {}).get("name") or "") if selected else ""
    by_id = {str(s.get("id")): s for s in strategies}
    selected = work.selected_id(session, by_id)
    sel_name = str(((recs.get(selected) or {}).get("strategy") or {}).get("name") or "") if selected else ""
    match = si.match_strategy_name(question, strategies) if question else None
    chosen = match.strategy if match is not None and match.sure else None
    if chosen is None:
        if sel_name:
            return session, sel_name
        chosen = by_id.get(selected) or (strategies[0] if len(strategies) == 1 else None)
    if chosen is None:
        return session, ""
    sid = str(chosen["id"])
    if sid == selected and sel_name:
        return session, sel_name
    rec = recs.get(sid) or work._record(v2.upgrade(dict(chosen)))
    return _View(session, {work.SELECTED_KEY: sid, work.WORK_KEY: {**recs, sid: rec}}), str(chosen.get("name") or "")


# ------------------------------------------------------------------------------------------------ answers

# Routing (browser QA 2026-12-10, compared with Dev): goal statements stay with the strategy builder, and a search with
# its own stat conditions that names no strategy stays a general search.
_GOAL = re.compile(r"\b(?:target(?:ing)?|focus(?:ed|ing)?\s+on|prioriti[sz]e|i\s+want|i'?d\s+like|without\s+sacrificing)\b", re.I)
_NAMES_STRATEGY = re.compile(r"\b(?:strateg(?:y|ies)|plan|draft queue|my queue)\b", re.I)
_CONDITIONS = re.compile(r"\b(?:at\s+least|or\s+(?:better|more|higher)|no\s+(?:less|fewer)\s+than)\b|\d+\s*\+|"
                         r"(?<![\w.])\.\d{3}\b|\b\d{1,3}\s*(?:home\s+runs?|homers?|hrs?|steals?|sbs?|rbis?|runs)\b", re.I)


def handle(session: MutableMapping[str, Any] | None, question: str, *, dataset: Any, conv: Any, page: str,
           page_players: tuple[str, ...], names: list[str]) -> tuple[Coached, StrategyProfile] | None:
    """The coach's answer, or None (another handler's question)."""
    if session is None or dataset is None:
        return None
    from ami_assistant.strategy_objectives import is_objectives_request

    if is_objectives_request(question):
        return None  # "I want my … strategy to only consider …": objectives to save, not a research question
    from ami_assistant.strategy_coach import detect_objective

    if _GOAL.search(question) and detect_objective(question):
        return None  # "For my Power-Hitting plan, target a team OPS of .800": a goal for the strategy builder
    if not _NAMES_STRATEGY.search(question) and _CONDITIONS.search(question):
        return None  # "Find me cheap power bats with at least 30 homers": a general search with its own conditions
    last = conv.turns[-1].intent if conv.turns else ""
    focus = str(getattr(conv, "strategy_focus", "") or "")
    after_list = focus.startswith("next:") and last == INTENT
    quick = understand(question, names=names, page_players=page_players, after_list=after_list)
    if not (quick.about_strategy or quick.wants or after_list or _HOW.search(question) or _FIT.search(question)):
        return None  # no storage read for questions that cannot be ours
    view, name = subject_strategy(session, question)
    if not name:
        return None
    ask = understand(question, strategy_name=name, names=names, page_players=page_players, after_list=after_list)
    if not ask.wants:
        return None
    if ask.wants == ["recommend"] and not ask.about_strategy and not after_list:
        from ami_assistant.strategy_coach import load_coach

        if load_coach(session) is not None:
            return None  # an active coaching goal keeps its own candidate list
    if not (ask.about_strategy or page in RESEARCH_PAGES or page == "Draft Strategy Assistant" or last == INTENT):
        return None  # "who should I add?" on a league page is about the league
    from ami_assistant import strategy_review as sr
    from ami_assistant.settings_context import ami_settings

    settings = ami_settings(session)
    sr.use_settings(settings)
    profile = strategy_profile(view)
    queue = sr.queue_names(view)
    shown = [p.split(" (")[0] for p in page_players]
    if "fit" in ask.wants:
        r = sr.fit(dataset, profile, ask.names[0], queue, team=sr.team_basis(view))
        return (Coached(r.text, "fit", players=r.players, followups=r.followups), profile) if r is not None else None
    if "trend" in ask.wants:
        return _trend(dataset, profile, ask, settings), profile
    if "decide" in ask.wants:
        decided = _decide(dataset, profile, queue, ask.names or shown[:2], settings)
        return (decided, profile) if decided is not None else None
    if "look_next" in ask.wants:
        who = ask.names or shown[:2] or list(conv.pair) or list(conv.discussed[:1])
        return _look_next(dataset, profile, queue, who, page, settings), profile
    out = Coached("", ask.wants[0])
    parts: list[str] = []
    if "recommend" in ask.wants:
        # A new question starts at 1; "more" right after a list continues that list (same positions, next ones).
        before = (focus.split(":") + ["", "", "", ""])[:4] if after_list else ["", "", "", ""]
        positions = tuple(ask.positions) or (tuple(p for p in before[2].split(",") if p) if ask.more else ())
        go_on = after_list and ask.more and before[2] == ",".join(positions) and before[1].isdigit()
        offset = int(before[1]) + int(before[3] or MANY) if go_on else 0
        limit = ask.count or (PER_POSITION if positions else MANY)
        text, out.listed = _recommend(dataset, profile, queue, positions, offset, limit, settings, view)
        parts.append(text)
        out.focus = f"next:{offset}:{','.join(positions)}:{limit}"
    if "guide" in ask.wants:
        who = out.listed or ask.names or shown or list(conv.candidates[:3])
        if not who:
            who = [r["name"] for r in _top(dataset, profile, queue, settings, tuple(ask.positions), 2)]
        places = tuple(ask.positions) or _positions_of(dataset, who, settings)
        if not out.listed:
            parts.append(how_to_decide(profile, queue, settings))
        parts.append(guide(dataset, profile, who, settings, positions=places))
    out.text = "\n\n".join(parts)
    out.followups = ([f"Does {out.listed[0]} fit my strategy?", "Show me more candidates"] if out.listed
                     else ["Who else should I add to my strategy?"])
    if "guide" not in ask.wants:
        out.followups.append("How can I research these players?")
    return out, profile


def _top(ds: Any, profile: StrategyProfile, queue: list[str], settings: Any, positions: tuple[str, ...], n: int) -> list[dict[str, Any]]:
    import strategy_fit as sf

    return sf.candidates(ds, profile, queue, settings=settings, positions=positions, limit=n)


def _positions_of(ds: Any, names: list[str], settings: Any) -> tuple[str, ...]:
    import strategy_fit as sf
    from ami_assistant.strategy_review import _resolve

    places = sf.positions_of(ds, settings.window)
    return tuple(dict.fromkeys(p for n in names[:3] for p in places.get(_resolve(ds, n) or "", ())[:1]))


def _recommend(ds: Any, profile: StrategyProfile, queue: list[str], positions: tuple[str, ...], offset: int, limit: int,
               settings: Any, view: Any) -> tuple[str, list[str]]:
    import strategy_fit as sf
    from ami_assistant import candidate_ranking as cr
    from ami_assistant import strategy_review as sr

    team = sr.team_basis(view)
    if not positions:
        r = sr.candidates(ds, profile, queue, offset=offset, limit=limit, team=team)
        return r.text, r.listed
    t = sf.table(ds, profile, queue, settings=settings, team=team)
    stats = sf.shown_stats(t, profile.saved_objectives)[:4]
    parts = [f"**{'Additional candidates' if offset else 'New players'} for {profile.name}**, by position (best fit first):"]
    names: list[str] = []
    allowed = getattr(profile.saved_objectives, "eligible", None) or []
    for pos in positions:
        rows = sf.candidates(ds, profile, queue, settings=settings, team=team, positions=(pos,), offset=offset, limit=limit + len(names))
        rows = [r for r in rows if r["name"] not in names][:limit]  # a 1B/OF is listed once
        head = f"**{sf.POSITION_NAMES[pos].capitalize()}**"
        if allowed and pos not in allowed:
            head += " _(not one of this strategy's allowed positions)_"
        if not rows:
            parts.append(f"{head}\nNobody {'else ' if offset else ''}at this position meets your requirements.")
            continue
        parts.append(head + "\n" + "\n".join(
            f"{i}. **{r['name']}** — " + " · ".join(f"{cr.fmt(c, r[c])} {cr._LABEL.get(c, c)}" for c in stats)
            + f" — {sr.reason(ds, profile, queue, r, team)}" for i, r in enumerate(rows, start=offset + 1)))
        names += [r["name"] for r in rows]
    parts.append(sr._pool_note(profile, t, settings))
    return "\n\n".join(parts), names


# ------------------------------------------------------------------------------------------------ research guidance
# Every bold label below is a control that exists on that page (tests/test_ami_research_coach.py checks the source).
RESEARCH_PAGES = ("Comparison Tool", "Trend Value", "Valuation", "Leaderboards", "Fantasy Sleepers & Busts", "ML Predictions",
                  "Historical Explorer", "Career Totals")


def _focus_stats(profile: StrategyProfile) -> list[str]:
    o = profile.saved_objectives
    wanted = [*(o.improving if o else []), *(o.prioritize if o else []), *profile.categories] or ["RBI", "HR", "AVG"]
    return list(dict.fromkeys({"BA": "AVG"}.get(c, c) for c in wanted))


def page_steps(page: str, *, players: list[str], stats: list[str], settings: Any, latest: int,
               positions: tuple[str, ...] = (), min_games: float = 0) -> list[str]:
    """What to set on one page, and how to read it."""
    n = min(5, max(3, int(settings.window)))  # these pages offer 3, 4 or 5 seasons
    lo = latest - int(settings.window) + 1
    stat = stats[0]
    col = {"AVG": "BA"}
    others = " and ".join(col.get(s, s) for s in stats[1:3])
    pos = f"; **Fantasy Position**: {', '.join('DH/UTIL' if p == 'DH' else p for p in positions)}" if positions else ""
    # The pages count games over the whole window.
    games = f"; **Minimum Games Played**: {int(min_games * n)} ({min_games:g} a season × {n})" if min_games else ""
    if page == "Comparison Tool":
        return [f"**Select up to 3 players**: {' and '.join(players[:2]) or 'two candidates'}.",
                f"**Season Year Range**: {lo}–{latest}.",
                f"**Chart options** → **Choose stat to plot**: {col.get(stat, stat)}" + (f", then {others}." if others else "."),
                "_How to read it:_ a line that rises over several seasons is stronger evidence than one big year. Check that "
                "more games did not cause the jump."]
    if page == "Trend Value":
        return [f"**Trend Window (Years)**: {n}; **Sort By Trend Stat**: {col.get(stat, stat)} Δ{pos}{games}.",
                f"**Select Player (full database)**: {players[0] if players else 'a candidate'}.",
                f"_How to read it:_ {col.get(stat, stat)} Δ is the change across the window. Clearly positive means {stat} is "
                "improving; close to zero means no trend."]
    if page == "Valuation":
        return [f"**Valuation Window (Years)**: {n}{pos}{games}.",
                f"**Choose a player to explain**: {players[0] if players else 'a candidate'}.",
                "_How to read it:_ raise **Weight: Trend Score** if you trust improvement, or **Weight: Current Score** if you "
                "want production now, and see who holds up both ways."]
    if page == "Fantasy Sleepers & Busts":
        where = f"; **Primary Position**: {', '.join(positions)}" if positions else ""
        return [f"**Projection Window (Years)**: {n}{where}.",
                "_How to read it:_ sleepers are players the app rates above the market, so they may come later in a draft; "
                "busts are the reverse."]
    if page == "Leaderboards":
        return [f"**Select Year Range**: {lo}–{latest}; **Sort by**: {col.get(stat, stat)}.",
                "_How to read it:_ who leads the category you want. There is no position filter here, so use it to spot names."]
    if page == "ML Predictions":
        return [f"**Lookback Window**: {n}{pos}.",
                "_How to read it:_ a model's estimate, not a fact. Trust it more when it agrees with the seasons you compared."]
    where = f"; **Primary Position**: {', '.join(positions)}" if positions else ""
    return [f"**Year Range**: {lo}–{latest}; **Sort by**: {col.get(stat, stat)}{where}.",
            "_How to read it:_ season by season totals: good for checking games played and one-off years."]


def how_to_decide(profile: StrategyProfile, queue: list[str], settings: Any) -> str:
    """The order to judge candidates in, from the strategy's own objectives."""
    from ami_assistant.strategy_objectives import fmt_rate

    o = profile.saved_objectives
    steps = []
    if o and (o.requirements or o.eligible):
        req = [f"{v:g} games a season" if k == "G" else f"{k} of {fmt_rate(v)}" for k, v in o.requirements.items()]
        req += [f"a position among {', '.join(o.eligible)}"] if o.eligible else []
        steps.append(f"**Requirements first**: at least {' and '.join(req)}. Whoever misses one is out.")
    stats = _focus_stats(profile)
    steps.append(f"**Then your priorities**: {', '.join(stats[:3])}" + (f" ({', '.join(o.improving)} should be improving)" if o and o.improving else "")
                 + f", over {settings.window} seasons rather than one.")
    steps.append("**Then what the queue still lacks**: ask me “What weaknesses does my strategy have?”" if queue else "**Then balance**: cover every category before doubling one.")
    return f"**How to decide who joins {profile.name}**\n" + "\n".join(f"{i}. {t}" for i, t in enumerate(steps, 1))


def guide(ds: Any, profile: StrategyProfile, players: list[str], settings: Any, *, positions: tuple[str, ...] = (),
          pages: tuple[str, ...] = ("Comparison Tool", "Trend Value", "Valuation", "Fantasy Sleepers & Busts")) -> str:
    from ami_assistant.context import display_label

    o = profile.saved_objectives
    games = float((o.requirements.get("G") if o else 0) or 0)
    parts = [f"**How to research {'candidates' if len(players) > 1 else players[0] if players else 'a player'} in the app** (your window: {settings.window} seasons)"]
    for i, page in enumerate(pages, 1):
        steps = page_steps(page, players=players, stats=_focus_stats(profile), settings=settings, latest=int(ds.latest_season),
                           positions=positions, min_games=games)
        parts.append(f"{i}. **{display_label(page)}**\n" + "\n".join(f"   - {s}" for s in steps))
    parts.append("Set up a page and ask me about what you see: “Which one is better for my strategy?” or “What should I look at next?”")
    return "\n\n".join(parts)


# ------------------------------------------------------------------------------------------------ one or two players

_RATES = ("AVG", "BA", "OBP", "SLG", "OPS")


def _seasons(ds: Any, pid: str, stat: str, window: int) -> list[tuple[int, float, int]]:
    """(season, value, games) for seasons with at least 100 at-bats, oldest first."""
    y = ds.yearly
    part = y[(y["playerID"] == pid) & (y["yearID"] > int(ds.latest_season) - window) & (y["AB"] >= 100)].sort_values("yearID")
    return [(int(r["yearID"]), float(r[{"AVG": "BA"}.get(stat, stat)]), int(r["G"])) for _i, r in part.iterrows()]


def _value(stat: str, v: float) -> str:
    return f"{v:.3f}".lstrip("0") if stat in _RATES else f"{v:.0f}"


def _age(ds: Any, pid: str) -> int:
    if "birthYear" not in ds.yearly.columns:
        return 0
    born = ds.yearly.loc[ds.yearly["playerID"] == pid, "birthYear"].dropna()
    return int(ds.latest_season) - int(born.iloc[0]) if len(born) else 0


def _age_line(name: str, age: int) -> str:
    if age < 33:
        return ""
    return (f"_Age:_ {name} was about {age} in the latest season. Hitters on average lose some production in their mid-thirties. "
            "That is a general pattern, not evidence about this player.")


def read_trend(stat: str, rows: list[tuple[int, float, int]]) -> tuple[str, str]:
    """("improving" | "declining" | "up and down" | "flat" | "unclear", the evidence in one sentence)."""
    if len(rows) < 3:
        return "unclear", f"only {len(rows)} season{'s' if len(rows) != 1 else ''} with enough at-bats in the window"
    vals = [v for _y, v, _g in rows]
    change, steps = vals[-1] - vals[0], [b - a for a, b in zip(vals, vals[1:])]
    small = 0.010 if stat in _RATES else max(4.0, 0.08 * max(vals[0], 1))
    up = sum(s > 0 for s in steps)
    if abs(change) < small:
        kind = "flat"
    elif change > 0:
        kind = "improving" if 2 * up >= len(steps) and vals[-1] >= vals[-2] - small else "up and down"
    else:
        kind = "declining" if 2 * up <= len(steps) and vals[-1] <= vals[-2] + small else "up and down"
    text = " → ".join(f"{_value(stat, v)} in {y} ({g} games)" for y, v, g in rows) + "."
    if stat not in _RATES and rows[0][2] and rows[-1][2]:
        a, b = rows[0][1] / rows[0][2], rows[-1][1] / rows[-1][2]
        if kind == "improving" and b <= a * 1.03:
            text += " The rise comes from more games, not from more production per game."
        elif kind == "declining" and b >= a * 0.97:
            text += " The fall comes from fewer games; production per game held."
    return kind, text


def _trend(ds: Any, profile: StrategyProfile, ask: Ask, settings: Any) -> Coached:
    from ami_assistant.strategy_review import _resolve

    name = ask.names[0]
    pid = _resolve(ds, name) or ""
    stat = (ask.stats or _focus_stats(profile))[0]
    kind, evidence = read_trend(stat, _seasons(ds, pid, stat, int(settings.window)))
    up = bool(re.search(r"improv|\bris|up\b|better|increas", ask.text, re.I))
    if kind == "unclear":
        parts = [f"**Too early to say: {name} has {evidence}.**"]
    else:
        agree = kind == ("improving" if up else "declining")
        parts = [f"**{'Yes' if agree else 'Not really'} — {name}'s {stat} is {kind}.**", f"{stat}: {evidence}"]
        o = profile.saved_objectives
        if o and stat in o.improving:
            parts.append(f"{profile.name} looks for improving {stat}, so this " + ("is what you want." if kind == "improving" else "counts a little against the fit."))
        elif o and stat in o.prioritize:
            parts.append(f"{stat} is a priority of {profile.name}, so it matters here.")
    parts += [line for line in (_age_line(name, _age(ds, pid)),) if line]
    return Coached("\n\n".join(parts), "trend", players=[name],
                   followups=[f"Does {name} fit my strategy?", f"Add {name} to my strategy", "What should I look at next?"])


def _decide(ds: Any, profile: StrategyProfile, queue: list[str], names: list[str], settings: Any) -> Coached | None:
    import strategy_fit as sf
    from ami_assistant.strategy_review import _resolve

    ids = [_resolve(ds, n) for n in names[:2]]
    if None in ids or len(ids) < 2:
        return None
    a, b = (sf.evaluate(ds, profile, queue, pid, settings=settings) for pid in ids)
    if not a.row or not b.row:
        return Coached(f"I don't have enough recent seasons for {(a if not a.row else b).name} to compare them.", "decide",
                       players=[a.name, b.name], pair=True)
    n, wanted = int(settings.window), _focus_stats(profile)

    def order(f: Any) -> tuple[int, int]:
        return (0 if f.verdict in (sf.FAILS, sf.UNKNOWN) else 1, f.score)

    best, rest = (a, b) if order(a) >= order(b) else (b, a)
    if best.failed:
        lead = f"**Neither meets {profile.name}'s requirements**: {best.name} ({best.failed[0]}); {rest.name} ({(rest.failed or rest.concerns)[0]})."
    elif rest.failed:
        lead = f"**{best.name}** — {rest.name} does not meet your requirement: {rest.failed[0]}."
    elif best.score - rest.score < 5:
        lead = f"**Very close, {best.name} by a little** (fit {best.score} and {rest.score} of 100). Let the differences below decide."
    else:
        lead = f"**{best.name} fits {profile.name} better** (fit {best.score} and {rest.score} of 100)."
    table = [f"| Per season | {a.name} | {b.name} |", "|---|---|---|"]
    diffs: list[tuple[float, str]] = []
    for s in list(dict.fromkeys([*wanted, "AVG", "HR", "RBI", "R", "SB"]))[:6]:
        col = {"AVG": "BA"}.get(s, s)
        va, vb = float(a.row[col]), float(b.row[col])
        table.append(f"| {s} | {_value(s, va)} | {_value(s, vb)} |")
        gap = sf.percentile(ds, n, col, va) - sf.percentile(ds, n, col, vb)
        if abs(gap) >= 10 or (s in wanted[:3] and abs(va - vb) >= 0.12 * max(va, vb)):
            diffs.append((abs(gap) + (40 if s in wanted[:3] else 0),
                          f"**{s}**: {a.name if gap > 0 else b.name} is clearly ahead ({_value(s, max(va, vb))} against {_value(s, min(va, vb))})"
                          + (", and it is one of your priorities" if s in wanted[:3] else "")))
    table.append(f"| Games | {a.row['G']:.0f} | {b.row['G']:.0f} |")
    main = wanted[0]
    trends = [read_trend(main, _seasons(ds, pid, main, n))[0] for pid in ids]
    ages = [_age(ds, pid) for pid in ids]
    table += [f"| {main} trend | {trends[0]} | {trends[1]} |", f"| Age | {ages[0] or '—'} | {ages[1] or '—'} |"]
    points = [t for _w, t in sorted(diffs, reverse=True)[:3]]
    if trends[0] != trends[1]:
        points.append(f"**{main} trend**: {a.name} {trends[0]}, {b.name} {trends[1]}")
    if abs(float(a.row["G"]) - float(b.row["G"])) >= 12:
        points.append(f"**Playing time**: {(a if a.row['G'] > b.row['G'] else b).name} plays more")
    parts = [lead, "\n".join(table), f"**What separates them for {profile.name or 'your strategy'}**",
             "\n".join(f"- {t}" for t in points) or "- Nothing large in the numbers: choose on the position you need or the draft price."]
    parts += [line for line in (_age_line(f.name, g) for f, g in zip((a, b), ages)) if line][:1]
    follow = ([] if best.in_queue or best.failed else [f"Add {best.name} to my strategy"])
    return Coached("\n\n".join(parts), "decide", players=[best.name, rest.name], pair=True,
                   followups=follow + ["What should I look at next?", f"Does {rest.name} fit my strategy?"])


def _look_next(ds: Any, profile: StrategyProfile, queue: list[str], names: list[str], page: str, settings: Any) -> Coached:
    """One concrete next check: the least settled priority of these players, on another page than the current one."""
    from ami_assistant.context import display_label
    from ami_assistant.strategy_review import _resolve

    if not names:
        who = [r["name"] for r in _top(ds, profile, queue, settings, (), 2)]
        if len(who) < 2:
            return Coached("Add a few players to your strategy first, then ask again.", "look_next")
        return Coached(f"Start with two candidates for {profile.name}: **{who[0]}** and **{who[1]}**.\n\n"
                       + guide(ds, profile, who, settings, pages=("Comparison Tool",)), "look_next", listed=who, focus="next:0::2",
                       followups=["Who else should I add to my strategy?"])
    stats, n = _focus_stats(profile), int(settings.window)
    reads = {s: [read_trend(s, _seasons(ds, _resolve(ds, x) or "", s, n))[0] for x in names[:2]] for s in stats[:4]}
    unsettled = [s for s, kinds in reads.items() if len(set(kinds)) > 1 or set(kinds) & {"up and down", "unclear"}]
    stat = (unsettled or stats)[0]
    target = next(p for p in ("Trend Value", "Comparison Tool", "Valuation") if p != page)
    games = float((profile.saved_objectives.requirements.get("G") if profile.saved_objectives else 0) or 0)
    steps = page_steps(target, players=names, stats=[stat, *[s for s in stats if s != stat]], settings=settings,
                       latest=int(ds.latest_season), min_games=games)
    so_far = "; ".join(f"{x}: {k}" for x, k in zip(names, reads.get(stat, [])))
    text = (f"**Look at {stat} over {n} seasons on {display_label(target)}.** It matters to {profile.name} and is the least settled "
            f"point ({so_far}).\n\n" + "\n".join(f"- {s}" for s in steps) + "\n\nThen tell me what you see.")
    return Coached(text, "look_next", players=names[:2], pair=len(names) == 2,
                   followups=[f"{names[0]}'s {stat} looks like it's improving. What do you think?", f"Does {names[0]} fit my strategy?"])
