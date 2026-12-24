"""Finalized scoring-period results and official league standings.

A period is scored from its lineup snapshots and that period's stats only:

    team period totals = sum over the snapshot's starters of their stats for the period's
                         exact dates (bench players never count; empty slots add nothing)
    AVG = H / AB, OBP = (H+BB+HBP) / (AB+BB+HBP+SF), SLG = TB / AB, OPS = OBP + SLG
                         — always rebuilt from summed components, never averaged.

Finalizing stores every starter's components, the team totals and the stat source in the
ledger. A finalized period is never recomputed: later drops, trades, waiver moves or
lineup changes cannot touch it. Official standings add up finalized periods, then award
roto points per category with ties sharing points (fantasy_team_rates.roto_points).
"""

from __future__ import annotations

import copy
from datetime import datetime, timezone
from typing import Any

import pandas as pd

from fantasy_period_stats import COMPONENTS, rates_from_components
from fantasy_season_ledger import (
    PERIOD_FINALIZED,
    PERIOD_LOCKED,
    _ledger_for_write,
    get_period,
    list_periods,
    period_id_for,
    period_status,
)

SCORED_COMPONENTS = tuple(c for c in COMPONENTS if c != "G") + ("G",)
DEFAULT_CATEGORIES = ("R", "HR", "RBI", "SB", "AVG")
RATE_CATEGORIES = ("AVG", "OBP", "SLG", "OPS")


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _index_stats(stats_df: pd.DataFrame | None) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    by_id: dict[str, dict[str, Any]] = {}
    by_name: dict[str, dict[str, Any]] = {}
    if stats_df is None or getattr(stats_df, "empty", True):
        return by_id, by_name
    from fantasy_league_context import normalize_player_key

    for rec in stats_df.to_dict("records"):
        pid = rec.get("MLBAM ID")
        try:
            pid_s = str(int(float(pid))) if pid is not None and str(pid).strip() not in ("", "nan") else ""
        except (TypeError, ValueError):
            pid_s = ""
        if pid_s:
            by_id[pid_s] = rec
        key = normalize_player_key(str(rec.get("Player") or ""))
        if key:
            # Phase 3.2: a name two MLB players share (the two Max Muncys) matches neither; only the id can say.
            by_name[key] = AMBIGUOUS if key in by_name and by_name[key] is not rec else rec
    return by_id, by_name


AMBIGUOUS: dict[str, Any] = {"_ambiguous": True}


def _starter_line(starter: dict[str, Any], by_id: dict[str, Any], by_name: dict[str, Any]) -> dict[str, Any]:
    from fantasy_league_context import normalize_player_key

    pid = str(starter.get("player_id") or "").strip()
    mlbam = str(starter.get("mlbam_id") or "").strip()
    mlbam = mlbam[:-2] if mlbam.endswith(".0") else mlbam
    rec, matched = None, "no_games"
    if mlbam and mlbam in by_id:
        rec, matched = by_id[mlbam], "mlbam_id"
    elif pid and pid in by_id:
        rec, matched = by_id[pid], "player_id"
    else:
        key = starter.get("player_key") or normalize_player_key(str(starter.get("player_name") or ""))
        if key in by_name and by_name[key] is AMBIGUOUS:
            matched = "ambiguous_name"  # flagged: two MLB players share this name and the lineup has no MLB id
        elif key in by_name:
            rec, matched = by_name[key], "name"
    line = {
        "player_name": starter.get("player_name"),
        "player_id": pid,
        "slot": starter.get("slot"),
        "slot_key": starter.get("slot_key"),
        "matched_by": matched,  # "no_games" = no plate appearances in the period
    }
    for comp in SCORED_COMPONENTS:
        line[comp] = float((rec or {}).get(comp) or 0)
    return line


def _sum_components(lines: list[dict[str, Any]]) -> dict[str, float]:
    return {comp: float(sum(float(l.get(comp) or 0) for l in lines)) for comp in SCORED_COMPONENTS}


