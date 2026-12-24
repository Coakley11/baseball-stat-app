"""A6: read-only live-draft questions answered from the board the draft page already holds.

"Which *available* players provide the most stolen bases?", "Am I falling behind in home runs?",
"How would drafting X affect my team?", "Should I take a catcher now or wait?", "Alternatives if X is
taken?" and "Which available player best fits my strategy?".

Rules that matter:

* **Availability first.** Every candidate comes from the draft page's own available pool (or, when the
  page did not hand one over, the season data minus every player already on this draft's board). A
  drafted or rostered player is never offered as an available target.
* **One draft at a time.** Only the active draft page's state is read: the Draft Assistant Simulator
  board, or the Live Draft Room's own room (Solo or Shared, whichever is open). Nothing is merged.
* **Honest numbers.** AMI's season data is historical MLB hitting (through the latest loaded season);
  every figure is labelled as a per-season average of the last three seasons, never as a projection.
  The page's own projection-based tools (Simulated Next Pick, Roster Fit) are named for that.
* **Read-only.** These tools never draft, queue, or write anything (session reads only).
"""

from __future__ import annotations

import re
from typing import Any, Iterable, Mapping

import pandas as pd

from ami_assistant.data import BaseballDataset
from ami_assistant.safety import clean_text
from ami_assistant.tools.draft import _missing, _snapshot
from ami_assistant.tools.registry import BAD_ARGUMENT, NOT_IN_POOL, ToolResult, fail, tool
from live_draft_player_identity import normalized_player_key

WINDOW = 3
COUNT_CATS = ("HR", "R", "RBI", "SB")
RATE_CATS = ("BA", "OBP", "SLG", "OPS")
CATEGORIES = COUNT_CATS + RATE_CATS
PITCHING_CATS = frozenset({"W", "SV", "K", "SO", "ERA", "WHIP", "QS", "HLD", "IP", "K/9"})
CATEGORY_ALIASES = {
    "home runs": "HR", "home run": "HR", "homers": "HR", "hr": "HR", "power": "HR",
    "stolen bases": "SB", "stolen base": "SB", "steals": "SB", "speed": "SB", "sb": "SB",
    "runs batted in": "RBI", "rbi": "RBI", "rbis": "RBI", "runs": "R", "r": "R",
    "batting average": "BA", "average": "BA", "avg": "BA", "ba": "BA",
    "on-base percentage": "OBP", "on base percentage": "OBP", "obp": "OBP",
    "slugging": "SLG", "slg": "SLG", "ops": "OPS",
}
POSITIONS = ("C", "1B", "2B", "3B", "SS", "OF", "DH")
_POOL_NAME_COLS = ("fullName", "Player", "player", "name")
_POOL_KEEP = ("Primary Position", "Eligible Positions", "Team", "Model Rank", "Market Rank", "Player Grade", "Decision Score",
              "Roster Fit Score", "Fantasy Edge", "Survival Probability", "Survival Label", "why_this_pick")


def _plays(rec: dict) -> set[str]:
    """Positions a candidate is eligible at: the page pool's games-played rule (Phase 2), else his history's primary."""
    from fantasy_position_eligibility import player_positions, split_positions

    if rec.get("Eligible Positions") is not None or rec.get("Primary Position"):
        found = set(player_positions(rec))
        if found:
            return found
    return set(split_positions((rec.get("profile") or {}).get("position")))


def category_from_text(text: str) -> str:
    """'stolen bases' → 'SB' (longest alias first); '' when none."""
    low = f" {str(text or '').lower()} "
    for alias in sorted(CATEGORY_ALIASES, key=len, reverse=True):
        if len(alias) <= 3:
            if re.search(rf"(?<![a-z]){re.escape(alias)}(?![a-z])", low):
                return CATEGORY_ALIASES[alias]
        elif alias in low:
            return CATEGORY_ALIASES[alias]
    return ""


# ---------------------------------------------------------------------------------------------- board


