"""Fuller answers for three evaluation cases rated "correct but thin" (owner follow-up 2026-12-08).

* "Why did Mookie Betts's numbers decline?" — separates lost playing time from a real drop in hitting rates, season by
  season, with age; says plainly what the data can't see (injuries, role, mechanics).
* "Why is Bobby Witt Jr. ranked higher than Freddie Freeman?" — the user's own ranking first (positions in the selected
  strategy, their notes), then whether the data agrees.
* Draft questions with no draft open — keep the honest "no draft in progress" and add what *is* useful before a draft:
  position depth for a now-or-wait question, or the strategy's next targets.

Only the app's season table and the selected strategy are used; nothing is invented, nothing is written.
"""

from __future__ import annotations

import re
from typing import Any, Mapping

DECLINE = re.compile(
    r"\bwhy\b.*\b(?:declin\w*|regress\w*|slump\w*|struggl\w*|(?:get|got|getting|gotten)\s+worse)\b"
    r"|\bwhy\b.*\b(?:numbers?|stats?|production|performance|average|avg|ops|obp|slugging|power|hitting|batting|"
    r"home runs?|output)\b.*\b(?:drop\w*|fall\w*|fell|worse|go(?:ne)? down|went down|dip\w*)\b", re.I)
# "I dropped him", "dropped from my roster": a roster move, not a decline in production.
_ROSTER_DROP = re.compile(r"\b(?:i|we|you)\s+(?:dropped|drop|released|cut|benched)\b|\bdropped\s+(?:him|her|them)\b", re.I)


def is_decline_question(question: str) -> bool:
    q = str(question or "")
    return bool(DECLINE.search(q)) and not _ROSTER_DROP.search(q)
WHY_RANKED = re.compile(r"\bwhy\b.*\b(?:ranked|rank|have|put|is)\b.*\b(?:higher|above|ahead|over|first|before)\b", re.I)
_RATE = ("BA", "OBP", "SLG", "OPS")


def _fmt(stat: str, v: float) -> str:
    return f"{v:.3f}".lstrip("0") if stat in _RATE else f"{v:.0f}"


def _seasons(ds: Any, pid: str, n: int = 4) -> list[dict[str, float]]:
    y = ds.yearly
    rows = y[(y["playerID"] == pid) & (y["yearID"] > int(ds.latest_season) - n)]
    out = []
    for year, g in rows.groupby("yearID"):
        t = g.sum(numeric_only=True)
        ab = float(t.get("AB", 0)) or 0.0
        if ab <= 0:
            continue
        h, bb, hbp, sf = (float(t.get(k, 0)) for k in ("H", "BB", "HBP", "SF"))
        tb = h + float(t.get("2B", 0)) + 2 * float(t.get("3B", 0)) + 3 * float(t.get("HR", 0))
        obp = (h + bb + hbp) / max(ab + bb + hbp + sf, 1.0)
        out.append({"year": int(year), "G": float(t.get("G", 0)), "AB": ab, "HR": float(t.get("HR", 0)),
                    "SB": float(t.get("SB", 0)), "BA": h / ab, "OBP": obp, "SLG": tb / ab, "OPS": obp + tb / ab,
                    "birth": float(g["birthYear"].dropna().iloc[0]) if "birthYear" in g and g["birthYear"].notna().any()
                    else None})
    return out


def explain_decline(ds: Any, name: str) -> str | None:
    from ami_assistant.players import RESOLVED, resolve_player

    res = resolve_player(ds, name)
    if res.status != RESOLVED or res.player is None:
        return None
    rows = _seasons(ds, res.player.player_id)
    if len(rows) < 2:
        return f"I only have one recent season for {res.player.name}, so there's no decline to explain from the app's data."
    last, prior = rows[-1], rows[:-1]
    avg = {k: sum(r[k] for r in prior) / len(prior) for k in ("G", "AB", "HR", "SB", "BA", "OBP", "SLG", "OPS")}
    g_drop = (avg["G"] - last["G"]) / max(avg["G"], 1)
    ops_drop = avg["OPS"] - last["OPS"]
    hr_rate_prior = avg["HR"] / max(avg["AB"], 1)
    hr_rate_last = last["HR"] / max(last["AB"], 1)
    parts_lead = []
    if g_drop >= 0.2:
        parts_lead.append(f"playing time ({last['G']:.0f} games in {last['year']} vs {avg['G']:.0f} a season before)")
    if ops_drop >= 0.040:
        parts_lead.append(f"a real drop in hitting rates (OPS {_fmt('OPS', last['OPS'])} vs "
                          f"{_fmt('OPS', avg['OPS'])})")
    if not parts_lead:
        lead = (f"**{res.player.name}'s {last['year']} wasn't a clear decline** — playing time and OPS are close to "
                f"his previous seasons (OPS {_fmt('OPS', last['OPS'])} vs {_fmt('OPS', avg['OPS'])}).")
    else:
        lead = f"**{res.player.name}'s {last['year']} dip is mostly " + " and ".join(parts_lead) + ".**"
    table = ["| Season | G | AB | HR | SB | BA | OBP | SLG | OPS |", "|---|---|---|---|---|---|---|---|---|"] + [
        f"| {r['year']} | {r['G']:.0f} | {r['AB']:.0f} | {r['HR']:.0f} | {r['SB']:.0f} | {_fmt('BA', r['BA'])} | "
        f"{_fmt('OBP', r['OBP'])} | {_fmt('SLG', r['SLG'])} | {_fmt('OPS', r['OPS'])} |" for r in rows]
    why = []
    if g_drop >= 0.2:
        why.append("- Fewer games means lower counting stats (HR, R, RBI, SB) even if he hit just as well — check his "
                   "per-game production before marking him down.")
    if ops_drop >= 0.040:
        which = [s for s in ("BA", "OBP", "SLG") if avg[s] - last[s] >= 0.015]
        why.append(f"- The rates fell in {', '.join(which) if which else 'OPS overall'}"
                   + (f"; his home-run rate went from one per {1 / hr_rate_prior:.0f} AB to one per "
                      f"{1 / hr_rate_last:.0f} AB." if hr_rate_prior > 0 and hr_rate_last > 0 else "."))
    if last.get("birth") and parts_lead:
        age = last["year"] - int(last["birth"])
        why.append(f"- He was about {age} in {last['year']}" + (" — an age where gradual decline is common." if age >= 32
                                                                else "."))
    why.append("- The app's data can't see the cause — injuries, a new role, lineup spot or a swing change. Check news "
               "before treating it as permanent.")
    return "\n\n".join([lead, "\n".join(table), "**What it shows**", "\n".join(why),
                        f"_App season table {rows[0]['year']}–{last['year']}; rates from season totals._"])


