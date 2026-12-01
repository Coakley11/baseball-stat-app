"""A6: conversational live-draft coaching (Part 2-E) and positional depth (Part 2-A).

Recognises the draft questions the general router answered badly (see docs/AMI_A6_DRAFT_COACH.md) and
answers them from the read-only ``draft_board`` tools:

* "Which available players provide the most stolen bases?"  → available pool only, never drafted players;
* "Which available player best fits my strategy?"             → selected strategy's categories + queue;
* "Should I draft a catcher now or wait?"                     → best now vs likely best at your next pick;
* "Am I falling behind in home runs?"                         → your team vs this draft's other teams;
* "How would drafting Kyle Schwarber affect my team?"         → before/after category totals and ranks;
* "Alternatives if Kyle Schwarber is selected?"               → closest available profiles;
* "Which positions should I prioritize early / can wait?", "later-round targets" → draft-specific when a
  draft is open, otherwise general (labelled so) from MLB positional depth.

Every answer says whether it is **general** or **tailored to this draft**, labels its numbers as
historical, and never drafts, queues or saves (AMI writes only through confirmed proposals).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping

from ami_assistant.players import RESOLVED, find_player_mentions
from ami_assistant.tools.draft_board import (
    CATEGORIES,
    PITCHING_CATS,
    POSITIONS,
    RATE_CATS,
    _profiles,
    board_state,
    category_from_text,
    window_label,
)

Call = Callable[[str, dict[str, Any]], Any]

DRAFT_COACH = "draft_coach"
NOT_A_PICK = "_AMI doesn't draft for you — make the pick on the draft page._"

_AVAIL = re.compile(r"\b(?:available|left|remaining|undrafted|still (?:on the board|out there|there)|on the board)\b")
_MOST = re.compile(r"\b(?:most|best|top|leaders?|leading|highest|lead|provide|give)\b")
_FIT = re.compile(r"\bfits? (?:with |for |into )?my (?:draft )?strateg|\bfor my (?:draft )?strateg|\bmatch(?:es)? my (?:draft )?strateg")
_POS_WORDS = (("catcher", "C"), ("first base", "1B"), ("first baseman", "1B"), ("second base", "2B"),
              ("second baseman", "2B"), ("third base", "3B"), ("third baseman", "3B"), ("shortstop", "SS"),
              ("outfielder", "OF"), ("outfield", "OF"))
_POS_RE = r"(?:catcher|c|first base(?:man)?|1b|second base(?:man)?|2b|third base(?:man)?|3b|shortstop|ss|outfield(?:er)?|of)"
_NOW_WAIT = re.compile(rf"\bnow or (?:wait|later)\b|\bwait (?:on|for|to (?:draft|take|get)) (?:a |an |my )?{_POS_RE}s?\b"
                       rf"|\b(?:draft|take|grab|get) (?:a |an |my )?{_POS_RE}s? (?:now|yet|this round|early)\b"
                       rf"|\bwhen should i (?:draft|take|get) (?:a |an |my )?{_POS_RE}s?\b")
_BEHIND = re.compile(r"\b(?:falling|fallen|fall|lagging|behind)\b|\bam i (?:weak|short|light|thin|good|strong|ok(?:ay)?) (?:in|on|at)\b"
                     r"|\bhow (?:am i|is my team|are we) doing (?:in|on|at)\b|\bdo i (?:need|have enough)\b")
_EFFECT = re.compile(r"\b(?:how (?:would|will|does)|what (?:would|will|does)|what happens if i|what if i|effect of|impact of|if i)\b"
                     r".*\b(?:draft|drafting|take|taking|pick|picking|select|selecting|add|adding)\b")
_EFFECT_NAME = re.compile(r"\b(?:draft|drafting|take|taking|pick|picking|select|selecting|add|adding)\s+(?:up\s+)?(?P<p>.+?)"
                          r"(?:\s+(?:affect|change|do|help|impact|mean|now|here|instead)\b|\?|$)", re.I)
_ALT = re.compile(r"\balternatives?\b|\bbackups?\b|\bplan b\b|\bpivots?\b|\bif (?P<p>.+?) (?:is|gets|was|goes|get) "
                  r"(?:taken|selected|drafted|gone|picked|off the board)\b|\binstead of\b|\bsimilar to\b")
_ALT_NAME = re.compile(r"(?:alternatives?|backups?|plan b|pivots?)\s+(?:if|to|for|in case)\s+(?P<p>.+?)(?:\s+(?:is|gets|was|goes)\b|\?|$)"
                       r"|\bif (?P<p2>.+?) (?:is|gets|was|goes|get) (?:taken|selected|drafted|gone|picked)"
                       r"|\binstead of (?P<p3>.+?)(?:\?|$)|\bsimilar to (?P<p4>.+?)(?:\?|$)", re.I)
_EARLY = re.compile(r"\bpositions?\b.*\b(?:prioriti[sz]e|early|first|scarce|scarcity|thin|shallow)\b"
                    r"|\b(?:prioriti[sz]e|scarce|scarcest|thinnest|shallowest)\b.*\bpositions?\b")
_WAIT = re.compile(r"\bpositions?\b.*\b(?:depth|deep|wait|later|late)\b|\b(?:deep|deepest)\b.*\bpositions?\b")
_LATE = re.compile(r"\b(?:later|late|final|last|deep|end)[- ](?:rounds?|picks?)\b|\blate[- ]round\b|\bdeep sleepers?\b")


@dataclass
class DraftAnswer:
    text: str
    kind: str
    followups: list[str] = field(default_factory=list)
    tools: list[str] = field(default_factory=list)


def _position(q: str) -> str:
    low = q.lower()
    for word, code in sorted(_POS_WORDS, key=lambda w: len(w[0]), reverse=True):
        if word in low:
            return code
    m = re.search(r"\b(1b|2b|3b|ss|of|c)\b", low)
    return m.group(1).upper() if m else ""


def _player_from(q: str, dataset: Any, pattern: re.Pattern | None = None) -> str:
    text = q
    if pattern is not None:
        m = pattern.search(q)
        if m:
            text = next((g for g in m.groupdict().values() if g), q)
    mentions = find_player_mentions(dataset, text)
    for m in mentions:
        if m.resolution.status == RESOLVED and m.resolution.player is not None:
            return m.resolution.player.name
    cleaned = re.sub(r"[?.!,]+$", "", text).strip()
    return cleaned if pattern is not None and text is not q and 2 <= len(cleaned) <= 40 else ""


def _fmt(cat: str, value: Any) -> str:
    if value is None:
        return "—"
    if cat in RATE_CATS:
        return f"{value:.3f}".lstrip("0") if value < 1 else f"{value:.3f}"
    return f"{value:.0f}" if abs(value - round(value)) < 0.05 or value >= 10 else f"{value:.1f}"


def _scope(board: dict[str, Any] | None) -> str:
    if not board:
        return ""
    pick = f", pick {board['current_pick']}" if board.get("current_pick") else ""
    return f"_Tailored to this draft ({board['page']}{pick})._"


def _hist(dataset: Any) -> str:
    return (f"_Numbers are each player's per-season average over {window_label(dataset)} (historical MLB stats, "
            "not projections)._")


def _blocked(res: Any) -> str | None:
    if res.ok:
        return None
    return res.message or "AMI couldn't read the draft for that."


# ------------------------------------------------------------------------------------------ handlers


def _category_leaders(q: str, cat: str, call: Call, dataset: Any) -> DraftAnswer:
    pos = _position(q)
    res = call("get_available_category_leaders", {"category": cat, "position": pos or None, "limit": 6})
    if not res.ok:
        return DraftAnswer(_blocked(res), "category_leaders", tools=[res.tool])
    d = res.data
    where = f" {d['position']}" if d["position"] else ""
    lines = [f"**Available{where} hitters with the most {cat}** (per season, {d['window']}):"]
    for i, r in enumerate(d["rows"], 1):
        extra = f" · page rank #{r['page_order']}" if r.get("page_order") else ""
        lines.append(f"{i}. **{r['player']}** ({r['position']}) — {_fmt(cat, r['value'])} {cat}{extra}")
    if not d["rows"]:
        lines.append("None of the available players have enough recent MLB at-bats to rank.")
    lines.append("")
    lines.append(f"Only players still available: {d['drafted_excluded']} drafted or rostered players are excluded. "
                 f"Pool: {d['pool_source']}.")
    lines.append(_hist(dataset))
    lines.append(_scope(board_like(d)))
    top = d["rows"][0]["player"] if d["rows"] else ""
    follow = ([f"How would drafting {top} affect my team?"] if top else []) + [
        f"Am I falling behind in {cat}?", "Who should I draft next?"]
    return DraftAnswer("\n".join(x for x in lines if x is not None), "category_leaders", follow, [res.tool])


def board_like(d: Mapping[str, Any]) -> dict[str, Any]:
    return {"page": d.get("page") or "draft page", "current_pick": d.get("current_pick")}


def _behind(q: str, cat: str, call: Call, dataset: Any) -> DraftAnswer:
    cats = [cat] if cat else list(CATEGORIES)
    res = call("get_team_category_standing", {"categories": list(CATEGORIES)})
    if not res.ok:
        return DraftAnswer(_blocked(res), "category_standing", tools=[res.tool])
    d = res.data
    rows = {r["category"]: r for r in d["rows"]}
    lines = []

    def verdict(r: Mapping[str, Any]) -> str:
        n = r["teams"]
        third = max(1, n // 3)
        return ("you're ahead" if r["rank"] <= third else
                "you're falling behind" if r["rank"] > n - third else "you're in the middle")

    for c in cats:
        r = rows[c]
        if r["rank"] is None or not cat:
            continue
        unit = f"{c} per hitter per season ({_fmt(c, r['total'])} combined)" if r["per_hitter"] else c
        lines.append(f"**{c}: {verdict(r)}** — your drafted hitters average **{_fmt(c, r['mine'])}** {unit}, "
                     f"**#{r['rank']} of {r['teams']}** teams in this draft (best {_fmt(c, r['league_best'])}, "
                     f"typical {_fmt(c, r['median_other'])}).")
    if not cat:
        ranked = [r for r in d["rows"] if r["rank"]]
        weak = sorted(ranked, key=lambda r: -r["rank"])[:3]
        strong = sorted(ranked, key=lambda r: r["rank"])[:2]
        lines.append("**Weakest categories:** " + ", ".join(f"{r['category']} (#{r['rank']} of {r['teams']})" for r in weak))
        lines.append("**Strongest:** " + ", ".join(f"{r['category']} (#{r['rank']} of {r['teams']})" for r in strong))
        cat = weak[0]["category"] if weak else "HR"
    lines += ["", "| | You | Rank |", "|---|---|---|"]
    lines += [f"| {r['category']}{' (per hitter)' if r['per_hitter'] else ''} | {_fmt(r['category'], r['mine'])} | "
              f"#{r['rank']} of {r['teams']} |" for r in d["rows"] if r["rank"]]
    lines.append("")
    lines.append(f"Compared: your {d['my_hitters']} drafted hitters vs the other {d['teams_compared'] - 1} teams on this "
                 "board. Counting stats are per drafted hitter, so teams that have made more picks aren't favoured.")
    if d["not_in_data"]:
        lines.append(f"Not counted (no recent MLB hitting): {', '.join(d['not_in_data'])}.")
    if d.get("page_category_needs"):
        lines.append(f"The draft page's own category needs: {', '.join(d['page_category_needs'])}.")
    lines.append(_hist(dataset))
    lines.append(_scope(board_like(d)))
    follow = [f"Which available players provide the most {cat}?", "Which available player best fits my strategy?",
              "Who should I draft next?"]
    return DraftAnswer("\n".join(lines), "category_standing", follow, [res.tool])


def _effect(q: str, call: Call, dataset: Any) -> DraftAnswer | None:
    name = _player_from(q, dataset, _EFFECT_NAME)
    if not name:
        return None
    res = call("simulate_draft_pick_effect", {"player": name})
    if not res.ok:
        if res.data.get("drafted"):
            return DraftAnswer(f"**{name} is already drafted** in this draft, so he can't be your pick.\n\n"
                               f"Ask “Who are some alternatives to {name}?” for available players like him.",
                               "pick_effect", [f"Who are some alternatives to {name}?", "Who should I draft next?"],
                               [res.tool])
        return DraftAnswer(_blocked(res), "pick_effect", tools=[res.tool])
    d = res.data
    lines = [f"**If you draft {d['player']}** ({d['position'] or 'position unknown'}):"]
    if d["fills_needed"]:
        lines.append(f"- Fills an open position: **{', '.join(d['fills_needed'])}**.")
    elif d["needed_positions"]:
        lines.append(f"- Doesn't fill an open position (still open: {', '.join(d['needed_positions'])}).")
    if not d["in_data"]:
        lines.append("- No recent MLB hitting in AMI's data, so category effects can't be estimated here.")
    else:
        up = [r for r in d["rows"] if r["rank_before"] and r["rank_after"] and r["rank_after"] < r["rank_before"]]
        down = [r for r in d["rows"] if r["rank_before"] and r["rank_after"] and r["rank_after"] > r["rank_before"]]
        adds = [f"+{_fmt(r['category'], r['after'] - r['before'])} {r['category']}" for r in d["rows"]
                if r["category"] in ("HR", "R", "RBI", "SB") and r["after"] is not None and r["before"] is not None]
        lines.append(f"- Adds about {', '.join(adds)} per season to your team.")
        if up:
            lines.append("- Moves you up in: " + ", ".join(f"**{r['category']}** (#{r['rank_before']} → #{r['rank_after']})"
                                                          for r in up) + ".")
        if down:
            lines.append("- Costs you rank in: " + ", ".join(f"**{r['category']}** (#{r['rank_before']} → #{r['rank_after']})"
                                                            for r in down) + ".")
        if not up and not down:
            lines.append(f"- No change in your category ranks among the {d['teams_compared']} teams.")
        lines += ["", "| | Now | With him | Rank |", "|---|---|---|---|"]
        for r in d["rows"]:
            rank = ((f"#{r['rank_before']} → #{r['rank_after']}" if r["rank_before"] != r["rank_after"]
                     else f"#{r['rank_after']}") if r["rank_after"] else "—")
            lines.append(f"| {r['category']} | {_fmt(r['category'], r['before'])} | {_fmt(r['category'], r['after'])} | {rank} |")
        lines.append("")
        lines.append("_Ranks compare counting stats per drafted hitter and rates as team averages._")
    row = d.get("page_row") or {}
    page_bits = [f"{k} {row[k]}" for k in ("Decision Score", "Player Grade", "Roster Fit Score") if k in row]
    if page_bits:
        lines.append(f"The draft page rates him: {' · '.join(page_bits)}.")
    lines.append("For projection-based impact, use the page's **Simulated Next Pick** panel.")
    lines.append(_hist(dataset))
    lines.append(_scope(board_like(d)))
    lines.append(NOT_A_PICK)
    return DraftAnswer("\n".join(lines), "pick_effect",
                       [f"Who are some alternatives to {d['player']}?", "Am I falling behind in any category?",
                        "Who should I draft next?"], [res.tool])


def _alternatives(q: str, call: Call, dataset: Any) -> DraftAnswer | None:
    name = _player_from(q, dataset, _ALT_NAME)
    if not name:
        return None
    res = call("get_draft_alternatives", {"player": name, "limit": 4})
    if not res.ok:
        return DraftAnswer(_blocked(res), "alternatives", tools=[res.tool])
    d = res.data
    status = "" if d["available"] else f" ({d['player']} is already drafted.)"
    lines = [f"**Available alternatives to {d['player']}**{status} — {d['basis']}:"]
    keys = [c for c in ("HR", "R", "RBI", "SB", "OPS") if c in (d["target_profile"] or {})] or ["HR", "SB", "OPS"]
    if d["target_profile"]:
        lines.append(f"{d['player']}: " + ", ".join(f"{_fmt(k, d['target_profile'][k])} {k}" for k in keys))
    for i, a in enumerate(d["alternatives"], 1):
        stats = ", ".join(f"{_fmt(k, a['profile'].get(k))} {k}" for k in keys)
        lines.append(f"{i}. **{a['player']}** ({a['position']}) — {stats}")
    if not d["alternatives"]:
        lines.append("No available hitter with recent MLB history is close.")
    lines.append(f"All are still available (pool: {d['pool_source']}).")
    lines.append(_hist(dataset))
    lines.append(_scope(board_like(d)))
    first = d["alternatives"][0]["player"] if d["alternatives"] else ""
    follow = ([f"How would drafting {first} affect my team?"] if first else []) + [
        f"Compare {d['player']} and {first}" if first else "Who should I draft next?", "Who should I draft next?"]
    return DraftAnswer("\n".join(lines), "alternatives", list(dict.fromkeys(follow))[:3], [res.tool])


def _now_or_wait(q: str, call: Call, dataset: Any) -> DraftAnswer:
    pos = _position(q) or "C"
    res = call("get_position_outlook", {"position": pos})
    if not res.ok:
        return DraftAnswer(_blocked(res), "now_or_wait", tools=[res.tool])
    d = res.data
    o = d["positions"][0]
    now, later = o["best_now"], o["likely_at_next_pick"]
    if not now:
        return DraftAnswer(f"There are no available {pos} players in this draft.", "now_or_wait", tools=[res.tool])
    need = pos in [p.upper() for p in d["needed_positions"]]
    gap = d["picks_until_next"]
    drop, label = _drop(now, later)
    taken = o["likely_taken_before_next_pick"]
    same = later is not None and normalize(later["player"]) == normalize(now["player"])
    if same:
        verdict = f"**You can probably wait.** {now['player']} is likely to still be there at your next pick."
    elif later is None:
        verdict = f"**Lean now.** Every available {pos} is likely gone before your next pick."
    elif drop is not None and drop >= 6:
        verdict = f"**Lean now.** The best {pos} falls off by about {drop:.0f} {label} points before your next pick."
    elif len(taken) >= 3:
        verdict = f"**Lean now.** {len(taken)} of the top {pos}s are likely gone before you pick again."
    else:
        verdict = f"**You can wait.** The drop-off at {pos} before your next pick looks small."
    if need and verdict.startswith("**You can"):
        verdict += f" (You still need a {pos}, so take one by the time the drop-off arrives.)"
    lines = [verdict]
    keys = ("HR", "R", "RBI", "SB", "OPS")

    def line(prof: Mapping[str, Any] | None) -> str:
        return ", ".join(f"{_fmt(k, prof.get(k))} {k}" for k in keys if prof and prof.get(k) is not None)

    lines.append(f"- Best {pos} now: **{now['player']}**" + (f" — {line(o['best_now_profile'])}" if o["best_now_profile"] else ""))
    if later and not same:
        lines.append(f"- Likely best {pos} at your next pick ({gap} picks away): **{later['player']}**"
                     + (f" — {line(o['later_profile'])}" if o["later_profile"] else ""))
    if taken:
        lines.append(f"- Likely gone before then: {', '.join(taken)}")
    surv = now.get("Survival Probability")
    if surv is not None:
        lines.append(f"- The page's Survival Probability for {now['player']}: {surv}.")
    lines.append(f"- {pos} is {'an open position on your roster' if need else 'not one of your open positions'}.")
    lines.append(f"_How: assumes the next {gap} picks follow {d['method']}._")
    lines.append(_hist(dataset))
    lines.append(_scope(board_like(d)))
    lines.append(NOT_A_PICK)
    return DraftAnswer("\n".join(lines), "now_or_wait",
                       [f"How would drafting {now['player']} affect my team?",
                        "Which positions have enough depth that I can wait?", "Who should I draft next?"], [res.tool])


def normalize(name: str) -> str:
    from live_draft_player_identity import normalized_player_key

    return normalized_player_key(name)


def _strategy_fit(call: Call, dataset: Any) -> DraftAnswer:
    strat = call("get_my_strategy", {})
    cats, queue, sname = [], [], ""
    if strat.ok:
        view = strat.data.get("saved") or strat.data.get("unsaved") or {}
        sname = view.get("name") or ""
        cats = list((view.get("preferences") or {}).get("category_priorities") or [])
        queue = [e.get("name") for e in view.get("entries") or [] if e.get("name")]
    res = call("rank_available_for_categories", {"categories": cats or ["HR", "R", "RBI", "SB", "OPS"],
                                                  "queue": queue, "limit": 5})
    if not res.ok:
        return DraftAnswer(_blocked(res), "strategy_fit", tools=[strat.tool, res.tool])
    d = res.data
    head = (f"**Best available fits for your {sname} strategy**" if sname else "**Best available fits**") + \
        f" (weights {', '.join(d['categories'])}{'' if cats else ' — no category priorities saved, so a balanced set'}):"
    lines = [head]
    if d["queued_available"]:
        lines.append("From your strategy's queue, still available: " +
                     ", ".join(f"**{q['player']}**" for q in d["queued_available"]) + ".")
    if d["queued_drafted"]:
        lines.append("Already drafted from your queue: " + ", ".join(d["queued_drafted"]) + ".")
    lines.append("")
    lines.append("Best category fit among all available hitters:")
    for i, r in enumerate(d["rows"], 1):
        top = sorted(r["z"].items(), key=lambda kv: -kv[1])[:2]
        why = ", ".join(f"{_fmt(c, r['profile'][c])} {c}" for c, _ in top)
        lines.append(f"{i}. **{r['player']}** ({r['position']}) — fit {r['score']:+.2f}; strongest: {why}")
    if not strat.ok:
        lines.append("")
        lines.append(f"_No saved strategy to read ({strat.message or 'none selected'}), so this uses a balanced category set._")
    lines.append("_Fit = average standard score in those categories among available hitters._")
    lines.append(_hist(dataset))
    lines.append(_scope(board_like(d)))
    lines.append(NOT_A_PICK)
    first = d["queued_available"][0]["player"] if d["queued_available"] else (d["rows"][0]["player"] if d["rows"] else "")
    follow = ([f"How would drafting {first} affect my team?"] if first else []) + [
        "Am I falling behind in any category?", "Should I draft a catcher now or wait?"]
    return DraftAnswer("\n".join(lines), "strategy_fit", follow, [strat.tool, res.tool])


# ------------------------------------------------------------------------- positional depth (A)


def general_position_depth(dataset: Any) -> list[dict[str, Any]]:
    """Per position: hitters averaging ≥400 AB and the OPS of the #1, #6 and #12 best (MLB, last 3 seasons)."""
    out = []
    profs = [p for p in _profiles(dataset).values() if isinstance(p, dict) and p["AB"] >= 400 and p["OPS"]]
    for pos in POSITIONS[:-1]:
        at = sorted((p for p in profs if p["position"] == pos), key=lambda p: -p["OPS"])
        solid = [p for p in at if p["OPS"] >= 0.780]
        out.append({"position": pos, "regulars": len(at), "solid": len(solid),
                    "top": [p["name"] for p in at[:3]],
                    "ops_1": at[0]["OPS"] if at else None, "ops_6": at[5]["OPS"] if len(at) > 5 else None,
                    "ops_12": at[11]["OPS"] if len(at) > 11 else None})
    # OF has three slots per team: compare per starting slot.
    for row in out:
        row["per_slot"] = row["solid"] / (3 if row["position"] == "OF" else 1)
    return sorted(out, key=lambda r: r["per_slot"])