def _name(entry: Mapping[str, Any]) -> str:
    for key in ("fullName", "Player", "player", "name"):
        val = str(entry.get(key) or "").strip()
        if val and val.lower() != "nan":
            return val
    return ""


def _team(entry: Mapping[str, Any]) -> str:
    for key in ("team", "Team", "drafting_team", "fantasy_team"):
        val = str(entry.get(key) or "").strip()
        if val and val.lower() != "nan":
            return val
    return ""


def _live_room(session: Mapping[str, Any]) -> dict[str, Any]:
    room = session.get("live_draft_room") if hasattr(session, "get") else None
    return room if isinstance(room, dict) else {}


def board_state(session: Mapping[str, Any]) -> dict[str, Any] | None:
    """The active draft page's board, my team and the available pool (read-only). None without a draft."""
    snap, proj = _snapshot(session)
    if not snap and not proj:
        return None
    page = clean_text(snap.get("page"), 60)
    live = page == "Live Draft Room"
    my_team = clean_text(proj.get("assistant_team") or snap.get("your_team")
                         or (session.get("room_your_team") if not live else "") or "", 60)
    picks: list[tuple[str, str]] = []  # (team, player)
    if live:
        room = _live_room(session)
        from ami_assistant.tools.draft import live_user_team

        my_team = my_team or clean_text(live_user_team(session, room), 60)
        for entry in room.get("draft_board") or []:
            if isinstance(entry, Mapping) and _name(entry):
                picks.append((_team(entry), _name(entry)))
    else:
        table = session.get("draft_room_table") if hasattr(session, "get") else None
        if isinstance(table, pd.DataFrame) and "Player" in table.columns:
            for _, row in table.iterrows():
                if _name(row):
                    picks.append((_team(row), _name(row)))
    if not picks:
        for entry in snap.get("draft_room_board") or []:
            if isinstance(entry, Mapping) and _name(entry):
                picks.append((_team(entry), _name(entry)))
    my_roster = [clean_text(p, 60) for p in (snap.get("user_roster") or proj.get("my_roster") or []) if p]
    drafted = {normalized_player_key(p) for _, p in picks}
    for key in ("drafted_players", "canonical_drafted_players"):
        drafted |= {normalized_player_key(p) for p in snap.get(key) or proj.get(key) or [] if p}
    drafted |= {normalized_player_key(p) for p in my_roster}
    drafted.discard("")

    teams: dict[str, list[str]] = {}
    for team, player in picks:
        if team:
            teams.setdefault(team, []).append(player)
    if my_team and my_roster:
        teams[my_team] = list(dict.fromkeys(teams.get(my_team, []) + my_roster))

    pool, pool_source = _available_pool(session, snap, proj, live, drafted)
    team_count = int(session.get("room_team_count") or 0) if hasattr(session, "get") else 0
    if live:
        team_count = len(_live_room(session).get("teams") or []) or team_count
    return {
        "page": page,
        "live": live,
        "current_pick": snap.get("current_pick", proj.get("current_pick")),
        "my_next_pick": snap.get("my_next_pick", proj.get("my_next_pick")),
        "draft_round": snap.get("draft_round", proj.get("draft_round")),
        "my_team": my_team,
        "my_roster": my_roster,
        "teams": teams,
        "team_count": team_count or len(teams),
        "drafted": drafted,
        "needed_positions": [clean_text(p, 8) for p in (snap.get("needed_positions") or proj.get("needed_positions") or [])],
        "category_needs": [clean_text(c, 12) for c in (snap.get("category_needs") or proj.get("category_needs") or [])],
        "pool": pool,
        "pool_source": pool_source,
    }


