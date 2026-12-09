"""Natural references in a follow-up question → explicit player names, before routing.

Owner script (2026-12-07): "Let's look at Francisco Lindor." → "How does he compare with Elly?" → "Which one
should I rank higher?" → "Save that finding." → "Move him higher in my queue."

Instead of teaching every handler about pronouns, the question is rewritten once with the names the
conversation's research focus (``ConversationState.discussed / pair / candidates / recommended``) points to:

    he / him / his / that player / this guy      → the current subject (or the player AMI just recommended)
    the other player / the other one             → the other half of the last comparison
    those players / them / both / the two        → the last comparison, or the last list shown
    the first three / top two                    → the first N of the last list shown
    the players we discussed (earlier)           → the most recent players discussed
    the previous comparison / that comparison    → the last compared pair
    which one / which of them                    → "…, A or B?" (the last pair)
    "Elly" (a first name or nickname)            → a player in focus, else a unique recent MLB player

The rewritten question is what the router sees; the answer starts with a short "I took … as …" line so the user
can see (and correct) the interpretation. When a reference is genuinely ambiguous — "him" right after comparing
two players with no recommendation — AMI asks a focused question instead of guessing.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from ami_assistant.conversation import ConversationState

_NUM = {"two": 2, "three": 3, "four": 4, "five": 5, "2": 2, "3": 3, "4": 4, "5": 5}
_FIRST_N = re.compile(r"\b(?:the\s+)?(?:first|top)\s+(two|three|four|five|[2-5])(?:\s+(?:players|ones|names|candidates|guys|of them))?\b", re.I)
_DISCUSSED = re.compile(r"\b(?:the\s+)?players\s+(?:we(?:'ve| have)?\s+)?(?:discussed|talked about|researched|looked at)(?:\s+(?:earlier|before|so far))?\b", re.I)
_PREV_COMPARISON = re.compile(r"\b(?:the|that|this|our)\s+(?:previous|last|earlier)?\s*comparison\b", re.I)
_PLURAL = re.compile(r"\b(?:those|these)\s+(?:players|guys|two|three|candidates|names)\b|\bboth of them\b|\bthe two of them\b|"
                     r"\bthe two\b|\bboth\b|\bthem\b", re.I)
_OTHER = re.compile(r"\bthe other (?:player|one|guy|hitter)\b", re.I)
_WHICH_ONE = re.compile(r"\b(?:which|what)\s+(?:one|of (?:them|the two|those|these)|player|of the two)\b", re.I)
_SINGULAR = re.compile(r"\b(?:that|this) (?:player|guy|hitter)\b|\b(?:he|him|his|he's|hes|she|her|hers|she's)\b", re.I)
_NAMEY = re.compile(r"\b([A-Z][a-zA-Z.'’-]{1,20})\b")
# Ordinary words that are also first names of recent players; never read as a name unless already in focus.
_COMMON = frozenset("will may mark max chase grant hunter chance june april august art bill bob buck pat rich "
                    "rob sandy sonny tucker victor warren wade drew lane miles brooks booker king lewis jett "
                    "save move add drop keep put pin note let lets ok okay great thanks yes no".split())


@dataclass
class Rewrite:
    text: str
    notes: list[str] = field(default_factory=list)
    clarification: str = ""

    @property
    def changed(self) -> bool:
        return bool(self.notes)

    def interpretation(self) -> str:
        return ("_I took " + "; ".join(self.notes) + "._") if self.notes else ""


def _join(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def _named_players(ds: Any, text: str, prefer: list[str]) -> list[str]:
    if ds is None:
        return []
    from ami_assistant.players import RESOLVED, find_player_mentions

    out = []
    for m in find_player_mentions(ds, text):
        if m.resolution.status == RESOLVED and m.resolution.player:
            out.append(m.resolution.player.name)
    return out


def _known(conv: ConversationState, page_players: tuple[str, ...]) -> list[str]:
    seen = list(conv.discussed) + list(conv.pair) + list(conv.candidates) + [p.split(" (")[0] for p in page_players]
    return list(dict.fromkeys(n for n in seen if n))


def _first_name_match(ds: Any, token: str, known: list[str]) -> tuple[str, list[str]]:
    """("Elly De La Cruz", []) / ("", [options]) / ("", []) for a first name or nickname."""
    t = token.lower().strip(".'’")
    hits = [n for n in known if n.lower().split(" ")[0] == t]
    if len(hits) == 1:
        return hits[0], []
    if len(hits) > 1:
        return "", hits[:4]
    if ds is None:
        return "", []
    table = ds.players
    recent = table[(table["last_season"] >= ds.latest_season - 1) & (table.get("recent_ab", 0) > 0)]
    pool = recent[recent["norm_full"].str.split(" ").str[0] == t]
    if len(pool) == 1:
        return str(pool["fullName"].iloc[0]), []
    if len(pool) > 1:
        ranked = pool.sort_values("recent_ab", ascending=False)
        top, second = float(ranked["recent_ab"].iloc[0]), float(ranked["recent_ab"].iloc[1])
        if top >= 3 * max(second, 1.0):
            return str(ranked["fullName"].iloc[0]), []
        return "", [str(n) for n in ranked["fullName"].head(4)]
    return "", []


def _focus_here(conv: ConversationState, page: str) -> bool:
    """Was the conversation's current focus (players, pair) built on this page? (Unknown → yes.)"""
    where = conv.focus_page or conv.page
    return not page or not where or where == page


