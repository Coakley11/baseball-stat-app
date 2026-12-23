"""Convert the Draft Room Simulator board into a Solo Live Draft — validated, all-or-nothing, idempotent.

The converted Live Draft is the Simulator draft continued with a clock. It keeps exactly:
the teams, their order, the user's team, the number of rounds and total picks, snake order,
every pick number, every player-to-team assignment, and the next open pick.

Rules (owner, Phase A):
- Each Simulator pick is written at its own pick number for its own team. Nothing is replayed
  "onto whichever team is on the clock", so a player can never move to another team.
- The board must be a consistent snake board for its own team order, with its filled picks as a
  prefix (Pick 1..k). Anything else is blocked with an explanation; nothing is guessed.
- Every filled pick must resolve to exactly one player in the Live Draft pool: by stable player id
  when the board has one, otherwise by an exact name match that keeps generational suffixes
  (Jr., Sr., II, III, IV). No last-name fallback; two pool players with the same name are
  ambiguous. Any unresolved pick blocks the whole conversion.
- Roster (Phase B): the user chooses Flexible (roster size = rounds, any player in any spot — stored as
  bench slots) or Position-based. Position-based slots are prefilled from the active league's roster
  settings, else the saved draft settings, else left empty for the user to enter; the panel copy is for
  this draft only and never changes the league or the saved settings. Slots that do not total the
  rounds are shown and need an explicit adjust-or-confirm; fewer slots than rounds always blocks.
- Every team is checked against its existing picks (bipartite matching: multi-position, UTIL, BN) and
  its remaining picks: compatible / incomplete (required positions still open, fillable with the picks
  left) / impossible (blocks Start). No bench slot is ever added and no player is moved or removed.
- The whole draft is validated before anything is created; nothing is written unless every check
  passes. The Simulator board, queue, watchlists and history are never touched here.
- A deterministic conversion key (board identity + teams + filled picks) is stamped on the room.
  A repeated confirmation — in this session or another session of the same account in this
  server process — returns the same converted Live Draft instead of creating a second one.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
import threading
import time
import unicodedata
from typing import Any, Callable

import pandas as pd

CONVERSION_META_KEY = "simulator_conversion"
CONVERSION_SOURCE = "draft_room_simulator"
PICK_SOURCE_LABEL = "Simulator Pick"
PICK_VERDICT = "Carried over from the Draft Room Simulator."
# Panel message after a blocked Start (the handler re-validates everything).
BLOCKED_MESSAGE_KEY = "_simulator_to_live_blocked_message"

# Default Live Draft roster slots — the same defaults the Live Draft setup page uses.
DEFAULT_LIVE_SLOTS: dict[str, int] = {
    "C": 1, "1B": 1, "2B": 1, "3B": 1, "SS": 1, "OF": 3, "DH": 1, "P": 0, "BN": 5,
}
LIVE_SLOT_KEYS: dict[str, str] = {
    "C": "live_slot_c", "1B": "live_slot_1b", "2B": "live_slot_2b", "3B": "live_slot_3b",
    "SS": "live_slot_ss", "OF": "live_slot_of", "DH": "live_slot_dh", "P": "live_slot_p",
    "BN": "live_slot_bench",
}
SLOT_LABELS: dict[str, str] = {"DH": "UTIL", "BN": "BN"}
LIVE_SETUP_SLOTS_SOURCE = "Live Draft setup — Roster Settings"

# Room statuses that are finished (a converted draft may replace them in this session).
_FINISHED_STATUSES = frozenset({"complete", "completed", "ended", "closed", "deleted"})
_MAX_LISTED = 8


class ConversionError(RuntimeError):
    """The room the conversion was about to create does not match the validated plan."""


# ── Player identity ───────────────────────────────────────────────────────────


def identity_name_key(name: Any) -> str:
    """Exact-identity key for a player name.

    Accents, case, punctuation and spacing are normalised; nothing else is dropped. Generational
    suffixes stay ("Vladimir Guerrero" and "Vladimir Guerrero Jr." are different people), and a
    qualifier such as "(Batter)" stays part of the name. Initials written with or without spaces
    ("J.D." / "J. D.") give the same key.
    """
    if name is None:
        return ""
    try:
        if pd.isna(name):
            return ""
    except (TypeError, ValueError):
        pass
    text = unicodedata.normalize("NFKD", str(name))
    text = "".join(ch for ch in text if not unicodedata.combining(ch)).lower()
    text = re.sub(r"['’`]", "", text)  # d'Arnaud == dArnaud
    text = re.sub(r"[^a-z0-9]+", " ", text).strip()
    merged: list[str] = []
    initials = ""
    for tok in text.split():
        # Runs of single-letter initials join: "j d martinez" == "jd martinez".
        if len(tok) == 1 and tok.isalpha():
            initials += tok
            continue
        if initials:
            merged.append(initials)
            initials = ""
        merged.append(tok)
    if initials:
        merged.append(initials)
    return " ".join(merged)


def _cell_text(value: Any) -> str:
    if value is None:
        return ""
    try:
        if pd.isna(value):
            return ""
    except (TypeError, ValueError):
        pass
    text = str(value).strip()
    return "" if text.lower() in ("nan", "none", "<na>") else text


def _player_id(row: dict[str, Any]) -> str:
    for key in ("playerID", "player_id"):
        text = _cell_text(row.get(key))
        if text:
            if text.endswith(".0") and text[:-2].isdigit():
                text = text[:-2]
            return text
    return ""


class PoolIdentityIndex:
    """Name key -> distinct pool players, and player id -> pool row (rows materialised on demand)."""

    def __init__(self, pool: Any) -> None:
        self.pool = pool if isinstance(pool, pd.DataFrame) else pd.DataFrame()
        self.by_name: dict[str, list[int]] = {}
        self.by_id: dict[str, int] = {}
        if self.pool.empty:
            return
        cols = self.pool.columns
        name_col = "fullName" if "fullName" in cols else ("Player" if "Player" in cols else None)
        if name_col is None:
            return
        id_cols = [c for c in ("playerID", "player_id") if c in cols]
        names = self.pool[name_col].tolist()
        ids = [_player_id({c: self.pool[c].iat[i] for c in id_cols}) for i in range(len(self.pool))] if id_cols \
            else [""] * len(self.pool)
        for pos, (name, pid) in enumerate(zip(names, ids)):
            if pid and pid not in self.by_id:
                self.by_id[pid] = pos
            key = identity_name_key(name)
            if not key:
                continue
            bucket = self.by_name.setdefault(key, [])
            if pid and any(ids[other] == pid for other in bucket):
                continue  # the same player listed twice is still one identity
            bucket.append(pos)

    def row(self, pos: int) -> dict[str, Any]:
        return self.pool.iloc[int(pos)].to_dict()


def build_pool_identity_index(pool: Any) -> PoolIdentityIndex:
    return PoolIdentityIndex(pool)


def resolve_player(name: str, board_player_id: str, index: PoolIdentityIndex) -> tuple[dict[str, Any] | None, str]:
    """(pool row, "") or (None, reason). Stable id first; else one exact name match."""
    if board_player_id:
        pos = index.by_id.get(board_player_id)
        if pos is None:
            return None, f"its player id {board_player_id} is not in the Live Draft player pool"
        return index.row(pos), ""
    matches = index.by_name.get(identity_name_key(name)) or []
    if not matches:
        return None, "no player with exactly this name is in the Live Draft player pool"
    if len(matches) > 1:
        return None, (
            f"{len(matches)} players in the Live Draft player pool have this name, "
            "so the Simulator pick cannot be identified"
        )
    return index.row(matches[0]), ""


# ── Board structure ───────────────────────────────────────────────────────────


def snake_team_for_pick(teams: list[str], pick: int) -> tuple[int, str]:
    n = len(teams)
    rnd = (int(pick) - 1) // n + 1
    within = (int(pick) - 1) % n
    order = teams if rnd % 2 == 1 else list(reversed(teams))
    return rnd, order[within]


def _as_int(value: Any) -> int | None:
    try:
        if value is None or (isinstance(value, float) and pd.isna(value)):
            return None
        f = float(value)
    except (TypeError, ValueError):
        return None
    return int(f) if f == int(f) else None


def _listed(items: list[str]) -> str:
    if len(items) <= _MAX_LISTED:
        return ", ".join(items)
    return ", ".join(items[:_MAX_LISTED]) + f" and {len(items) - _MAX_LISTED} more"


def analyze_board(board: Any, *, your_team: str) -> dict[str, Any]:
    """Teams, rounds, picks and structural problems of a Simulator board (no player pool needed)."""
    out: dict[str, Any] = {
        "problems": [], "teams": [], "team_count": 0, "rounds": 0, "total_picks": 0,
        "picks": [], "completed_picks": 0, "complete": False, "next_pick": None,
        "next_round": None, "next_team": "", "your_team": str(your_team or "").strip(),
    }
    problems: list[str] = out["problems"]
    df = board if isinstance(board, pd.DataFrame) else pd.DataFrame()
    if df.empty or not {"Pick", "Team", "Player"}.issubset(df.columns):
        problems.append("The Draft Room Simulator board is empty, so there is no draft to convert.")
        return out
    rows: list[dict[str, Any]] = []
    bad_numbers = False
    for rec in df.to_dict("records"):
        pick = _as_int(rec.get("Pick"))
        if pick is None or pick < 1:
            bad_numbers = True
            continue
        rows.append({
            "pick": pick,
            "round": _as_int(rec.get("Round")),
            "team": _cell_text(rec.get("Team")),
            "player": _cell_text(rec.get("Player")),
            "player_id": _player_id(rec),
        })
    rows.sort(key=lambda r: r["pick"])
    numbers = [r["pick"] for r in rows]
    if bad_numbers or numbers != list(range(1, len(rows) + 1)):
        problems.append(
            "The Simulator board's pick numbers do not run 1, 2, 3… without gaps or repeats, "
            "so each pick's place in the Live Draft cannot be known."
        )
        return out
    teams: list[str] = []
    for r in rows:
        if not r["team"]:
            problems.append(f"Pick {r['pick']} on the Simulator board has no team.")
            return out
        if r["team"] not in teams:
            teams.append(r["team"])
    n_teams = len(teams)
    total = len(rows)
    out.update({"teams": teams, "team_count": n_teams, "total_picks": total})
    if n_teams < 2:
        problems.append("The Simulator board has fewer than 2 teams; a Live Draft needs at least 2.")
        return out
    if total % n_teams:
        problems.append(
            f"The Simulator board has {total} picks, which is not a whole number of rounds for "
            f"{n_teams} teams."
        )
        return out
    rounds = total // n_teams
    out["rounds"] = rounds
    mismatches: list[str] = []
    for r in rows:
        exp_round, exp_team = snake_team_for_pick(teams, r["pick"])
        if r["team"] != exp_team or (r["round"] is not None and r["round"] != exp_round):
            mismatches.append(f"Pick {r['pick']} ({r['team']}, round {r['round'] or '?'}; snake order: "
                              f"{exp_team}, round {exp_round})")
    if mismatches:
        problems.append(
            "The Simulator board is not in snake order for its team order "
            f"({', '.join(teams)}): {_listed(mismatches)}. The Live Draft only drafts in snake order, so "
            "converting would change who holds those picks."
        )
    filled = [r for r in rows if r["player"]]
    first_open = next((r["pick"] for r in rows if not r["player"]), None)
    if first_open is not None:
        later = [r["pick"] for r in filled if r["pick"] > first_open]
        if later:
            problems.append(
                f"Pick {first_open} is empty but later picks are filled ({_listed([str(p) for p in later])}). "
                "A Live Draft continues from its first open pick, so fill or clear those picks in the "
                "Simulator first."
            )
    out["picks"] = filled
    out["completed_picks"] = len(filled)
    if first_open is None:
        out["complete"] = True
        out["complete_problem"] = (
            f"The Simulator draft is already complete — all {total} picks are made — so there is nothing "
            "left to draft live unless you extend it. Choose Extend and Continue as Live Draft and set a larger "
            "total number of rounds, or open Draft Room Simulator and use Save Draft Board Now, or Set Active "
            "Draft on its Rosters & grades tab to add it to your Saved Draft Library and use it as your league."
        )
        problems.append(out["complete_problem"])
    else:
        nxt = next(r for r in rows if r["pick"] == first_open)
        out["next_pick"] = first_open
        out["next_round"] = nxt["round"] or snake_team_for_pick(teams, first_open)[0]
        out["next_team"] = nxt["team"]
    if not out["your_team"]:
        problems.append("Choose your team in the Draft Room Simulator first; the Live Draft keeps that team.")
    elif out["your_team"] not in teams:
        problems.append(
            f"Your Simulator team ({out['your_team']}) is not one of the teams on the Simulator board "
            f"({', '.join(teams)})."
        )
    seen: dict[str, int] = {}
    for r in filled:
        ident = r["player_id"] or identity_name_key(r["player"])
        if ident in seen:
            problems.append(f"{r['player']} is on the Simulator board twice (picks {seen[ident]} and {r['pick']}).")
        else:
            seen[ident] = r["pick"]
    return out


# ── Roster slots ──────────────────────────────────────────────────────────────

ROSTER_MODE_FLEXIBLE = "flexible"
ROSTER_MODE_POSITIONS = "positions"
ROSTER_MODE_LABELS: dict[str, str] = {
    ROSTER_MODE_FLEXIBLE: "Flexible",
    ROSTER_MODE_POSITIONS: "Position-based",
}
FLEXIBLE_SLOTS_SOURCE = "Flexible — roster size equals the rounds; any player fills any spot"
SLOT_ORDER: tuple[str, ...] = ("C", "1B", "2B", "3B", "SS", "OF", "DH", "P", "BN")

# Prefill sources for Position-based slots (never Draft Assistant priorities or Strategy preferences).
SOURCE_LEAGUE = "league"
SOURCE_SAVED = "saved_settings"
SOURCE_NONE = "none"
SAVED_SETTINGS_LABEL = "From the saved draft settings"
NO_SOURCE_LABEL = "No roster settings were found in your active league or saved draft settings — enter the slots"

# Panel-only keys. They exist only while the conversion panel is in use; the league's roster settings,
# the saved draft settings and the Live Draft setup widgets (live_slot_*) are never written from them.
PANEL_MODE_KEY = "sim_convert_roster_mode"
PANEL_SLOT_KEYS: dict[str, str] = {pos: f"sim_convert_slot_{pos.lower()}" for pos in SLOT_ORDER}
PANEL_MISMATCH_OK_KEY = "sim_convert_slots_mismatch_ok"
PANEL_PREFILL_KEY = "_sim_convert_roster_prefill"
# The user's explicit extension and renames (panel keys; the Simulator board and saved copies are never touched).
PANEL_ROUNDS_KEY = "sim_convert_total_rounds"
PANEL_TEAM_PREFIX = "sim_convert_team_name::"
PANEL_MANAGE_TEAM_KEY = "sim_convert_manage_team"
# The roster choice the user confirmed with Start; the Start handler plans from exactly this.
CONFIRMED_ROSTER_KEY = "_simulator_to_live_roster"
# Room config marker: these slots belong to this converted draft only (not the user's setup).
ROSTER_SCOPE_CONFIG_KEY = "roster_slots_scope"
ROSTER_SCOPE_THIS_DRAFT = "this_draft"

TEAM_COMPATIBLE = "compatible"
TEAM_INCOMPLETE = "incomplete"
TEAM_IMPOSSIBLE = "impossible"
TEAM_STATUS_LABELS: dict[str, str] = {
    TEAM_COMPATIBLE: "Compatible",
    TEAM_INCOMPLETE: "Incomplete — can be completed with the picks left",
    TEAM_IMPOSSIBLE: "Impossible — cannot be made valid",
}

# League / saved roster codes -> Live Draft slots. SP and RP count as the general P slot (separate
# SP/RP slots are not available yet); UTIL is the Live Draft's DH slot (shown as UTIL).
_EXTERNAL_SLOT_MAP: dict[str, str] = {
    "C": "C", "1B": "1B", "2B": "2B", "3B": "3B", "SS": "SS",
    "OF": "OF", "LF": "OF", "CF": "OF", "RF": "OF",
    "DH": "DH", "UTIL": "DH", "UT": "DH",
    "P": "P", "SP": "P", "RP": "P",
    "BN": "BN", "BENCH": "BN",
}
_NOT_DRAFT_SLOTS = frozenset({"IL", "IR", "DL", "NA", "MINORS", "MIN"})


def conversion_roster_slots(session: dict[str, Any]) -> tuple[dict[str, int], str]:
    """Phase A helper (Live Draft setup — Roster Settings). Phase B plans from the panel choice instead;
    kept for callers that still read the Live setup slots."""
    try:
        from user_page_preferences import live_draft_setup_number_default as _default
    except ImportError:
        _default = None  # type: ignore[assignment]
    slots: dict[str, int] = {}
    for pos, key in LIVE_SLOT_KEYS.items():
        fallback = DEFAULT_LIVE_SLOTS[pos]
        value: Any = None
        if key in session and session.get(key) is not None:
            value = session.get(key)
        elif _default is not None:
            try:
                value = _default(session, key, fallback)
            except Exception:
                value = fallback
        try:
            slots[pos] = max(0, int(value if value is not None else fallback))
        except (TypeError, ValueError):
            slots[pos] = fallback
    return slots, LIVE_SETUP_SLOTS_SOURCE


def describe_slots(slots: dict[str, int]) -> str:
    parts = [f"{SLOT_LABELS.get(p, p)} {n}" for p, n in slots.items() if int(n or 0) > 0]
    return ", ".join(parts) or "none"


def _slot_list(slots: dict[str, int]) -> list[str]:
    out: list[str] = []
    for pos in SLOT_ORDER:
        out.extend([pos] * int(slots.get(pos, 0) or 0))
    return out


def flexible_slots(rounds: int) -> dict[str, int]:
    """Flexible roster: one spot per round that any player can fill (bench slots in the Live Draft)."""
    out = {pos: 0 for pos in SLOT_ORDER}
    out["BN"] = max(0, int(rounds or 0))
    return out


def _full_slots(raw: dict[str, Any]) -> dict[str, int]:
    out: dict[str, int] = {}
    for pos in SLOT_ORDER:
        try:
            out[pos] = max(0, int(raw.get(pos) or 0))
        except (TypeError, ValueError):
            out[pos] = 0
    return out


def _position_tokens(row: dict[str, Any]) -> list[str]:
    try:
        from live_draft_roster_slots import _player_position_tokens

        return list(_player_position_tokens(pd.Series(row)))
    except ImportError:
        raw = str(row.get("Primary Position") or row.get("Position") or "DH")
        return [t.strip().upper() for t in re.split(r"[,/]", raw) if t.strip()] or ["DH"]


def required_slot_count(slots: dict[str, int]) -> int:
    return sum(int(n or 0) for pos, n in slots.items() if pos != "BN")


def slot_problems(slots: dict[str, int], rounds: int, *, mismatch_confirmed: bool = False) -> list[str]:
    """Slots against rounds. Fewer slots than rounds always blocks (picks would have no spot); more
    slots than rounds needs an explicit confirmation (every team finishes with open slots)."""
    total = sum(int(n or 0) for n in slots.values())
    if not rounds:
        return []
    if total <= 0:
        return ["Enter the roster slots for the Live Draft; no slots are set."]
    head = (
        f"The Live Draft roster has {total} slots ({describe_slots(slots)}) but the Simulator draft has "
        f"{rounds} rounds."
    )
    if total < rounds:
        return [
            f"{head} Each team drafts one player per round, so {rounds - total} pick(s) per team would have no "
            f"roster spot. Change the position boxes in Step 2 of this panel so they total {rounds} (use the Adjust button there); no bench slots are added for you."
        ]
    if total > rounds:
        required = required_slot_count(slots)
        if required > rounds:
            return [
                f"{head} {required} of those slots are required (non-bench) positions — more than the {rounds} "
                "picks each team makes, so no team could fill them. Lower a position box in Step 2 of this panel, or raise Total rounds in Step 1."
            ]
        if not mismatch_confirmed:
            return [
                f"{head} Every team would finish the draft with {total - rounds} open slot(s). Change the position boxes in "
                f"Step 2 of this panel to total {rounds}, or tick the confirmation under them that teams finish with open slots."
            ]
    return []


def team_compatibility(
    teams: list[str],
    picks: list[dict[str, Any]],
    resolved: list[dict[str, Any]],
    slots: dict[str, int],
    rounds: int,
) -> list[dict[str, Any]]:
    """Every team against its existing picks and remaining picks.

    compatible  — all existing picks have a spot and every required position is covered
    incomplete  — all existing picks have a spot; required positions are still open and the picks left
                  can fill them
    impossible  — an existing pick has no spot, the picks left cannot fill the required positions, or
                  the picks left have no open spots
    Existing players are only placed (best assignment), never moved to another team or removed.
    """
    from fantasy_lineup_fill import unfilled_slots

    slot_list = _slot_list(slots)
    by_team: dict[str, list[tuple[str, list[str]]]] = {t: [] for t in teams}
    for pick, row in zip(picks, resolved):
        by_team.setdefault(pick["team"], []).append((pick["player"], _position_tokens(row)))
    out: list[dict[str, Any]] = []
    for team in teams:
        players = by_team.get(team) or []
        open_slots = unfilled_slots([toks for _, toks in players], slot_list)
        placed = len(slot_list) - len(open_slots)
        left = max(0, int(rounds) - len(players))
        required_open = [s for s in open_slots if s != "BN"]
        bench_open = len(open_slots) - len(required_open)
        needs = _listed([SLOT_LABELS.get(s, s) for s in required_open])
        entry: dict[str, Any] = {
            "team": team,
            "picks_made": len(players),
            "picks_left": left,
            "placed": placed,
            "players": [f"{name} ({'/'.join(toks)})" for name, toks in players],
            "open_required": [SLOT_LABELS.get(s, s) for s in required_open],
            "open_bench": bench_open,
            "open_total": len(open_slots),
        }
        if placed < len(players):
            entry["status"] = TEAM_IMPOSSIBLE
            entry["fit_failed"] = True
            entry["unplaced"] = _unplaced_players(players, slot_list)
            entry["reason"] = (
                f"only {placed} of its {len(players)} picks fit the roster slots ({describe_slots(slots)})"
            )
        elif len(required_open) > left:
            entry["status"] = TEAM_IMPOSSIBLE
            entry["reason"] = (
                f"still needs {len(required_open)} required spot(s) ({needs}) but has only {left} pick(s) left"
            )
        elif len(open_slots) < left:
            entry["status"] = TEAM_IMPOSSIBLE
            entry["reason"] = f"has {left} pick(s) left but only {len(open_slots)} open spot(s)"
        elif required_open:
            entry["status"] = TEAM_INCOMPLETE
            entry["reason"] = f"needs {needs} with {left} pick(s) left"
        else:
            entry["status"] = TEAM_COMPATIBLE
            entry["reason"] = (
                "every required position is covered"
                + (f"; {left} pick(s) left for any position" if left else "")
                + (f"; finishes with {len(open_slots) - left} open bench spot(s)" if len(open_slots) > left else "")
            )
        out.append(entry)
    return out


def _unplaced_players(players: list[tuple[str, list[str]]], slot_list: list[str]) -> list[dict[str, Any]]:
    """Players with no roster spot in the best placement: [{"player", "positions"}] (one optimal choice)."""
    from fantasy_lineup_fill import unfilled_slots

    keep = list(range(len(players)))
    best = len(slot_list) - len(unfilled_slots([players[i][1] for i in keep], slot_list))
    dropped: list[int] = []
    for i in reversed(range(len(players))):
        if len(keep) <= best:
            break
        trial = [j for j in keep if j != i]
        if len(slot_list) - len(unfilled_slots([players[j][1] for j in trial], slot_list)) == best:
            keep, dropped = trial, dropped + [i]
    return [{"player": players[i][0], "positions": list(players[i][1])} for i in sorted(dropped)]


def suggest_roster_adjustment(
    teams: list[str], picks: list[dict[str, Any]], resolved: list[dict[str, Any]],
    slots: dict[str, int], rounds: int,
) -> dict[str, Any]:
    """Smallest slot change, applied only when the user clicks it, that lets every existing pick fit.

    Each player without a spot gets one more slot at a position it can play. The slot comes from the bench when
    there is one, else from a position slot that no team needs, so the slots keep totalling the rounds. Nothing is
    added to the bench and no setting is changed here.
    """
    def unplaced_total(sl: dict[str, int]) -> int:
        return sum(len(t.get("unplaced") or []) for t in team_compatibility(teams, picks, resolved, sl, rounds))

    work = {k: int(v or 0) for k, v in slots.items()}
    changes: list[str] = []
    for _ in range(60):
        status = team_compatibility(teams, picks, resolved, work, rounds)
        bad = next((t for t in status if t.get("fit_failed")), None)
        if bad is None:
            break
        player = (bad.get("unplaced") or [None])[0]
        if not player:
            return {"slots": None, "changes": [], "resolves": False}
        position = next((p for p in player["positions"] if p in SLOT_ORDER and p != "BN"), "")
        before = unplaced_total(work)
        chosen = ""
        if position:
            for donor in ["BN"] + [p for p in SLOT_ORDER if p not in ("BN", position)]:
                if work.get(donor, 0) <= 0:
                    continue
                trial = dict(work)
                trial[position] = trial.get(position, 0) + 1
                trial[donor] -= 1
                if unplaced_total(trial) < before:
                    chosen, work = donor, trial
                    break
        if not chosen:
            return {"slots": None, "changes": changes, "resolves": False}
        changes.append(f"{SLOT_LABELS.get(position, position)} +1 and {SLOT_LABELS.get(chosen, chosen)} -1 "
                       f"(for {player['player']}, {bad['team']})")
    else:
        return {"slots": None, "changes": changes, "resolves": False}
    return {"slots": work if changes else None, "changes": changes, "resolves": bool(changes)}


def team_compatibility_problems(team_status: list[dict[str, Any]], slots: dict[str, int]) -> list[str]:
    """Blocking problems for impossible teams (slot totals below the rounds are reported once, elsewhere)."""
    problems: list[str] = []
    for t in team_status:
        if t.get("status") != TEAM_IMPOSSIBLE:
            continue
        if t.get("fit_failed"):
            who = "; ".join(
                f"{u['player']} ({'/'.join(u['positions']) or 'no listed position'}) has no spot"
                for u in (t.get("unplaced") or [])
            ) or f"only {t['placed']} of {t['picks_made']} picks can be placed"
            problems.append(
                f"{t['team']}: {who} in the Live Draft roster ({describe_slots(slots)}). Fix it in Step 2 of this "
                "panel: raise the position box for that player's position (and lower another box so the total stays the "
                "same), use the suggested change shown under Step 2, or choose Flexible."
            )
        elif len(t.get("open_required") or []) > int(t.get("picks_left") or 0):
            problems.append(
                f"{t['team']} cannot be completed: it {t['reason']}. Change the position boxes in Step 2 of this panel, raise Total rounds in Step 1, or choose Flexible in Step 2."
            )
    return problems


def roster_fit_problems(teams: list[str], picks: list[dict[str, Any]], resolved: list[dict[str, Any]],
                        slots: dict[str, int]) -> list[str]:
    """Teams whose existing picks cannot all be placed in the roster slots."""
    status = team_compatibility(teams, picks, resolved, slots, rounds=sum(int(n or 0) for n in slots.values()))
    return team_compatibility_problems([t for t in status if t.get("fit_failed")], slots)


# ── Roster choice: prefill sources and the panel ─────────────────────────────


def map_external_slots(raw: Any) -> tuple[dict[str, int], list[str]]:
    """League or saved roster slots -> Live Draft slots, with a note for anything not carried as-is."""
    slots = {pos: 0 for pos in SLOT_ORDER}
    notes: list[str] = []
    if not isinstance(raw, dict):
        return slots, notes
    merged_p: list[str] = []
    not_drafted: list[str] = []
    unsupported: list[str] = []
    for key, val in raw.items():
        code = str(key or "").strip().upper()
        try:
            n = int(val or 0)
        except (TypeError, ValueError):
            continue
        if n <= 0 or not code:
            continue
        target = _EXTERNAL_SLOT_MAP.get(code)
        if target:
            slots[target] += n
            if code in ("SP", "RP"):
                merged_p.append(f"{code} {n}")
        elif code in _NOT_DRAFT_SLOTS:
            not_drafted.append(f"{code} {n}")
        else:
            unsupported.append(f"{code} {n}")
    if merged_p:
        notes.append(
            f"{', '.join(merged_p)} counted as general P slots (separate SP and RP slots are not available yet)."
        )
    if not_drafted:
        notes.append(f"{', '.join(not_drafted)} left out: not a draft slot.")
    if unsupported:
        notes.append(
            f"{', '.join(unsupported)} left out: the Live Draft has no such slot. Adjust the slots below if needed."
        )
    return slots, notes


def _slots_from_instances(instances: Any) -> dict[str, int]:
    counts: dict[str, int] = {}
    for inst in instances if isinstance(instances, list) else []:
        if isinstance(inst, dict):
            code = str(inst.get("position") or inst.get("position_code") or "").strip()
            if code:
                counts[code] = counts.get(code, 0) + 1
    return counts


def _active_league_slots(session: dict[str, Any]) -> tuple[dict[str, int] | None, str, list[str]]:
    """The stored Active League's roster slots (read-only: never creates league state)."""
    try:
        from fantasy_league_context import FANTASY_LEAGUE_CONTEXT_STATE_KEY
    except ImportError:
        return None, "", []
    store = session.get(FANTASY_LEAGUE_CONTEXT_STATE_KEY)
    if not isinstance(store, dict):
        return None, "", []
    active_id = str(store.get("active_league_context_id") or "").strip()
    contexts = store.get("contexts") if isinstance(store.get("contexts"), dict) else {}
    ctx = contexts.get(active_id) if active_id else None
    if not isinstance(ctx, dict):
        return None, "", []
    try:
        from fantasy_league_context import active_league_copy_hidden

        if active_league_copy_hidden(session, ctx):
            return None, "", []
    except Exception:
        pass
    roster = ctx.get("roster_settings") if isinstance(ctx.get("roster_settings"), dict) else {}
    raw = roster.get("roster_slots") if isinstance(roster.get("roster_slots"), dict) else {}
    if not any(_as_int(v) for v in raw.values()):
        raw = _slots_from_instances(roster.get("slot_instances"))
    slots, notes = map_external_slots(raw)
    if not any(slots.values()):
        return None, "", []
    name = str(ctx.get("display_name") or ctx.get("league_name") or "").strip()
    return slots, name, notes


