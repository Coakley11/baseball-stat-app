"""Waiver Wire planned moves: lists of planned adds / drops and pending add-drop pairs.

Plans are kept per league and team (``scope``) in one session dict that the account
workspace persists (``WAIVER_PLAN_STORE_KEY`` is registered in baseball_persistent_state),
so a plan follows the signed-in account across pages, refreshes and sign-ins while another
league or team always shows its own plan.

Executing moves is a two-step flow: ``create_move_review`` records exactly which pairs will
run under a one-time token, and ``take_confirmed_review`` hands them back only for a matching
token, scope and unchanged selection. Nothing here changes a roster.

The core functions take plain dicts / callables and import nothing from the app; the small
adapters at the bottom (``resolve_plan_scope``, ``owner_lookup_for_context``) read the
active league context lazily.
"""

from __future__ import annotations

import re
import unicodedata
import uuid
from datetime import datetime, timezone
from typing import Any, Callable, Iterable

WAIVER_PLAN_STORE_KEY = "waiver_planned_moves"
WAIVER_PLAN_REVIEW_KEY = "_waiver_plan_review"
WAIVER_PLAN_ACTIVE_SCOPE_KEY = "_waiver_plan_active_scope"
WAIVER_PLAN_SEED_WIDGETS_KEY = "_waiver_plan_seed_widgets"
LEGACY_ADD_KEY = "waiver_planner_add_pick"
LEGACY_DROP_KEY = "waiver_planner_drop_pick"
LEGACY_PAIRS_KEY = "_waiver_pending_move_pairs"

SIDE_ADD = "add"
SIDE_DROP = "drop"
_SIDE_FIELD = {SIDE_ADD: "adds", SIDE_DROP: "drops"}

MAX_PLANNED_PER_SIDE = 30
MAX_PENDING_PAIRS = 20
MAX_SCOPES = 40

STATUS_OK = "ok"
STATUS_STALE = "stale"

_FINGERPRINT_PREFIX = "league:"


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _display(name: Any) -> str:
    return str(name or "").split(" (")[0].strip()


def player_identity(name: Any) -> str:
    """Accent/case/punctuation-folded name used for duplicate checks."""
    raw = _display(name)
    if not raw:
        return ""
    folded = unicodedata.normalize("NFKD", raw)
    folded = "".join(ch for ch in folded if not unicodedata.combining(ch)).casefold()
    folded = re.sub(r"[^a-z0-9 ]+", " ", folded)
    return " ".join(folded.split())


def _same_player(a: Any, b: Any) -> bool:
    ka, kb = player_identity(a), player_identity(b)
    return bool(ka) and ka == kb


# --------------------------------------------------------------------------- scope


def plan_scope_key(league_id: Any, team: Any) -> str:
    league = str(league_id or "").strip()
    owner = str(team or "").strip()
    if not league or not owner:
        return ""
    return f"{league}||{owner}"


def league_plan_id(context: dict[str, Any] | None, canonical_league_id: str = "") -> str:
    """Stable league id for a plan: shared league id, else this league context id."""
    if not isinstance(context, dict):
        return ""
    meta = context.get("metadata") if isinstance(context.get("metadata"), dict) else {}
    shared = str(meta.get("league_id") or context.get("league_id") or "").strip()
    if shared and not shared.startswith(_FINGERPRINT_PREFIX):
        return shared
    context_id = str(context.get("league_context_id") or "").strip()
    if context_id:
        return context_id
    return str(shared or canonical_league_id or "").strip()


def _store(session: dict[str, Any]) -> dict[str, Any]:
    raw = session.get(WAIVER_PLAN_STORE_KEY)
    if not isinstance(raw, dict):
        raw = {}
    return raw


def _empty_plan(league_id: str, team: str) -> dict[str, Any]:
    return {"league_id": league_id, "team": team, "adds": [], "drops": [], "pairs": [], "updated_at": ""}


def _read_plan(session: dict[str, Any], scope: str) -> dict[str, Any]:
    rec = _store(session).get(scope)
    league_id, _, team = scope.partition("||")
    plan = _empty_plan(league_id, team)
    if isinstance(rec, dict):
        for field in ("adds", "drops", "pairs"):
            plan[field] = [dict(x) for x in (rec.get(field) or []) if isinstance(x, dict)]
        plan["updated_at"] = str(rec.get("updated_at") or "")
    return plan


