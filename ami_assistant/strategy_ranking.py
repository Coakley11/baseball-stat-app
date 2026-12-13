"""AMI A4: confirmed ranking changes to a Draft Strategy.

"Add Aaron Judge and Juan Soto to my Power-Hitting strategy", "Remove Pete Alonso from my Power strategy",
"Move Kyle Schwarber to #2", "Move Will Smith above Salvador Perez", "Move Judge up 2", "Pin Witt in my
Speed strategy", "Make Judge, Soto and Schwarber my top three". AMI turns the request into a list of
operations, previews them on a copy with the same ``draft_strategy_v2`` functions the editor uses
(``insert`` / ``remove`` / ``move`` / ``pin`` / ``unpin``) and shows the ranking before → after. Only the
user's **Save** applies them (``strategy_proposals.apply_proposal`` → one working-copy edit + the revision
check). The Global Queue is never read for writing and never changed; other strategies are untouched.
"""

from __future__ import annotations

import copy
import re
from typing import Any, Iterable

from ami_assistant.safety import clean_text

_STRAT = r"(?:strategy|plan)"
_WHERE = rf"(?:\s+(?:to|into|in|on|onto|from|off|out of|of|for)\s+(?:my|the|this)\s*[\"“']?[\w&+.' -]{{0,60}}?[\"”']?\s*(?:draft\s+)?{_STRAT})"
_ORDINALS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
             "ten": 10, "first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5}
_ADD = re.compile(rf"^\s*(?:please\s+)?(?:add|put|include|insert|rank)\s+(?P<who>.+?)(?:\s+at\s+(?P<at>.+?))?{_WHERE}\s*(?:at\s+(?P<at2>.+?))?\s*[.!]?$", re.I)
_REMOVE = re.compile(rf"^\s*(?:please\s+)?(?:remove|drop|delete|cut|take)\s+(?P<who>.+?)(?:\s+off|\s+out)?{_WHERE}\s*[.!]?$", re.I)
_PIN = re.compile(rf"^\s*(?:please\s+)?(?P<un>un)?pin\s+(?P<who>.+?)(?:{_WHERE})?\s*[.!]?$", re.I)
_MOVE = re.compile(
    rf"^\s*(?:please\s+)?(?:move|bump|raise|lower|push|shift)\s+(?P<who>.+?)\s+"
    rf"(?P<how>up|down|higher|lower|to|above|below|ahead of|behind|before|after)\b(?P<rest>.*?)(?:{_WHERE})?\s*[.!]?$", re.I)
_TOP = re.compile(rf"^\s*(?:please\s+)?(?:make|set|put)\s+(?P<who>.+?)\s+(?:as\s+)?(?:my|the)\s+top\s+(?P<n>\w+)\b(?:{_WHERE})?", re.I)
_SHORTLIST = re.compile(rf"^\s*(?:please\s+)?(?:shortlist|rank)[: ]\s*(?P<who>.+?)(?:{_WHERE})?\s*[.!]?$", re.I)
_SPLIT = re.compile(r"\s*(?:,|\band\b|&|\bthen\b)\s*", re.I)


def _names(chunk: str) -> list[str]:
    return [n.strip(" .\"'“”") for n in _SPLIT.split(chunk or "") if n.strip(" .\"'“”")]


def _position(text: str, queue_len: int) -> int | None:
    t = (text or "").strip().lower()
    if not t:
        return None
    if "top" in t or t in ("first", "1", "#1", "number one"):
        return 0
    if "bottom" in t or "end" in t or "last" in t:
        return queue_len
    m = re.search(r"#?\s*(\d{1,3})", t)
    if m:
        return max(0, int(m.group(1)) - 1)
    word = next((v for k, v in _ORDINALS.items() if re.search(rf"\b{k}\b", t)), None)
    return word - 1 if word else None