def _saved_settings_slots(session: dict[str, Any]) -> tuple[dict[str, int] | None, list[str]]:
    """Roster slots in the saved Live Draft setup (read-only), else in the shared draft settings."""
    try:
        from user_page_preferences import PAGE_KEY_LIVE_DRAFT_SETUP, _resolve_ids
    except ImportError:
        PAGE_KEY_LIVE_DRAFT_SETUP, _resolve_ids = "live_draft_setup", None  # type: ignore[assignment]
    root = session.get("page_filter_state")
    block = root.get("_user_page_preferences") if isinstance(root, dict) else None
    entry = block.get(PAGE_KEY_LIVE_DRAFT_SETUP) if isinstance(block, dict) else None
    settings = entry.get("settings") if isinstance(entry, dict) else None
    if isinstance(settings, dict) and _resolve_ids is not None:
        try:
            uid, wid = _resolve_ids(session)
        except Exception:
            uid, wid = "", ""
        saved_user = str(entry.get("user_id") or "").strip()
        saved_ws = str(entry.get("workspace_id") or "").strip()
        if (uid and saved_user and saved_user != uid) or (wid and saved_ws and saved_ws != wid):
            settings = None
    if isinstance(settings, dict):
        present = {pos: settings.get(key) for pos, key in LIVE_SLOT_KEYS.items() if key in settings}
        if present:
            slots = _full_slots(present)
            if any(slots.values()):
                return slots, []
    shared = session.get("draft_shared_settings")
    if isinstance(shared, dict):
        raw = shared.get("slots") or shared.get("roster_slots")
        slots, notes = map_external_slots(raw)
        if any(slots.values()):
            return slots, notes
    return None, []