def _write_plan(session: dict[str, Any], scope: str, plan: dict[str, Any]) -> None:
    store = dict(_store(session))
    plan = dict(plan)
    plan["updated_at"] = _now_iso()
    store[scope] = plan
    if len(store) > MAX_SCOPES:
        ordered = sorted(store.items(), key=lambda kv: str((kv[1] or {}).get("updated_at") or ""))
        for key, _ in ordered[: len(store) - MAX_SCOPES]:
            if key != scope:
                store.pop(key, None)
    session[WAIVER_PLAN_STORE_KEY] = store


def get_plan(session: dict[str, Any], scope: str) -> dict[str, Any]:
    """Copy of the plan for ``scope`` (empty when scope is unknown)."""
    if not scope:
        return _empty_plan("", "")
    return _read_plan(session, scope)


def planned_players(session: dict[str, Any], scope: str, side: str) -> list[str]:
    field = _SIDE_FIELD.get(side)
    if not field or not scope:
        return []
    return [str(x.get("player") or "") for x in _read_plan(session, scope)[field] if str(x.get("player") or "")]


def planned_adds(session: dict[str, Any], scope: str) -> list[str]:
    return planned_players(session, scope, SIDE_ADD)


def planned_drops(session: dict[str, Any], scope: str) -> list[str]:
    return planned_players(session, scope, SIDE_DROP)


def pending_pairs(session: dict[str, Any], scope: str) -> list[dict[str, Any]]:
    if not scope:
        return []
    return _read_plan(session, scope)["pairs"]


# --------------------------------------------------------------------------- mutation


def add_planned(
    session: dict[str, Any],
    scope: str,
    side: str,
    player: Any,
    *,
    source: str = "waiver_wire",
) -> tuple[bool, str]:
    """Add one player to the planned adds or drops. Returns (added, reason-if-not)."""
    field = _SIDE_FIELD.get(side)
    name = _display(player)
    if not field:
        return False, "Unknown plan side."
    if not name:
        return False, "Pick a player first."
    if not scope:
        return False, "Set an active league and team before planning waiver moves."
    plan = _read_plan(session, scope)
    label = "planned adds" if side == SIDE_ADD else "planned drops"
    if any(_same_player(x.get("player"), name) for x in plan[field]):
        return False, f"{name} is already in your {label}."
    other = "drops" if side == SIDE_ADD else "adds"
    if any(_same_player(x.get("player"), name) for x in plan[other]):
        other_label = "planned drops" if side == SIDE_ADD else "planned adds"
        return False, f"{name} is already in your {other_label}. Remove him there first."
    for pair in plan["pairs"]:
        if _same_player(pair.get("add_player"), name) or _same_player(pair.get("drop_player"), name):
            return False, f"{name} is already in a pending add/drop move."
    if len(plan[field]) >= MAX_PLANNED_PER_SIDE:
        return False, f"You can plan at most {MAX_PLANNED_PER_SIDE} {label}. Remove one first."
    plan[field].append({"player": name, "source": str(source or ""), "added_at": _now_iso()})
    _write_plan(session, scope, plan)
    return True, ""


def remove_planned(session: dict[str, Any], scope: str, side: str, player: Any) -> bool:
    field = _SIDE_FIELD.get(side)
    if not field or not scope:
        return False
    plan = _read_plan(session, scope)
    kept = [x for x in plan[field] if not _same_player(x.get("player"), player)]
    if len(kept) == len(plan[field]):
        return False
    plan[field] = kept
    _write_plan(session, scope, plan)
    return True


def clear_plan_side(session: dict[str, Any], scope: str, side: str) -> None:
    field = _SIDE_FIELD.get(side)
    if not field or not scope:
        return
    plan = _read_plan(session, scope)
    plan[field] = []
    _write_plan(session, scope, plan)


