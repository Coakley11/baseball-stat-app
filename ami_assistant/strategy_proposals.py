"""AMI A3: confirmed saves to a Draft Strategy (notes, findings, preferences).

AMI never writes by itself. This module has two halves:

* **Proposals (read-only).** ``handle_save_request`` (an Ask AMI question such as "Save this finding to my
  Power-Hitting strategy") and ``propose_from_last_answer`` (the **Save to strategy** button under an
  answer) build at most one ``Proposal``: plain data naming one strategy, the exact text and what it would
  replace. Building a proposal reads the account's strategies through the page's own access check and
  makes no storage write. The proposal waits in this session (``PROPOSAL_KEY``) for the user's decision.
* **Apply (the only write).** ``apply_proposal`` runs from the **Save** button's handler. It re-checks
  access and the selected strategy, then writes through the same functions as the Pro editor
  (``draft_strategy_work.edit`` + ``save`` for notes and preferences, ``draft_strategy_v2.append_research``
  for findings), with ``source``/``actor`` = ``ami_confirmed`` and the editor's revision check. A strategy
  changed elsewhere is refused, never overwritten. ``dismiss_proposal`` writes nothing.

What can be saved (owner, 2026-11-28): player notes, research findings, category priorities, the ranking
approach, positional preferences, strategic observations and preferred draft-round targets. Notes,
category priorities and the approach use the strategy's own fields; the rest are research-log entries
with a clear label, so they appear in the strategy's Research findings exactly like the user's own.

Never: the Global Queue, another strategy, the trash, a live draft's copy, queue order (that is A4).
"""

from __future__ import annotations

import re
import time
import uuid
from dataclasses import asdict, dataclass, field
from typing import Any, Mapping, MutableMapping

from ami_assistant.conversation import load_conversation
from ami_assistant.safety import clean_text

PROPOSAL_KEY = "_ami_strategy_proposal"
RESULT_KEY = "_ami_strategy_save_result"
SOURCE = "ami_confirmed"
TEXT_MAX = 280  # proposals stay short; the user can edit the text before saving

NOTE, FINDING, OBSERVATION, CATEGORIES, APPROACH, POSITIONS, ROUND_TARGET, QUEUE, CREATE = (
    "note", "finding", "observation", "categories", "approach", "positions", "round_target", "queue", "create")
OBJECTIVES = "objectives"  # saved research objectives (requirements, preferences, team targets) — 2026-12-08
KINDS = (NOTE, FINDING, OBSERVATION, CATEGORIES, APPROACH, POSITIONS, ROUND_TARGET, QUEUE, CREATE, OBJECTIVES)
KIND_LABELS = {
    NOTE: "Player note", FINDING: "Research finding", OBSERVATION: "Strategic observation",
    CATEGORIES: "Category priorities", APPROACH: "Ranking approach", POSITIONS: "Positional preference",
    ROUND_TARGET: "Draft-round target", QUEUE: "Ranking change", CREATE: "New strategy",
    OBJECTIVES: "Research objectives",
}
# Research-log kinds and the label each entry starts with (the editor lists entries by text).
_RESEARCH_KIND = {FINDING: ("finding", ""), OBSERVATION: ("observation", "Observation: "),
                  POSITIONS: ("position_preference", "Positional preference: "),
                  ROUND_TARGET: ("round_target", "Round target: ")}
_FIELD_KINDS = (NOTE, CATEGORIES, APPROACH, QUEUE, OBJECTIVES)  # saved on the strategy itself (working copy + save)


@dataclass
class Proposal:
    id: str
    kind: str
    strategy_id: str
    strategy_name: str
    base_revision: Any
    text: str = ""
    player: str = ""
    replaces: str = ""
    categories: list[str] = field(default_factory=list)
    approach: str = ""
    before: str = ""            # the current value shown as "before" for preference changes
    candidates: list[dict[str, str]] = field(default_factory=list)  # other strategies the user may pick
    ops: list[dict[str, Any]] = field(default_factory=list)          # A4 ranking operations
    preview: list[str] = field(default_factory=list)                 # A4 before -> after lines
    problems: list[str] = field(default_factory=list)                # A4 parts of the request not applied
    objectives: dict[str, Any] = field(default_factory=dict)         # OBJECTIVES: the preferences to save
    created_at: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: Any) -> "Proposal | None":
        if not isinstance(raw, dict) or raw.get("kind") not in KINDS or not raw.get("id"):
            return None
        try:
            return cls(**{k: raw[k] for k in cls.__dataclass_fields__ if k in raw})
        except TypeError:
            return None


# --- request parsing (deterministic) -------------------------------------------------------------------

_SAVE_VERBS = r"(?:save|add|record|log|keep|store|put|remember|write down|note down)"
_STRATEGY_NAME = re.compile(
    r"\b(?:to|in|into|for|on|under)\s+(?:my|the|this|our)\s+[\"“']?(?P<name>[\w&+.' -]{1,60}?)[\"”']?\s+"
    r"(?:draft\s+)?(?:strategy|plan)\b", re.I)
_THIS_STRATEGY = re.compile(r"\b(?:to|in|into|for)\s+(?:my|this|the)\s+(?:draft\s+)?(?:strategy|plan)\b", re.I)
# A save request names WHAT to save: AMI's answer ("this", "that finding"), a kind of record, or dictated
# words. "Save my strategy" (the editor's own Save) and "Add Judge to my Speed strategy" (a ranking change,
# A4) are not A3 requests.
_SAVE_OBJECT = (r"(?:this|that|it|these|those|the\s+(?:finding|answer|result|research|note|observation)s?"
                r"|(?:a|an|my|this|that)?\s*(?:finding|observation|note|research|insight|preference)s?)")