def _available_pool(session: Mapping[str, Any], snap: dict, proj: dict, live: bool,
                    drafted: set[str]) -> tuple[list[dict[str, Any]], str]:
    """Ordered available rows (page order = the page's own ranking) with drafted players removed."""
    rows: list[dict[str, Any]] = []
    source = ""
    if live:
        pool = _live_room(session).get("pool")
        if isinstance(pool, pd.DataFrame) and not pool.empty:
            col = next((c for c in _POOL_NAME_COLS if c in pool.columns), None)
            if col:
                keep = [c for c in _POOL_KEEP if c in pool.columns]
                for rec in pool[[col] + keep].head(1500).to_dict(orient="records"):
                    rows.append({"player": str(rec.pop(col) or "").strip(), **rec})
                source = "the Live Draft Room's player pool"
    else:
        lookup = session.get("_ami_undrafted_pool_lookup") if hasattr(session, "get") else None
        if isinstance(lookup, dict) and lookup:
            rows.extend(dict(v) for v in lookup.values() if isinstance(v, Mapping))
            source = "the draft page's available pool"
    for key, alt in (("recommended_players", "top_recommendations"), ("best_available_players", "best_available"),
                     ("available_players", "available_players")):
        for r in snap.get(key) or proj.get(alt) or []:
            if isinstance(r, Mapping) and r.get("player"):
                rows.append(dict(r))
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for r in rows:
        name = str(r.get("player") or "").strip()
        key = normalized_player_key(name)
        if not key or key in seen or key in drafted:
            continue
        seen.add(key)
        clean = {"player": clean_text(name, 60)}
        for k in _POOL_KEEP:
            v = r.get(k)
            if isinstance(v, (str, int, float)) and not (isinstance(v, float) and pd.isna(v)) and v != "":
                clean[k] = clean_text(v, 200) if isinstance(v, str) else v
        out.append(clean)
    return out, source or "the draft page's recommendation lists"


# ---------------------------------------------------------------------------------------------- stats

_PROFILE_CACHE: dict[tuple, dict[str, Any]] = {}


def _profiles(dataset: BaseballDataset) -> dict[str, Any]:
    """normalized name → per-season averages over the last WINDOW seasons (cached per dataset)."""
    key = (dataset.fingerprint, WINDOW)
    hit = _PROFILE_CACHE.get(key)
    if hit is not None:
        return hit
    last = int(dataset.latest_season)
    first = last - WINDOW + 1
    y = dataset.yearly
    y = y[(y["yearID"] >= first) & (y["yearID"] <= last)]
    y = y[pd.to_numeric(y["AB"], errors="coerce").fillna(0) > 0]
    cols = ["AB", "H", "HR", "R", "RBI", "SB", "BB", "HBP", "SF", "2B", "3B"]
    g = y.groupby("playerID")
    tot = g[[c for c in cols if c in y.columns]].sum()
    seasons = g["yearID"].nunique()
    names = g["fullName"].last()
    pos = g["careerPrimaryPos"].last() if "careerPrimaryPos" in y.columns else None
    out: dict[str, Any] = {}
    for pid, row in tot.iterrows():
        n = int(seasons.get(pid, 1) or 1)
        ab, h = float(row.get("AB", 0)), float(row.get("H", 0))
        bb, hbp, sf = float(row.get("BB", 0)), float(row.get("HBP", 0)), float(row.get("SF", 0))
        tb = h + float(row.get("2B", 0)) + 2 * float(row.get("3B", 0)) + 3 * float(row.get("HR", 0))
        obp_den = ab + bb + hbp + sf
        prof = {
            "player_id": pid, "name": str(names.get(pid, pid)), "seasons": n, "AB": round(ab / n),
            "position": str(pos.get(pid, "")) if pos is not None else "",
            **{c: round(float(row.get(c, 0)) / n, 1) for c in COUNT_CATS},
            "BA": round(h / ab, 3) if ab else None,
            "OBP": round((h + bb + hbp) / obp_den, 3) if obp_den else None,
            "SLG": round(tb / ab, 3) if ab else None,
            "_ab_total": ab, "_h": h, "_tb": tb, "_obp_num": h + bb + hbp, "_obp_den": obp_den,
        }
        prof["OPS"] = round(prof["OBP"] + prof["SLG"], 3) if prof["OBP"] is not None and prof["SLG"] is not None else None
        if prof["position"] in ("P", "") and prof["AB"] >= 300:
            prof["position"] = "DH"  # a two-way player's bat (Ohtani): his hitting line is what counts here
        nk = normalized_player_key(prof["name"])
        prev = out.get(nk)
        if prev is None or prof["_ab_total"] > prev["_ab_total"]:
            out[nk] = prof
    _PROFILE_CACHE.clear()
    _PROFILE_CACHE[key] = out
    return out