def prefill_position_slots(session: dict[str, Any]) -> dict[str, Any]:
    """Where Position-based slots start: active league, else saved draft settings, else nothing.

    Never Draft Assistant priorities or Strategy preferences, and never a built-in default.
    """
    slots, name, notes = _active_league_slots(session)
    if slots is not None:
        label = f"From your active league {name}".rstrip() if name else "From your active league"
        return {"source": SOURCE_LEAGUE, "label": label, "slots": slots, "notes": notes, "league_name": name}
    slots, notes = _saved_settings_slots(session)
    if slots is not None:
        return {"source": SOURCE_SAVED, "label": SAVED_SETTINGS_LABEL, "slots": slots, "notes": notes}
    return {"source": SOURCE_NONE, "label": NO_SOURCE_LABEL, "slots": None, "notes": []}


def seed_panel_conversion_choices(session: dict[str, Any]) -> dict[str, Any]:
    """Seed the panel's own choices (only those not set yet): total rounds = the board's, names = the board's,
    managed team = the Simulator's. Returns the board facts the panel shows. Nothing outside the panel is written."""
    base = analyze_board(simulator_board_for_conversion(session), your_team=simulator_your_team(session))
    teams = list(base.get("teams") or [])
    if base.get("rounds"):
        session.setdefault(PANEL_ROUNDS_KEY, int(base["rounds"]))
    for t in teams:
        session.setdefault(PANEL_TEAM_PREFIX + t, t)
    if teams:
        mine = str(base.get("your_team") or "")
        if PANEL_MANAGE_TEAM_KEY not in session or session.get(PANEL_MANAGE_TEAM_KEY) not in teams:
            session[PANEL_MANAGE_TEAM_KEY] = mine if mine in teams else teams[0]
    return base