_SAVE_REQUEST = re.compile(
    rf"\b{_SAVE_VERBS}\s+{_SAVE_OBJECT}\b.*\b(?:strategy|plan)\b"
    rf"|\b{_SAVE_VERBS}\b\s+(?:to|in|into)\s+(?:my|the|this)\s+[\w&+.' -]{{0,60}}(?:strategy|plan)\s+that\b"
    r"|\b(?:note|remember)\s+that\b.*\b(?:strategy|plan)\b"
    r"|\b(?:prioriti[sz]e|focus on)\b.*\b(?:strategy|plan)\b"
    r"|\btarget\b.*\bin\s+(?:round|rd\.?)\s*\d+|\bround\s*\d+\s+target\b",
    re.I)
_NOTE_THAT = re.compile(r"\b(?:note|remember)\s+that\s+(?P<text>.+)$", re.I)
# "Add a note to Elly De La Cruz that his strikeouts worry me" / "Save a note on Soto: elite plate discipline".
_NOTE_TO = re.compile(r"^\s*(?:please\s+)?(?:add|save|put|write|leave|make)\s+(?:a\s+)?note\s+(?:to|for|on|about)\s+"
                      r"(?P<who>[A-Za-z][\w.'’ -]{1,60}?)\s*(?:that|saying|:|—|-)\s+(?P<text>.+)$", re.I)
# With a Draft Strategy selected, these name what to save without saying "strategy" (owner testing 2026-12-07):
# the selected strategy is the target, shown in the confirmation box before anything is written.
_SELECTED_SAVE = re.compile(
    rf"^\s*(?:please\s+)?(?:{_SAVE_VERBS})\s+(?:this|that|it|the\s+(?:finding|answer|result|research|comparison|note)s?|"
    rf"(?:this|that)\s+(?:finding|result|comparison|research|answer|observation|note))\b"
    r"|^\s*(?:please\s+)?(?:note|remember)\s+that\b", re.I)
_ROUND = re.compile(r"\b(?:round|rd\.?)\s*(?P<n>\d{1,2})\b|\b(?P<n2>\d{1,2})(?:st|nd|rd|th)[- ]round\b", re.I)
_EARLY_LATE = re.compile(r"\b(early|late|middle|mid)\b", re.I)
_NAMED_KIND = (
    (re.compile(r"\bobservation\b", re.I), OBSERVATION),
    (re.compile(r"\b(?:note|notes)\b", re.I), NOTE),
    (re.compile(r"\b(?:finding|findings|research|this|that|result|answer)\b", re.I), FINDING),
)
_APPROACH_WORDS = (("best available", "best_available"), ("best player available", "best_available"),
                   ("value", "value_based"), ("scarcity", "positional_scarcity"), ("scarce", "positional_scarcity"),
                   ("roster", "roster_aware"), ("balanced", "balanced"))


def is_save_request(question: str, *, strategy_selected: bool = False) -> bool:
    """Does this question ask AMI to save something to a Draft Strategy (not just ask about it)?
    ``strategy_selected``: a strategy is open in the editor, so "save that finding", "note that …" and
    "add a note to <player> that …" target it without naming it."""
    q = str(question or "").strip()
    if not q or q.endswith("?") and not re.search(rf"^\s*(?:can|could|would|will)\s+you\s+{_SAVE_VERBS}\b", q, re.I):
        return False
    if strategy_selected and (_NOTE_TO.search(q) or _SELECTED_SAVE.search(q)):
        return True
    return bool(_SAVE_REQUEST.search(q))


def strategy_hint(question: str) -> str:
    """The strategy name typed in the request ('' = the selected one)."""
    if _THIS_STRATEGY.search(question or ""):
        return ""
    m = _STRATEGY_NAME.search(question or "")
    if not m:
        return ""
    name = re.sub(r"^(?:my|the|this)\s+", "", m.group("name").strip(), flags=re.I)
    return "" if name.lower() in ("", "my", "this", "the", "draft") else name


def _kind_for(question: str) -> str:
    from ami_assistant.router import parse_position, parse_stats

    q = question or ""
    if _ROUND.search(q) and re.search(r"\btarget|draft|take|pick\b", q, re.I):
        return ROUND_TARGET
    if re.search(r"\bprioriti[sz]e|focus on|categor|weight\b", q, re.I):
        if parse_position(q) and not parse_stats(q)[0]:
            return POSITIONS
        if parse_stats(q)[0]:
            return CATEGORIES
    if re.search(r"\bapproach\b|\bbest (?:player )?available\b", q, re.I):
        return APPROACH
    if re.search(r"\b(?:catcher|shortstop|first base|second base|third base|outfield|pitcher|closer|position)",
                 q, re.I) and re.search(r"\b(?:early|late|prefer|prioriti|wait on|scarce)", q, re.I):
        return POSITIONS
    if _NOTE_THAT.search(q):
        return NOTE
    for pat, kind in _NAMED_KIND:
        if pat.search(q):
            return kind
    return FINDING


# --- grounded text -------------------------------------------------------------------------------------

_MD = re.compile(r"[*_`#>|]+")