def window_label(dataset: BaseballDataset) -> str:
    last = int(dataset.latest_season)
    return f"{last - WINDOW + 1}–{last}"


def profile(dataset: BaseballDataset, name: str) -> dict[str, Any] | None:
    p = _profiles(dataset).get(normalized_player_key(name))
    return p if isinstance(p, dict) else None


def team_totals(dataset: BaseballDataset, players: Iterable[str]) -> dict[str, Any]:
    """Per-season averages summed (counting) and AB-weighted (rates) over the players we have data for."""
    found, missing = [], []
    for name in players:
        p = profile(dataset, name)
        (found if p else missing).append(p or name)
    ab = sum(p["_ab_total"] for p in found)
    obp_den = sum(p["_obp_den"] for p in found)
    out: dict[str, Any] = {c: round(sum(p[c] for p in found), 1) for c in COUNT_CATS}
    out["BA"] = round(sum(p["_h"] for p in found) / ab, 3) if ab else None
    out["SLG"] = round(sum(p["_tb"] for p in found) / ab, 3) if ab else None
    out["OBP"] = round(sum(p["_obp_num"] for p in found) / obp_den, 3) if obp_den else None
    out["OPS"] = round(out["OBP"] + out["SLG"], 3) if out["OBP"] is not None and out["SLG"] is not None else None
    out["hitters_counted"] = len(found)
    out["per_hitter"] = {c: (round(out[c] / len(found), 1) if found else None) for c in COUNT_CATS}
    out["not_in_data"] = [clean_text(m, 60) for m in missing][:12]
    return out


def _metric(totals: Mapping[str, Any], cat: str) -> Any:
    """What teams are ranked on: per drafted hitter for counting stats (teams have made different numbers
    of picks mid-draft), the AB-weighted rate for rate stats."""
    return totals["per_hitter"].get(cat) if cat in COUNT_CATS else totals.get(cat)


def _rank_of(value: Any, others: list[Any]) -> int | None:
    if value is None:
        return None
    return 1 + sum(1 for o in others if o is not None and o > value)


def _require_board(session: Mapping[str, Any], tool_name: str) -> tuple[dict[str, Any] | None, ToolResult | None]:
    board = board_state(session)
    if board is None:
        res = _missing()
        res.tool = tool_name
        return None, res
    return board, None


def _is_available(board: dict[str, Any], name: str) -> bool:
    return normalized_player_key(name) not in board["drafted"]


def _pool_row(board: dict[str, Any], name: str) -> dict[str, Any] | None:
    key = normalized_player_key(name)
    return next((r for r in board["pool"] if normalized_player_key(r["player"]) == key), None)


def _candidates(board: dict[str, Any], dataset: BaseballDataset, *, min_ab: int = 150, widen: bool = False) -> tuple[list[dict], str]:
    """Available hitters with historical profiles. The page's pool when it has one; else all not-drafted."""
    out = []
    for idx, row in enumerate(board["pool"]):
        p = profile(dataset, row["player"])
        if p and p["AB"] >= min_ab:
            out.append({**row, "page_order": idx + 1, "profile": p})
    if len(out) >= 10 and not widen:
        return out, board["pool_source"]
    names = {normalized_player_key(r["player"]) for r in out}
    for key, p in _profiles(dataset).items():
        if not isinstance(p, dict) or key in names or key in board["drafted"] or p["AB"] < max(min_ab, 300):
            continue
        if p["seasons"] and int(dataset.latest_season) and p.get("AB"):
            out.append({"player": p["name"], "Primary Position": p["position"], "profile": p})
    return out, (f"every MLB hitter not yet drafted in this draft (the page shared only {len(board['pool'])} "
                 "available players with AMI)")


def _brief(p: dict[str, Any], cats: Iterable[str]) -> dict[str, Any]:
    return {c: p.get(c) for c in cats}