def _depth(kind: str, call: Call, dataset: Any, board: dict[str, Any] | None) -> DraftAnswer:
    if board is not None:
        res = call("get_position_outlook", {})
        if not res.ok:
            return DraftAnswer(_blocked(res), f"depth_{kind}", tools=[res.tool])
        d = res.data
        rows = []
        for o in d["positions"]:
            drop, label = _drop(o["best_now"], o["likely_at_next_pick"])
            if o["best_now"] and not o["likely_at_next_pick"]:
                drop = 99.0
            rows.append({**o, "drop": drop, "label": label})
        ranked = sorted((r for r in rows if r["best_now"]), key=lambda r: (-(r["drop"] or 0), r["available"]))
        pick = ranked[:3] if kind == "early" else list(reversed(ranked))[:3]
        lines = ["**Positions to prioritize now** (biggest drop-off before your next pick):" if kind == "early"
                 else "**Positions you can wait on** (smallest drop-off before your next pick):"]
        for r in pick:
            later = (r["likely_at_next_pick"] or {}).get("player")
            if later is None:
                tail = "none likely left by your next pick"
            elif r["drop"] is not None:
                tail = f"likely {later} at your next pick ({r['drop']:.0f} {r['label']} points lower)"
            else:
                tail = f"likely {later} at your next pick"
            lines.append(f"- **{r['position']}** — best now {r['best_now']['player']}; {tail}; {r['available']} available")
        if d["needed_positions"]:
            lines.append(f"Your open positions: {', '.join(d['needed_positions'])}.")
        lines.append(f"_How: assumes the next {d['picks_until_next']} picks follow {d['method']}._")
        lines.append(_scope(board_like(d)))
        first = pick[0]["position"] if pick else "C"
        return DraftAnswer("\n".join(lines), f"depth_{kind}",
                           [f"Should I draft a {_POS_NAME.get(first, first)} now or wait?",
                            "Which available player best fits my strategy?",
                            "Which positions have enough depth that I can wait?" if kind == "early"
                            else "Which positions should I prioritize early?"], [res.tool])
    depth = general_position_depth(dataset)
    win = window_label(dataset)
    if kind == "early":
        pick = depth[:3]
        lines = ["**Positions to prioritize early** — the thinnest at the top:"]
    else:
        pick = list(reversed(depth))[:3]
        lines = ["**Positions with enough depth to wait on:**"]
    for r in pick:
        slot = " (three OF starting slots per team, so per slot that's fewer)" if r["position"] == "OF" else ""
        lines.append(f"- **{r['position']}** — {r['solid']} regulars averaged an .780+ OPS{slot}; OPS of the #1/#6/#12: "
                     f"{_fmt('OPS', r['ops_1'])} / {_fmt('OPS', r['ops_6'])} / {_fmt('OPS', r['ops_12'])}. "
                     f"Top: {', '.join(r['top'])}.")
    lines.append("")
    lines.append(f"_General advice: no draft is open, so this uses MLB positional depth ({win}, hitters averaging 400+ AB "
                 "per season). Open your draft (Draft Assistant Simulator or Live Draft Room) for advice tailored to "
                 "your league's roster slots and who's still available._")
    return DraftAnswer("\n".join(lines), f"depth_{kind}",
                       ["Which positions have enough depth that I can wait?" if kind == "early"
                        else "Which positions should I prioritize early?",
                        "Which players should I target in the later rounds?", "Help me identify undervalued players."])


