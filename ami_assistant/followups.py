"""A6 (Part 2-F): up to three contextual next questions under an answer.

Each suggestion is a question AMI answers well in the same context (checked by
tests/test_ami_a6_draft_coach.py), never an instruction that would write anything — saving stays a
confirmed proposal. Draft-coach answers bring their own; this covers the general router's intents.
"""

from __future__ import annotations

from typing import Any, Mapping

MAX_FOLLOWUPS = 3


def _has_draft(session: Mapping[str, Any]) -> bool:
    from ami_assistant.tools.draft import _snapshot

    snap, proj = _snapshot(session)
    return bool(snap or proj)


def suggest_followups(intent: str, plan: Any, session: Mapping[str, Any], *, answer_ok: bool = True) -> list[str]:
    if not answer_ok:
        return []
    names = [getattr(p, "name", "") for p in (getattr(plan, "players", None) or []) if getattr(p, "name", "")]
    stats = [s for s in (getattr(plan, "stats", None) or []) if s]
    drafting = _has_draft(session)
    out: list[str] = []
    if intent == "draft_next":
        out = ["Which available player best fits my strategy?", "Am I falling behind in any category?",
               "Which positions should I prioritize early?"]
    elif intent == "compare" and len(names) >= 2:
        a, b = names[0], names[1]
        out = ([f"How would drafting {a} affect my team?", f"Who are some alternatives to {a}?"] if drafting else
               [f"How has {a}'s power changed?", f"How has {b}'s power changed?"])
        out.append(f"Who led in {stats[0] if stats else 'OPS'} from 2023 to 2025?")
    elif intent == "player_profile" and names:
        n = names[0]
        out = ([f"How would drafting {n} affect my team?", f"Who are some alternatives to {n}?"] if drafting else
               [f"How has {n}'s power changed?"])
        out.append(f"Compare {n} and Aaron Judge" if n != "Aaron Judge" else "Compare Aaron Judge and Juan Soto")
    elif intent == "leaderboard":
        stat = stats[0] if stats else "OPS"
        if drafting and stat in ("HR", "R", "RBI", "SB", "BA", "OBP", "SLG", "OPS"):
            out.append(f"Which available players provide the most {stat}?")
        if len(names) >= 2:
            out.append(f"Compare {names[0]} and {names[1]}")
        out.append("Which positions should I prioritize early?")
    elif intent == "strategy_coach":
        out = ["Show me more candidates", "Which positions should I prioritize early?",
               "Which players should I target in the later rounds?"]
    elif intent == "my_strategy":
        out = (["Which available player best fits my strategy?"] if drafting else []) + [
            "Which positions should I prioritize early?", "Help me identify undervalued players."]
    return list(dict.fromkeys(out))[:MAX_FOLLOWUPS]