def composite_order(cands: list[dict[str, Any]], cats: Iterable[str]) -> list[dict[str, Any]]:
    """Candidates sorted by mean z-score over ``cats`` among themselves (adds ``score`` and ``z``)."""
    cats = list(cats)
    stats = {}
    for c in cats:
        vals = [x["profile"].get(c) for x in cands if x["profile"].get(c) is not None]
        mean = sum(vals) / len(vals) if vals else 0.0
        sd = (sum((v - mean) ** 2 for v in vals) / len(vals)) ** 0.5 if vals else 1.0
        stats[c] = (mean, sd or 1.0)
    out = []
    for x in cands:
        z = {c: ((x["profile"].get(c) if x["profile"].get(c) is not None else stats[c][0]) - stats[c][0]) / stats[c][1]
             for c in cats}
        out.append({**x, "z": {c: round(v, 2) for c, v in z.items()}, "score": round(sum(z.values()) / max(1, len(cats)), 2)})
    out.sort(key=lambda r: r["score"], reverse=True)
    return out


# ---------------------------------------------------------------------------------------------- tools


@tool(
    "get_available_category_leaders",
    capability="draft_intelligence",
    description=("Available (undrafted) hitters in the active draft ranked by one hitting category, from their "
                 "last three MLB seasons (per-season average). Drafted and rostered players are excluded."),
    parameters={"properties": {"category": {"type": "string", "enum": list(CATEGORIES)},
                               "position": {"type": "string"}, "limit": {"type": "integer", "minimum": 1, "maximum": 10}},
                "required": ["category"]},
    reuses=("draft page available pool (_ami_undrafted_pool_lookup / Live Draft pool)", "season data (yearly)"),
    needs_session=True,
    needs_dataset=True,
)
def get_available_category_leaders(*, session: Mapping[str, Any], dataset: BaseballDataset, category: str,
                                   position: str | None = None, limit: int = 5) -> ToolResult:
    cat = str(category or "").upper()
    if cat in PITCHING_CATS:
        return fail("get_available_category_leaders", BAD_ARGUMENT,
                    f"AMI's season data covers hitting only, so it can't rank {cat}. Use the draft page's projections.")
    if cat not in CATEGORIES:
        return fail("get_available_category_leaders", BAD_ARGUMENT, f"Can't rank by “{category}”.")
    board, failure = _require_board(session, "get_available_category_leaders")
    if failure is not None:
        return failure
    cands, source = _candidates(board, dataset, min_ab=250 if cat in RATE_CATS else 150)
    if position:
        pos = position.upper()
        cands = [c for c in cands if pos in _plays(c)]
    cands = [c for c in cands if c["profile"].get(cat) is not None]
    cands.sort(key=lambda c: c["profile"][cat], reverse=True)
    limit = max(1, min(int(limit or 5), 10))
    rows = [{"player": c["player"], "position": c.get("Primary Position") or c["profile"]["position"],
             "value": c["profile"][cat], "seasons": c["profile"]["seasons"], "AB": c["profile"]["AB"],
             "page_order": c.get("page_order"), "Market Rank": c.get("Market Rank")} for c in cands[:limit]]
    return ToolResult("get_available_category_leaders", True, {
        "category": cat, "position": position.upper() if position else None, "rows": rows,
        "window": window_label(dataset), "pool_source": source, "page": board["page"],
        "drafted_excluded": len(board["drafted"]), "current_pick": board["current_pick"],
    })


