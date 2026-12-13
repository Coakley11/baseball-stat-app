"""Saved Draft Strategy requests, understood by object and operation before any other handler.

Owner personal testing 2026-12-08 (Dev 1e0a064), Draft Strategy page, selected strategy "Good balanced lineup":

* "What players do I have in the Good balanced lineup draft strategy?" → answered with Simulator recommendations
  at pick 6 (the word "draft" won; "the … strategy" wasn't a personal cue).
* "… queue right now?" → "needs current MLB information" ("right now" won).
* "my good balance lineup strategy" → "You don't have a strategy called …" (exact names only).
* "Add a note to … José Ramírez. Say that I added him because …" → "I can't add a waiver player for you"
  (the verb "add" won), and "Say" was read as the player Lou Say.

The cause was the same each time: handlers ran in a fixed order and each one matched its own keywords
("draft", "right now", "add") without first deciding **what the question is about**. This module decides that
first, from the object the user names (a saved strategy — by name, even misspelt or mis-transcribed — or "my /
the / this strategy", "my queue" on the strategy page, or the strategy we're already talking about), then the
operation (read the queue, who is first, notes; add / move / pin / remove / note, several at once), then the
players (explicit names, "him", the player we're discussing).

Reads answer from the saved strategy (and the editor's unsaved working copy, labelled). Writes never write: they
build **one** pending proposal (``strategy_proposals``) the user confirms; the Save button applies every change
in one working-copy edit and one revision-checked save, then reads the strategy back to verify. The Global Queue,
rosters, waivers, trades, lineups and drafts are never touched.
"""

from __future__ import annotations

import copy
import difflib
import re
import time
import unicodedata
import uuid
from dataclasses import dataclass, field
from typing import Any, Mapping, MutableMapping

from ami_assistant.safety import clean_text

STRATEGY_PAGE = "Draft Strategy Assistant"
READ_INTENT = "my_strategy"
EDIT_INTENT = "strategy_save"
CLARIFY_INTENT = "clarify"
# Intents that mean "we're working on the strategy" (follow-ups without the strategy's name stay with it).
STRATEGY_INTENTS = frozenset({"my_strategy", "strategy_save", "strategy_review", "strategy_coach", "rank_between"})

NAME_SURE = 0.86      # fuzzy score at which a typed/spoken name is taken as the strategy (read: answer + say so)
NAME_MAYBE = 0.72     # below SURE but at least this, next to a strategy word: ask "Did you mean …?"
_AMBIGUOUS_GAP = 0.04


# --- text helpers ----------------------------------------------------------------------------------------------


def fold(text: Any) -> str:
    """Lower case, accents removed (José → jose), punctuation → spaces."""
    t = unicodedata.normalize("NFKD", str(text or ""))
    t = "".join(c for c in t if not unicodedata.combining(c)).lower().replace("’", "'")
    t = re.sub(r"[^a-z0-9#' ]+", " ", t).replace("'", "")
    return " ".join(t.split())


_NAME_NOISE = {"strategy", "strategies", "plan", "draft", "queue", "ranked", "list", "my", "the", "this", "saved",
               "selected", "pro", "a", "an", "our"}
_CUE_WORDS = {"strategy", "strategies", "plan", "queue", "list", "rankings", "ranking"}


def _name_tokens(name: Any) -> list[str]:
    words = fold(name).split()
    return [w for w in words if w not in _NAME_NOISE] or words


@dataclass
class NameMatch:
    strategy: dict[str, Any] | None = None
    score: float = 0.0
    typed: str = ""                     # the words the user used for it
    ambiguous: list[dict[str, Any]] = field(default_factory=list)
    near_cue: bool = False

    @property
    def sure(self) -> bool:
        return self.strategy is not None and not self.ambiguous and self.score >= NAME_SURE


def match_strategy_name(question: str, strategies: list[dict[str, Any]]) -> NameMatch:
    """The saved strategy the question names, tolerating case, punctuation, missing letters and small grammatical
    or speech-transcription differences ("good balance lineup" → "Good balanced lineup")."""
    q = fold(question).split()
    scored: list[tuple[float, dict[str, Any], str, bool]] = []
    for s in strategies:
        target_words = _name_tokens(s.get("name"))
        if not target_words:
            continue
        target = " ".join(target_words)
        size_n = len(target_words)
        best, span, cue = 0.0, "", False
        for size in sorted({max(1, size_n - 1), size_n, size_n + 1}):
            for i in range(0, max(0, len(q) - size) + 1):
                window = q[i:i + size]
                if not window or all(w in _NAME_NOISE for w in window):
                    continue
                text = " ".join(window)
                ratio = difflib.SequenceMatcher(None, text, target).ratio()
                near = any(w in _CUE_WORDS for w in q[i + size:i + size + 3]) or any(
                    w in _CUE_WORDS for w in q[max(0, i - 1):i])
                # A one-word name ("Power") is an ordinary word too: only next to "strategy / queue / plan".
                if size_n == 1 and not near:
                    continue
                if ratio > best or (ratio == best and near and not cue):
                    best, span, cue = ratio, text, near
        if best >= NAME_MAYBE:
            scored.append((best, s, span, cue))
    if not scored:
        return NameMatch()
    scored.sort(key=lambda x: -x[0])
    top_score, top, typed, cue = scored[0]
    if top_score < NAME_SURE and not cue:
        return NameMatch()
    close = [s for sc, s, _t, _c in scored[1:] if top_score - sc <= _AMBIGUOUS_GAP and sc >= NAME_MAYBE]
    return NameMatch(top, top_score, typed, [top, *close] if close else [], cue)


# --- what the question is about ------------------------------------------------------------------------------

_GLOBAL = re.compile(r"\bglobal\s+(?:queue|list)\b", re.I)
_STRATEGY_WORD = re.compile(r"\bstrateg(?:y|ies)\b", re.I)
_GENERIC_STRATEGY = re.compile(
    r"\b(?:my|the|this|that|current|selected|saved|our|open)\s+(?:(?:draft|pro|saved|selected|current|ranked)\s+)*"
    r"strategy\b(?!\s+(?:page|tab|assistant))", re.I)
_STRATEGY_QUEUE = re.compile(r"\bstrategy(?:'s)?\s+(?:ranked\s+)?(?:queue|list|rankings?)\b|\branked\s+queue\b", re.I)
_QUEUE_WORD = re.compile(r"\b(?:queue|ranked list|rankings|my list|the list)\b", re.I)
# Other objects: the official fantasy team, waivers, trades, a live draft, real-world MLB.
_OTHER_OBJECT = re.compile(
    r"\b(?:roster|waivers?|waiver wire|trades?|standings|my team|our team|bench|matchup|this week|free agents?|"
    r"draft (?:next|now|pick|room)|should i draft|my picks?|injur\w*|lineup card|start(?:ing)? lineup)\b", re.I)