def _subject(conv: ConversationState, page_players: tuple[str, ...], page: str = "") -> str:
    """The player “he” means. On a page with a selected player, that player — unless the conversation has
    already been about someone else *on this page*. Otherwise the most recent player discussed."""
    page_player = page_players[0].split(" (")[0] if page_players else ""
    if page_player and not (_focus_here(conv, page) and conv.discussed):
        return page_player
    if conv.discussed:
        return conv.discussed[0]
    return page_player


def _pair(conv: ConversationState, page_players: tuple[str, ...], page: str) -> list[str]:
    """“Which one / the other / this comparison”: the page's two selected players unless the conversation's
    comparison was made on this page."""
    page_pair = [p.split(" (")[0] for p in page_players[:2]]
    if len(page_pair) == 2 and not (_focus_here(conv, page) and len(conv.pair) == 2):
        return page_pair
    return list(conv.pair)


def resolve_references(question: str, conv: ConversationState, ds: Any = None,
                       page_players: tuple[str, ...] = (), page: str = "") -> Rewrite:
    q = str(question or "").strip()
    if not q:
        return Rewrite(q)
    notes: list[str] = []
    out = q
    named = _named_players(ds, q, [])
    known = _known(conv, page_players)

    # 1. First names / nicknames that the normal name finder doesn't resolve ("Elly", "Shohei").
    if ds is not None:
        from ami_assistant.players import BASE_STOPWORDS

        named_words = {w.lower() for n in named for w in n.split()}
        for m in _NAMEY.finditer(q):
            tok = m.group(1)
            low = tok.lower()
            if low in BASE_STOPWORDS or low in _COMMON or low in named_words:
                continue
            sentence_start = m.start() == 0 or q[:m.start()].rstrip().endswith((".", "?", "!", ":"))
            if sentence_start and not any(n.lower().split(" ")[0] == low for n in known):
                continue  # "Will he hit?", "Save that", "Move him": a capitalised first word is rarely a name
            # A capitalised word that already is a full name / surname is handled by the router.
            if any(low == n.lower().split(" ")[-1] for n in named):
                continue
            full, options = _first_name_match(ds, tok, known)
            if full and full.lower() != low:
                if full not in named:
                    out = re.sub(rf"\b{re.escape(tok)}\b", full, out, count=1)
                    notes.append(f"“{tok}” as **{full}**")
                    named.append(full)
            elif options:
                return Rewrite(q, clarification=f"Which “{tok}” do you mean: " + ", ".join(options) + "?")
        # Lower-case first names of players already in focus (speech-to-text often lower-cases names).
        for n in known:
            first = n.split(" ")[0]
            if len(first) >= 4 and re.search(rf"\b{re.escape(first.lower())}\b", out) and n not in named:
                out = re.sub(rf"\b{re.escape(first.lower())}\b", n, out, count=1)
                notes.append(f"“{first.lower()}” as **{n}**")
                named.append(n)

    # 2. Group references.
    m = _FIRST_N.search(out)
    group = conv.candidates or conv.discussed
    # "Add the top five" is the coach's confirmed ranking change (it reads its own candidate list); "my top two
    # shortstops" / "top three catchers" are questions about the user's strategy or a leaderboard, not references.
    if m:
        before = out[:m.start()].lower()
        after = re.match(r"\s*([A-Za-z]+)", out[m.end():])
        if (re.search(r"(?:^|\s)(?:add|queue|put)\s", out, re.I) or re.search(r"\b(?:my|our|your)\s+$", before)
                or (after and after.group(1).lower() not in ("and", "or", "in", "on", "for", "to", "with", "from",
                                                             "against", "at", "by"))):
            m = None
    if m and group:
        n = _NUM[m.group(1).lower()]
        names = group[:n]
        out = out[:m.start()] + _join(names) + out[m.end():]
        notes.append(f"“{m.group(0).strip()}” as {_join([f'**{x}**' for x in names])}")
    m = _DISCUSSED.search(out)
    if m and conv.discussed:
        names = conv.discussed[:5]
        out = out[:m.start()] + _join(names) + out[m.end():]
        notes.append(f"“{m.group(0).strip()}” as {_join([f'**{x}**' for x in names])}")
    here = _focus_here(conv, page)
    pair = _pair(conv, page_players, page)
    m = _PREV_COMPARISON.search(out)
    if m and len(pair) == 2:
        out = out[:m.start()] + f"the comparison of {pair[0]} and {pair[1]}" + out[m.end():]
        notes.append(f"“{m.group(0).strip()}” as **{pair[0]}** vs **{pair[1]}**")
    m = _OTHER.search(out)
    if m and len(pair) == 2:
        subj = (conv.recommended if here else "") or _subject(conv, page_players, page)
        other = pair[1] if subj == pair[0] else pair[0]
        out = out[:m.start()] + other + out[m.end():]
        notes.append(f"“{m.group(0)}” as **{other}**")
    if not named or len(named) < 2:
        m = _PLURAL.search(out)
        # "these players" points at what the page shows: only the conversation's own list/pair *on this page*.
        deictic = bool(m) and m.group(0).lower().startswith("these")
        if m and not re.search(r"\b(?:both|them)\b\s+(?:categories|ways)\b", out, re.I) and (here or not deictic):
            names = pair if len(pair) == 2 and (pair[0] in conv.discussed[:3] or not here) else (
                (conv.candidates[:5] if here else []) or pair)
            if len(names) >= 2:
                out = out[:m.start()] + _join(names) + out[m.end():]
                notes.append(f"“{m.group(0)}” as {_join([f'**{x}**' for x in names])}")
    w1 = _WHICH_ONE.search(out)
    if w1 and len(pair) == 2 and not named and (here or "these" not in w1.group(0).lower()):
        out = out.rstrip(" ?.!") + f", {pair[0]} or {pair[1]}?"
        notes.append(f"“{_WHICH_ONE.search(q).group(0) if _WHICH_ONE.search(q) else 'which one'}” as "
                     f"**{pair[0]}** or **{pair[1]}**")

    # 3. Singular references. With nobody named, “he/she” is the subject (or the player just recommended); when
    # the question names someone else first (“How does he compare with Elly?”), “he” is still the subject — but
    # a pronoun *after* a named player refers to that player (“a note to Elly that his strikeouts…”).
    m = _SINGULAR.search(out)
    subject = _subject(conv, page_players, page)
    # Accent-insensitive (cloud QA 2026-12-08): "José Ramírez" typed vs "Jose Ramirez" in the data; otherwise "pin him"
    # after his name was rewritten to the previous player. (NFKD keeps the string length for these accents.)
    _out_plain = _plain(out)
    first_named = min((_out_plain.find(_plain(n)) for n in named if _plain(n) in _out_plain), default=-1)
    if m and named and first_named >= 0 and m.start() > first_named:
        m = None
    if m and not named and m.group(0).lower().startswith("this") and not page_players and not here:
        # "Why did this player's numbers decline?" on a page with nobody selected: which player is on screen is
        # unknown, and the conversation's player was from another page — ask (evaluation 2026-12-07).
        return Rewrite(q, clarification="Which player do you mean? Select one on this page, or name him.")
    if m and (not named or (subject and subject not in named)):
        referent = ""
        if named:
            referent = subject
        elif conv.recommended and here:
            referent = conv.recommended
        elif len(conv.pair) == 2 and here and conv.pair[0] in conv.discussed[:2] and conv.pair[1] in conv.discussed[:2] \
                and not page_players:
            return Rewrite(q, clarification=f"Do you mean **{conv.pair[0]}** or **{conv.pair[1]}**?")
        else:
            referent = subject
        if referent:
            def repl(mm: re.Match[str]) -> str:
                word = mm.group(0).lower()
                return referent + "'s" if word in ("his", "hers") else referent

            out = _SINGULAR.sub(repl, out, count=0)
            notes.append(f"“{m.group(0)}” as **{referent}**")
    return Rewrite(out, notes)


def _plain(text: str) -> str:
    """Lower case without accents, one character per character (positions stay comparable)."""
    import unicodedata

    return "".join(unicodedata.normalize("NFKD", ch)[:1] for ch in str(text or "")).lower()