def compute_period_result(context: dict[str, Any], number: int, stats_df: pd.DataFrame | None) -> dict[str, Any]:
    """Score every team's snapshot for a period from that period's stats (does not store)."""
    period = get_period(context, number) or {}
    by_id, by_name = _index_stats(stats_df)
    teams = sorted(str(t) for t in (context.get("league_rosters") or {}) if str(t).strip())
    lineups = period.get("lineups") or {}
    out_teams: dict[str, Any] = {}
    for team in teams:
        snap = lineups.get(team)
        if not isinstance(snap, dict):
            totals = {comp: 0.0 for comp in SCORED_COMPONENTS}
            out_teams[team] = {"lineup_missing": True, "starters": [], "bench": [], "empty_slots": [],
                               "totals": totals, "rates": rates_from_components(totals)}
            continue
        lines = [_starter_line(s, by_id, by_name) for s in (snap.get("starters") or [])]
        totals = _sum_components(lines)
        out_teams[team] = {
            "lineup_missing": False,
            "starters": lines,
            # Missing data is not a zero: a starter with no MLB games in the period scores a genuine 0; a starter the
            # stats could not be matched to (a shared name with no MLB id) is listed as unmatched.
            "no_games": [l["player_name"] for l in lines if l.get("matched_by") == "no_games"],
            "unmatched": [l["player_name"] for l in lines if l.get("matched_by") == "ambiguous_name"],
            "bench": [b.get("player_name") for b in (snap.get("bench") or [])],
            "empty_slots": list(snap.get("empty_slots") or []),
            "set_after_lock": bool(snap.get("set_after_lock")),
            "totals": totals,
            "rates": rates_from_components(totals),
        }
    return {
        "period_id": period.get("period_id") or period_id_for(number),
        "number": int(number),
        "start": period.get("start"),
        "end": period.get("end"),
        "teams": out_teams,
        "stats_rows": 0 if stats_df is None else int(len(stats_df)),
        "computed_at": _now_iso(),
    }


def finalize_period(
    context: dict[str, Any],
    number: int,
    *,
    stats_df: pd.DataFrame,
    actor: dict[str, Any],
    is_commissioner: bool,
    score_missing_lineups_as_zero: bool = False,
    accept_flagged_starters: bool = False,
    stats_source: str = "MLB Stats API byDateRange",
    now: datetime | None = None,
) -> tuple[bool, str, dict[str, Any] | None]:
    """Score and permanently store a period. Returns (ok, error, result)."""
    if not is_commissioner:
        return False, "Only the commissioner can finalize a scoring period.", None
    period = get_period(context, number)
    if period is None:
        return False, f"Week {int(number)} is not on the league calendar.", None
    label = str(period.get("label") or f"Week {int(number)}")
    status = period_status(period, now=now)
    if status == PERIOD_FINALIZED:
        return False, f"{label} is already final.", None
    if status != PERIOD_LOCKED:
        return False, f"{label} can be finalized after it ends on {period.get('end')}; until then its stats are incomplete.", None
    earlier = [p for p in list_periods(context) if int(p["number"]) < int(number) and period_status(p, now=now) != PERIOD_FINALIZED]
    if earlier:
        return False, f"Finalize {earlier[0]['label']} first — periods are finalized in order.", None
    if stats_df is None or getattr(stats_df, "empty", True):
        return False, f"No stats were returned for {label} ({period.get('start')} – {period.get('end')}).", None
    scoring = league_scoring(context)
    if scoring["mode"] == "points" and scoring["blocked"]:
        return False, scoring["message"], None
    result = compute_period_result(context, number, stats_df)
    missing = [t for t, r in result["teams"].items() if r.get("lineup_missing")]
    if missing and not score_missing_lineups_as_zero:
        return False, (
            f"No {label} lineup for: {', '.join(missing)}. Set them (as commissioner for unclaimed teams) "
            "or confirm they score zero."
        ), result
    # Phase 3.4: a starter must be eligible at his slot (Phase 2 games-played rule, recorded when the lineup was
    # saved). An ineligible or unverified starter is flagged before the week is final.
    flagged = flagged_starters(context, number)
    if flagged and not accept_flagged_starters:
        names = "; ".join(f"{f['team']}: {f['player_name']} at {f['slot']} ({f['reason']})" for f in flagged)
        return False, f"Check these starters before finalizing: {names}. Fix the lineup or confirm to score it as saved.", result
    result["flagged_starters"] = flagged
    result["stats_source"] = stats_source
    result["missing_lineups_scored_zero"] = missing
    result["categories"] = list(scoring_categories(context))  # the scoring this period was final under
    # The scoring the week was final under, and each team's points: later edits to point values never rescore it.
    result["scoring"] = {"mode": scoring["mode"], "weights": dict(scoring["weights"])}
    if scoring["mode"] == "points":
        for res in result["teams"].values():
            res["points"], res["points_breakdown"] = points_from_totals(res.get("totals") or {}, scoring["weights"])
    stamp = _now_iso()
    target = _ledger_for_write(context)["periods"][period_id_for(number)]
    target["result"] = copy.deepcopy(result)
    target["finalized_at"] = stamp
    target["finalized_by"] = dict(actor or {})
    target.setdefault("audit", []).append(
        {"at": stamp, "action": "finalized", "actor": dict(actor or {}), "missing_lineups_scored_zero": missing}
    )
    return True, "", result