def add_pending_pair(
    session: dict[str, Any],
    scope: str,
    *,
    add_player: Any,
    drop_player: Any,
    category_impact: Iterable[str] | None = None,
) -> tuple[bool, str]:
    """Save one add/drop pair; the two players leave the planned lists (they are now paired)."""
    add_name, drop_name = _display(add_player), _display(drop_player)
    if not add_name or not drop_name:
        return False, "Select both an add target and a drop player before saving a pending move."
    if not scope:
        return False, "Set an active league and team before saving a pending move."
    if _same_player(add_name, drop_name):
        return False, f"Add and drop cannot be the same player: {add_name}"
    plan = _read_plan(session, scope)
    for pair in plan["pairs"]:
        if _same_player(pair.get("add_player"), add_name):
            return False, f"{add_name} is already the add in a pending move."
        if _same_player(pair.get("drop_player"), drop_name):
            return False, f"{drop_name} is already the drop in a pending move."
    if len(plan["pairs"]) >= MAX_PENDING_PAIRS:
        return False, f"At most {MAX_PENDING_PAIRS} pending moves. Remove one first."
    plan["pairs"].append(
        {
            "add_player": add_name,
            "drop_player": drop_name,
            "category_impact": [str(x) for x in (category_impact or [])],
            "recorded_at": _now_iso(),
        }
    )
    plan["adds"] = [x for x in plan["adds"] if not _same_player(x.get("player"), add_name)]
    plan["drops"] = [x for x in plan["drops"] if not _same_player(x.get("player"), drop_name)]
    _write_plan(session, scope, plan)
    return True, ""


def remove_pending_pair(session: dict[str, Any], scope: str, index: int) -> bool:
    if not scope:
        return False
    plan = _read_plan(session, scope)
    if index < 0 or index >= len(plan["pairs"]):
        return False
    plan["pairs"].pop(index)
    _write_plan(session, scope, plan)
    return True


def remove_executed_moves(session: dict[str, Any], scope: str, moves: Iterable[dict[str, Any]]) -> None:
    """After a confirmed transaction: drop the executed players from this scope's plan only."""
    if not scope:
        return
    moves = [m for m in moves if isinstance(m, dict)]
    if not moves:
        return
    added = [str(m.get("add_player") or "") for m in moves]
    dropped = [str(m.get("drop_player") or "") for m in moves if str(m.get("drop_player") or "")]
    plan = _read_plan(session, scope)
    plan["adds"] = [x for x in plan["adds"] if not any(_same_player(x.get("player"), a) for a in added)]
    plan["drops"] = [x for x in plan["drops"] if not any(_same_player(x.get("player"), d) for d in dropped)]
    plan["pairs"] = [
        p for p in plan["pairs"]
        if not any(_same_player(p.get("add_player"), a) for a in added)
        and not any(_same_player(p.get("drop_player"), d) for d in dropped)
    ]
    _write_plan(session, scope, plan)


def migrate_legacy_plan(session: dict[str, Any], scope: str) -> list[str]:
    """Move the old single planner picks / unscoped pending pairs into ``scope`` once.

    The legacy keys are removed afterwards so they are never adopted by a second scope.
    Returns the names that were migrated.
    """
    if not scope:
        return []
    migrated: list[str] = []
    legacy_add = _display(session.get(LEGACY_ADD_KEY))
    legacy_drop = _display(session.get(LEGACY_DROP_KEY))
    legacy_pairs = session.get(LEGACY_PAIRS_KEY)
    if not legacy_add and not legacy_drop and not legacy_pairs:
        return []
    if isinstance(legacy_pairs, list):
        for pair in legacy_pairs:
            if not isinstance(pair, dict):
                continue
            ok, _ = add_pending_pair(
                session,
                scope,
                add_player=pair.get("add_player"),
                drop_player=pair.get("drop_player"),
                category_impact=pair.get("category_impact") or [],
            )
            if ok:
                migrated.append(_display(pair.get("add_player")))
    if legacy_add and add_planned(session, scope, SIDE_ADD, legacy_add, source="migrated")[0]:
        migrated.append(legacy_add)
    if legacy_drop and add_planned(session, scope, SIDE_DROP, legacy_drop, source="migrated")[0]:
        migrated.append(legacy_drop)
    for key in (LEGACY_ADD_KEY, LEGACY_DROP_KEY, LEGACY_PAIRS_KEY):
        session.pop(key, None)
    return migrated


# --------------------------------------------------------------------------- revalidation


def check_add(
    player: str,
    *,
    owner_of: Callable[[str], str],
    my_team: str,
    pitcher_blocked: Callable[[str], bool] | None = None,
) -> tuple[str, str]:
    """(status, reason) for a planned add: still a free agent this league can roster?"""
    owner = str(owner_of(player) or "").strip()
    if owner:
        if owner == my_team:
            return STATUS_STALE, f"{player} is already on {my_team}."
        return STATUS_STALE, f"{player} is no longer available: rostered by {owner}."
    if pitcher_blocked is not None and pitcher_blocked(player):
        return STATUS_STALE, f"{player} is a pitcher and this league has no pitcher roster spots."
    return STATUS_OK, ""