@tool(
    "get_team_category_standing",
    capability="draft_intelligence",
    description=("Your drafted hitters' categories versus every other team on this draft's board (last three MLB "
                 "seasons, per-season average; counting stats per drafted hitter), with your rank in each."),
    parameters={"properties": {"categories": {"type": "array", "items": {"type": "string"}}}},
    reuses=("draft board (Draft Assistant Simulator board / Live Draft Room board)", "season data (yearly)"),
    needs_session=True,
    needs_dataset=True,
)
def get_team_category_standing(*, session: Mapping[str, Any], dataset: BaseballDataset,
                               categories: list[str] | None = None) -> ToolResult:
    board, failure = _require_board(session, "get_team_category_standing")
    if failure is not None:
        return failure
    cats = [c.upper() for c in (categories or CATEGORIES) if str(c).upper() in CATEGORIES] or list(CATEGORIES)
    mine = board["my_team"]
    if not board["my_roster"] and not board["teams"].get(mine):
        return fail("get_team_category_standing", NOT_IN_POOL, "You haven't drafted anyone yet, so there's nothing to compare.")
    totals = {team: team_totals(dataset, players) for team, players in board["teams"].items()}
    if mine not in totals:
        mine = mine or "Your team"
        totals[mine] = team_totals(dataset, board["my_roster"])
    rows = []
    for c in cats:
        others = [v for name, t in totals.items() if name != mine and (v := _metric(t, c)) is not None]
        mv = _metric(totals[mine], c)
        rows.append({"category": c, "mine": mv, "total": totals[mine][c], "rank": _rank_of(mv, others),
                     "teams": len(others) + 1, "per_hitter": c in COUNT_CATS,
                     "league_best": max(others + ([mv] if mv is not None else []), default=None),
                     "median_other": sorted(others)[len(others) // 2] if others else None})
    return ToolResult("get_team_category_standing", True, {
        "team": mine, "rows": rows, "window": window_label(dataset), "page": board["page"],
        "current_pick": board["current_pick"], "my_hitters": totals[mine]["hitters_counted"],
        "not_in_data": totals[mine]["not_in_data"], "teams_compared": len(totals),
        "page_category_needs": board["category_needs"],
    })


@tool(
    "simulate_draft_pick_effect",
    capability="draft_intelligence",
    plan_capability="draft_recommendations",
    description=("What drafting one available player would change for your team: open positions, category totals "
                 "and your rank among this draft's teams (last three MLB seasons). Read-only; never drafts."),
    parameters={"properties": {"player": {"type": "string"}}, "required": ["player"]},
    reuses=("draft board", "season data (yearly)", "draft page recommendation row"),
    needs_session=True,
    needs_dataset=True,
)
def simulate_draft_pick_effect(*, session: Mapping[str, Any], dataset: BaseballDataset, player: str) -> ToolResult:
    board, failure = _require_board(session, "simulate_draft_pick_effect")
    if failure is not None:
        return failure
    name = clean_text(player, 60)
    if not _is_available(board, name):
        return fail("simulate_draft_pick_effect", NOT_IN_POOL, f"{name} has already been drafted in this draft.",
                    drafted=True, player=name)
    p = profile(dataset, name)
    row = _pool_row(board, name) or {}
    mine = board["my_team"] or "Your team"
    roster = board["teams"].get(mine) or board["my_roster"]
    before, after = team_totals(dataset, roster), team_totals(dataset, list(roster) + [name])
    others = {t: team_totals(dataset, ps) for t, ps in board["teams"].items() if t != mine}
    rows = []
    for c in CATEGORIES:
        vals = [v for o in others.values() if (v := _metric(o, c)) is not None]
        mb, ma = _metric(before, c), _metric(after, c)
        rows.append({"category": c, "before": before[c], "after": after[c], "per_hitter_before": mb,
                     "per_hitter_after": ma, "rank_before": _rank_of(mb, vals), "rank_after": _rank_of(ma, vals)})
    position = str(row.get("Primary Position") or (p or {}).get("position") or "")
    needed = board["needed_positions"]
    fills = [n for n in needed if n and n.upper() in position.upper().replace("/", ",").split(",")]
    return ToolResult("simulate_draft_pick_effect", True, {
        "player": name, "position": position, "fills_needed": fills, "needed_positions": needed,
        "profile": _brief(p, CATEGORIES) if p else None, "in_data": p is not None, "rows": rows,
        "teams_compared": len(others) + 1, "window": window_label(dataset), "page_row": row,
        "page": board["page"], "current_pick": board["current_pick"], "category_needs": board["category_needs"],
    })


@tool(
    "get_position_outlook",
    capability="draft_intelligence",
    plan_capability="draft_recommendations",
    description=("For one position (or every position): the best available now, and who is likely left at your "
                 "next pick if the picks in between follow the page's order."),
    parameters={"properties": {"position": {"type": "string"}}},
    reuses=("draft page available pool and order", "draft board", "season data (yearly)"),
    needs_session=True,
    needs_dataset=True,
)
def get_position_outlook(*, session: Mapping[str, Any], dataset: BaseballDataset, position: str | None = None) -> ToolResult:
    board, failure = _require_board(session, "get_position_outlook")
    if failure is not None:
        return failure
    try:
        gap = max(0, int(board["my_next_pick"] or 0) - int(board["current_pick"] or 0))
    except (TypeError, ValueError):
        gap = 0
    if not gap and board["team_count"]:
        gap = max(1, int(board["team_count"]) - 1)
    pool = board["pool"]
    # Historical value (HR, R, RBI, SB, OPS z-scores among every available hitter) lets AMI size a drop-off
    # even when the page's rows carry no Player Grade.
    cands, _ = _candidates(board, dataset, min_ab=250, widen=True)
    ranked = composite_order(cands, ("HR", "R", "RBI", "SB", "OPS"))
    value = {normalized_player_key(c["player"]): c["score"] for c in ranked}
    # The page's order models who goes before your next pick only when the page shared a deep enough pool;
    # otherwise use that historical value order (labelled as such).
    if len(pool) >= gap + 15:
        order = [dict(r, value=value.get(normalized_player_key(r["player"]))) for r in pool]
        method = f"the draft page's order ({board['pool_source']})"
    else:
        order = [{"player": c["player"], "Primary Position": c.get("Primary Position") or c["profile"]["position"],
                  **{k: c[k] for k in _POOL_KEEP if k in c}, "value": c["score"]} for c in ranked]
        method = (f"historical value order (HR, R, RBI, SB, OPS z-scores, {window_label(dataset)}) among every hitter "
                  f"still available — the page shared only {len(pool)} players with AMI")
    gone = {normalized_player_key(r["player"]) for r in order[:gap]}
    wanted = [position.upper()] if position else list(POSITIONS[:-1])
    out = []
    for pos in wanted:
        at = [r for r in order if pos in _plays(r)]
        now = at[0] if at else None
        later = next((r for r in at if normalized_player_key(r["player"]) not in gone), None)
        taken_before = [r["player"] for r in at if normalized_player_key(r["player"]) in gone]
        out.append({"position": pos, "available": len(at), "best_now": now, "likely_at_next_pick": later,
                    "likely_taken_before_next_pick": taken_before[:5],
                    "top_available": [r["player"] for r in at[:5]],
                    "best_now_profile": _brief(profile(dataset, now["player"]) or {}, CATEGORIES) if now else None,
                    "later_profile": _brief(profile(dataset, later["player"]) or {}, CATEGORIES) if later else None})
    return ToolResult("get_position_outlook", True, {
        "positions": out, "picks_until_next": gap, "current_pick": board["current_pick"],
        "my_next_pick": board["my_next_pick"], "needed_positions": board["needed_positions"],
        "pool_source": board["pool_source"], "pool_size": len(pool), "page": board["page"],
        "window": window_label(dataset), "method": method,
    })


@tool(
    "get_draft_alternatives",
    capability="draft_intelligence",
    plan_capability="draft_recommendations",
    description="Available players most like one player (same position first, closest category profile), for when he's taken.",
    parameters={"properties": {"player": {"type": "string"}, "limit": {"type": "integer", "minimum": 1, "maximum": 6}},
                "required": ["player"]},
    reuses=("draft page available pool", "season data (yearly)"),
    needs_session=True,
    needs_dataset=True,
)
def get_draft_alternatives(*, session: Mapping[str, Any], dataset: BaseballDataset, player: str, limit: int = 4) -> ToolResult:
    board, failure = _require_board(session, "get_draft_alternatives")
    if failure is not None:
        return failure
    name = clean_text(player, 60)
    target = profile(dataset, name)
    row = _pool_row(board, name) or {}
    position = str(row.get("Primary Position") or (target or {}).get("position") or "").upper()
    key = normalized_player_key(name)
    cands = [c for c in _candidates(board, dataset)[0] if normalized_player_key(c["player"]) != key]
    n = max(1, min(int(limit or 4), 6))
    if not target:
        picked = [c for c in cands if position and position in _plays(c)][:n]
        basis = "page order at the same position (no recent MLB history for this player)"
    else:
        strong = [c for c in COUNT_CATS if (target.get(c) or 0) >= 10] or ["HR", "R", "RBI"]
        scale = {c: max(1.0, float(target.get(c) or 0)) for c in strong}

        def distance(c: dict) -> float:
            p = c["profile"]
            d = sum(abs((p.get(k) or 0) - (target.get(k) or 0)) / scale[k] for k in strong)
            d += abs((p.get("OPS") or 0) - (target.get("OPS") or 0)) * 4
            same_pos = bool(position) and position in _plays(c)
            return d - (0.5 if same_pos else 0)

        picked = sorted(cands, key=distance)[:n]
        basis = f"closest {', '.join(strong)} and OPS profile, same position preferred"
    return ToolResult("get_draft_alternatives", True, {
        "player": name, "available": _is_available(board, name), "position": position,
        "target_profile": _brief(target, CATEGORIES) if target else None, "basis": basis,
        "alternatives": [{"player": c["player"], "position": c.get("Primary Position") or c["profile"]["position"],
                          "profile": _brief(c["profile"], CATEGORIES), "page_order": c.get("page_order")} for c in picked],
        "window": window_label(dataset), "pool_source": board["pool_source"], "page": board["page"],
        "current_pick": board["current_pick"],
    })


@tool(
    "rank_available_for_categories",
    capability="draft_intelligence",
    plan_capability="draft_recommendations",
    description=("Available players ranked for a set of categories (z-scores among available hitters, last three "
                 "seasons), with any of your strategy's queued players who are still available listed first."),
    parameters={"properties": {"categories": {"type": "array", "items": {"type": "string"}},
                               "queue": {"type": "array", "items": {"type": "string"}},
                               "limit": {"type": "integer", "minimum": 1, "maximum": 8}},
                "required": ["categories"]},
    reuses=("draft page available pool", "season data (yearly)"),
    needs_session=True,
    needs_dataset=True,
)
def rank_available_for_categories(*, session: Mapping[str, Any], dataset: BaseballDataset, categories: list[str],
                                  queue: list[str] | None = None, limit: int = 5) -> ToolResult:
    board, failure = _require_board(session, "rank_available_for_categories")
    if failure is not None:
        return failure
    cats = [c.upper() for c in categories or [] if str(c).upper() in CATEGORIES] or ["HR", "R", "RBI", "SB", "OPS"]
    cands, source = _candidates(board, dataset, min_ab=250)
    if not cands:
        return fail("rank_available_for_categories", NOT_IN_POOL, "No available hitters with recent MLB history.")
    scored = [{"player": x["player"], "position": x.get("Primary Position") or x["profile"]["position"],
               "score": x["score"], "z": x["z"], "profile": _brief(x["profile"], cats), "page_order": x.get("page_order")}
              for x in composite_order(cands, cats)]
    queue_avail, queue_gone = [], []
    for q in queue or []:
        (queue_avail if _is_available(board, q) else queue_gone).append(clean_text(q, 60))
    by_key = {normalized_player_key(s["player"]): s for s in scored}
    queued = [by_key.get(normalized_player_key(q)) or {"player": q} for q in queue_avail]
    return ToolResult("rank_available_for_categories", True, {
        "categories": cats, "rows": scored[: max(1, min(int(limit or 5), 8))], "queued_available": queued[:5],
        "queued_drafted": queue_gone[:8], "window": window_label(dataset), "pool_source": source,
        "page": board["page"], "current_pick": board["current_pick"],
    })