def flagged_starters(context: dict[str, Any] | None, number: int) -> list[dict[str, Any]]:
    """Starters in a period's saved lineups who are not eligible at their slot, or whose eligibility is unknown."""
    from fantasy_league_context import normalize_player_key

    period = get_period(context, number) or {}
    rosters = (context or {}).get("league_rosters") or {}

    def _on_roster(team: str, name: Any) -> bool | None:
        entry = rosters.get(team) if isinstance(rosters, dict) else None
        if not isinstance(entry, dict):
            return None  # no roster to compare with
        keys = {normalize_player_key(p.get("player_name") or p.get("Player") or "") for p in entry.get("players") or []
                if isinstance(p, dict)}
        return normalize_player_key(str(name or "")) in keys

    out: list[dict[str, Any]] = []
    for team, snap in sorted((period.get("lineups") or {}).items()):
        for s in (snap or {}).get("starters") or []:
            ok = s.get("eligible_for_slot")
            if ok is not True:
                out.append({"team": str(team), "player_name": s.get("player_name"), "slot": s.get("slot"),
                            "reason": "not eligible at this slot" if ok is False else "eligibility unknown"})
            # Phase 3.7: a starter dropped or traded since the lineup was saved still counts for that week (weekly
            # lineups), but the commissioner sees it before the week is final.
            if _on_roster(str(team), s.get("player_name")) is False:
                out.append({"team": str(team), "player_name": s.get("player_name"), "slot": s.get("slot"),
                            "reason": "no longer on this team's roster (dropped or traded)"})
    return out


def correct_finalized_period(
    context: dict[str, Any],
    number: int,
    *,
    stats_df: pd.DataFrame,
    actor: dict[str, Any],
    is_commissioner: bool,
    reason: str,
    lineups: dict[str, dict[str, Any]] | None = None,
) -> tuple[bool, str, dict[str, Any] | None]:
    """Phase 3.7: the only way a final week changes. Commissioner only, with a reason; the week is rescored under the
    scoring it was finalized with (never today's settings), and the previous result is kept in the week's history."""
    if not is_commissioner:
        return False, "Only the commissioner can correct a finalized week.", None
    reason = str(reason or "").strip()
    if not reason:
        return False, "A correction to a finalized week needs a reason, which is kept with the week.", None
    period = get_period(context, number)
    if period is None or not str(period.get("finalized_at") or "").strip():
        return False, f"Week {int(number)} is not final; change it before it is finalized.", None
    if stats_df is None or getattr(stats_df, "empty", True):
        return False, "No stats were given for the correction.", None
    target = _ledger_for_write(context)["periods"][period_id_for(number)]
    previous = copy.deepcopy(target.get("result") or {})
    previous_lineups = copy.deepcopy(target.get("lineups") or {})
    if lineups:
        for team, snap in lineups.items():
            target.setdefault("lineups", {})[str(team)] = {**copy.deepcopy(snap), "correction_reason": reason[:300],
                                                            "saved_at": _now_iso(), "saved_by": dict(actor or {})}
    result = compute_period_result(context, number, stats_df)
    scoring = dict(previous.get("scoring") or {"mode": "roto", "weights": {}})
    result["scoring"] = scoring
    result["categories"] = list(previous.get("categories") or scoring_categories(context))
    if scoring.get("mode") == "points":
        for res in result["teams"].values():
            res["points"], res["points_breakdown"] = points_from_totals(res.get("totals") or {}, scoring.get("weights") or {})
    result["stats_source"] = previous.get("stats_source", "")
    result["flagged_starters"] = flagged_starters(context, number)
    stamp = _now_iso()
    target["result"] = copy.deepcopy(result)
    target.setdefault("corrections", []).append({"at": stamp, "actor": dict(actor or {}), "reason": reason[:300],
                                                 "previous_result": previous, "previous_lineups": previous_lineups})
    target.setdefault("audit", []).append({"at": stamp, "action": "corrected", "actor": dict(actor or {}),
                                           "reason": reason[:300]})
    return True, "", result