def summarize_answer(answer: str, limit: int = TEXT_MAX) -> str:
    """The first sentences of an AMI answer (the numbers the user just read), markdown stripped."""
    lines = [ln.strip(" -•\t") for ln in str(answer or "").splitlines()]
    lines = [ln for ln in lines if ln and not ln.lower().startswith(("you asked", "source", "based on"))
             and not ln.startswith("|") and not re.fullmatch(r"[-:| ]+", ln)  # tables are not findings
             and not (ln.startswith("_") and ln.endswith("_"))]  # method footnotes
    text = _MD.sub("", " ".join(ln if ln[-1:] in ".!?:;" else ln + "." for ln in lines))
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) <= limit:
        return text
    cut = text[:limit]
    end = max(cut.rfind(". "), cut.rfind("; "))
    return (cut[: end + 1] if end > limit // 3 else cut.rsplit(" ", 1)[0] + "…").strip()


_NOT_SAVEABLE = frozenset({"clarify", "error", "capabilities", "action_request", "help_howto", "help_page",
                           "help_metric", "help_draft_tools", "strategy_save"})


def _last_answer(session: MutableMapping[str, Any]) -> tuple[str, str, list[str]]:
    """(last answer text, its question, the players it was about) from this session's conversation."""
    conv = load_conversation(session)
    if not conv.turns:
        return "", "", []
    last = next((t for t in reversed(conv.turns) if t.intent not in _NOT_SAVEABLE), None)
    if last is None or last is not conv.turns[-1]:
        return "", "", []  # the latest answer was a question back to the user, help or an error
    names = list(conv.player_names) or ([conv.subject_player] if conv.subject_player else [])
    return str(last.answer or ""), str(last.question or ""), names


# --- building (read-only) ------------------------------------------------------------------------------


def _strategies(session: MutableMapping[str, Any]) -> tuple[list[dict[str, Any]] | None, str]:
    """Live strategies of this account through AMI's read-only tool helpers (same access check as the page)."""
    from ami_assistant.tools import strategy as ts

    rows, failure = ts._live(session, "strategy_save")
    if failure is not None:
        msg = str(failure.message or "Saved Draft Strategies aren't available right now.")
        if "Pro" in msg:
            msg += (" See Pricing & Upgrade to compare plans. Nothing was saved; research answers, comparisons "
                    "and coaching guidance stay available.")
        return None, msg
    return rows or [], ""


def _choose(session: MutableMapping[str, Any], strategies: list[dict[str, Any]], hint: str
            ) -> tuple[dict[str, Any] | None, str]:
    from ami_assistant.tools import strategy as ts

    chosen, unsaved, how, failure = ts._pick(session, strategies, hint, "strategy_save")
    if failure is not None:
        names = ", ".join(f"“{n}”" for n in (failure.data or {}).get("candidates") or [] if n)
        msg = str(failure.message or "Which strategy do you mean?")
        return None, msg + (f" Your strategies: {names}." if names else "")
    if chosen is None:  # a brand-new strategy that was never saved
        return None, "Save this new strategy once in Draft Strategy first; then AMI can add to it."
    return chosen, ""


def _working_strategy(session: MutableMapping[str, Any], chosen: dict[str, Any]) -> dict[str, Any]:
    """The strategy as the user sees it: their open working copy when it has unsaved edits."""
    import draft_strategy_work as work

    rec = (session.get(work.WORK_KEY) or {}).get(str(chosen["id"])) if isinstance(session.get(work.WORK_KEY), dict) else None
    if isinstance(rec, dict) and isinstance(rec.get("strategy"), dict):
        return rec["strategy"]
    return chosen


def _candidates(strategies: list[dict[str, Any]], chosen_id: str) -> list[dict[str, str]]:
    return [{"id": str(s["id"]), "name": clean_text(s.get("name"), 60)} for s in strategies
            if str(s.get("id")) != chosen_id][:12]


def build_proposal(session: MutableMapping[str, Any], *, kind: str, hint: str = "", text: str = "",
                   player: str = "", categories: list[str] | None = None, approach: str = ""
                   ) -> tuple[Proposal | None, str]:
    """One proposal for the named (or selected) strategy, or (None, the reason in plain words)."""
    import draft_strategy_v2 as v2

    strategies, refused = _strategies(session)
    if strategies is None:
        return None, refused
    if not strategies:
        return None, "You don't have any saved Draft Strategies yet. Create one in Draft Strategy, then ask again."
    chosen, why = _choose(session, strategies, hint)
    if chosen is None:
        return None, why
    s = _working_strategy(session, chosen)
    sid, name = str(chosen["id"]), clean_text(chosen.get("name"), 60)
    p = Proposal(id=uuid.uuid4().hex[:12], kind=kind, strategy_id=sid, strategy_name=name,
                 base_revision=chosen.get("revision"), created_at=time.time(),
                 candidates=_candidates(strategies, sid))
    if kind == NOTE:
        from ami_assistant.tools.strategy import find_entry, _entries

        entries = _entries(s)
        # The player named in the note's own words wins; otherwise the subject of the last answer.
        entry = find_entry("", entries, text) or (find_entry(player, entries, player) if player else None)
        if entry is None and player:
            # Part 2-C (2026-11-30): a note can be about a player who isn't queued. It's kept on the
            # strategy's notes and never adds him to the queue.
            p.player = clean_text(player, 80)
            existing = v2.note_for(s, p.player, None) or {}
            p.replaces = clean_text(existing.get("text"), v2.NOTE_MAX)
        elif entry is None:
            # No player named at all: keep it as a finding.
            p.kind = FINDING
        else:
            p.player = entry["name"]
            existing = v2.note_for(s, entry["name"], None) or {}
            p.replaces = clean_text(existing.get("text"), v2.NOTE_MAX)
    if p.kind in (NOTE, FINDING, OBSERVATION, POSITIONS, ROUND_TARGET):
        body = clean_text(text, TEXT_MAX)
        if not body:
            return None, ("There's nothing to save yet: ask a research question first (my last answer was a question "
                      "back to you or help text), then save the answer.")
        p.text = body
        p.player = p.player or clean_text(player, 80)
    elif kind == CATEGORIES:
        from draft_strategy_pro_ui import CATEGORY_CHOICES

        cats = [c for c in (categories or []) if c in CATEGORY_CHOICES]
        if not cats:
            return None, f"Which categories? I can save these: {', '.join(CATEGORY_CHOICES)}."
        prefs = s.get("preferences") if isinstance(s.get("preferences"), dict) else {}
        p.before = ", ".join(prefs.get("category_priorities") or []) or "none"
        p.categories = cats
        p.text = ", ".join(cats)
    elif kind == APPROACH:
        import draft_strategy_store as store

        if approach not in store.APPROACHES:
            return None, "Which ranking approach? Balanced, best available, value-based, positional scarcity or roster-aware."
        p.before = str(s.get("approach") or "balanced")
        p.approach = approach
        p.text = approach
    return p, ""


CATEGORY_WORDS = (("home runs", "HR"), ("homers", "HR"), ("runs batted in", "RBI"), ("stolen bases", "SB"),
                  ("steals", "SB"), ("batting average", "AVG"), ("average", "AVG"), ("on base", "OBP"),
                  ("on-base", "OBP"), ("runs", "R"), ("wins", "W"), ("saves", "SV"), ("strikeouts", "K"),
                  ("quality starts", "QS"))
_CATEGORY_TOKENS = {"HR": "HR", "R": "R", "RBI": "RBI", "SB": "SB", "AVG": "AVG", "BA": "AVG", "OBP": "OBP",
                    "W": "W", "SV": "SV", "K": "K", "SO": "K", "ERA": "ERA", "WHIP": "WHIP", "QS": "QS"}


def _categories_from(question: str) -> list[str]:
    """Category codes in the order written: exact codes (HR, R, RBI, AVG…) and words (runs, steals…)."""
    hits: list[tuple[int, str]] = []
    text = str(question or "")
    for m in re.finditer(r"\b[A-Za-z]{1,4}\b", text):
        tok = m.group(0)
        if tok.isupper() and tok in _CATEGORY_TOKENS:
            hits.append((m.start(), _CATEGORY_TOKENS[tok]))
    low = text.lower()
    for word, code in CATEGORY_WORDS:
        for m in re.finditer(rf"\b{re.escape(word)}\b", low):
            if not any(abs(m.start() - pos) < 2 for pos, _ in hits):
                hits.append((m.start(), code))
    return list(dict.fromkeys(code for _pos, code in sorted(hits)))


def _approach_from(question: str) -> str:
    low = (question or "").lower()
    return next((code for word, code in _APPROACH_WORDS if word in low), "")


def _request_text(question: str, kind: str, answer: str, players: list[str]) -> tuple[str, str]:
    """(text, player) for a typed request: the user's own words when they dictate them, else the last answer."""
    from ami_assistant.router import parse_position

    q = question.strip()
    mt = _NOTE_TO.search(q)
    if mt:
        own = re.sub(r"\s+(?:to|in|into|for)\s+(?:my|the|this)\s+[\w&+.' -]{0,60}(?:strategy|plan)\b.*$", "",
                     mt.group("text"), flags=re.I).strip(" .")
        return own[:1].upper() + own[1:TEXT_MAX], mt.group("who").strip()
    m = _NOTE_THAT.search(q)
    if m:
        own = re.sub(r"\s+(?:to|in|into|for)\s+(?:my|the|this)\s+[\w&+.' -]{0,60}(?:strategy|plan)\b.*$", "",
                     m.group("text"), flags=re.I).strip(" .")
        return own[:TEXT_MAX], players[0] if len(players) == 1 else ""
    if kind == ROUND_TARGET:
        rm = _ROUND.search(q)
        n = (rm.group("n") or rm.group("n2")) if rm else ""
        who = players[0] if len(players) == 1 else ""
        target = re.sub(r"\s+(?:to|in|into|for)\s+(?:my|the|this)\s+[\w&+.' -]{0,60}(?:strategy|plan)\b.*$", "",
                        q, flags=re.I)
        target = re.sub(r"^(?:please\s+)?(?:save|add|record|note)\s+(?:that\s+)?", "", target, flags=re.I).strip(" .")
        return (f"{who} in round {n}" if who and n and who.lower() not in target.lower() else target)[:TEXT_MAX], who
    if kind == POSITIONS:
        pos = parse_position(q)
        timing = (_EARLY_LATE.search(q).group(1).lower() if _EARLY_LATE.search(q) else "")
        body = re.sub(r"\s+(?:to|in|into|for)\s+(?:my|the|this)\s+[\w&+.' -]{0,60}(?:strategy|plan)\b.*$", "",
                      q, flags=re.I)
        body = re.sub(r"^(?:please\s+)?(?:save|add|record|note)\s+(?:that\s+)?", "", body, flags=re.I).strip(" .")
        return (body or f"{pos} {timing}".strip())[:TEXT_MAX], ""
    if kind == OBSERVATION and not answer:
        body = re.sub(r"^(?:please\s+)?(?:save|add|record)\s+(?:an?\s+)?observation[: ]+", "", q, flags=re.I)
        return body[:TEXT_MAX], ""
    return summarize_answer(answer), players[0] if len(players) == 1 else ""


def build_ranking_proposal(session: MutableMapping[str, Any], question: str, dataset: Any = None
                           ) -> tuple[Proposal | None, str]:
    """A4: ranking operations for the named (or selected) strategy, previewed on a copy (read-only)."""
    from ami_assistant import strategy_ranking as sr
    from ami_assistant.tools.strategy import _entries

    strategies, refused = _strategies(session)
    if strategies is None:
        return None, refused
    if not strategies:
        return None, "You don't have any saved Draft Strategies yet. Create one in Draft Strategy, then ask again."
    chosen, why = _choose(session, strategies, strategy_hint(question))
    if chosen is None:
        return None, why
    s = _working_strategy(session, chosen)
    ops, problems = sr.parse_ops(question, _entries(s), dataset)
    name = clean_text(chosen.get("name"), 60)
    if not ops:
        return None, (" ".join(problems) or "I couldn't tell which change to make.") + (
            f" Nothing in “{name}” was changed.")
    lines, err = sr.preview(s, ops)
    if err:
        return None, f"{err} Nothing in “{name}” was changed."
    unverified = [op["name"] for op in ops if op.get("op") == "add" and not op.get("verified")]
    if unverified:
        problems.append("Not found in the app's player data (check the spelling): " + ", ".join(unverified) + ".")
    sid = str(chosen["id"])
    return Proposal(id=uuid.uuid4().hex[:12], kind=QUEUE, strategy_id=sid, strategy_name=name,
                    base_revision=chosen.get("revision"), created_at=time.time(),
                    candidates=_candidates(strategies, sid), ops=ops, preview=lines, problems=problems,
                    text="; ".join(f"{op['op']} {op['name']}" for op in ops)), ""


def propose_objectives(session: MutableMapping[str, Any], question: str, dataset: Any = None) -> str:
    """"I want my Good balanced lineup strategy to prioritize HR and RBI, maintain reasonable speed and only consider
    players with a batting average of at least .260" → one proposal listing each objective with its kind and what it
    applies to. "Save these objectives" takes the conditions of the current research conversation. Nothing is saved
    until the user presses Save."""
    import draft_strategy_v2 as v2
    from ami_assistant import strategy_objectives as so

    hint = strategy_hint(question)
    p, why = build_proposal(session, kind=OBJECTIVES, hint=hint)
    if p is None:
        return why
    new = so.parse(_without_names(session, question))
    if new.empty() and re.search(r"\bsave\s+(?:these|those|the)\b", question, re.I):
        new = _conversation_objectives(session)
    if new.empty():
        return ("Which objectives should I save? For example: “only consider players with a batting average of at least "
                ".260”, “prioritize HR and RBI”, “maintain reasonable speed”, “target a team batting average of .270”.")
    current = so.Objectives.from_prefs((v2.get_strategy_v2(session, p.strategy_id) or {}).get("preferences"))
    merged = current.merged(new)
    try:
        from ami_assistant.settings_context import ami_settings

        st = ami_settings(session)
        latest = int(getattr(dataset, "latest_season", 0) or 0)
        window = st.window_phrase(latest) if latest else ""
    except Exception:
        window = ""
    p.objectives = merged.to_prefs()
    p.preview = merged.lines(window)
    p.before = "; ".join(f"{title}: {', '.join(items)}" for title, items in current.groups()) if not current.empty() else ""
    p.text = "; ".join(ln.replace("**", "") for ln in new.lines())
    session[PROPOSAL_KEY] = p.to_dict()
    session.pop(RESULT_KEY, None)
    return describe(p)


def _conversation_objectives(session: Mapping[str, Any]) -> Any:
    """The temporary conditions of the current research (coaching goal + floors) as objectives."""
    from ami_assistant import strategy_objectives as so

    o = so.Objectives()
    try:
        from ami_assistant.strategy_coach import _BY_ID, load_coach

        st = load_coach(session) if session is not None else None
    except Exception:
        st = None
    if st is None:
        return o
    for stat, v in (st.floors or {}).items():
        o.requirements["AVG" if stat == "BA" else stat] = float(v)
    for oid in st.objectives or []:
        obj = _BY_ID.get(oid)
        for c in getattr(obj, "categories", ()) or ():
            c = "AVG" if c == "BA" else c
            if c in so.CATS and c not in o.prioritize:
                o.prioritize.append(c)
    return o


def _without_names(session: MutableMapping[str, Any], question: str) -> str:
    """The request with saved strategies' names taken out: the "balanced" of "Good balanced lineup" is not an objective."""
    from ami_assistant.research_coach import mask_name

    for s in (_strategies(session)[0] or []) if re.search(r"prioriti|only|at least|minimum|keep|maintain|target|improv|prefer|save|want", question, re.I) else []:
        question = mask_name(question, str(s.get("name") or ""))
    return question


def handle_save_request(session: MutableMapping[str, Any], question: str, dataset: Any = None) -> str | None:
    """Turn a typed save or ranking request into a pending proposal. Returns AMI's answer, or None."""
    from ami_assistant.strategy_ranking import is_ranking_request

    # "Add the top five (to my Power strategy)" while coaching: the coach knows who "the top five" are.
    from ami_assistant.strategy_coach import is_coach_add_request

    if is_coach_add_request(session, question):
        return None
    from ami_assistant.strategy_context import selected_strategy

    selected = bool(selected_strategy(session))
    from ami_assistant import strategy_objectives as so

    if so.is_objectives_request(_without_names(session, question)):
        return propose_objectives(session, question, dataset=dataset)
    if is_ranking_request(question) and not is_save_request(question, strategy_selected=selected):
        proposal, why = build_ranking_proposal(session, question, dataset)
        if proposal is None:
            session.pop(PROPOSAL_KEY, None)
            return why
        session[PROPOSAL_KEY] = proposal.to_dict()
        session.pop(RESULT_KEY, None)
        return describe(proposal)
    if not is_save_request(question, strategy_selected=selected):
        return None
    kind = _kind_for(question)
    answer, _q, players = _last_answer(session)
    hint = strategy_hint(question)
    if not hint:
        from ami_assistant.strategy_coach import coach_strategy_hint

        hint = coach_strategy_hint(session)
    if kind == CATEGORIES:
        proposal, why = build_proposal(session, kind=kind, hint=hint, categories=_categories_from(question))
    elif kind == APPROACH:
        proposal, why = build_proposal(session, kind=kind, hint=hint, approach=_approach_from(question))
    else:
        text, player = _request_text(question, kind, answer, players)
        if kind == NOTE and dataset is not None:
            # The player named in the note's own words, when exactly one resolves (queued or not).
            from ami_assistant.players import RESOLVED, find_player_mentions

            named = [m.resolution.player.name for m in find_player_mentions(dataset, text)
                     if m.resolution.status == RESOLVED and m.resolution.player is not None]
            if len(named) == 1:
                player = named[0]
            elif player and _NOTE_TO.search(question):
                from ami_assistant.players import resolve_player

                res = resolve_player(dataset, player)  # "Add a note to Elly De La Cruz that …"
                player = res.player.name if res.status == RESOLVED and res.player else player
        proposal, why = build_proposal(session, kind=kind, hint=hint, text=text, player=player)
    if proposal is None:
        session.pop(PROPOSAL_KEY, None)
        return why
    session[PROPOSAL_KEY] = proposal.to_dict()
    session.pop(RESULT_KEY, None)
    return describe(proposal)


def propose_from_last_answer(session: MutableMapping[str, Any], strategy_id: str = "") -> None:
    """The **Save to strategy** button under an answer: propose that answer as a research finding."""
    answer, _q, players = _last_answer(session)
    hint = ""
    if strategy_id:
        strategies, _ = _strategies(session)
        hint = next((str(s.get("name") or "") for s in strategies or [] if str(s.get("id")) == strategy_id), "")
    proposal, why = build_proposal(session, kind=FINDING, hint=hint, text=summarize_answer(answer),
                                   player=players[0] if len(players) == 1 else "")
    if proposal is None:
        session.pop(PROPOSAL_KEY, None)
        session[RESULT_KEY] = {"ok": False, "message": why}
        return
    session[PROPOSAL_KEY] = proposal.to_dict()
    session.pop(RESULT_KEY, None)


def propose_create_strategy(session: MutableMapping[str, Any], name: str, *, approach: str = "balanced",
                            categories: list[str] | None = None, note: str = "") -> str:
    """A5: propose a new Draft Strategy (name, approach, category priorities). Read-only until Save."""
    import draft_strategy_store as store

    clean = " ".join(str(name or "").split())[: store.NAME_MAX]
    strategies, refused = _strategies(session)
    if strategies is None:
        return refused
    if not clean:
        return "What should the strategy be called?"
    if any(str(s.get("name") or "").lower() == clean.lower() for s in strategies):
        return f"You already have a strategy called “{clean}” — I'll build into it. Say “add the top five” to fill it."
    try:
        from draft_strategy_pro_ui import CATEGORY_CHOICES
    except Exception:
        CATEGORY_CHOICES = ()
    cats = [c for c in (categories or []) if c in CATEGORY_CHOICES]
    p = Proposal(id=uuid.uuid4().hex[:12], kind=CREATE, strategy_id="", strategy_name=clean, base_revision=None,
                 created_at=time.time(), categories=cats,
                 approach=approach if approach in store.APPROACHES else "balanced",
                 text=clean_text(note, 200))
    session[PROPOSAL_KEY] = p.to_dict()
    session.pop(RESULT_KEY, None)
    return describe(p)


def describe(p: Proposal) -> str:
    """AMI's answer for a pending proposal (the panel shows the Save / Dismiss box under it)."""
    label = KIND_LABELS.get(p.kind, "Change")
    if p.kind == CATEGORIES:
        return (f"I can set the **category priorities** of **{p.strategy_name}** to **{p.text}** "
                f"(now: {p.before}). Press **Save to {p.strategy_name}** to keep it, or Dismiss.")
    if p.kind == CREATE:
        cats = ", ".join(p.categories) or "none yet"
        return (f"I can create a new Draft Strategy **{p.strategy_name}** (approach: {p.approach}; category "
                f"priorities: {cats}). Press **Save to {p.strategy_name}** to create it, or Dismiss. "
                "Then say \u201cadd the top five\u201d to fill it.")
    if p.kind == QUEUE:
        notes = (" " + " ".join(p.problems)) if p.problems else ""
        return (f"Here's the ranking change I'd make to **{p.strategy_name}**:\n\n"
                + "\n".join(f"- {ln}" for ln in p.preview)
                + f"\n\nPress **Save to {p.strategy_name}** to apply it, or Dismiss. "
                  f"Your Global Queue is not changed.{notes}")
    if p.kind == APPROACH:
        return (f"I can change the **ranking approach** of **{p.strategy_name}** from {p.before} to **{p.approach}**. "
                f"Press **Save to {p.strategy_name}** to keep it, or Dismiss.")
    if p.kind == OBJECTIVES:
        return (f"**Strategy:** {p.strategy_name}\n\n**Research objectives to save:**\n"
                + "\n".join(f"- {ln}" for ln in p.preview)
                + (f"\n\n_Currently saved: {p.before}._" if p.before else "")
                + (("\n\n" + " ".join(p.problems)) if p.problems else "")
                + f"\n\nPress **Save to {p.strategy_name}** to keep them — AMI will then use them whenever you research "
                  "this strategy (candidates, fit, rankings, weaknesses). Or Dismiss: they stay temporary, for this "
                  "conversation only.")
    about = f" for **{p.player}**" if p.player else ""
    replaces = " Your earlier notes on this player stay." if p.replaces else ""
    return (f"Here's the {label.lower()}{about} I'd save to **{p.strategy_name}**: “{p.text}”.{replaces} "
            f"You can edit it, then press **Save to {p.strategy_name}**, or Dismiss. Nothing is saved until you do.")


def pending(session: MutableMapping[str, Any]) -> Proposal | None:
    return Proposal.from_dict(session.get(PROPOSAL_KEY))


def dismiss_proposal(session: MutableMapping[str, Any], proposal_id: str = "") -> None:
    p = pending(session)
    if p is not None and (not proposal_id or p.id == proposal_id):
        session.pop(PROPOSAL_KEY, None)
        session[RESULT_KEY] = {"ok": True, "dismissed": True, "message": "Dismissed. Nothing was saved."}


def retarget(session: MutableMapping[str, Any], proposal_id: str, strategy_id: str) -> None:
    """The user picked another strategy for the pending proposal: rebuild it for that one (still read-only)."""
    p = pending(session)
    if p is None or p.id != proposal_id or not strategy_id or strategy_id == p.strategy_id:
        return
    strategies, _ = _strategies(session)
    name = next((str(s.get("name") or "") for s in strategies or [] if str(s.get("id")) == strategy_id), "")
    if not name:
        return
    if p.kind in (QUEUE, CREATE):
        return  # tied to the strategy it was previewed on / creates
    q, why = build_proposal(session, kind=p.kind, hint=name, text=p.text, player=p.player,
                            categories=p.categories, approach=p.approach)
    if q is not None:
        session[PROPOSAL_KEY] = q.to_dict()


# --- apply (the only write; called from the Save button's handler) -------------------------------------


def apply_proposal(session: MutableMapping[str, Any], proposal_id: str, *, text: str | None = None) -> dict[str, Any]:
    """Save the pending proposal through the editor's own functions. Returns {"ok", "message"}."""
    import draft_strategy_store as store
    import draft_strategy_v2 as v2
    import draft_strategy_work as work

    def done(ok: bool, message: str, **extra: Any) -> dict[str, Any]:
        out = {"ok": ok, "message": message, "proposal_id": proposal_id, **extra}
        session[RESULT_KEY] = out
        if ok or extra.get("partial"):
            # Written (fully, or written but the read-back differed): the Save button must not be offered again.
            session.pop(PROPOSAL_KEY, None)
        return out

    p = pending(session)
    if p is None or p.id != proposal_id:
        prior = session.get(RESULT_KEY) if isinstance(session.get(RESULT_KEY), dict) else {}
        if prior.get("ok") and prior.get("proposal_id") == proposal_id and not prior.get("dismissed"):
            # A second press of the same Save button: already applied once — never applied twice.
            return {**prior, "message": "Already saved — not applied a second time. " + str(prior.get("message") or "")}
        return done(False, "That suggestion is no longer current. Nothing was saved.")
    try:
        store._require_access(session)
    except store.StrategyError as exc:
        return done(False, f"{exc} Nothing was saved.")
    if p.kind == CREATE:
        try:
            rec = work.create(session, p.strategy_name, approach=p.approach or "balanced")
            sid = rec["strategy"]["id"]
            prefs = {"category_priorities": list(p.categories) or None,
                     "ranking_note": (p.text or None)}
            work.edit(session, sid, v2.set_preferences, prefs, actor=SOURCE)
            work.save(session, sid)
        except store.StrategyError as exc:
            return done(False, f"{exc} Nothing was saved.")
        return done(True, f"Created the strategy {p.strategy_name}. It's open in Draft Strategy; "
                          "say \u201cadd the top five\u201d to fill it.")
    strategies, refused = _strategies(session)
    live = {str(s["id"]): s for s in strategies or []}
    if strategies is None or p.strategy_id not in live:
        return done(False, (refused or f"“{p.strategy_name}” is no longer one of your strategies.") + " Nothing was saved.")
    if p.base_revision is not None and live[p.strategy_id].get("revision") != p.base_revision:
        return done(False, f"“{p.strategy_name}” changed since AMI suggested this (another tab or device). "
                           "Nothing was saved. Ask again to get a fresh suggestion.")
    body = clean_text(text if text is not None else p.text, v2.RESEARCH_TEXT_MAX)
    try:
        if p.kind in _RESEARCH_KIND:
            if not body:
                return done(False, "The text is empty. Nothing was saved.")
            kind, label = _RESEARCH_KIND[p.kind]
            entry_text = body if not label or body.lower().startswith(label.lower().strip()) else label + body
            v2.append_research(session, p.strategy_id, entry_text, kind=kind, player=p.player, source=SOURCE)
            return done(True, f"Saved to {p.strategy_name}: {KIND_LABELS[p.kind].lower()}"
                              f"{' for ' + p.player if p.player else ''}. It's in the strategy's Research findings.")
        # Notes and preferences live on the strategy: edit the working copy, then save with the revision check.
        records = session.get(work.WORK_KEY) if isinstance(session.get(work.WORK_KEY), dict) else None
        if records is None:
            session[work.WORK_KEY] = records = {}
        loaded_here = p.strategy_id not in records
        if loaded_here:
            records[p.strategy_id] = work._record(v2.get_strategy_v2(session, p.strategy_id))  # editor selection unchanged
        was_dirty = work.is_dirty(session, p.strategy_id)
        if p.kind == NOTE:
            if not body:
                return done(False, "The note is empty. Nothing was saved.")
            work.edit(session, p.strategy_id, v2.add_note, p.player, body[: v2.NOTE_MAX], source=SOURCE, actor=SOURCE)
            what = f"note for {p.player}"
        elif p.kind == CATEGORIES:
            work.edit(session, p.strategy_id, v2.set_preferences, {"category_priorities": list(p.categories)}, actor=SOURCE)
            what = f"category priorities ({', '.join(p.categories)})"
        elif p.kind == OBJECTIVES:
            work.edit(session, p.strategy_id, v2.set_preferences, dict(p.objectives), actor=SOURCE)
            what = "research objectives"
        elif p.kind == QUEUE:
            from ami_assistant.strategy_ranking import apply_ops

            work.edit(session, p.strategy_id, apply_ops, list(p.ops), actor=SOURCE)
            kinds = {op.get("op") for op in p.ops}
            if kinds == {"note"}:
                what = f"note for {p.ops[0].get('name')}"
            else:
                what = f"{'ranking change' if 'note' not in kinds else 'changes'} ({len(p.ops)} step{'s' if len(p.ops) != 1 else ''})"
        else:
            work.edit(session, p.strategy_id, v2.set_approach, p.approach, actor=SOURCE)
            what = f"ranking approach ({p.approach})"
        if was_dirty:
            # Never save the user's other unsaved edits on their behalf.
            return done(True, f"Added the {what} to your unsaved changes in {p.strategy_name}. "
                              "Press Save strategy in Draft Strategy to keep them.", unsaved=True)
        try:
            work.save(session, p.strategy_id)
        except store.StrategyError:
            work.discard(session, p.strategy_id)  # leave the working copy exactly as stored
            raise
        if loaded_here:
            # Keep the editor as it was: a copy AMI loaded only to save is not left open.
            if session.get(work.OPEN_KEY) != p.strategy_id:
                records.pop(p.strategy_id, None)
        if p.kind == OBJECTIVES:
            # Read the saved strategy back: report what is actually stored.
            from ami_assistant import strategy_objectives as so

            stored = so.Objectives.from_prefs((v2.get_strategy_v2(session, p.strategy_id) or {}).get("preferences"))
            want = so.Objectives.from_prefs({k: v for k, v in p.objectives.items() if v is not None})
            if stored.to_prefs() != want.to_prefs():
                return done(False, f"Saved to {p.strategy_name}, but reading it back the objectives don't match. "
                                   "Check them on Draft Strategy · PRO.", partial=True)
            return done(True, f"Saved to {p.strategy_name} and checked: " + "; ".join(
                f"{title}: {', '.join(items)}" for title, items in stored.groups()) + ".")
        if p.kind == QUEUE:
            # Read the saved strategy back and report what is actually stored (2026-12-08: never report every
            # change as saved unless it is).
            missing = verify_ops(session, p.strategy_id, list(p.ops))
            if missing:
                return done(False, f"Saved to {p.strategy_name}, but reading it back these don't match: "
                                   + "; ".join(missing) + ". Check the strategy in Draft Strategy.", partial=True)
            return done(True, f"Saved to {p.strategy_name} and checked: " + "; ".join(_verified_lines(p.ops)) + ".")
        return done(True, f"Saved to {p.strategy_name}: {what}.")
    except store.StrategyError as exc:
        return done(False, f"{exc} Nothing was saved.")


def _verified_lines(ops: list[dict[str, Any]]) -> list[str]:
    out = []
    for op in ops:
        kind, name = op.get("op"), op.get("name")
        out.append({"add": f"{name} added", "move": f"{name} at #{int(op.get('to') or 0) + 1}", "pin": f"{name} pinned",
                    "unpin": f"{name} unpinned", "remove": f"{name} removed", "note": f"note on {name}"}.get(kind, str(kind)))
    return out


def verify_ops(session: MutableMapping[str, Any], strategy_id: str, ops: list[dict[str, Any]]) -> list[str]:
    """Changes that are NOT in the stored strategy after a save (empty = all verified)."""
    import draft_strategy_v2 as v2

    try:
        stored = v2.get_strategy_v2(session, strategy_id)
    except Exception as exc:  # pragma: no cover - storage read failure
        return [f"couldn't read the strategy back ({exc})"]
    if not isinstance(stored, dict):
        return ["the strategy couldn't be read back"]
    names = [v2.player_key(e.get("name")) for e in stored.get("queue") or [] if isinstance(e, dict)]
    pins = {str(x) for x in stored.get("pins") or []}
    # The last queue-changing op fixes its player's rank (earlier ones may be shifted by later ones).
    final_rank: dict[str, int] = {}
    order_ops = [op for op in ops if op.get("op") in ("add", "move", "remove")]
    last = order_ops[-1] if order_ops else None
    if last and (last.get("op") == "move" or (last.get("op") == "add" and last.get("index") is not None)):
        final_rank[v2.player_key(last["name"])] = int(last.get("to") if last.get("op") == "move" else last["index"])
    problems = []
    for op in ops:
        key, kind = v2.player_key(op.get("name")), op.get("op")
        if kind == "add" and key not in names:
            problems.append(f"{op['name']} isn't in the queue")
        elif kind == "remove" and key in names:
            problems.append(f"{op['name']} is still in the queue")
        elif kind == "pin" and key not in pins:
            problems.append(f"{op['name']} isn't pinned")
        elif kind == "unpin" and key in pins:
            problems.append(f"{op['name']} is still pinned")
        elif kind == "note" and str(op.get("text") or "")[: v2.NOTE_MAX].strip() not in {n["text"] for n in v2.notes_of(stored, op["name"])}:
            problems.append(f"the note on {op['name']} is missing")
    if len(names) != len(set(names)):
        problems.append("a player appears twice")
    for key, idx in final_rank.items():
        if key in names and names.index(key) != min(idx, len(names) - 1):
            problems.append(f"{key.title()} is #{names.index(key) + 1}, not #{idx + 1}")
    return list(dict.fromkeys(problems))