def clear_panel_roster(session: dict[str, Any]) -> None:
    """Forget the panel's roster choice (a freshly opened panel prefills again)."""
    for key in (PANEL_MODE_KEY, PANEL_MISMATCH_OK_KEY, PANEL_PREFILL_KEY, CONFIRMED_ROSTER_KEY, PANEL_ROUNDS_KEY,
                PANEL_MANAGE_TEAM_KEY, *PANEL_SLOT_KEYS.values(), *[k for k in list(session) if str(k).startswith(PANEL_TEAM_PREFIX)]):
        session.pop(key, None)


def seed_panel_roster(session: dict[str, Any]) -> dict[str, Any]:
    """Seed the panel's own roster keys (only those not set yet). Returns the prefill info.

    After a blocked Start the panel reopens with the choice that was confirmed; otherwise the
    Position-based slots start from ``prefill_position_slots``. With no source they stay empty.
    """
    prefill = session.get(PANEL_PREFILL_KEY)
    if not isinstance(prefill, dict):
        prefill = prefill_position_slots(session)
        session[PANEL_PREFILL_KEY] = copy.deepcopy(prefill)
    confirmed = session.get(CONFIRMED_ROSTER_KEY)
    confirmed = confirmed if isinstance(confirmed, dict) else {}
    if session.get(PANEL_MODE_KEY) is None and confirmed.get("mode") in ROSTER_MODE_LABELS:
        session[PANEL_MODE_KEY] = confirmed["mode"]
    start_slots = confirmed.get("position_slots") if isinstance(confirmed.get("position_slots"), dict) else None
    if start_slots is None and isinstance(prefill.get("slots"), dict):
        start_slots = prefill["slots"]
    # Only when no slot box exists yet (panel just opened, or reopened after Start): a box the user
    # cleared stays empty instead of being refilled.
    if start_slots is not None and all(key not in session for key in PANEL_SLOT_KEYS.values()):
        for pos, key in PANEL_SLOT_KEYS.items():
            if start_slots.get(pos) is not None:
                session[key] = int(start_slots.get(pos) or 0)
    if PANEL_MISMATCH_OK_KEY not in session and confirmed.get("mismatch_confirmed"):
        session[PANEL_MISMATCH_OK_KEY] = True
    return prefill


def panel_roster_choice(session: dict[str, Any]) -> dict[str, Any]:
    """The roster the panel currently shows: mode, slots, where they came from, and what is missing."""
    mode = str(session.get(PANEL_MODE_KEY) or "")
    prefill = session.get(PANEL_PREFILL_KEY) if isinstance(session.get(PANEL_PREFILL_KEY), dict) else {}
    values: dict[str, int] = {}
    missing: list[str] = []
    for pos, key in PANEL_SLOT_KEYS.items():
        raw = session.get(key)
        n = _as_int(raw)
        if n is None or n < 0:
            missing.append(SLOT_LABELS.get(pos, pos))
        else:
            values[pos] = n
    position_slots = _full_slots(values) if not missing else None
    source = str(prefill.get("source") or SOURCE_NONE)
    label = str(prefill.get("label") or NO_SOURCE_LABEL)
    edited = bool(
        position_slots is not None
        and isinstance(prefill.get("slots"), dict)
        and _full_slots(prefill["slots"]) != position_slots
    )
    if source == SOURCE_NONE:
        source_label = "Entered in this panel for this draft"
    elif edited:
        source_label = f"{label}, changed in this panel for this draft only"
    else:
        source_label = label
    return {
        "mode": mode if mode in ROSTER_MODE_LABELS else "",
        "position_slots": position_slots,
        "missing": missing,
        "source": source,
        "source_label": source_label,
        "edited": edited,
        "notes": list(prefill.get("notes") or []),
        "mismatch_confirmed": bool(session.get(PANEL_MISMATCH_OK_KEY)),
        "total_rounds": _as_int(session.get(PANEL_ROUNDS_KEY)),
        "manage_team": str(session.get(PANEL_MANAGE_TEAM_KEY) or ""),
        "team_names": {str(k)[len(PANEL_TEAM_PREFIX):]: str(session.get(k) or "")
                       for k in list(session) if str(k).startswith(PANEL_TEAM_PREFIX)},
    }


def confirm_panel_roster(session: dict[str, Any]) -> dict[str, Any]:
    """Freeze the panel's roster choice for the Start handler (session only; nothing else is written)."""
    choice = copy.deepcopy(panel_roster_choice(session))
    session[CONFIRMED_ROSTER_KEY] = choice
    return choice


def roster_inputs(choice: Any) -> dict[str, Any]:
    """plan_conversion keyword arguments for a roster choice (and the chosen rounds and names)."""
    choice = choice if isinstance(choice, dict) else {}
    out = _roster_inputs(choice)
    out["total_rounds"] = _as_int(choice.get("total_rounds"))
    out["team_names"] = dict(choice.get("team_names") or {})
    out["manage_team"] = str(choice.get("manage_team") or "") or None
    return out