def why_ranked_lead(session: Mapping[str, Any], profile: Any, names: list[str]) -> str:
    """“You ranked X #1 and Y #4 …”, with the user's notes, before the data comparison."""
    from ami_assistant.strategy_context import selected_strategy
    from ami_assistant.strategy_review import queue_names

    if not profile.has_strategy:
        return ""
    queue = [n.lower() for n in queue_names(session)]
    def rank(n: str) -> int:
        n = n.lower()
        return next((i for i, q in enumerate(queue, 1) if q == n or q.startswith(n) or n.startswith(q)), 0)
    sel = selected_strategy(session)
    notes = {}
    try:
        import draft_strategy_work as work

        rec = (session.get(work.WORK_KEY) or {}).get(sel.get("id")) or {}
        notes = (rec.get("strategy") or {}).get("notes") or {}
    except Exception:
        notes = {}
    bits = []
    for n in names[:2]:
        r = rank(n)
        bits.append(f"{n} #{r}" if r else f"{n} (not in your queue)")
    line = f"**In {profile.name} you have " + " and ".join(bits) + ".**"
    said = []
    for n in names[:2]:
        note = notes.get(n.lower()) if isinstance(notes, dict) else None
        text = (note or {}).get("text") if isinstance(note, dict) else None
        if text:
            said.append(f"Your note on {n}: “{text}”")
    line += (" " + " ".join(said)) if said else " You haven't saved a note explaining it, so here's what the data says:"
    return line


def predraft_addendum(ds: Any, profile: Any, session: Mapping[str, Any], question: str) -> str:
    """What's useful before a draft when a draft question is asked with no draft open."""
    from ami_assistant.router import POSITION_NAMES, parse_position

    pos = parse_position(question)
    if pos or re.search(r"\b(?:now or wait|wait on|position|positions|prioriti[sz]e)\b", question, re.I):
        from ami_assistant.draft_coach import general_position_depth

        depth = general_position_depth(ds)
        rows = [d for d in depth if not pos or d["position"] == pos] or depth
        lines = []
        for d in rows[:8]:
            tail = (f"#1 {_fmt('OPS', d['ops_1'])}, #6 {_fmt('OPS', d['ops_6'])}, #12 {_fmt('OPS', d['ops_12'])}"
                    if d.get("ops_12") else f"{d['regulars']} regulars")
            lines.append(f"- **{d['position']}** — {d['solid']} solid regulars (OPS ≥ .780); {tail}")
        verdict = ""
        if pos and rows and rows[0].get("ops_1") and rows[0].get("ops_12"):
            gap = rows[0]["ops_1"] - rows[0]["ops_12"]
            one = POSITION_NAMES.get(pos, pos)
            one = one[:-3] + "man" if one.endswith("men") else (one[:-1] if one.endswith("s") else one)
            verdict = (f"\n\n**Before the draft:** the drop from the best to the 12th-best {one} is "
                       f"{gap:.3f} OPS — {'steep: one of the top few is worth an early pick' if gap >= 0.150 else 'gentle: you can wait'}."
                       " Ask again during your draft for an answer based on who's still available.")
        return ("**Position depth from MLB data (last 3 seasons)** — useful before the draft:\n" + "\n".join(lines)
                + verdict)
    if profile.has_strategy:
        from ami_assistant.settings_context import ami_settings
        from ami_assistant.strategy_review import candidates, queue_names, use_settings

        use_settings(ami_settings(session))  # the effective projection window, not a fixed 3 seasons
        r = candidates(ds, profile, queue_names(session))
        return "**Before the draft — best fits for your strategy:**\n\n" + r.text
    return ""
