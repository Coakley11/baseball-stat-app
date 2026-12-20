"""“Which one should I rank higher?” / “Which player better fits my strategy?” between two players.

Answered from the app's data (the last three seasons, per-season averages from the season table) and weighted by
the active strategy's categories (``strategy_context``): a category the strategy names counts; batting average
counts double when the strategy protects it. The answer names one player, shows the evidence table, and records
the recommendation in the research focus so “save that finding” / “move him higher” know who is meant.
Read-only: ranking changes still go through the confirmed A4 proposal.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from ami_assistant.strategy_context import StrategyProfile

RANK_BETWEEN = "rank_between"
_CUE = re.compile(r"\b(?:rank(?:ed)?\s+(?:him\s+|them\s+)?(?:higher|first|ahead|above)|"
                  r"(?:should|would|do)\s+i\s+rank\b[^?]+\bor\b[^?]+\b(?:higher|first|ahead)|(?:better|best)\s+fit|fits?\s+(?:my|the|this)\s+"
                  r"(?:strategy|plan|build|lineup)\s+better|(?:should|would)\s+i\s+(?:prefer|take|pick|choose|draft|go with)|"
                  r"who(?:m)?\s+(?:should|would)\s+i\s+(?:rank|prefer|take|pick|choose|go with)|"
                  r"which\s+(?:one|player|of\s+(?:them|the\s+two))\s+(?:should|would|is|fits|better|helps))\b", re.I)
_CAT_STAT = {"AVG": "BA", "BA": "BA", "OBP": "OBP", "R": "R", "HR": "HR", "RBI": "RBI", "SB": "SB", "SLG": "SLG",
             "OPS": "OPS"}
_DEFAULT = ("R", "HR", "RBI", "SB", "BA")
_RATE = ("BA", "OBP", "SLG", "OPS")


@dataclass
class Ranked:
    text: str
    winner: str
    pair: list[str]
    followups: list[str] = field(default_factory=list)
    finding: str = ""  # one-line summary a saved finding uses


def is_rank_between(question: str) -> bool:
    return bool(_CUE.search(str(question or "")))


def _categories(profile: StrategyProfile) -> tuple[list[str], str]:
    from ami_assistant import strategy_coach as coach

    if profile.categories:
        cats = [_CAT_STAT[c] for c in profile.categories if c in _CAT_STAT]
        if cats:
            return list(dict.fromkeys(cats)), f"the category priorities of **{profile.name}**"
    for oid in profile.objectives:
        obj = coach._BY_ID.get(oid)
        if obj and obj.categories:
            cats = [_CAT_STAT[c] for c in obj.categories if c in _CAT_STAT]
            if cats:
                src = f"**{profile.name}**'s goal" if profile.name else "your coaching goal"
                return list(dict.fromkeys(cats)), f"{src} ({obj.name.lower()})"
    return list(_DEFAULT), "standard 5×5 hitting categories (no strategy selected)"


def _line(ds: Any, pid: str, seasons: int = 3) -> dict[str, float] | None:
    y = ds.yearly
    lo = int(ds.latest_season) - seasons + 1
    rows = y[(y["playerID"] == pid) & (y["yearID"] >= lo)]
    if rows.empty:
        return None
    tot = rows.sum(numeric_only=True)
    n = int(rows["yearID"].nunique())
    ab = float(tot.get("AB", 0)) or 1.0
    h, bb, hbp, sf = (float(tot.get(k, 0)) for k in ("H", "BB", "HBP", "SF"))
    tb = h + float(tot.get("2B", 0)) + 2 * float(tot.get("3B", 0)) + 3 * float(tot.get("HR", 0))
    obp = (h + bb + hbp) / max(ab + bb + hbp + sf, 1.0)
    slg = tb / ab
    out = {k: float(tot.get(k, 0)) / n for k in ("R", "HR", "RBI", "SB", "G")}
    out.update({"BA": h / ab, "OBP": obp, "SLG": slg, "OPS": obp + slg, "seasons": n, "lo": lo,
                "hi": int(ds.latest_season)})
    return out


def _fmt(stat: str, v: float) -> str:
    return f"{v:.3f}".lstrip("0") if stat in _RATE else f"{v:.0f}"


def rank_between(names: list[str], ds: Any, profile: StrategyProfile, *, queue: list[str] | None = None,
                 settings: Any = None) -> Ranked | None:
    """With a saved strategy the recommendation is strategy_fit's, like every other fit answer; without one, the player
    who wins more of the weighted categories."""
    from ami_assistant.players import RESOLVED, resolve_player

    refs = []
    for n in names[:2]:
        res = resolve_player(ds, n)
        if res.status != RESOLVED or res.player is None:
            return None
        refs.append(res.player)
    window = int(getattr(settings, "window", 0) or 3)
    lines = [_line(ds, r.player_id, window) for r in refs]
    if any(x is None for x in lines):
        missing = [r.name for r, x in zip(refs, lines) if x is None]
        return Ranked(f"I don't have recent seasons for {', '.join(missing)} in the app's data, so I can't rank "
                      "them against each other.", "", [r.name for r in refs])
    a, b = lines
    cats, source = _categories(profile)
    protect_avg = profile.wants("balanced") or "BA" in profile.floors
    weights = {c: (2.0 if c == "BA" and protect_avg else 1.0) for c in cats}
    score = [0.0, 0.0]
    rows = ["| Per season (last " + str(window) + ") | " + refs[0].name + " | " + refs[1].name + " |", "|---|---|---|"]
    for c in cats:
        va, vb = a[c], b[c]
        if abs(va - vb) < (0.003 if c in _RATE else 0.5):
            cell_a, cell_b = _fmt(c, va), _fmt(c, vb)
        elif va > vb:
            score[0] += weights[c]
            cell_a, cell_b = f"**{_fmt(c, va)}**", _fmt(c, vb)
        else:
            score[1] += weights[c]
            cell_a, cell_b = _fmt(c, va), f"**{_fmt(c, vb)}**"
        label = "AVG (BA)" if c == "BA" else c
        rows.append(f"| {label}{' ×2' if weights[c] > 1 else ''} | {cell_a} | {cell_b} |")
    rows.append(f"| Games | {a['G']:.0f} | {b['G']:.0f} |")
    if score[0] == score[1]:
        winner_i = 0 if a["OPS"] >= b["OPS"] else 1
        head = (f"**Close call — lean {refs[winner_i].name}.** They split your categories evenly; "
                f"{refs[winner_i].name} has the higher OPS ({_fmt('OPS', max(a['OPS'], b['OPS']))}).")
    else:
        winner_i = 0 if score[0] > score[1] else 1
        head = (f"**Recommendation: rank {refs[winner_i].name} higher** — wins "
                f"{max(score):g} of {sum(weights.values()):g} weighted category points.")
    if profile.has_strategy:
        import strategy_fit as sf

        fits = [sf.evaluate(ds, profile, queue or [], r.player_id, settings=settings) for r in refs]
        if all(f.verdict != sf.UNKNOWN for f in fits):
            winner_i = 0 if (not fits[0].failed, fits[0].score) >= (not fits[1].failed, fits[1].score) else 1
            best, rest = fits[winner_i], fits[1 - winner_i]
            why = (f"{rest.name} does not meet your requirement: {rest.failed[0]}" if rest.failed and not best.failed else
                   f"fit {best.score} against {rest.score} of 100 for {profile.name}")
            close = not rest.failed and best.score - rest.score < 3
            head = f"**{'Close call — lean ' + best.name + '.' if close else 'Recommendation: rank ' + best.name + ' higher'}** — {why}."
    w, l = refs[winner_i].name, refs[1 - winner_i].name
    wl, ll = (a, b) if winner_i == 0 else (b, a)
    edges = [c for c in cats if (wl[c] < ll[c] and abs(wl[c] - ll[c]) >= (0.003 if c in _RATE else 0.5))]
    parts = [head, "\n".join(rows), "**Why**",
             f"- Weighted by {source}" + ("; batting average counts double because the strategy protects it." if protect_avg else "."),
             f"- {l} is ahead in " + (", ".join("AVG" if c == "BA" else c for c in edges) if edges else "none of them")
             + (" — worth it only if you need that category most." if edges else ".")]
    if wl["G"] < 0.8 * ll["G"]:
        parts.append(f"- Note: {w} played fewer games ({wl['G']:.0f} vs {ll['G']:.0f} a season), so per-season "
                     "totals understate him slightly when healthy — and carry more availability risk.")
    parts.append(f"_Data: app seasons {a['lo']}–{a['hi']}, per-season averages; general MLB stats, not your league's "
                 "availability. Nothing was changed — say “move him higher” to propose a queue change._")
    def stats(d: dict[str, float]) -> str:
        return ", ".join(f"{_fmt(c, d[c])} {'AVG' if c == 'BA' else c}" for c in cats)

    finding = (f"Rank {w} above {l}" + (f" for {profile.name}" if profile.name else "") +
               f" — per season {a['lo']}–{a['hi']}: {w} {stats(wl)}; {l} {stats(ll)}" +
               (" (AVG weighted double)." if protect_avg else "."))
    return Ranked("\n\n".join(parts), w, [refs[0].name, refs[1].name],
                  ["Save this finding", f"Move {w} higher in my queue", f"How has {l}'s batting average changed?"],
                  finding)