def is_ranking_request(question: str) -> bool:
    q = str(question or "").strip()
    if not q or (q.endswith("?") and not re.match(r"^\s*(?:can|could|would|will)\s+you\b", q, re.I)):
        return False
    q = re.sub(r"^\s*(?:can|could|would|will)\s+you\s+(?:please\s+)?", "", q, flags=re.I).rstrip("?")
    if re.search(r"\b(?:global\s+)?queue\b", q, re.I) and not re.search(_STRAT, q, re.I):
        return False  # the Global Queue is not AMI's to change
    if _TOP.search(q) or (_SHORTLIST.search(q) and re.search(_STRAT, q, re.I)):
        return True
    if _PIN.search(q) and re.search(_STRAT, q, re.I):
        return True
    return bool((_ADD.search(q) or _REMOVE.search(q) or _MOVE.search(q)) and re.search(_STRAT, q, re.I))


def _clean_request(question: str) -> str:
    return re.sub(r"^\s*(?:can|could|would|will)\s+you\s+(?:please\s+)?", "", str(question or ""), flags=re.I).strip().rstrip("?")


def _resolve(name: str, entries: list[dict[str, Any]], dataset: Any) -> dict[str, Any]:
    """{"name", "in_strategy", "verified", "position"} for one typed name."""
    from ami_assistant.tools.strategy import find_entry

    entry = find_entry(name, entries, name)
    if entry is not None:
        return {"name": entry["name"], "in_strategy": True, "verified": True, "position": entry.get("position", "")}
    if dataset is not None:
        try:
            from ami_assistant.players import RESOLVED, resolve_player

            res = resolve_player(dataset, name)
            if res.status == RESOLVED and res.player is not None:
                return {"name": res.player.name, "in_strategy": False, "verified": True, "position": ""}
        except Exception:
            pass
    return {"name": clean_text(name, 80), "in_strategy": False, "verified": False, "position": ""}


def parse_ops(question: str, entries: list[dict[str, Any]], dataset: Any = None) -> tuple[list[dict[str, Any]], list[str]]:
    """(operations, problems) for a ranking request against the strategy's current entries."""
    q = _clean_request(question)
    ops: list[dict[str, Any]] = []
    problems: list[str] = []
    n = len(entries)

    def need_present(who: str) -> dict[str, Any] | None:
        r = _resolve(who, entries, dataset)
        if not r["in_strategy"]:
            problems.append(f"{r['name']} isn't in this strategy.")
            return None
        return r

    m = _TOP.search(q)
    if m:
        names = _names(m.group("who"))
        want = _ORDINALS.get(m.group("n").lower()) or (int(m.group("n")) if m.group("n").isdigit() else len(names))
        if want != len(names):
            problems.append(f"You named {len(names)} players for a top {want}.")
        for i, who in enumerate(names):
            r = _resolve(who, entries, dataset)
            ops.append({"op": "move" if r["in_strategy"] else "add", "name": r["name"], "to": i, "index": i,
                        "verified": r["verified"]})
        return ops, problems
    m = _SHORTLIST.search(q)
    if m and re.search(_STRAT, q, re.I):
        for i, who in enumerate(_names(m.group("who"))):
            r = _resolve(who, entries, dataset)
            ops.append({"op": "move" if r["in_strategy"] else "add", "name": r["name"], "to": i, "index": i,
                        "verified": r["verified"]})
        return ops, problems
    m = _PIN.search(q)
    if m:
        for who in _names(m.group("who")):
            r = need_present(who)
            if r:
                ops.append({"op": "unpin" if m.group("un") else "pin", "name": r["name"]})
        return ops, problems
    m = _REMOVE.search(q)
    if m:
        for who in _names(m.group("who")):
            r = need_present(who)
            if r:
                ops.append({"op": "remove", "name": r["name"]})
        return ops, problems
    m = _ADD.search(q)
    if m:
        at = _position(m.group("at") or m.group("at2") or "", n)
        for i, who in enumerate(_names(m.group("who"))):
            r = _resolve(who, entries, dataset)
            if r["in_strategy"]:
                rank = next((k + 1 for k, e in enumerate(entries) if e["name"] == r["name"]), 0)
                problems.append(f"{r['name']} is already in this strategy (#{rank}).")
                continue
            ops.append({"op": "add", "name": r["name"], "index": None if at is None else at + i,
                        "verified": r["verified"]})
        return ops, problems
    m = _MOVE.search(q)
    if m:
        r = need_present(m.group("who"))
        if r is None:
            return ops, problems
        cur = next(k for k, e in enumerate(entries) if e["name"] == r["name"])
        how, rest = m.group("how").lower(), (m.group("rest") or "").strip()
        steps = re.search(r"(\d{1,3})", rest)
        if how in ("up", "higher"):
            to = cur - (int(steps.group(1)) if steps else 1)
        elif how in ("down", "lower"):
            to = cur + (int(steps.group(1)) if steps else 1)
        elif how == "to":
            to = _position(rest, n)
        else:
            other = need_present(re.sub(r"^\s*(?:of\s+)?", "", rest))
            if other is None:
                return ops, problems
            oi = next(k for k, e in enumerate(entries) if e["name"] == other["name"])
            # v2.move pops the player first: a target below him moves up one place.
            if how in ("above", "ahead of", "before"):
                to = oi if oi < cur else oi - 1
            else:
                to = oi + 1 if oi < cur else oi
        if to is None:
            problems.append("Where should it go? Say e.g. “to #3”, “up 2” or “above Juan Soto”.")
            return ops, problems
        ops.append({"op": "move", "name": r["name"], "to": max(0, min(int(to), n - 1))})
    return ops, problems