def check_drop(player: str, *, owner_of: Callable[[str], str], my_team: str) -> tuple[str, str]:
    """(status, reason) for a planned drop: still on your roster?"""
    owner = str(owner_of(player) or "").strip()
    if owner != my_team:
        return STATUS_STALE, f"{player} is no longer on {my_team}."
    return STATUS_OK, ""


def revalidate_plan(
    plan: dict[str, Any],
    *,
    owner_of: Callable[[str], str],
    my_team: str,
    pitcher_blocked: Callable[[str], bool] | None = None,
) -> dict[str, dict[str, dict[str, str]]]:
    """Status per planned player: {"adds": {name: {status, reason}}, "drops": {...}}."""
    out: dict[str, dict[str, dict[str, str]]] = {"adds": {}, "drops": {}}
    for item in plan.get("adds") or []:
        name = str(item.get("player") or "")
        status, reason = check_add(name, owner_of=owner_of, my_team=my_team, pitcher_blocked=pitcher_blocked)
        out["adds"][name] = {"status": status, "reason": reason}
    for item in plan.get("drops") or []:
        name = str(item.get("player") or "")
        status, reason = check_drop(name, owner_of=owner_of, my_team=my_team)
        out["drops"][name] = {"status": status, "reason": reason}
    return out


def validate_pairs_for_execution(
    pairs: list[dict[str, Any]],
    *,
    owner_of: Callable[[str], str],
    my_team: str,
    tx_mode: str,
    max_pairs: int,
    pitcher_blocked: Callable[[str], bool] | None = None,
) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    """Split pairs into (executable, flagged). Stale items are flagged, never executed.

    ``tx_mode`` follows fantasy_waiver_wire: "add_only" (open spots, drop optional),
    "add_drop" (full roster: every add needs a drop), "cleanup_required" (over capacity).
    """
    executable: list[dict[str, str]] = []
    flagged: list[dict[str, str]] = []
    if tx_mode == "cleanup_required":
        for pair in pairs:
            flagged.append({**_pair(pair), "reason": "Roster is over capacity. Drop players before adding more."})
        return executable, flagged
    seen_add: list[str] = []
    seen_drop: list[str] = []
    for pair in pairs:
        p = _pair(pair)
        add_name, drop_name = p["add_player"], p["drop_player"]
        reasons: list[str] = []
        if not add_name:
            reasons.append("Each move needs a player to add.")
        else:
            status, reason = check_add(add_name, owner_of=owner_of, my_team=my_team, pitcher_blocked=pitcher_blocked)
            if status != STATUS_OK:
                reasons.append(reason)
        if drop_name:
            status, reason = check_drop(drop_name, owner_of=owner_of, my_team=my_team)
            if status != STATUS_OK:
                reasons.append(reason)
        elif tx_mode == "add_drop":
            reasons.append("Roster is full. Each add needs a matching drop.")
        if add_name and drop_name and _same_player(add_name, drop_name):
            reasons.append(f"Add and drop cannot be the same player: {add_name}")
        if any(_same_player(add_name, s) for s in seen_add) or (
            drop_name and any(_same_player(drop_name, s) for s in seen_drop)
        ):
            reasons.append("The same player appears in more than one move.")
        if not reasons and len(executable) >= max_pairs:
            reasons.append(f"At most {max_pairs} add/drop pairs per transaction. Confirm the rest separately.")
        if reasons:
            flagged.append({**p, "reason": " ".join(reasons)})
            continue
        executable.append(p)
        seen_add.append(add_name)
        if drop_name:
            seen_drop.append(drop_name)
    return executable, flagged


def _pair(pair: dict[str, Any]) -> dict[str, str]:
    return {
        "add_player": _display((pair or {}).get("add_player")),
        "drop_player": _display((pair or {}).get("drop_player")),
    }


# --------------------------------------------------------------------------- review / confirm


def selection_signature(pairs: Iterable[dict[str, Any]]) -> str:
    return "|".join(
        f"{player_identity(p.get('add_player'))}>{player_identity(p.get('drop_player'))}"
        for p in pairs
        if isinstance(p, dict)
    )