_POS_NAME = {"C": "catcher", "1B": "first baseman", "2B": "second baseman", "3B": "third baseman", "SS": "shortstop",
             "OF": "outfielder"}


def _late_targets(call: Call, dataset: Any, board: dict[str, Any] | None) -> DraftAnswer:
    if board is not None:
        rows = []
        for idx, r in enumerate(board["pool"], 1):
            model, market = r.get("Model Rank"), r.get("Market Rank")
            if isinstance(model, (int, float)) and isinstance(market, (int, float)) and market - model >= 15:
                rows.append((market - model, idx, r))
        rows.sort(key=lambda t: -t[0])
        if rows:
            lines = ["**Later-round targets in this draft** — the page's model ranks them well ahead of the market:"]
            for gap, _, r in rows[:6]:
                lines.append(f"- **{r['player']}** ({r.get('Primary Position', '?')}) — Model Rank {r['Model Rank']} vs "
                             f"Market Rank {r['Market Rank']} ({gap:.0f} spots of value)")
            lines.append("They're likely to last longer than their value suggests, so you can take them later than the model would.")
            lines.append(_scope(board))
            return DraftAnswer("\n".join(lines), "late_targets",
                               [f"How would drafting {rows[0][2]['player']} affect my team?",
                                "Which positions have enough depth that I can wait?", "Who should I draft next?"])
    res = call("get_sleepers_busts", {})
    if res.ok and res.data.get("sleepers"):
        lines = ["**Later-round targets** — from the Fantasy Sleepers & Busts page's sleeper list:"]
        for r in res.data["sleepers"][:6]:
            lines.append(f"- **{r.get('player')}** ({r.get('Primary Position', '?')})"
                         + (f" — Market Rank {r['Market Rank']}" if r.get("Market Rank") else ""))
        source = [res.tool]
    else:
        trend = call("get_trend_leaders", {"stat": "OPS", "direction": "improving", "top_n": 8})
        source = [res.tool, trend.tool]
        lines = ["**Later-round targets** — hitters whose OPS has been improving fastest (Trends):"]
        for r in (trend.data.get("rows") or [])[:6] if trend.ok else []:
            lines.append(f"- **{r.get('player')}**" + (f" — OPS {r.get('latest')}" if r.get("latest") else ""))
    lines.append("")
    lines.append("_General advice: no draft is open. During a draft, ask again and AMI will use who is still available "
                 "and the page's Model vs Market ranks._")
    return DraftAnswer("\n".join(lines), "late_targets",
                       ["Help me identify undervalued players.", "Which positions should I prioritize early?",
                        "Which positions have enough depth that I can wait?"], source)