def _roster_inputs(choice: dict[str, Any]) -> dict[str, Any]:
    """Roster part of ``roster_inputs``; problems when the choice is incomplete."""
    mode = str(choice.get("mode") or "")
    if mode == ROSTER_MODE_FLEXIBLE:
        return {"roster_mode": mode, "slots": {}, "slots_source": FLEXIBLE_SLOTS_SOURCE,
                "mismatch_confirmed": False, "roster_problems": []}
    if mode == ROSTER_MODE_POSITIONS:
        slots = choice.get("position_slots")
        if not isinstance(slots, dict):
            missing = ", ".join(choice.get("missing") or []) or "every position"
            return {"roster_mode": mode, "slots": {}, "slots_source": str(choice.get("source_label") or ""),
                    "mismatch_confirmed": False,
                    "roster_problems": [f"Enter the Position-based roster slots ({missing})."]}
        return {"roster_mode": mode, "slots": _full_slots(slots),
                "slots_source": str(choice.get("source_label") or ""),
                "mismatch_confirmed": bool(choice.get("mismatch_confirmed")), "roster_problems": []}
    return {"roster_mode": "", "slots": {}, "slots_source": "", "mismatch_confirmed": False,
            "roster_problems": ["Choose the roster for the Live Draft: Flexible or Position-based."]}


def apply_panel_slots(session: dict[str, Any], slots: dict[str, int]) -> bool:
    """Put a suggested slot set into the panel's own position boxes (explicit user click; panel keys only)."""
    if not isinstance(slots, dict):
        return False
    for pos, key in PANEL_SLOT_KEYS.items():
        session[key] = int(slots.get(pos, 0) or 0)
    session.pop(PANEL_MISMATCH_OK_KEY, None)
    return True


def adjust_bench_to_rounds(session: dict[str, Any], rounds: int) -> bool:
    """Explicit "adjust" action: change the panel's bench count so the slots total the rounds."""
    choice = panel_roster_choice(session)
    slots = choice.get("position_slots")
    if not isinstance(slots, dict) or not rounds:
        return False
    total = sum(slots.values())
    new_bn = int(slots.get("BN", 0)) + int(rounds) - total
    if new_bn < 0:
        return False
    session[PANEL_SLOT_KEYS["BN"]] = new_bn
    session.pop(PANEL_MISMATCH_OK_KEY, None)
    return True




# ── Conversion key ────────────────────────────────────────────────────────────


def conversion_key(*, teams: list[str], rounds: int, your_team: str, picks: list[dict[str, Any]],
                   board_epoch: int = 0) -> str:
    # board_epoch is accepted for older callers and deliberately not part of the identity: two devices of one
    # account can hold different reset counters for the same board, and must still name the same conversion.
    payload = {
        "v": 2,
        "teams": list(teams),
        "rounds": int(rounds),
        "your_team": str(your_team or ""),
        "picks": [[int(p["pick"]), p["team"], p.get("player_id") or "n:" + identity_name_key(p["player"])]
                  for p in picks],
    }
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()
    return f"simconv-{digest[:20]}"



# ── Extension and renaming (explicit user choices; the Simulator board is never changed) ──────────────────