_LETS_WORK = re.compile(r"^\s*(?:ok(?:ay)?[, ]+)?(?:let'?s|let us|i want to|i'd like to|can we|we'll|i'm going to)\s+"
                        r"(?:work on|look at|focus on|open|use|switch to|go to|talk about|review|go over)\b", re.I)
_QUESTION_LEAD = re.compile(
    r"^\s*(?:ok(?:ay)?[, ]+|so[, ]+|and[, ]+|now[, ]+)*(?:who|what|which|where|whose|how|is|are|do|does|did|"
    r"show|list|tell me|give me|read|remind me|display)\b", re.I)
_POLITE = re.compile(r"^\s*(?:ami[,:]?\s+)?(?:ok(?:ay)?[, ]+|so[, ]+|now[, ]+|and[, ]+|also[, ]+)*"
                     r"(?:please\s+|can you\s+|could you\s+|would you\s+|will you\s+|go ahead and\s+|i want you to\s+|"
                     r"i'd like you to\s+|let'?s\s+)*", re.I)

_EDIT_VERB = (r"(?:put|move|place|bump|raise|lower|push|shift|rank|make|set|add|include|insert|queue|pin|unpin|"
              r"remove|drop|delete|cut|take)")
_EDIT_START = re.compile(rf"^{_EDIT_VERB}\b", re.I)
_NOTE_REQUEST = re.compile(
    r"\b(?:add|write|save|put|leave|make|attach|record|include|jot|create|type)\s+(?:down\s+)?"
    r"(?:a|an|the|my|this|that|one)?\s*(?:short\s+|quick\s+|brief\s+|research\s+|player\s+|new\s+)?note\b"
    r"|\bnote\s+(?:on|for|to|about)\s+[A-Za-zÀ-ÿ]", re.I)

# Reads.
_READ_FIRST = re.compile(
    r"\b(?:who(?:'s| is| was)?|what(?:'s| is)?|which player(?:'s| is)?)\b[^?]*?\b(?:ranked\s+|listed\s+)?"
    r"(?:first|1st|#\s?1|number one|no\.?\s?1|at the top|on top|top (?:player|pick|spot|name|of))\b"
    r"|\b(?:my|the)\s+(?:#\s?1|number one|top)\s+(?:player|pick|guy|name|target)\b", re.I)
_READ_CONTENTS = re.compile(
    r"\b(?:what|which)\s+players\b|\bwho(?:'s| is| are)?\s+(?:currently\s+|now\s+|already\s+)?(?:in|on)\b"
    r"|\bwho\s+(?:do|did|have)\s+i\s+(?:currently\s+|now\s+|already\s+|got\s+)?(?:have|got|put|add(?:ed)?|queued|ranked|saved)"
    r"|\bwhat(?:'s| is| do i have)\s+(?:currently\s+|now\s+)?in\b|\bwho(?:'s| is| are)\s+(?:currently\s+)?(?:queued|ranked)\b"
    r"|\b(?:show|list|read|display|give me|remind me of)\b|\bwhat do i (?:currently )?have\b|\bhow many players\b"
    r"|\bwhat does\b.*\b(?:have|contain|look like)\b|\bwho do i currently have\b|\bwho(?:'s| is) there\b", re.I)
_READ_NOTES = re.compile(r"\bnotes?\b", re.I)
_RESEARCH_WORDS = re.compile(r"\b(?:research|findings?|priorit\w*|preferences?|categor\w*|approach|differ\w*|compare|"
                             r"overlap|positions?|fit|weakness\w*|should i|recommend|suggest|who else|add next|next target)\b",
                             re.I)
_PRONOUN = re.compile(r"\b(?:him|he|his|he's|her|she|she's|them|they|that player|this player|that guy|this guy)\b", re.I)
_YES = re.compile(r"^\s*(?:yes|yeah|yep|yup|correct|right|that's right|that one|exactly|sure|ok(?:ay)?)\b", re.I)
_NO = re.compile(r"^\s*(?:no|nope|neither|not that one|wrong)\b", re.I)
# A whole message that is only a yes / no (a pending "Did you mean …?" is answered by nothing else).
_YES_ONLY = re.compile(r"^\s*(?:yes|yeah|yep|yup|correct|right|that's right|that one|exactly|sure|ok(?:ay)?)"
                       r"(?:[\s,.!-]+(?:please|thanks|thank you|that one|go ahead|do it|it is|that's it|that's the one|"
                       r"yes|correct|exactly))*[\s.!]*$", re.I)
_NO_ONLY = re.compile(r"^\s*(?:no|nope|neither|not that one|wrong)(?:[\s,.!-]+(?:thanks|thank you|not that one))*"
                      r"[\s.!]*$", re.I)


@dataclass
class StrategyRequest:
    kind: str                         # "read" | "edit" | "confirm_name" | "unknown_strategy"
    strategy: dict[str, Any] | None
    how: str                          # "named" | "fuzzy" | "selected" | "conversation" | "only"
    typed: str = ""
    read: str = ""                    # "contents" | "first" | "notes" | "delegate"
    candidates: list[dict[str, Any]] = field(default_factory=list)


def _strategies(session: Mapping[str, Any]) -> tuple[list[dict[str, Any]] | None, str]:
    from ami_assistant.tools import strategy as ts

    rows, failure = ts._live(session, "get_my_strategy")
    if failure is not None:
        return None, str(failure.message or "")
    return rows or [], ""


def _selected_id(session: Mapping[str, Any]) -> str:
    from ami_assistant.tools import strategy as ts

    return str(ts._open_id(session) or "")


def _recent_strategy_talk(conv: Any) -> bool:
    turns = list(getattr(conv, "turns", []) or [])[-3:]
    return any(t.intent in STRATEGY_INTENTS for t in turns) or getattr(conv, "intent", "") == READ_INTENT


def _is_edit(q: str) -> bool:
    body = _POLITE.sub("", q.strip())
    if _QUESTION_LEAD.match(body) and not re.match(r"^\s*(?:can|could|would|will)\s+you\b", q.strip(), re.I):
        return False
    return bool(_EDIT_START.match(body) or _NOTE_REQUEST.search(q))