def apply_ops(strategy: dict[str, Any], ops: Iterable[dict[str, Any]], *, actor: str = "ami_confirmed") -> dict[str, Any]:
    """Apply operations with the editor's own functions (each raises StrategyError on an invalid change)."""
    import draft_strategy_v2 as v2

    s = strategy
    for op in ops:
        kind = op.get("op")
        if kind == "add":
            s = v2.insert(s, {"name": op["name"], "position": str(op.get("position") or ""), "source": "ami_confirmed"},
                          op.get("index"), source="ami_confirmed", actor=actor)
        elif kind == "remove":
            s = v2.remove(s, op["name"], actor=actor)
        elif kind == "move":
            s = v2.move(s, op["name"], int(op.get("to") or 0), actor=actor)
        elif kind == "pin":
            s = v2.pin(s, op["name"], actor=actor)
        elif kind == "unpin":
            s = v2.unpin(s, op["name"], actor=actor)
        elif kind == "note":
            # A player note in the user's own words (2026-12-08): saved with the ranking changes in the same edit.
            # It joins the player's earlier notes (owner 2026-12-10: another note never erases one).
            s = v2.add_note(s, op["name"], str(op.get("text") or "")[: v2.NOTE_MAX], source="ami_confirmed",
                            actor=actor)
    return s


def preview(strategy: dict[str, Any], ops: list[dict[str, Any]], *, top: int = 12) -> tuple[list[str], str]:
    """(before → after lines, error) computed on a copy; nothing is stored."""
    import draft_strategy_v2 as v2

    before = [e["name"] for e in strategy.get("queue") or [] if isinstance(e, dict)]
    try:
        after_s = apply_ops(copy.deepcopy(strategy), ops)
    except v2.StrategyError as exc:
        return [], str(exc)
    after = [e["name"] for e in after_s.get("queue") or [] if isinstance(e, dict)]
    pins = {str(p) for p in after_s.get("pins") or []}
    old_rank = {name: i + 1 for i, name in enumerate(before)}
    touched = {op["name"] for op in ops if op.get("op") != "note"}
    lines = []
    for i, name in enumerate(after):
        if i >= top and name not in touched:
            continue
        was = old_rank.get(name)
        change = "new" if was is None else ("" if was == i + 1 else f"was #{was}")
        pin = " 📌" if v2.player_key(name) in pins else ""
        lines.append(f"#{i + 1} {name}{pin}" + (f" ({change})" if change else ""))
    for name in before:
        if name not in after:
            lines.append(f"removed: {name} (was #{old_rank[name]})")
    lines.append(f"{len(before)} → {len(after)} players")
    return lines, ""