def period_result(context: dict[str, Any] | None, number: int) -> dict[str, Any] | None:
    period = get_period(context, number)
    if not period or not str(period.get("finalized_at") or "").strip():
        return None
    result = period.get("result")
    return copy.deepcopy(result) if isinstance(result, dict) else None


# --- Phase 3.5: points leagues ---------------------------------------------------------------
# A points league scores each finalized week as sum(point value x the starters' summed stat), with the league's saved
# point values only. With no saved values the week cannot be finalized (no default is applied silently). Rate stats
# (AVG, OBP, SLG, OPS) are not point stats and are reported as not scored.
_POINT_ALIASES = {"K": "SO", "SO": "SO", "STRIKEOUTS": "SO", "BA": "AVG"}


def league_scoring(context: dict[str, Any] | None) -> dict[str, Any]:
    """{"mode": "roto" | "points", "categories", "weights", "blocked", "message"} from the league's saved scoring."""
    try:
        from fantasy_weekly_hitter_scoring import resolve_hitter_scoring_profile

        profile = resolve_hitter_scoring_profile(context)
    except Exception:
        profile = None
    if profile is not None and profile.scoring_mode == "points":
        weights = {_POINT_ALIASES.get(str(k).upper(), str(k).upper()): float(v)
                   for k, v in (profile.points_weights or {}).items()}
        blocked = bool(profile.blocked) or not weights
        message = ((profile.block_message or "This points league has no saved point values. The commissioner sets "
                    "them in League settings; no default values are used.") if blocked else "")
        return {"mode": "points", "categories": tuple(weights), "weights": weights, "blocked": blocked,
                "message": message}
    cats: tuple[str, ...] = ()
    if profile is not None:
        cats = tuple(c for c in profile.display_categories if c in set(SCORED_COMPONENTS) | set(RATE_CATEGORIES))
    return {"mode": "roto", "categories": cats or DEFAULT_CATEGORIES, "weights": {}, "blocked": False, "message": ""}


def _point_stat_value(totals: dict[str, float], stat: str) -> float | None:
    """A team's period total for one point stat; None for a rate stat (not a points stat)."""
    if stat in RATE_CATEGORIES:
        return None
    if stat == "1B":
        return float(totals.get("H") or 0) - float(totals.get("2B") or 0) - float(totals.get("3B") or 0) - float(totals.get("HR") or 0)
    return float(totals.get(stat) or 0)


def points_from_totals(totals: dict[str, float], weights: dict[str, float]) -> tuple[float, dict[str, float]]:
    """(points, {stat: points}) for one team's summed starter stats under the league's point values."""
    breakdown: dict[str, float] = {}
    for stat, weight in (weights or {}).items():
        value = _point_stat_value(totals, stat)
        if value is None:
            continue
        breakdown[stat] = round(float(weight) * value, 4)
    return round(sum(breakdown.values()), 4), breakdown


def scoring_categories(context: dict[str, Any] | None) -> tuple[str, ...]:
    """The league's scored stats: roto categories, or the stats a points league gives point values to."""
    scoring = league_scoring(context)
    if scoring["mode"] == "points":
        return tuple(s for s in scoring["weights"] if s not in RATE_CATEGORIES) or DEFAULT_CATEGORIES
    return tuple(scoring["categories"]) or DEFAULT_CATEGORIES


def _category_value(totals: dict[str, float], cat: str) -> float | None:
    if cat in RATE_CATEGORIES:
        return rates_from_components(totals).get(cat)
    return float(totals.get(cat) or 0)


def standings_from_totals(team_totals: dict[str, dict[str, float]], categories: tuple[str, ...]) -> pd.DataFrame:
    """Roto table from cumulative component totals; tied teams split points."""
    from fantasy_team_rates import roto_points

    rows = []
    for team, totals in sorted(team_totals.items()):
        row: dict[str, Any] = {"Team": team}
        for cat in categories:
            row[cat] = _category_value(totals, cat)
        row["H"] = totals.get("H", 0.0)
        row["AB"] = totals.get("AB", 0.0)
        rows.append(row)
    table = pd.DataFrame(rows)
    if table.empty:
        return table
    point_cols = []
    for cat in categories:
        col = f"{cat} Points"
        values = pd.to_numeric(table[cat], errors="coerce")
        # No at-bats means no average: rank below every team that has one (ties among them split).
        table[col] = roto_points(values.fillna(float("-inf")))
        point_cols.append(col)
    table["Total Points"] = table[point_cols].sum(axis=1)
    table["Rank"] = table["Total Points"].rank(ascending=False, method="min").astype(int)
    return table.sort_values(["Rank", "Team"]).reset_index(drop=True)