def classify(question: str, session: Mapping[str, Any], conv: Any, page: str) -> StrategyRequest | None:
    """Is this about a saved Draft Strategy, and which one? None = not a strategy request (other handlers run)."""
    q = str(question or "").strip()
    if not q or _GLOBAL.search(q):
        return None  # the Global Queue has its own reader and is never changed by AMI
    pending = getattr(conv, "pending_strategy", None) or {}
    if pending and (_YES_ONLY.match(q) or _NO_ONLY.match(q)):
        return StrategyRequest("confirm_name", None, "pending")

    named_cue = bool(_STRATEGY_WORD.search(q))
    edit = _is_edit(q)
    note_request = bool(_NOTE_REQUEST.search(q))
    selected = _selected_id(session)
    working = str(getattr(conv, "working_strategy_id", "") or "")
    if working and getattr(conv, "working_for", "") != selected:
        working = ""  # the editor switched strategies since: follow the new selection
    context_active = bool(selected or working) and (page == STRATEGY_PAGE or _recent_strategy_talk(conv))

    strategies: list[dict[str, Any]] | None = None
    match = NameMatch()
    # Cheap gate before any storage read: only questions that could be about a saved strategy go further.
    my_notes = bool(_READ_NOTES.search(q) and re.search(r"\b(?:my|i have|i've|did i|have i|i saved|i wrote)\b", q, re.I))
    could_be = (named_cue or _STRATEGY_QUEUE.search(q) or note_request
                or (context_active and (edit or _QUEUE_WORD.search(q) or _READ_FIRST.search(q)
                                        or _READ_CONTENTS.search(q) or my_notes)))
    if not could_be:
        return None
    strategies, _why = _strategies(session)
    if strategies is None:
        # Not available to this account (Free plan / signed out): the existing handlers say why.
        return None
    if not strategies and (note_request or (edit and (named_cue or _QUEUE_WORD.search(q)))):
        # A note / ranking request with no saved strategy: say that, never the waiver/roster wording (cloud QA
        # 2026-12-08: "Add a note … because he's balanced" with no strategies answered "I can't add a waiver player").
        return StrategyRequest("no_strategies", None, "")
    live_ids = {str(s.get("id")) for s in strategies}
    from ami_assistant.tools import strategy as ts

    selected = str(ts._open_id(session, strategies) or "")  # a deleted selection falls back to the editor's strategy
    if selected and selected not in live_ids:
        return None  # the open strategy was deleted elsewhere or never saved: the existing reader labels that
    # While coaching, its own follow-ups ("add the top five", "show me more candidates", "status") stay with it.
    if re.search(r"\b(?:candidates|top (?:\d+|two|three|four|five|ten)|show (?:me )?more|status|coaching|goal)\b", q, re.I):
        try:
            from ami_assistant.strategy_coach import load_coach

            if load_coach(session) is not None:  # type: ignore[arg-type]
                return None
        except Exception:
            pass
    match = match_strategy_name(q, strategies)
    if match.strategy is None and named_cue:
        from ami_assistant.strategy_router import strategy_name_hint

        if strategy_name_hint(q):
            return None  # a name that matches none of the user's strategies: the existing reader says so
    if match.ambiguous:
        return StrategyRequest("confirm_name", None, "ambiguous", typed=match.typed, candidates=match.ambiguous)
    if match.strategy is not None and not match.sure:
        # A near miss next to "strategy / queue": ask, unless it's the selected strategy and only a read.
        if not (str(match.strategy.get("id")) in (selected, working) and not edit):
            return StrategyRequest("confirm_name", match.strategy, "fuzzy", typed=match.typed)

    by_id = {str(s.get("id")): s for s in strategies}
    if match.strategy is not None:
        exact = fold(match.typed) == " ".join(_name_tokens(match.strategy.get("name")))
        strategy, how = match.strategy, ("named" if exact else "fuzzy")
    elif working in by_id:
        strategy, how = by_id[working], "conversation"
    elif selected in by_id:
        strategy, how = by_id[selected], "selected"
    elif len(strategies) == 1:
        strategy, how = strategies[0], "only"
    else:
        strategy, how = None, ""

    generic = bool(_GENERIC_STRATEGY.search(q) or _STRATEGY_QUEUE.search(q))
    explicit = match.strategy is not None or generic
    if _OTHER_OBJECT.search(q) and not explicit:
        return None  # "Which players are on my team?" is the official roster, not a strategy
    if not explicit and not context_active and not (note_request and strategy is not None and how == "selected"):
        return None
    if _LETS_WORK.search(q) and not explicit:
        return None  # "Let's look at Francisco Lindor" is player research, not the strategy
    if strategy is None:
        # No selection and no name: the existing handlers ask which one (or use the strategy being coached).
        return None

    if edit:
        return StrategyRequest("edit", strategy, how, typed=match.typed)
    if _LETS_WORK.search(q):
        return StrategyRequest("read", strategy, how, typed=match.typed, read="contents")
    if _READ_NOTES.search(q):
        # The existing reader quotes notes exactly and finds them in the user's other strategies too.
        return StrategyRequest("read", strategy, how, typed=match.typed, read="delegate")
    if _READ_FIRST.search(q):
        return StrategyRequest("read", strategy, how, typed=match.typed, read="first")
    if _READ_CONTENTS.search(q) and not _RESEARCH_WORDS.search(q) and not (
            _mentions_player_only(q) and not explicit):
        return StrategyRequest("read", strategy, how, typed=match.typed, read="contents")
    if explicit and how in ("named", "fuzzy"):
        # Other questions about a named strategy (rank of a player, priorities, research, fit): the existing
        # readers answer them once the strategy's exact name is in the question.
        return StrategyRequest("read", strategy, how, typed=match.typed, read="delegate")
    return None


def _existing_proposal_ok(session: MutableMapping[str, Any], question: str, dataset: Any) -> bool:
    """Would the existing single-change handlers already build a proposal for this request? (Read-only dry run on
    a copy of the session.) They handle "Make Judge, Soto and Schwarber my top three", unknown players, notes
    "to X that …" and more, so a one-change request goes to them when they understand it."""
    from ami_assistant import strategy_proposals as sp

    trial = dict(session.items()) if hasattr(session, "items") else {}
    trial.pop(sp.PROPOSAL_KEY, None)
    try:
        answer = sp.handle_save_request(trial, question, dataset=dataset)
    except Exception:
        return False
    p = sp.Proposal.from_dict(trial.get(sp.PROPOSAL_KEY))
    if p is None:
        # Recognised but refused ("Nobody Atall isn't in this strategy"): that plain answer stands.
        low = str(answer or "").lower()
        return answer is not None and not any(s in low for s in (
            "couldn't tell which change", "don't have a saved strategy", "couldn't find", "which strategy"))
    if p.kind == sp.QUEUE:
        if any(op.get("op") == "add" and not op.get("verified") for op in p.ops):
            return False  # e.g. "Put Lindor first in my strategy" read as adding a player called "Lindor first"
        if (_TO_TOP.search(question) or _TO_RANK.search(question)) and not any(
                op.get("op") == "move" or (op.get("op") == "add" and op.get("index") is not None) for op in p.ops):
            return False  # asked for a position the proposal ignores
    if p.kind == sp.NOTE:
        # The player the existing handler chose must be one the request names (2026-12-08: "Say" → Lou Say).
        return bool(p.player) and (fold(p.player) in fold(question) or
                                   fold(p.player).split(" ")[-1] in fold(question).split())
    return p.kind in (sp.QUEUE, sp.FINDING, sp.OBSERVATION, sp.CATEGORIES, sp.APPROACH, sp.POSITIONS,
                      sp.ROUND_TARGET, sp.CREATE)