def create_move_review(
    session: dict[str, Any],
    scope: str,
    *,
    source: str,
    pairs: list[dict[str, str]],
    flagged: list[dict[str, str]],
    signature: str,
) -> dict[str, Any]:
    """Record exactly what a Confirm press would execute. Nothing is executed here."""
    review = {
        "token": uuid.uuid4().hex,
        "scope": scope,
        "source": str(source or ""),
        "pairs": [dict(p) for p in pairs],
        "flagged": [dict(f) for f in flagged],
        "signature": signature,
        "created_at": _now_iso(),
    }
    session[WAIVER_PLAN_REVIEW_KEY] = review
    return review


def get_move_review(session: dict[str, Any], scope: str = "") -> dict[str, Any] | None:
    review = session.get(WAIVER_PLAN_REVIEW_KEY)
    if not isinstance(review, dict):
        return None
    if scope and str(review.get("scope") or "") != scope:
        return None
    return review


def cancel_move_review(session: dict[str, Any]) -> None:
    session.pop(WAIVER_PLAN_REVIEW_KEY, None)


def take_confirmed_review(
    session: dict[str, Any],
    token: str,
    *,
    scope: str,
    current_signature: str,
) -> tuple[list[dict[str, str]] | None, str]:
    """Pairs to execute for a matching one-time token, else (None, reason). Always single-use."""
    review = session.pop(WAIVER_PLAN_REVIEW_KEY, None)
    if not isinstance(review, dict) or not token or str(review.get("token") or "") != str(token):
        return None, "This review is no longer current. Review the moves again before confirming."
    if str(review.get("scope") or "") != str(scope or ""):
        return None, "Your active league or team changed. Review the moves again before confirming."
    if str(review.get("signature") or "") != str(current_signature or ""):
        return None, "Your selected moves changed after the review. Review them again before confirming."
    pairs = [dict(p) for p in (review.get("pairs") or []) if isinstance(p, dict)]
    if not pairs:
        return None, "Nothing in this review can be executed."
    return pairs, ""


# --------------------------------------------------------------------------- adapters (lazy app imports)


def resolve_plan_scope(session: dict[str, Any], context: dict[str, Any] | None = None, team: str = "") -> str:
    """Scope for the active league context and ``team`` (default: your team in it)."""
    ctx = context
    if ctx is None:
        try:
            from fantasy_league_context import get_active_league_context

            ctx = get_active_league_context(session)
        except Exception:
            ctx = None
    if not isinstance(ctx, dict):
        return ""
    owner = str(team or "").strip()
    if not owner:
        try:  # same identity the Player Action handoff uses; no shared-store sync here
            from fantasy_league_team_ownership import owned_team_for_user

            owner = str(owned_team_for_user(ctx) or "").strip()
        except Exception:
            owner = ""
    owner = owner or str(ctx.get("my_team_name") or "").strip()
    if not owner:
        rosters = ctx.get("league_rosters") if isinstance(ctx.get("league_rosters"), dict) else {}
        owner = next(
            (str(name) for name, entry in rosters.items() if isinstance(entry, dict) and entry.get("is_user_team")),
            "",
        )
    canonical = ""
    try:
        from fantasy_league_identity import resolve_canonical_league_id

        canonical = str(resolve_canonical_league_id(ctx) or "").strip()
    except Exception:
        canonical = ""
    return plan_scope_key(league_plan_id(ctx, canonical), owner)


def owner_lookup_for_context(context: dict[str, Any] | None) -> Callable[[str], str]:
    """``owner_of(name)`` -> owning fantasy team in ``context`` ("" when a free agent)."""
    if not isinstance(context, dict):
        return lambda _name: ""
    try:
        from fantasy_league_context import build_ownership_map, normalize_player_key
    except ImportError:
        return lambda _name: ""
    # Rebuild from the rosters (the cached map can lag a just-applied move); fall back to it.
    try:
        ownership = build_ownership_map(context)
    except Exception:
        ownership = {}
    if not ownership and isinstance(context.get("ownership_map"), dict):
        ownership = context.get("ownership_map") or {}

    def owner_of(name: str) -> str:
        key = normalize_player_key(_display(name))
        rec = ownership.get(key) if key else None
        return str(rec.get("owner_team") or "").strip() if isinstance(rec, dict) else ""

    return owner_of