def official_standings(context: dict[str, Any] | None) -> tuple[pd.DataFrame, list[int]]:
    """(standings, finalized period numbers) — the league's official season standings."""
    finalized = [p for p in list_periods(context) if str(p.get("finalized_at") or "").strip()]
    teams = sorted(str(t) for t in ((context or {}).get("league_rosters") or {}) if str(t).strip())
    totals: dict[str, dict[str, float]] = {t: {c: 0.0 for c in SCORED_COMPONENTS} for t in teams}
    for period in finalized:
        for team, res in ((period.get("result") or {}).get("teams") or {}).items():
            bucket = totals.setdefault(team, {c: 0.0 for c in SCORED_COMPONENTS})
            for comp in SCORED_COMPONENTS:
                bucket[comp] += float((res.get("totals") or {}).get(comp) or 0)
    if not finalized:
        return pd.DataFrame(), []
    if league_scoring(context)["mode"] == "points":
        table = _points_standings(finalized, teams, totals, context)
    else:
        table = standings_from_totals(totals, scoring_categories(context))
    table.insert(1, "Weeks", len(finalized))
    return table, [int(p["number"]) for p in finalized]


def _period_points(period: dict[str, Any], team: str, fallback_weights: dict[str, float]) -> tuple[float, dict[str, float]]:
    """A finalized week's points for one team, as stamped at finalize (older weeks: rescored from stored totals)."""
    result = period.get("result") or {}
    res = (result.get("teams") or {}).get(team) or {}
    if "points" in res:
        return float(res.get("points") or 0), dict(res.get("points_breakdown") or {})
    weights = ((result.get("scoring") or {}).get("weights")) or fallback_weights
    return points_from_totals(res.get("totals") or {}, weights)


def _points_standings(finalized: list[dict[str, Any]], teams: list[str], totals: dict[str, dict[str, float]],
                      context: dict[str, Any] | None) -> pd.DataFrame:
    """Points standings: each team's points summed over finalized weeks, ranked by total points."""
    weights = league_scoring(context)["weights"]
    rows = []
    for team in sorted(set(teams) | set(totals)):
        total, by_stat = 0.0, {}
        for period in finalized:
            pts, breakdown = _period_points(period, team, weights)
            total += pts
            for stat, val in breakdown.items():
                by_stat[stat] = by_stat.get(stat, 0.0) + float(val)
        row: dict[str, Any] = {"Team": team}
        for stat in (s for s in weights if s not in RATE_CATEGORIES):
            row[stat] = _point_stat_value(totals.get(team) or {}, stat)
            row[f"{stat} Points"] = round(by_stat.get(stat, 0.0), 4)
        row["Total Points"] = round(total, 4)
        rows.append(row)
    table = pd.DataFrame(rows)
    if table.empty:
        return table
    table["Rank"] = table["Total Points"].rank(ascending=False, method="min").astype(int)
    return table.sort_values(["Rank", "Team"]).reset_index(drop=True)


def period_category_table(context: dict[str, Any] | None, number: int) -> pd.DataFrame:
    """One finalized period: each team's totals and that week's category points."""
    result = period_result(context, number)
    if not result:
        return pd.DataFrame()
    totals = {team: res.get("totals") or {} for team, res in (result.get("teams") or {}).items()}
    if (result.get("scoring") or {}).get("mode") == "points":
        period = get_period(context, number) or {}
        weights = dict((result.get("scoring") or {}).get("weights") or {})
        return _period_points_table(period, totals, weights)
    stamped = tuple(str(c) for c in result.get("categories") or ())
    return standings_from_totals(totals, stamped or scoring_categories(context))


def _period_points_table(period: dict[str, Any], totals: dict[str, dict[str, float]], weights: dict[str, float]) -> pd.DataFrame:
    rows = []
    for team in sorted(totals):
        pts, breakdown = _period_points(period, team, weights)
        row: dict[str, Any] = {"Team": team}
        for stat in (s for s in weights if s not in RATE_CATEGORIES):
            row[stat] = _point_stat_value(totals[team], stat)
            row[f"{stat} Points"] = breakdown.get(stat, 0.0)
        row["Total Points"] = pts
        rows.append(row)
    table = pd.DataFrame(rows)
    if table.empty:
        return table
    table["Rank"] = table["Total Points"].rank(ascending=False, method="min").astype(int)
    return table.sort_values(["Rank", "Team"]).reset_index(drop=True)