def _rounds_summary(plan: dict[str, Any]) -> None:
    n = int(plan.get("team_count") or 0)
    done = int(plan.get("completed_picks") or 0)
    total = int(plan.get("total_picks") or 0)
    plan["completed_rounds"] = (done // n) if n else 0
    plan["partial_round_picks"] = (done % n) if n else 0
    plan["remaining_picks"] = max(0, total - done)
    plan["remaining_rounds"] = max(0, int(plan.get("rounds") or 0) - plan["completed_rounds"])


def apply_extension_and_names(
    plan: dict[str, Any], *, total_rounds: int | None, team_names: dict[str, str] | None,
    manage_team: str | None = None,
) -> None:
    """Apply the user's chosen total rounds and team names to a plan from ``analyze_board``.

    Nothing is ever chosen automatically: without a ``total_rounds`` above the board's own the plan keeps the board's
    rounds. The conversion identity is split in two: ``source_key`` names the Simulator draft alone (teams, rounds,
    picks, your team) and is what two simultaneous Starts of that draft share, whatever extension or names each
    chose; ``conversion_key`` also covers the chosen total rounds and names.
    """
    teams = list(plan.get("teams") or [])
    orig_rounds = int(plan.get("rounds") or 0)
    plan["original_rounds"] = orig_rounds
    plan["original_teams"] = list(teams)
    plan["original_total_picks"] = int(plan.get("total_picks") or 0)
    plan["extended"] = False
    plan["team_renames"] = []
    plan["source_key"] = ""
    orig_picks = [dict(p) for p in plan.get("picks") or []]
    orig_your_team = str(plan.get("your_team") or "")
    if teams and orig_rounds:
        plan["source_key"] = conversion_key(teams=teams, rounds=orig_rounds, your_team=orig_your_team, picks=orig_picks)
    requested = orig_rounds
    if total_rounds not in (None, ""):
        try:
            requested = int(total_rounds)
        except (TypeError, ValueError):
            requested = orig_rounds
            plan["problems"].append("The total number of rounds must be a whole number.")
    if teams and orig_rounds:
        if requested < orig_rounds:
            plan["problems"].append(
                f"The total number of rounds ({requested}) cannot be lower than the Simulator draft's {orig_rounds}: "
                "the existing picks would be removed."
            )
            requested = orig_rounds
        if requested > 200:
            plan["problems"].append("The total number of rounds is too large (200 at most).")
            requested = orig_rounds
        if requested > orig_rounds:
            plan["extended"] = True
            n = len(teams)
            plan["rounds"] = requested
            plan["total_picks"] = n * requested
            if plan.get("complete"):
                complete_problem = plan.get("complete_problem")
                plan["problems"] = [p for p in plan["problems"] if p != complete_problem]
                plan["complete"] = False
            done = int(plan.get("completed_picks") or 0)
            if plan.get("next_pick") is None and done < plan["total_picks"]:
                nxt = done + 1
                rnd, team = snake_team_for_pick(teams, nxt)
                plan.update({"next_pick": nxt, "next_round": rnd, "next_team": team})
    # Team names: an explicit old -> new mapping; every team keeps its identity, order, picks and ownership.
    mapping: dict[str, str] = {}
    for old in teams:
        new = str((team_names or {}).get(old, old) or "").strip()
        if not new:
            plan["problems"].append(f"{old} needs a team name.")
            new = old
        mapping[old] = new
    finals = [mapping[t] for t in teams]
    folded = [f.casefold() for f in finals]
    dupes = sorted({finals[i] for i, f in enumerate(folded) if folded.count(f) > 1})
    if dupes:
        plan["problems"].append(
            f"Team names must be different from each other (repeated: {_listed(dupes)}). Rename a team to a unique name."
        )
        mapping = {t: t for t in teams}
    renames = [{"from": t, "to": mapping[t]} for t in teams if mapping[t] != t]
    if renames:
        plan["team_renames"] = renames
        plan["teams"] = [mapping[t] for t in teams]
        plan["picks"] = [{**p, "team": mapping.get(p["team"], p["team"])} for p in plan.get("picks") or []]
        plan["your_team"] = mapping.get(orig_your_team, orig_your_team)
        plan["next_team"] = mapping.get(str(plan.get("next_team") or ""), plan.get("next_team") or "")
    # The team the user manages, chosen by its ORIGINAL Simulator name (the panel shows its new name); every original
    # pick of that team belongs to the renamed team.
    chosen = str(manage_team or "").strip()
    default_team = str(plan.get("your_team") or "")
    if chosen and teams:
        if chosen in mapping:
            plan["your_team"] = mapping[chosen]
            plan["problems"] = [p for p in plan["problems"]
                                if not p.startswith("Choose your team in the Draft Room Simulator")
                                and not p.startswith("Your Simulator team (")]
        else:
            plan["problems"].append(f"{chosen} is not one of the Simulator's teams ({_listed(teams)}). Choose your team in Step 1.")
    plan["your_team_changed"] = bool(chosen and plan["your_team"] != default_team)
    _rounds_summary(plan)

    if not plan["extended"] and not renames and not plan["your_team_changed"]:
        plan["_key"] = plan["source_key"]
    else:
        payload = {"src": plan["source_key"], "rounds": int(plan["rounds"]),
                   "names": [[r["from"], r["to"]] for r in renames], "mine": str(plan.get("your_team") or "")}
        digest = hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()
        plan["_key"] = f"simconv-{digest[:20]}"


# ── Plan ──────────────────────────────────────────────────────────────────────


def plan_conversion(
    board: Any,
    *,
    your_team: str,
    slots: dict[str, int],
    slots_source: str,
    pool: Any = None,
    board_epoch: int = 0,
    roster_mode: str = ROSTER_MODE_POSITIONS,
    mismatch_confirmed: bool = False,
    roster_problems: list[str] | None = None,
    total_rounds: int | None = None,
    team_names: dict[str, str] | None = None,
    manage_team: str | None = None,
) -> dict[str, Any]:
    """Everything the conversion will carry over, and every problem that blocks it.

    Without ``pool`` only the structure, roster choice, slot totals and key are checked
    (``pool_checked`` False); player identities and the per-team compatibility need the Live Draft pool.
    ``roster_mode`` Flexible ignores ``slots`` and uses one any-player spot per round.
    """
    plan = analyze_board(board, your_team=your_team)
    apply_extension_and_names(plan, total_rounds=total_rounds, team_names=team_names, manage_team=manage_team)
    mode = roster_mode if roster_mode in ROSTER_MODE_LABELS else ""
    roster_problems = [str(p) for p in (roster_problems or []) if str(p).strip()]
    if mode == ROSTER_MODE_FLEXIBLE:
        slots = flexible_slots(plan["rounds"])
        slots_source = FLEXIBLE_SLOTS_SOURCE
        mismatch_confirmed = False
    plan["roster_mode"] = mode
    plan["roster_mode_label"] = ROSTER_MODE_LABELS.get(mode, "")
    plan["slots"] = dict(slots)
    plan["slots_total"] = sum(int(n or 0) for n in slots.values())
    plan["slots_source"] = slots_source
    plan["slot_difference"] = plan["slots_total"] - int(plan["rounds"] or 0) if plan["rounds"] else 0
    plan["mismatch_confirmed"] = bool(mismatch_confirmed)
    plan["team_status"] = []
    plan["resolved"] = []
    plan["pool_checked"] = False
    plan["conversion_key"] = ""
    slots_usable = False
    if plan["teams"] and plan["rounds"]:
        if roster_problems:
            plan["problems"].extend(roster_problems)
        else:
            slot_issues = slot_problems(slots, plan["rounds"], mismatch_confirmed=mismatch_confirmed)
            plan["problems"].extend(slot_issues)
            slots_usable = plan["slots_total"] > 0
        plan["conversion_key"] = plan.pop("_key", "")
    if pool is not None and plan["picks"]:
        index = build_pool_identity_index(pool)
        unresolved: list[str] = []
        resolved: list[dict[str, Any]] = []
        for p in plan["picks"]:
            row, reason = resolve_player(p["player"], p.get("player_id") or "", index)
            if row is None:
                unresolved.append(f"Pick {p['pick']} ({p['team']}): {p['player']} — {reason}")
            else:
                resolved.append(row)
        if unresolved:
            plan["problems"].append(
                "These Simulator picks cannot be matched to exactly one player in the Live Draft player pool, "
                "so nothing was converted: " + "; ".join(unresolved) + "."
            )
        else:
            ids: dict[str, int] = {}
            for p, row in zip(plan["picks"], resolved):
                pid = _player_id(row)
                if pid and pid in ids:
                    plan["problems"].append(
                        f"Picks {ids[pid]} and {p['pick']} are the same Live Draft pool player "
                        f"({row.get('fullName') or p['player']})."
                    )
                elif pid:
                    ids[pid] = p["pick"]
            plan["resolved"] = resolved
        plan["pool_checked"] = True
    elif pool is not None:
        plan["pool_checked"] = True
    if slots_usable and plan["pool_checked"] and len(plan["resolved"]) == len(plan["picks"]):
        plan["team_status"] = team_compatibility(
            plan["teams"], plan["picks"], plan["resolved"], slots, plan["rounds"]
        )
        plan["problems"].extend(team_compatibility_problems(plan["team_status"], slots))
        if mode == ROSTER_MODE_POSITIONS and any(t.get("fit_failed") for t in plan["team_status"]):
            plan["roster_suggestion"] = suggest_roster_adjustment(
                plan["teams"], plan["picks"], plan["resolved"], slots, plan["rounds"])
    plan["ok"] = not plan["problems"]
    return plan


# ── Session reads (no writes) ─────────────────────────────────────────────────


def simulator_board_for_conversion(session: dict[str, Any]) -> pd.DataFrame:
    """The Simulator board the user sees (pinned board after edits, else the richest copy). Read-only."""
    try:
        from draft_room_state import (
            DRAFT_ROOM_TABLE_KEY,
            _resolve_richest_draft_board,
            coerce_board_table,
            draft_room_authority_blocks_richest_restore,
        )
    except ImportError:
        return pd.DataFrame()
    try:
        if draft_room_authority_blocks_richest_restore(session):
            return coerce_board_table(session.get(DRAFT_ROOM_TABLE_KEY))
    except Exception:
        pass
    try:
        probe: Any = session
        if DRAFT_ROOM_TABLE_KEY not in session:
            # With no board at all, _resolve_richest_draft_board creates one in the session it is
            # given; read from a shallow copy so conversion never creates or changes the board.
            probe = dict(session)
        board, _count, _source = _resolve_richest_draft_board(probe)
        return board.copy()
    except Exception:
        return coerce_board_table(session.get(DRAFT_ROOM_TABLE_KEY))


def board_epoch(session: dict[str, Any]) -> int:
    try:
        return int(session.get("_simulator_board_epoch") or 0)
    except (TypeError, ValueError):
        return 0


def simulator_your_team(session: dict[str, Any]) -> str:
    """The Simulator's own "Your Team". With the Simulator team selection in place (``simulator_team_selection``),
    ``room_your_team`` can hold the account's official league team after identity sync, so the conversion must use the
    Simulator's stored choice when it names one of the Simulator teams; otherwise ``room_your_team`` as before."""
    try:
        from simulator_team_selection import selected_simulator_team

        chosen = selected_simulator_team(session)
        if chosen:
            return chosen
    except ImportError:
        pass
    return str(session.get("room_your_team") or "").strip()


def plan_from_session(session: dict[str, Any], *, pool: Any = None, roster: Any = None) -> dict[str, Any]:
    """Plan with ``roster`` (the panel's current choice) or, by default, the choice confirmed with Start.

    No roster choice means nothing to convert with: the plan is blocked, never filled with a default.
    """
    choice = roster if roster is not None else session.get(CONFIRMED_ROSTER_KEY)
    return plan_conversion(
        simulator_board_for_conversion(session),
        your_team=simulator_your_team(session),
        pool=pool,
        board_epoch=board_epoch(session),
        **roster_inputs(choice),
    )


def carried_lists_summary(session: dict[str, Any]) -> dict[str, int]:
    """Queue / watchlist / tracked-player counts (shown as unchanged; conversion never edits them)."""
    def _names(raw: Any) -> list[str]:
        return [str(x).strip() for x in raw if str(x).strip()] if isinstance(raw, list) else []

    watch = list(dict.fromkeys(_names(session.get("workflow_favorite_targets"))
                               + _names(session.get("draft_assistant_focus_players"))))
    return {
        "queue_count": len(_names(session.get("draft_queue"))),
        "watchlist_count": len(watch),
        "tracked_count": len(_names(session.get("workflow_recently_viewed"))),
    }


def _room_key(room: Any) -> str:
    if not isinstance(room, dict):
        return ""
    meta = room.get(CONVERSION_META_KEY)
    if isinstance(meta, dict) and meta.get("key"):
        return str(meta["key"])
    cfg = room.get("config")
    if isinstance(cfg, dict) and cfg.get("simulator_conversion_key"):
        return str(cfg["simulator_conversion_key"])
    return ""


def room_conversion_key(room: Any) -> str:
    """The conversion key of a Live Draft converted from the Simulator; "" for any other Live Draft."""
    return _room_key(room)


def _room_status(room: Any) -> str:
    return str((room or {}).get("status") or "").strip().lower() if isinstance(room, dict) else ""


def _room_id(room: Any) -> str:
    if not isinstance(room, dict):
        return ""
    return str(room.get("draft_room_id") or room.get("draft_id") or room.get("room_id") or "").strip()


def _is_retired(session: dict[str, Any], room: Any) -> bool:
    try:
        from live_draft_termination import is_live_draft_permanently_retired

        return bool(is_live_draft_permanently_retired(session, draft_id=_room_id(room), room=room))
    except Exception:
        return False


def _session_live_rooms(session: dict[str, Any]) -> list[dict[str, Any]]:
    rooms: list[dict[str, Any]] = []
    for key in ("live_draft_room", "live_draft_state"):
        room = session.get(key)
        if isinstance(room, dict) and _room_id(room):
            rooms.append(room)
    return rooms


def existing_conversion(session: dict[str, Any], key: str) -> dict[str, Any] | None:
    """This exact Simulator draft already converted, as seen by this session (live or saved for later)."""
    if not key:
        return None
    for room in _session_live_rooms(session):
        if _room_key(room) == key and not _is_retired(session, room) and _room_status(room) not in (
            "ended", "closed", "deleted"
        ):
            return {"where": "live", "draft_room_id": _room_id(room), "status": _room_status(room)}
    try:
        from live_draft_resumable_slot import get_resumable_live_draft_slot

        slot = get_resumable_live_draft_slot(session)
    except ImportError:
        slot = None
    if isinstance(slot, dict) and _room_key(slot.get("room")) == key:
        return {"where": "saved_for_later", "draft_room_id": str(slot.get("draft_id") or ""), "status": "saved_for_later"}
    return None


def unfinished_live_draft(session: dict[str, Any]) -> dict[str, Any] | None:
    """An unfinished Live Draft in this session that a new draft would replace (never silently)."""
    for room in _session_live_rooms(session):
        status = _room_status(room)
        if status in _FINISHED_STATUSES or _is_retired(session, room):
            continue
        board = room.get("draft_board") if isinstance(room.get("draft_board"), list) else []
        teams = room.get("teams") or (room.get("config") or {}).get("teams") or []
        return {
            "draft_room_id": _room_id(room),
            "status": status or "not_started",
            "picks": len(board),
            "teams": len(teams) if isinstance(teams, list) else 0,
            "converted_key": _room_key(room),
        }
    return None


def describe_unfinished(info: dict[str, Any]) -> str:
    status = {
        "in_progress": "in progress", "paused": "paused", "not_started": "ready to start",
        "saved_for_later": "being saved for later",
    }.get(str(info.get("status") or ""), str(info.get("status") or "unfinished"))
    return (
        f"You have an unfinished Live Draft ({status}, {int(info.get('picks') or 0)} picks made). "
        "Converting would replace it, so nothing was converted. Resume it, or save it for later, "
        "before converting the Simulator."
    )


def gate_conversion(session: dict[str, Any], plan: dict[str, Any]) -> dict[str, Any]:
    """Session-level gates on top of the plan: already converted / unfinished Live Draft."""
    key = str(plan.get("conversion_key") or "")
    existing = existing_conversion(session, key)
    if existing and existing["where"] == "live":
        # "already": this session's Live Draft IS this conversion — Start just opens it.
        return {"ok": True, "already": existing, "problems": [], "unfinished": None}
    problems = list(plan.get("problems") or [])
    if existing and existing["where"] == "saved_for_later":
        problems.insert(0, (
            "This Simulator draft was already converted to a Live Draft that is saved for later. "
            "Use Continue Saved Draft on the Live Draft Room page to resume it."
        ))
    unfinished = unfinished_live_draft(session)
    if unfinished is not None:
        problems.insert(0, describe_unfinished(unfinished))
    return {"ok": not problems, "already": None, "problems": problems, "unfinished": unfinished}


# ── Building the room ─────────────────────────────────────────────────────────


def build_live_config(plan: dict[str, Any], base_config: dict[str, Any]) -> dict[str, Any]:
    """Room config: teams/order/rounds/your team/slots from the plan, live-only settings from the caller."""
    cfg = dict(base_config or {})
    cfg.update({
        "num_teams": int(plan["team_count"]),
        "picks_per_team": int(plan["rounds"]),
        "draft_type": "snake",
        "teams": list(plan["teams"]),
        "user_team": plan["your_team"],
        "your_team": plan["your_team"],
        "slots": dict(plan["slots"]),
        "simulator_conversion_key": plan["conversion_key"],
        "roster_mode": plan.get("roster_mode") or ROSTER_MODE_POSITIONS,
        "slots_source": plan.get("slots_source") or "",
        # The slots were chosen for this converted draft only: they are not mirrored into the
        # Live Draft setup (and so never saved as the user's draft settings).
        ROSTER_SCOPE_CONFIG_KEY: ROSTER_SCOPE_THIS_DRAFT,
    })
    try:
        from live_draft_roster_slots import freeze_slot_instances_on_config

        cfg = freeze_slot_instances_on_config(cfg)
    except ImportError:
        pass
    return cfg


def write_plan_onto_room(room: dict[str, Any], plan: dict[str, Any]) -> dict[str, Any]:
    """Write every Simulator pick at its own pick number for its own team. Raises on any mismatch."""
    teams = list(room.get("teams") or [])
    order = list(room.get("pick_order") or [])
    if teams != list(plan["teams"]):
        raise ConversionError("Live Draft team order does not match the Simulator team order.")
    if len(order) != int(plan["total_picks"]):
        raise ConversionError("Live Draft pick count does not match the Simulator pick count.")
    for i, slot in enumerate(order, start=1):
        exp_round, exp_team = snake_team_for_pick(teams, i)
        if int(slot.get("Pick") or 0) != i or slot.get("Team") != exp_team or int(slot.get("Round") or 0) != exp_round:
            raise ConversionError(f"Live Draft pick {i} does not match snake order.")
    if room.get("draft_board"):
        raise ConversionError("The Live Draft room already has picks.")
    picks = list(plan["picks"])
    resolved = list(plan.get("resolved") or [])
    if len(picks) != len(resolved):
        raise ConversionError("Not every Simulator pick was matched to a pool player.")
    room.setdefault("rosters", {t: [] for t in teams})
    for t in teams:
        room["rosters"].setdefault(t, [])
    board: list[dict[str, Any]] = []
    drafted: list[str] = []
    for idx, (pick, row) in enumerate(zip(picks, resolved)):
        slot = order[idx]
        if int(slot["Pick"]) != int(pick["pick"]) or slot["Team"] != pick["team"]:
            raise ConversionError(f"Simulator pick {pick['pick']} would land on the wrong team.")
        record = dict(row)
        try:
            from live_draft_team_identity import stamp_team_id_on_pick_record

            stamp_team_id_on_pick_record(room, record, pick["team"])
        except ImportError:
            record.update({"Team": pick["team"], "Fantasy Team": pick["team"]})
        record.update({
            "Round": int(slot["Round"]),
            "Pick": int(slot["Pick"]),
            "Pick Verdict": PICK_VERDICT,
            "pick_source": PICK_SOURCE_LABEL,
            "simulator_player_name": pick["player"],
        })
        board.append(record)
        room["rosters"][pick["team"]].append(record)
        pid = _player_id(record)
        if pid:
            drafted.append(pid)
    room["draft_board"] = board
    room["drafted_player_ids"] = drafted
    room["current_pick_index"] = len(board)
    if isinstance(room.get("meta"), dict):
        room["meta"].setdefault("turn_model", {})["current_pick_index"] = len(board)
    try:
        from live_draft_pick_engine import live_draft_bump_sync_revision

        live_draft_bump_sync_revision(room, event="simulator_conversion")
    except ImportError:
        pass
    room[CONVERSION_META_KEY] = {
        "key": plan["conversion_key"],
        "source": CONVERSION_SOURCE,
        "converted_at": time.time(),
        "completed_picks": len(board),
        "total_picks": int(plan["total_picks"]),
        "rounds": int(plan["rounds"]),
        "original_rounds": int(plan.get("original_rounds") or plan["rounds"]),
        "extended": bool(plan.get("extended")),
        "team_renames": [dict(r) for r in plan.get("team_renames") or []],
        "teams": list(plan["teams"]),
        "your_team": plan["your_team"],
        "slots_source": plan.get("slots_source") or "",
        "roster_mode": plan.get("roster_mode") or "",
        "slots": dict(plan.get("slots") or {}),
        "picks": [{"pick": p["pick"], "team": p["team"], "player": p["player"]} for p in picks],
    }
    return room


def build_converted_room(
    plan: dict[str, Any],
    base_config: dict[str, Any],
    pool: pd.DataFrame,
    *,
    init_room_fn: Callable[[dict[str, Any], pd.DataFrame], dict[str, Any]],
) -> dict[str, Any]:
    if not plan.get("ok") or not plan.get("pool_checked"):
        raise ConversionError("The conversion plan was not fully validated.")
    room = init_room_fn(build_live_config(plan, base_config), pool)
    return write_plan_onto_room(room, plan)


# ── Cross-session idempotency (same account, same server process) ────────────

REGISTRY_TTL_SECONDS = 15 * 60
_REGISTRY: dict[tuple[str, str], dict[str, Any]] = {}
_REGISTRY_GUARD = threading.Lock()
_KEY_LOCKS: dict[tuple[str, str], threading.Lock] = {}


def conversion_owner(session: dict[str, Any]) -> str:
    """Account identity for cross-session idempotency; "" when sessions cannot be tied to one account."""
    user_id = str(session.get("_suite_auth_user_id") or session.get("_suite_account_user_id") or "").strip()
    workspace = str(session.get("_suite_active_workspace_id") or "").strip()
    if user_id:
        return f"user:{user_id}|ws:{workspace}"
    try:
        from suite_storage_config import cloud_storage_enabled

        cloud = bool(cloud_storage_enabled())
    except Exception:
        cloud = True
    # Local single-user install: every tab is the same person and workspace.
    return f"local|ws:{workspace or 'default'}" if not cloud else ""


def _copy_room(room: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, val in room.items():
        if key == "pool" and isinstance(val, pd.DataFrame):
            out[key] = val.copy()
        else:
            out[key] = copy.deepcopy(val)
    return out


def _prune(now: float) -> None:
    for k in [k for k, v in _REGISTRY.items() if now - float(v.get("at") or 0) > REGISTRY_TTL_SECONDS]:
        _REGISTRY.pop(k, None)


STABLE_ID_MAX_GENERATIONS = 500


def stable_room_id(owner: str, key: str, retired_ids: Any = frozenset()) -> str:
    """The Live Draft id every device and server process of this account derives for this Simulator draft.

    Same account + same board gives the same id, so two simultaneous confirmations (other tab, other
    device, other server process) end up with one Live Draft once their account copies merge. Starting a
    genuinely new draft from the same board is possible after the first one is retired: the next id is
    the first generation that is not retired. "" when sessions cannot be tied to one account.
    """
    if not owner or not key:
        return ""
    retired = {str(x) for x in (retired_ids or ())}
    for generation in range(STABLE_ID_MAX_GENERATIONS):
        digest = hashlib.sha256(f"{owner}|{key}|{generation}".encode("utf-8")).hexdigest()
        candidate = digest[:8].upper()
        if candidate not in retired:
            return candidate
    return ""


def _assign_room_id(room: dict[str, Any], new_id: str) -> None:
    old = _room_id(room)
    if not new_id or new_id == old:
        return
    for holder in [room] + [v for v in room.values() if isinstance(v, dict)]:
        for field in ("draft_room_id", "draft_id", "room_id"):
            if field in holder and str(holder.get(field) or "") == old:
                holder[field] = new_id


def _key_lock(ident: tuple[str, str]) -> threading.Lock:
    with _REGISTRY_GUARD:
        lock = _KEY_LOCKS.get(ident)
        if lock is None:
            lock = _KEY_LOCKS[ident] = threading.Lock()
        return lock


def claim_conversion(
    owner: str,
    key: str,
    build_fn: Callable[[], dict[str, Any]],
    *,
    retired_ids: set[str] | frozenset[str] = frozenset(),
    now: float | None = None,
    lock_timeout: float = 60.0,
    id_key: str = "",
) -> tuple[str, dict[str, Any]]:
    """("created", room) — ("attached", copy of the room another session created with the same choices) — or
    ("attached_other", copy of the room another session created from the same Simulator draft with DIFFERENT
    choices: first Start wins, and the caller tells the user which configuration was accepted).

    ``id_key`` names the Simulator draft itself (the plan's ``source_key``): the registry, the lock and the Live Draft
    id all come from it, so simultaneous Starts of one Simulator draft create one Live Draft whatever rounds, names
    or managed team each chose, in this server process (lock + registry) and across processes (same id).

    Holds a per-(account, Simulator draft) lock around check-and-create, so two simultaneous confirmations in one
    server process create exactly one Live Draft. ``build_fn`` must not touch Streamlit.
    """
    if not owner or not key:
        return "created", build_fn()
    ident = (owner, id_key or key)
    lock = _key_lock(ident)
    if not lock.acquire(timeout=lock_timeout):
        raise ConversionError("Another conversion of this Simulator draft is still running. Try again shortly.")
    try:
        stamp = time.time() if now is None else float(now)
        with _REGISTRY_GUARD:
            _prune(stamp)
            entry = _REGISTRY.get(ident)
        if entry and entry.get("draft_room_id") not in retired_ids:
            return ("attached" if entry.get("key") == key else "attached_other"), _copy_room(entry["room"])
        room = build_fn()
        _assign_room_id(room, stable_room_id(owner, id_key or key, retired_ids))
        with _REGISTRY_GUARD:
            _REGISTRY[ident] = {"room": _copy_room(room), "draft_room_id": _room_id(room), "key": key, "at": stamp}
        return "created", room
    finally:
        lock.release()


def refresh_registered_room(owner: str, key: str, room: dict[str, Any], id_key: str = "") -> None:
    """Keep the registered copy current after the room is installed (status, clock)."""
    if not owner or not key or not isinstance(room, dict):
        return
    with _REGISTRY_GUARD:
        entry = _REGISTRY.get((owner, id_key or key))
        if entry and entry.get("draft_room_id") == _room_id(room):
            entry["room"] = _copy_room(room)


def retired_draft_ids(session: dict[str, Any]) -> set[str]:
    try:
        from live_draft_termination import load_durable_tombstones

        blob = load_durable_tombstones(session)
        return {str(x) for x in (blob.get("draft_ids") or []) + (blob.get("room_ids") or [])}
    except Exception:
        return set()


def reset_registry_for_tests() -> None:
    with _REGISTRY_GUARD:
        _REGISTRY.clear()
        _KEY_LOCKS.clear()


# ── After success ─────────────────────────────────────────────────────────────


def switch_draft_assistant_to_converted_draft(session: dict[str, Any]) -> dict[str, Any]:
    """The converted Live Draft becomes Draft Assistant's draft, not the Simulator board.

    Clears the Simulator override (still available as an explicit research option). When it was on,
    the user had chosen a draft board as their context, so the Live Draft override takes its place:
    the converted draft then stays authoritative when paused and after it completes.
    """
    try:
        from fantasy_context_source import (
            LIVE_OVERRIDE_SNAPSHOT_KEY,
            USE_LIVE_DRAFT_AS_FANTASY_CONTEXT_KEY,
            USE_SIMULATOR_BOARD_AS_FANTASY_CONTEXT_KEY,
        )
    except ImportError:
        return {"changed": False}
    was_on = bool(session.get(USE_SIMULATOR_BOARD_AS_FANTASY_CONTEXT_KEY))
    session[USE_SIMULATOR_BOARD_AS_FANTASY_CONTEXT_KEY] = False
    if not was_on:
        return {"changed": False, "simulator_override_was_on": False}
    session[USE_LIVE_DRAFT_AS_FANTASY_CONTEXT_KEY] = True
    session.pop(LIVE_OVERRIDE_SNAPSHOT_KEY, None)
    try:
        from fantasy_context_ui import reseed_fantasy_context_toggle_widgets

        reseed_fantasy_context_toggle_widgets(session)
    except Exception:
        pass
    try:
        from account_fantasy_preferences import (
            invalidate_preference_dependent_caches,
            record_verified_fantasy_override,
            update_account_fantasy_preference_fields,
        )

        record_verified_fantasy_override(session, kind="live_draft_room", override_id="")
        invalidate_preference_dependent_caches(session)
        update_account_fantasy_preference_fields(
            session,
            changed_fields={"fantasy_source_override_kind": "live_draft_room", "fantasy_source_override_id": ""},
            reason="simulator_to_live_conversion",
        )
    except Exception:
        try:
            from fantasy_context_source import invalidate_fantasy_workflow_descriptor_cache

            invalidate_fantasy_workflow_descriptor_cache(session)
        except Exception:
            pass
    return {"changed": True, "simulator_override_was_on": True}


def accepted_configuration_view(plan: dict[str, Any], room: dict[str, Any]) -> dict[str, Any]:
    """The plan as the already-created Live Draft has it (first Start wins), for messages and the user's team."""
    cfg = room.get("config") if isinstance(room.get("config"), dict) else {}
    teams = [str(t) for t in room.get("teams") or []]
    idx = int(room.get("current_pick_index") or 0)
    order = room.get("pick_order") or []
    nxt = order[idx] if 0 <= idx < len(order) and isinstance(order[idx], dict) else {}
    view = dict(plan)
    view.update({
        "teams": teams or plan.get("teams"),
        "rounds": int(cfg.get("picks_per_team") or plan.get("rounds") or 0),
        "your_team": str(cfg.get("your_team") or cfg.get("user_team") or plan.get("your_team") or ""),
        "next_team": str(nxt.get("Team") or plan.get("next_team") or ""),
        "slots": dict(cfg.get("slots") or plan.get("slots") or {}),
    })
    return view


def accepted_configuration_note(room_view: dict[str, Any], plan: dict[str, Any]) -> str:
    return (
        "Another session started this Live Draft from the same Simulator draft first, so its configuration was "
        f"used: {room_view.get('rounds')} total rounds, teams {', '.join(room_view.get('teams') or [])}, "
        f"you manage {room_view.get('your_team')}. The different settings you chose here "
        f"({plan.get('rounds')} rounds, teams {', '.join(plan.get('teams') or [])}, you manage {plan.get('your_team')}) "
        "were not applied."
    )


def success_message(plan: dict[str, Any], *, attached: bool, draft_room_id: str, accepted_note: str = "") -> str:
    teams = list(plan.get("teams") or [])
    preview = ", ".join(teams[:6]) + (f" +{len(teams) - 6} more" if len(teams) > 6 else "")
    head = (
        "This Simulator draft was already converted — opened the same Live Draft."
        if attached
        else f"Live Draft created from the Simulator — **{plan.get('completed_picks', 0)}** pick(s) carried over "
        "at their original pick numbers."
    )
    lines = [head]
    if plan.get("next_pick"):
        lines.append(f"Next: **Pick {plan['next_pick']}** ({plan.get('next_team')}).")
    if not int(plan.get("completed_picks") or 0) and not attached:
        lines.append("Press **Start Draft** when you are ready; the Pick 1 clock starts then.")
    if preview:
        lines.append(f"Teams: {preview}.")
    if plan.get("your_team"):
        lines.append(f"Your team: **{plan['your_team']}**.")
    if plan.get("roster_mode_label") and not attached:
        lines.append(f"Roster: {plan['roster_mode_label']} ({describe_slots(plan.get('slots') or {})}).")
    lines.append("The Simulator board, queue and watchlist are unchanged.")
    if accepted_note:
        lines.append(accepted_note)
    if draft_room_id:
        lines.append(f"Room ID **{draft_room_id}**.")
    return " ".join(lines)


# ── Preview before Start ──────────────────────────────────────────────────────


def _live_setting_text(session: dict[str, Any], panel_key: str, live_key: str, fallback: str) -> str:
    val = session.get(panel_key)
    if val is None or str(val).strip() == "":
        val = session.get(live_key)
    text = str(val).strip() if val is not None else ""
    return text or fallback


def conversion_preview(plan: dict[str, Any], session: dict[str, Any]) -> list[tuple[str, str]]:
    """What Start will create, as label/value rows (read-only).

    Scoring, stat window, timer and auto-pick are shown exactly as the Start handler applies them: the
    panel's timer / window / style / auto-pick (copied on Start) and the Live Draft setup's scoring.
    """
    teams = list(plan.get("teams") or [])
    rows: list[tuple[str, str]] = []
    rows.append(("Teams", f"{len(teams)} — " + ", ".join(f"{i}. {t}" for i, t in enumerate(teams, start=1))
                 if teams else "—"))
    rows.append(("Your team", str(plan.get("your_team") or "—")))
    renames = plan.get("team_renames") or []
    if renames:
        rows.append(("Team names", "; ".join(f"{r['from']} → {r['to']}" for r in renames) + " (picks and order stay with each team)"))
    if plan.get("extended"):
        rows.append(("Rounds", f"{plan.get('rounds') or 0} (extended from {plan.get('original_rounds')}: "
                               f"{plan.get('completed_rounds')} completed, {plan.get('remaining_rounds')} remaining)"))
    else:
        rows.append(("Rounds", str(plan.get("rounds") or 0)))
    rows.append(("Total picks", f"{plan.get('total_picks') or 0} ({plan.get('remaining_picks') or 0} remaining)"))
    rows.append(("Completed picks", f"{plan.get('completed_picks') or 0} (kept at their pick numbers and teams)"))
    if plan.get("next_pick"):
        rows.append(("Next pick", f"Pick {plan['next_pick']} (round {plan.get('next_round') or '?'}) — "
                                  f"{plan.get('next_team') or '?'}"))
    else:
        rows.append(("Next pick", "—"))
    mode_label = str(plan.get("roster_mode_label") or "Not chosen yet")
    rows.append(("Roster", mode_label))
    if plan.get("roster_mode"):
        rows.append(("Roster slots", f"{describe_slots(plan.get('slots') or {})} = {plan.get('slots_total') or 0}"))
        rows.append(("Slots source", str(plan.get("slots_source") or "—")))
    rows.append(("Draft type", "Snake"))
    rows.append(("Scoring", str(session.get("sim_convert_live_draft_scoring") or session.get("live_draft_scoring")
                                or "Roto (5x5)")))
    window = _live_setting_text(session, "sim_convert_live_draft_proj_window", "live_draft_proj_window", "3")
    style = _live_setting_text(session, "sim_convert_live_draft_proj_style", "live_draft_proj_style", "Balanced")
    rows.append(("Stat window", f"{window} years · {style} projections"))
    rows.append(("Timer per pick", _live_setting_text(session, "sim_convert_live_draft_timer", "live_draft_timer", "—")))
    rows.append(("Auto-pick", _live_setting_text(session, "sim_convert_live_draft_auto_rule", "live_draft_auto_rule", "—")))
    return rows


def team_status_rows(plan: dict[str, Any]) -> list[dict[str, Any]]:
    """Per-team compatibility rows for the preview table."""
    out: list[dict[str, Any]] = []
    for t in plan.get("team_status") or []:
        out.append({
            "Team": t["team"] + (" (you)" if t["team"] == plan.get("your_team") else ""),
            "Picks made": int(t.get("picks_made") or 0),
            "Picks left": int(t.get("picks_left") or 0),
            "Status": TEAM_STATUS_LABELS.get(str(t.get("status")), str(t.get("status"))),
            "Detail": str(t.get("reason") or ""),
        })
    return out