# --------------------------------------------------------------------------------------------- entry


def handle_draft_question(session: Mapping[str, Any], question: str, *, dataset: Any, call: Call) -> DraftAnswer | None:
    """A6 entry point. None when the question isn't one of these draft questions."""
    q = str(question or "").strip()
    low = q.lower()
    if not q:
        return None
    if _EARLY.search(low) and "trade" not in low:
        return _depth("early", call, dataset, board_state(session))
    if _WAIT.search(low) and "trade" not in low:
        return _depth("wait", call, dataset, board_state(session))
    if _LATE.search(low) and re.search(r"\b(?:target|draft|take|sleeper|value|who|which)\b", low):
        return _late_targets(call, dataset, board_state(session))
    board = board_state(session)
    cat = category_from_text(low)
    if board is None:
        if _AVAIL.search(low) and _MOST.search(low) and cat:
            # Never answer "available" with an unfiltered leaderboard (browser QA 2026-11-30).
            return DraftAnswer(
                f"**I can't tell who's still available**: no draft is open in this session. Start or resume one in "
                f"Draft Assistant Simulator or the Live Draft Room and ask again; I'll rank only undrafted players.\n\n"
                f"_General question instead? Ask “Who led in {cat} from 2023 to 2025?” (every player, drafted or not)._",
                "category_leaders", [f"Who led in {cat} from 2023 to 2025?", "Which positions should I prioritize early?"])
        return None
    if _FIT.search(low):
        return _strategy_fit(call, dataset)
    if _NOW_WAIT.search(low):
        return _now_or_wait(q, call, dataset)
    if _AVAIL.search(low) and _MOST.search(low):
        pitch = next((c for c in PITCHING_CATS if re.search(rf"\b{c.lower()}\b", low)), "")
        if pitch or re.search(r"\b(?:strikeouts|saves|wins|era|whip)\b", low):
            return DraftAnswer("AMI's season data covers hitting only, so it can't rank available pitchers by "
                               "that category. The draft page's projections and Best Available table can.",
                               "category_leaders", ["Who should I draft next?"])
        if cat:
            return _category_leaders(q, cat, call, dataset)
    if cat and _BEHIND.search(low) or re.search(r"\b(?:falling behind|behind)\b.*\bcategor", low):
        return _behind(q, cat, call, dataset)
    if _ALT.search(q):
        ans = _alternatives(q, call, dataset)
        if ans is not None:
            return ans
    if _EFFECT.search(low):
        ans = _effect(q, call, dataset)
        if ans is not None:
            return ans
    return None


def _drop(now: Mapping[str, Any] | None, later: Mapping[str, Any] | None) -> tuple[float | None, str]:
    """How much the best player at a position falls off by your next pick, on one comparable scale:
    the page's Player Grade when both rows carry it, else AMI's historical value score (x10)."""
    if not now or not later:
        return None, ""
    a, b = now.get("Player Grade"), later.get("Player Grade")
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return float(a) - float(b), "Player Grade"
    a, b = now.get("value"), later.get("value")
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return (float(a) - float(b)) * 10, "value"
    return None, ""