def _op_families(question: str) -> set[str]:
    q = question.lower()
    fam = set()
    if _NOTE_REQUEST.search(question):
        fam.add("note")
    if re.search(r"\bunpin\b|\bpin\b", q):
        fam.add("pin")
    if re.search(r"\b(?:put|move|place|bump|raise|lower|push|shift|rank|make|set)\b", q) and not re.search(
            r"\b(?:put|make|set)\s+(?:a|an|the)?\s*note\b", q):
        fam.add("move")
    if re.search(r"\b(?:add|include|insert)\b(?!\s+(?:a|an|the|my)?\s*note)|^\s*(?:please\s+)?queue\b", q):
        fam.add("add")
    if re.search(r"\b(?:remove|drop|delete|cut|take)\b", q):
        fam.add("remove")
    return fam


def _mentions_player_only(q: str) -> bool:
    """"Show me Lindor's stats" names a player and no queue/strategy object: research, not the queue."""
    return bool(re.search(r"\b(?:stats?|numbers|career|season|seasons|trend|compare|profile)\b", q, re.I))


# --- reading -------------------------------------------------------------------------------------------------


def _working_copy(session: Mapping[str, Any], strategy: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    """The strategy as the user sees it now (their open working copy when it has unsaved edits)."""
    import draft_strategy_work as work

    recs = session.get(work.WORK_KEY) if isinstance(session.get(work.WORK_KEY), dict) else {}
    rec = recs.get(str(strategy.get("id"))) if isinstance(recs, dict) else None
    if isinstance(rec, dict) and isinstance(rec.get("strategy"), dict) and rec.get("dirty"):
        return rec["strategy"], True
    return strategy, False


def _team(dataset: Any, name: str) -> str:
    """The player's team in the latest season the app's data has for him (e.g. "Cleveland Guardians")."""
    if dataset is None:
        return ""
    try:
        from ami_assistant.players import RESOLVED, resolve_player

        res = resolve_player(dataset, name)
        if res.status != RESOLVED or res.player is None:
            return ""
        rows = dataset.player_rows(res.player.player_id) if hasattr(dataset, "player_rows") else None
        if rows is None or len(rows) == 0:
            return ""
        last = rows.sort_values("yearID").iloc[-1]
        team = str(last.get("primaryTeamName") or "").strip()
        return team if team and team.lower() != "nan" else ""
    except Exception:
        return ""


def _interpretation(req: StrategyRequest, name: str) -> str:
    if req.how == "fuzzy" and req.typed:
        return f"_I took “{req.typed}” as your strategy **{name}**._\n\n"
    return ""


def _entry_line(e: dict[str, Any], dataset: Any) -> str:
    bits = [f"**{e['name']}**"]
    if e.get("position"):
        bits.append(e["position"])
    team = _team(dataset, e["name"])
    if team:
        bits.append(team)
    line = " — ".join(bits) + (" 📌 pinned" if e.get("pinned") else "")
    if e.get("note"):
        line += f"\n   _Note:_ “{e['note']}”"
    return line


def answer_read(session: Mapping[str, Any], req: StrategyRequest, question: str, dataset: Any) -> str:
    from ami_assistant.tools.strategy import _entries, _unqueued_notes, find_entry

    strategy, unsaved = _working_copy(session, req.strategy or {})
    name = clean_text((req.strategy or {}).get("name"), 60)
    entries = _entries(strategy)
    lead = _interpretation(req, name)
    tag = " _(includes your unsaved edits — press **Save strategy** in Draft Strategy to keep them)_" if unsaved else ""
    if req.read == "first":
        if not entries:
            return lead + f"**{name}** has no players in its ranked queue yet, so nobody is ranked first."
        e = entries[0]
        return lead + f"Ranked **#1** in **{name}**: " + _entry_line(e, dataset) + tag
    if req.read == "notes":
        subject = ""
        if dataset is not None:
            from ami_assistant.players import RESOLVED, find_player_mentions

            named = [m.resolution.player.name for m in find_player_mentions(dataset, question)
                     if m.resolution.status == RESOLVED and m.resolution.player is not None]
            subject = named[0] if named else ""
        notes = [(e["name"], e["note"]) for e in entries if e.get("note")]
        notes += [(n["name"], n["note"]) for n in _unqueued_notes(strategy)]
        if subject:
            hit = find_entry(subject, [{"name": n, "note": t} for n, t in notes])
            if hit is None:
                return lead + f"You haven't saved a note on **{subject}** in **{name}**."
            return lead + f"Your note on **{hit['name']}** in **{name}**: “{hit['note']}”" + tag
        if not notes:
            return lead + f"You haven't saved any player notes in **{name}** yet."
        return lead + f"**{name}** — player notes:\n" + "\n".join(f"- **{n}**: “{t}”" for n, t in notes) + tag
    # contents
    if not entries:
        return lead + f"**{name}** — current ranked queue: **no players yet.**" + tag
    head = f"**{name}** — current ranked queue ({len(entries)} player{'s' if len(entries) != 1 else ''}):"
    lines = [f"{e['rank']}. " + _entry_line(e, dataset) for e in entries[:25]]
    more = f"\n…and {len(entries) - 25} more." if len(entries) > 25 else ""
    return lead + head + "\n" + "\n".join(lines) + more + tag


# --- editing -------------------------------------------------------------------------------------------------

# The note: what to write (the user's own words) and, optionally, whom it is about.
_NOTE_TEXT = re.compile(
    r"(?:\bsaying\b|\bthat says\b|\bwhich says\b|\bto say\b|\bthat reads\b|\breading\b|\bstating\b|\bexplaining\b|"
    r"\bwith the text\b|[:—–]|(?:^|[.!?;]\s*|,\s*|\band\s+)(?:say|write|it should say|have it say|mention|explain)\b)"
    r"\s*(?:that\s+)?(?P<text>.+)$", re.I | re.S)
_NOTE_ABOUT_THAT = re.compile(r"^\s*(?:to|for|on|about)\s+(?:the\s+player\s+)?(?P<who>[^.,;]+?)\s+that\s+(?P<text>.+)$",
                              re.I | re.S)
_NEEDS_REASON = re.compile(r"^\s*(?:why|the reason|my reason|the reasons?)\b(?!.*\bbecause\b)", re.I)
_STRATEGY_PHRASE = re.compile(
    r"\s*\b(?:in|to|into|on|onto|for|of|within|from|off|under)\s+(?:my|the|this|our)\s+(?:[\w'’&+.-]+\s+){0,6}?"
    r"(?:draft\s+)?(?:strategy|plan|queue|ranked queue|list|rankings)(?:'s)?(?:\s+(?:queue|list))?\b", re.I)
_CLAUSE_SPLIT = re.compile(
    rf"\s*(?:,|;|\.(?:\s|$)|\band\b|\bthen\b)\s*(?=(?:and\s+|then\s+|also\s+|please\s+)*{_EDIT_VERB}\b)", re.I)
_TRAIL = re.compile(r"\s*(?:\btoo\b|\bas well\b|\balso\b|\bplease\b|\bfor me\b|\bnow\b)\s*[.!?]*\s*$", re.I)
_TO_TOP = re.compile(r"\b(?:first|1st|#\s?1|number one|no\.?\s?1|(?:at|to|on)\s+(?:the\s+)?top|on top|top spot)\b", re.I)
_TO_RANK = re.compile(r"\b(?:at|to)\s+(?:#\s?|number\s+|rank\s+|no\.?\s?)?(?P<n>\d{1,3})(?:st|nd|rd|th)?\b"
                      r"|\b(?P<w>second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|2nd|3rd|4th|5th)\b", re.I)
_ORD = {"second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6, "seventh": 7, "eighth": 8, "ninth": 9,
        "tenth": 10, "2nd": 2, "3rd": 3, "4th": 4, "5th": 5}


@dataclass
class EditPlan:
    ops: list[dict[str, Any]] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    players: list[str] = field(default_factory=list)   # players the request is about, in order
    note_needs_reason: str = ""                         # player whose note needs the user's reason


def _resolve_player(dataset: Any, text: str, entries: list[dict[str, Any]]) -> str:
    """A typed name → the strategy's own entry first (accent-insensitive), else the app's player data."""
    t = clean_text(text, 80).strip(" .,'\"“”")
    if not t:
        return ""
    from ami_assistant.tools.strategy import find_entry

    hit = find_entry(t, entries, t)
    if hit is not None:
        return hit["name"]
    if dataset is not None:
        from ami_assistant.players import RESOLVED, find_player_mentions, resolve_player

        res = resolve_player(dataset, t)
        if res.status == RESOLVED and res.player is not None:
            return res.player.name
        found = [m.resolution.player.name for m in find_player_mentions(dataset, t)
                 if m.resolution.status == RESOLVED and m.resolution.player is not None]
        if len(found) == 1:
            return found[0]
    return ""


def _position_of(dataset: Any, name: str) -> str:
    """The player's primary position in the app's data (so an added entry shows it like the editor's adds)."""
    if dataset is None:
        return ""
    try:
        from ami_assistant.players import RESOLVED, resolve_player

        res = resolve_player(dataset, name)
        if res.status == RESOLVED and res.player is not None:
            pos = str(dataset.players.loc[res.player.player_id, "position"] or "")
            return "" if pos.lower() == "nan" else pos[:20]
    except Exception:
        pass
    return ""


def _mentions(dataset: Any, text: str, entries: list[dict[str, Any]]) -> list[str]:
    """Players named in ``text``: queued entries (accent-insensitive full or unique last name), then the data."""
    out: list[str] = []
    folded = f" {fold(text)} "
    for e in entries:
        full = fold(e.get("name"))
        if full and f" {full} " in folded:
            out.append(e["name"])
    if dataset is not None:
        from ami_assistant.players import RESOLVED, find_player_mentions

        for m in find_player_mentions(dataset, text):
            if m.resolution.status == RESOLVED and m.resolution.player is not None:
                name = m.resolution.player.name
                queued = next((e["name"] for e in entries if fold(e.get("name")) == fold(name)), "")
                name = queued or name
                if name not in out:
                    out.append(name)
    return out


def _split_note(question: str) -> tuple[str, str, str]:
    """(question without the note part, note text, the note's own "about" words)."""
    m = _NOTE_REQUEST.search(question)
    if not m:
        return question, "", ""
    before, rest = question[:m.start()], question[m.end():]
    about, text = rest, ""
    tm = _NOTE_TEXT.search(rest)
    if tm:
        about, text = rest[:tm.start()], tm.group("text")
    else:
        am = _NOTE_ABOUT_THAT.match(rest)
        if am:
            about, text = am.group("who"), am.group("text")
    text = _STRATEGY_PHRASE.sub("", text) if len(_STRATEGY_PHRASE.sub("", text).strip()) > 3 else text
    text = text.strip().strip(" .\"“”'")
    if text:
        text = text[0].upper() + text[1:]
        if not text.endswith((".", "!", "?")):
            text += "."
    return before.rstrip(" ,;") or "", text, about


def _clauses(text: str) -> list[str]:
    out = []
    for part in _CLAUSE_SPLIT.split(text or ""):
        part = _POLITE.sub("", part.strip(" ,;."))
        part = re.sub(r"^(?:and|then|also)\s+", "", part, flags=re.I)
        part = _TRAIL.sub("", part).strip(" ,;.")
        if part and _EDIT_START.match(part):
            out.append(part)
    return out


# Words a clause may contain besides a player: what's left after removing them is an unrecognised name.
_FILLER = re.compile(
    r"\b(?:to|at|in|on|my|the|a|an|as|of|for|from|and|then|also|too|please|now|again|it|this|that|one|player|"
    r"strategy|queue|list|draft|rank(?:ed|ing)?|place|spot|position|top|first|second|third|fourth|fifth|last|"
    r"bottom|number|no|\d+(?:st|nd|rd|th)?|up|down|higher|lower|above|below|very|right|just|back|there|here|"
    r"pin(?:ned)?|unpin|notes?|saying|say|says|with|write|add|put|move|make|remove|drop|cut|include|insert)\b",
    re.I)


def unresolved_name(clause: str) -> str:
    """The words left once fillers, pronouns and the strategy phrase are removed: a name the data doesn't know
    ("Zqxv Plorkington"), or ''."""
    rest = _STRATEGY_PHRASE.sub(" ", str(clause or ""))
    rest = _FILLER.sub(" ", _PRONOUN.sub(" ", rest))
    rest = re.sub(r"[^\w'’.-]+", " ", rest).strip(" .-'’#")
    rest = re.sub(r"\s+", " ", rest)
    return rest if len(rest) >= 3 else ""


def _subject_from(clause: str, dataset: Any, entries: list[dict[str, Any]], current: str) -> list[str]:
    names = _mentions(dataset, clause, entries)
    if names:
        return names
    # The player under discussion only for "him" / "it" / a bare verb — never in place of a name the data doesn't
    # know (review 2026-12-08: "Add Zqxv Plorkington" proposed the last-discussed player).
    if _PRONOUN.search(clause) or re.match(rf"^{_EDIT_VERB}\s*(?:it\b|$)", clause, re.I):
        return [current] if current else []
    if current and not unresolved_name(clause):
        return [current]
    return []


def _who_problem(text: str, default: str) -> str:
    unknown = unresolved_name(text)
    return (f"I couldn't find “{clean_text(unknown, 40)}” in the app's player data — check the spelling, or name "
            "the player another way. Nothing was changed for that part." if unknown else default)


def plan_edits(question: str, strategy: dict[str, Any], dataset: Any, focus: str,
               reasons: Mapping[str, str] | None = None, *, typed_name: str = "", original: str = "") -> EditPlan:
    """Every change the request asks for, previewed in order on a copy (nothing stored).

    ``question`` may have references resolved ("him" → a name); the note's words come from ``original`` — the
    user's own text — so a note is saved exactly as they said it."""
    from ami_assistant import strategy_ranking as sr
    from ami_assistant.tools.strategy import _entries

    plan = EditPlan()
    sim = copy.deepcopy(strategy)
    body, note_text, note_about = _split_note(question)
    if original and original != question:
        _b, own_text, _a = _split_note(original)
        note_text = own_text or note_text
    if typed_name:
        body = replace_typed(body, typed_name, " ")
    body = _STRATEGY_PHRASE.sub(" ", body)
    current = focus

    def entries() -> list[dict[str, Any]]:
        return _entries(sim)

    def queued(name: str) -> bool:
        return any(fold(e["name"]) == fold(name) for e in entries())

    def run(op: dict[str, Any]) -> bool:
        nonlocal sim
        try:
            sim = sr.apply_ops(sim, [op])
        except Exception as exc:  # StrategyError: e.g. queue full, already present
            plan.problems.append(str(exc))
            return False
        plan.ops.append(op)
        return True

    for clause in _clauses(body):
        low = clause.lower()
        verb = re.match(rf"^{_EDIT_VERB}", low).group(0)
        rest = clause[len(verb):]
        if verb in ("pin", "unpin"):
            who = _subject_from(rest, dataset, entries(), current)
            for name in who:
                current = name
                if verb == "pin" and not queued(name):
                    run({"op": "add", "name": name, "index": None, "verified": True,
                         "position": _position_of(dataset, name)})
                if verb == "unpin" and not queued(name):
                    plan.problems.append(f"{name} isn't in this strategy.")
                    continue
                run({"op": verb, "name": name})
                plan.players.append(name)
            if not who:
                plan.problems.append(_who_problem(rest, "Who should I pin? Name the player."))
            continue
        if verb in ("remove", "drop", "delete", "cut", "take"):
            who = _subject_from(re.sub(r"\b(?:off|out)\b", " ", rest), dataset, entries(), current)
            for name in who:
                current = name
                if not queued(name):
                    plan.problems.append(f"{name} isn't in this strategy.")
                    continue
                run({"op": "remove", "name": name})
                plan.players.append(name)
            continue
        # Relative moves ("above Elly", "up 2", "higher", "below Soto"): the ranking parser does those.
        rel = re.search(r"\b(?:above|below|ahead of|behind|before|after|up|down|higher|lower)\b", rest, re.I)
        top = _TO_TOP.search(rest)
        rank = _TO_RANK.search(rest)
        if rel and not top and not rank:
            who_text = rest[:rel.start()]
            names = _subject_from(who_text, dataset, entries(), current)
            if not names:
                plan.problems.append(_who_problem(who_text, "Which player should I move?"))
                continue
            name = names[0]
            current = name
            if not queued(name):
                plan.problems.append(f"{name} isn't in this strategy — say “add {name}” first.")
                continue
            target_text = rest[rel.start():]
            for other in _mentions(dataset, target_text, entries()):
                target_text = re.sub(re.escape(other), other, target_text, flags=re.I)
            ops, problems = sr.parse_ops(f"Move {name} {target_text.strip()}", entries(), dataset)
            plan.problems.extend(problems)
            for op in ops:
                run(op)
            plan.players.append(name)
            continue
        position = 0 if top else (int(rank.group("n")) - 1 if rank and rank.group("n") else
                                  (_ORD.get((rank.group("w") or "").lower(), 0) - 1 if rank else None))
        who_text = rest
        for pat in (_TO_TOP, _TO_RANK):
            who_text = pat.sub(" ", who_text)
        who_text = re.sub(r"\b(?:to|at|in|on|my|the|as|of|rank(?:ed)?|place|spot|position)\b", " ", who_text, flags=re.I)
        names = _subject_from(who_text, dataset, entries(), current)
        if not names:
            plan.problems.append(_who_problem(who_text, "Which player do you mean? Name him, or ask about him first."))
            continue
        for i, name in enumerate(names):
            current = name
            at = None if position is None else position + i
            if queued(name):
                if at is None:
                    if verb in ("add", "include", "insert", "queue"):
                        rank_now = next(e["rank"] for e in entries() if fold(e["name"]) == fold(name))
                        plan.problems.append(f"{name} is already in this strategy (#{rank_now}) — not added twice.")
                    continue
                run({"op": "move", "name": next(e["name"] for e in entries() if fold(e["name"]) == fold(name)),
                     "to": at})
            else:
                verified = bool(_resolve_player(dataset, name, []) or not dataset)
                run({"op": "add", "name": name, "index": at, "verified": verified,
                     "position": _position_of(dataset, name)})
            plan.players.append(name)

    if note_text or _NOTE_REQUEST.search(question):
        about = _mentions(dataset, note_about, entries()) if note_about.strip() else []
        if not about and note_about.strip() and not _PRONOUN.search(note_about):
            guess = _resolve_player(dataset, re.sub(r"^\s*(?:to|for|on|about)\s+(?:the\s+player\s+)?", "",
                                                    _STRATEGY_PHRASE.sub(" ", note_about), flags=re.I), entries())
            about = [guess] if guess else []
        unknown_about = "" if about else unresolved_name(re.sub(r"^\s*(?:to|for|on|about)\s+", "", note_about))
        who = about[0] if about else ("" if unknown_about else (plan.players[-1] if plan.players else current))
        if unknown_about:
            plan.problems.append(_who_problem(note_about, ""))
        elif not who:
            plan.problems.append("Which player is the note about? Name him, or ask about him first.")
        elif not note_text or _NEEDS_REASON.match(note_text):
            remembered = (reasons or {}).get(fold(who), "")
            if remembered:
                note_text = remembered
            else:
                plan.note_needs_reason = who
        import draft_strategy_v2 as v2

        same = who and note_text and note_text[:500].strip() in {n["text"] for n in v2.notes_of(sim, who)}
        if same:
            plan.problems.append(f"{who} already has that note.")
        elif who and note_text and not plan.note_needs_reason:
            run({"op": "note", "name": who, "text": note_text[:500]})
            if who not in plan.players:
                plan.players.append(who)
    plan.players = list(dict.fromkeys(plan.players))
    return plan


def describe_ops(ops: list[dict[str, Any]], before: dict[str, Any]) -> list[str]:
    import draft_strategy_v2 as v2

    lines = []
    for op in ops:
        kind, name = op.get("op"), op.get("name")
        if kind == "add":
            where = "at the end" if op.get("index") is None else f"at rank #{int(op['index']) + 1}"
            lines.append(f"Add **{name}** to the ranked queue {where}")
        elif kind == "move":
            lines.append(f"Move **{name}** to rank **#{int(op.get('to') or 0) + 1}**")
        elif kind == "pin":
            lines.append(f"Pin **{name}**")
        elif kind == "unpin":
            lines.append(f"Unpin **{name}**")
        elif kind == "remove":
            lines.append(f"Remove **{name}** from the ranked queue")
        elif kind == "note":
            kept = len(v2.notes_of(before, name))
            also = " (your earlier note stays)" if kept == 1 else f" (your {kept} earlier notes stay)" if kept else ""
            lines.append(f"Add the note on **{name}**, in your words: “{op['text']}”{also}")
    return lines


def build_edit_proposal(session: MutableMapping[str, Any], req: StrategyRequest, question: str, dataset: Any,
                        conv: Any, original: str = "") -> str:
    """One pending proposal for every requested change, or a question back. Never writes."""
    from ami_assistant import strategy_proposals as sp
    from ami_assistant import strategy_ranking as sr
    from ami_assistant.references import _subject

    chosen = req.strategy or {}
    s, _unsaved = _working_copy(session, sp._working_strategy(session, chosen))
    name, sid = clean_text(chosen.get("name"), 60), str(chosen.get("id"))
    focus = _subject(conv, (), "") if conv is not None else ""
    plan = plan_edits(question, s, dataset, focus, getattr(conv, "reasons", {}) or {}, typed_name=req.typed,
                      original=original)
    for who in plan.players[:1]:
        remember_reason(conv, original or question, who)
    lead = _interpretation(req, name)
    if not plan.ops:
        session.pop(sp.PROPOSAL_KEY, None)
        if plan.note_needs_reason:
            return lead + (f"What should the note on **{plan.note_needs_reason}** say? Tell me your reason (for "
                           f"example “because he's a well-balanced player”) and I'll prepare it for **{name}**. "
                           "I won't invent a reason or add statistics you didn't ask for.")
        why = " ".join(dict.fromkeys(plan.problems)) or "I couldn't tell which change to make."
        return lead + f"{why} Nothing in **{name}** was changed."
    queue_ops = [op for op in plan.ops if op["op"] != "note"]
    lines, err = sr.preview(s, queue_ops) if queue_ops else ([], "")
    if err:
        session.pop(sp.PROPOSAL_KEY, None)
        return lead + f"{err} Nothing in **{name}** was changed."
    strategies, _ = sp._strategies(session)
    p = sp.Proposal(id=uuid.uuid4().hex[:12], kind=sp.QUEUE, strategy_id=sid, strategy_name=name,
                    base_revision=chosen.get("revision"), created_at=time.time(),
                    candidates=sp._candidates(strategies or [], sid), ops=plan.ops, preview=lines,
                    problems=list(dict.fromkeys(plan.problems)),
                    player=plan.players[0] if len(plan.players) == 1 else "",
                    text="; ".join(f"{op['op']} {op['name']}" for op in plan.ops))
    if plan.note_needs_reason:
        p.problems.append(f"No note yet: tell me your reason for {plan.note_needs_reason} and I'll add it.")
    session[sp.PROPOSAL_KEY] = p.to_dict()
    session.pop(sp.RESULT_KEY, None)
    return lead + describe_strategy_edit(p, s)


def describe_strategy_edit(p: Any, before: dict[str, Any]) -> str:
    changes = describe_ops(list(p.ops), before)
    who = f"\n**Player:** {p.player}" if p.player else ""
    text = (f"**Proposed change to your saved strategy — nothing is saved yet.**\n\n**Strategy:** {p.strategy_name}"
            f"{who}\n\n**Proposed changes:**\n" + "\n".join(f"- {c}" for c in changes))
    queue_lines = [ln for ln in p.preview if not ln.endswith(" players")]
    if queue_lines and any(op.get("op") != "note" for op in p.ops):
        text += "\n\n**Ranked queue after the change:**\n" + "\n".join(f"- {ln}" for ln in queue_lines[:8])
    if p.problems:
        text += "\n\n_Not included:_ " + " ".join(p.problems)
    text += (f"\n\nPress **Save to {p.strategy_name}** to apply these together, or **Dismiss**. Your Global Queue, "
             "league rosters, waivers, trades and drafts are not changed.")
    return text


# --- conversation bookkeeping ----------------------------------------------------------------------------------

_BECAUSE = re.compile(r"\b(?:because|since|as)\b\s+(?P<why>.+)$", re.I)


def remember_reason(conv: Any, question: str, player: str) -> None:
    """A reason the user stated for a player ("I picked him because he's balanced"), kept for this conversation."""
    if not player:
        return
    _b, note_text, _a = _split_note(question)
    if note_text and not _NEEDS_REASON.match(note_text):
        reasons = dict(getattr(conv, "reasons", {}) or {})
        reasons[fold(player)] = note_text
        conv.reasons = dict(list(reasons.items())[-10:])


def handle(question: str, session: MutableMapping[str, Any] | None, conv: Any, page: str, dataset: Any,
           *, original: str = "") -> tuple[str, str, str] | None:
    """(answer, intent, rewritten question for delegation) for a strategy request, or None.

    When the third item is set, the caller re-asks that question (the strategy named exactly) through the
    normal pipeline — used for reads the existing strategy readers already answer well."""
    if session is None:
        return None
    req = classify(question, session, conv, page)
    if req is None:
        if getattr(conv, "pending_strategy", None):
            conv.pending_strategy = {}  # an unrelated question ends the "Did you mean …?" (review 2026-12-08)
        return None
    selected = _selected_id(session)
    if req.kind == "confirm_name":
        pending = dict(getattr(conv, "pending_strategy", None) or {})
        if req.how == "pending":
            conv.pending_strategy = {}
            if _NO.match(question):
                return ("OK — which strategy did you mean? Say its name, or pick it in Draft Strategy.", CLARIFY_INTENT,
                        "")
            strategies, _ = _strategies(session)
            hit = next((s for s in strategies or [] if str(s.get("id")) == pending.get("id")), None)
            if hit is None:
                return ("That strategy is no longer one of yours. Nothing was changed.", CLARIFY_INTENT, "")
            conv.working_strategy_id, conv.working_strategy, conv.working_for = str(hit["id"]), clean_text(
                hit.get("name"), 60), selected
            original = str(pending.get("question") or "")
            if original:
                again = replace_typed(original, str(pending.get("typed") or ""), conv.working_strategy) \
                    if pending.get("typed") else original
                if pending.get("typed") and fold(again) == fold(original):
                    # Couldn't place the name in the original words: name the strategy explicitly instead of
                    # asking the same question again.
                    again = original.rstrip(" ?.!") + f" in my {conv.working_strategy} strategy"
                return ("", "rerun", again)
            return (f"OK — we're working on **{conv.working_strategy}**.", READ_INTENT, "")
        if req.strategy is not None:
            nm = clean_text(req.strategy.get("name"), 60)
            conv.pending_strategy = {"id": str(req.strategy.get("id")), "name": nm, "typed": req.typed,
                                     "question": str(question)[:500]}
            return (f"Did you mean your **{nm}** strategy? Say **yes** to continue with it, or tell me the strategy's "
                    "name. Nothing has been changed.", CLARIFY_INTENT, "")
        names = ", ".join(f"**{clean_text(s.get('name'), 60)}**" for s in req.candidates)
        return (f"Which strategy do you mean: {names}? Nothing has been changed.", CLARIFY_INTENT, "")
    if req.kind == "no_strategies":
        return ("You don't have a saved Draft Strategy yet, so there's nowhere to keep that note or ranking. Create one "
                "on **Draft Strategy · PRO** (start empty or from your Global Queue), then ask again — I'll show the "
                "change for you to confirm before anything is saved.", READ_INTENT, "")
    if req.kind == "unknown_strategy":
        names = "; ".join(f"**{clean_text(s.get('name'), 60)}**" for s in req.candidates) or "none yet"
        return (f"I couldn't find a saved strategy by that name. Your strategies: {names}.", READ_INTENT, "")

    name = clean_text((req.strategy or {}).get("name"), 60)
    sid = str((req.strategy or {}).get("id"))
    # Keep the strategy for the rest of the conversation once it is named (or confirmed).
    if req.how in ("named", "fuzzy"):
        conv.working_strategy_id, conv.working_strategy, conv.working_for = sid, name, selected
    conv.pending_strategy = {}
    if req.kind == "read":
        if req.read == "delegate":
            rewritten = question
            if req.typed:
                rewritten = replace_typed(fold_safe(question), req.typed, name)
            if not re.search(rf"\bmy\s+{re.escape(name)}\s+strategy\b", rewritten, re.I):
                rewritten = re.sub(rf"\b(?:the|my|this)?\s*{re.escape(name)}\s+(?:draft\s+)?strategy\b",
                                   lambda _m: f"my {name} strategy", rewritten, flags=re.I)
            if not re.search(rf"\bmy\s+{re.escape(name)}\s+strategy\b", rewritten, re.I):
                # "What notes do I have about Jose Ramirez?" names no strategy; the existing reader needs one
                # (cloud QA 2026-12-08: after a reload it answered with his career profile).
                rewritten = rewritten.rstrip(" ?.!") + f" in my {name} strategy?"
            return ("", "delegate", rewritten)
        text = answer_read(session, req, question, dataset)
        return (text, READ_INTENT, "")
    # One kind of change that the existing handlers already understand: let them build it (same wording the user
    # knows; "Make Judge, Soto and Schwarber my top three"; unknown players reported). Combined requests ("put him
    # first, pin him and add a note") and the phrasings they missed are built here as one proposal.
    families = _op_families(original or question)
    if "note" in families:
        about = _mentions(dataset, question, [])
        if about:
            remember_reason(conv, original or question, about[0])
    if len(families) <= 1:
        trial_q = question
        if req.typed and req.how == "fuzzy":
            trial_q = replace_typed(trial_q, req.typed, name)
        from ami_assistant.engine import _GLOBAL as _G, _MY_QUEUE

        dry = trial_q
        if _MY_QUEUE.search(dry) and not _G.search(dry):
            dry = _MY_QUEUE.sub(lambda _m: f"in my {name} strategy", dry, count=1)
        # The existing handlers use the strategy named in the text, else the selected one: hand them the request only
        # when that is this strategy, and hand them exactly the text that was checked (review 2026-12-08: "Add Soto
        # to my queue" went to the selected strategy while the conversation was about another one).
        names_it = fold(name) in fold(dry)
        if (sid == selected or names_it) and _existing_proposal_ok(session, dry, dataset):
            # Same strategy as selected: the original words (the engine adds its "“my queue” as …" explanation).
            return ("", "delegate", trial_q if sid == selected else dry)
    text = build_edit_proposal(session, req, question, dataset, conv, original=original)
    return (text, EDIT_INTENT, "")


def replace_typed(text: str, typed: str, replacement: str) -> str:
    """Replace the span of ``text`` whose words fold to ``typed`` ("spd-dmns", "Good Balance  Line-up") with
    ``replacement``; ``text`` unchanged when not found. No regex replacement string (a name with "\\" is safe)."""
    want = fold(typed).split()
    if not want:
        return text
    toks = [(m.start(), m.end(), fold(m.group(0))) for m in re.finditer(r"[\w'’]+", str(text or ""))]
    toks = [(a, b, f) for a, b, f in toks if f]
    n = len(want)
    for i in range(len(toks) - n + 1):
        if [t[2] for t in toks[i:i + n]] == want:
            return text[:toks[i][0]] + replacement + text[toks[i + n - 1][1]:]
    return text


def fold_safe(text: str) -> str:
    """The question with accents kept but typographic quotes normalised (for name substitution)."""
    return str(text or "").replace("’", "'")


def followups(intent: str, session: Mapping[str, Any], conv: Any) -> list[str]:
    """Next questions that keep working on the same strategy."""
    if intent == EDIT_INTENT:
        return ["Show my queue now", "Who else should I add?"]
    if intent == READ_INTENT:
        focus = (getattr(conv, "discussed", []) or [""])[0]
        out = ["Who else should I add?", "What weaknesses does my strategy have?"]
        if focus:
            out.insert(0, f"Does {focus} fit my strategy?")
        return out[:3]
    return []
