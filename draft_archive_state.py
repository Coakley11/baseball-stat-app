"""Saved draft teams — simulator and live draft archive with persistence."""

from __future__ import annotations

import copy
import uuid
from datetime import datetime, timezone
from typing import Any

import pandas as pd

DRAFT_ARCHIVE_KEY = "draft_archive_teams"
ACTIVE_DRAFT_ARCHIVE_KEY = "active_draft_archive_id"
DELETED_DRAFT_ARCHIVE_IDS_KEY = "_deleted_draft_archive_ids"

DRAFT_TYPE_SIMULATOR = "simulator"
DRAFT_TYPE_LIVE = "live_draft_room"
DRAFT_TYPE_IMPORTED = "imported_draft"


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _archive_list(session: dict[str, Any]) -> list[dict[str, Any]]:
    raw = session.get(DRAFT_ARCHIVE_KEY)
    if not isinstance(raw, list):
        return []
    return [dict(x) for x in raw if isinstance(x, dict)]


def _set_archive_list(session: dict[str, Any], entries: list[dict[str, Any]]) -> None:
    session[DRAFT_ARCHIVE_KEY] = copy.deepcopy(entries)
    try:
        from workflow_persist_guard import mark_workflow_persist_authoritative

        mark_workflow_persist_authoritative(session)
    except ImportError:
        pass


def list_draft_archives(session: dict[str, Any]) -> list[dict[str, Any]]:
    """All saved draft teams, newest first."""
    entries = _archive_list(session)
    return sorted(
        [copy.deepcopy(e) for e in entries],
        key=lambda e: str(e.get("updated_at") or e.get("created_at") or ""),
        reverse=True,
    )


def _build_archive_snapshot(
    entry: dict[str, Any],
    *,
    league_rosters: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Frozen display metadata for library cards — never read live league context."""
    rosters = dict(league_rosters or entry.get("league_rosters") or {})
    team_names = sorted(str(name).strip() for name in rosters.keys() if str(name).strip())
    if not team_names:
        team = str(entry.get("team_name") or "").strip()
        if team:
            team_names = [team]
    direct_players = [p for p in (entry.get("players") or []) if isinstance(p, dict)]
    my_team_player_count = len(direct_players)
    if my_team_player_count == 0 and team_names:
        my_team = str(entry.get("team_name") or "").strip()
        if my_team and isinstance(rosters.get(my_team), dict):
            roster_players = rosters[my_team].get("players") or []
            my_team_player_count = len([p for p in roster_players if isinstance(p, dict)])
    return {
        "team_count": len(team_names),
        "team_names": team_names,
        "my_team_player_count": my_team_player_count,
        "snapshot_at": _utc_now_iso(),
        "schema_version": 1,
    }


def get_draft_archive(session: dict[str, Any], draft_id: str) -> dict[str, Any] | None:
    draft_id = str(draft_id or "").strip()
    if not draft_id:
        return None
    for entry in _archive_list(session):
        if str(entry.get("draft_id") or "") == draft_id:
            return copy.deepcopy(entry)
    return None


def set_active_draft_archive(session: dict[str, Any], draft_id: str | None) -> None:
    if draft_id:
        session[ACTIVE_DRAFT_ARCHIVE_KEY] = str(draft_id)
    else:
        session.pop(ACTIVE_DRAFT_ARCHIVE_KEY, None)


def get_active_draft_archive(session: dict[str, Any]) -> dict[str, Any] | None:
    draft_id = str(session.get(ACTIVE_DRAFT_ARCHIVE_KEY) or "").strip()
    if not draft_id:
        return None
    return get_draft_archive(session, draft_id)


def _roster_rows_from_live_room(room: dict[str, Any], team: str) -> list[dict[str, Any]]:
    rows = list((room.get("rosters") or {}).get(str(team), []) or [])
    return [dict(r) for r in rows if isinstance(r, dict)]


def _board_rows_for_team(board_df: pd.DataFrame, team: str) -> list[dict[str, Any]]:
    if board_df is None or board_df.empty:
        return []
    team_col = "Fantasy Team" if "Fantasy Team" in board_df.columns else "Team"
    if team_col not in board_df.columns:
        return []
    subset = board_df[board_df[team_col].astype(str) == str(team)].copy()
    if subset.empty:
        return []
    return subset.to_dict(orient="records")


def save_draft_archive(
    session: dict[str, Any],
    *,
    draft_type: str,
    draft_name: str,
    team_name: str,
    config: dict[str, Any] | None = None,
    roster_rows: list[dict[str, Any]] | None = None,
    pick_rows: list[dict[str, Any]] | None = None,
    draft_board_rows: list[dict[str, Any]] | None = None,
    draft_id: str | None = None,
    league_rosters: dict[str, dict[str, Any]] | None = None,
    league_context_id: str | None = None,
    fixed_draft_id: bool = False,
) -> dict[str, Any]:
    """Persist one saved draft team snapshot. ``fixed_draft_id``: keep ``draft_id`` as given, never
    re-point it at another entry with the same content (Shared Draft recovery: one id per room)."""
    now = _utc_now_iso()
    cfg = copy.deepcopy(config or {})
    draft_fingerprint = ""
    entry_id = str(draft_id or "").strip() or None
    if fixed_draft_id and entry_id and isinstance(league_rosters, dict) and league_rosters:
        try:
            from fantasy_league_context import compute_save_draft_fingerprint

            draft_fingerprint = compute_save_draft_fingerprint(
                league_rosters=league_rosters,
                config=cfg,
                fantasy_format=str(cfg.get("fantasy_format") or cfg.get("scoring_type") or ""),
            )
        except ImportError:
            pass
    elif isinstance(league_rosters, dict) and league_rosters:
        try:
            from fantasy_league_context import resolve_canonical_save_ids

            entry_id, league_context_id, draft_fingerprint = resolve_canonical_save_ids(
                session,
                league_rosters=league_rosters,
                config=cfg,
                fantasy_format=str(cfg.get("fantasy_format") or cfg.get("scoring_type") or ""),
                draft_id=entry_id,
                league_context_id=str(league_context_id or "").strip() or None,
            )
        except ImportError:
            pass
    if entry_id and str(draft_type or DRAFT_TYPE_SIMULATOR) == DRAFT_TYPE_SIMULATOR:
        _existing = get_draft_archive(session, entry_id)
        if isinstance(_existing, dict) and str(_existing.get("draft_type") or "") == DRAFT_TYPE_LIVE:
            # A mock save never rewrites a Live Draft record (same picks, e.g. an unedited Live
            # Draft handoff on the Simulator): it becomes its own entry.
            entry_id, league_context_id = None, None
    entry_id = str(entry_id or uuid.uuid4().hex[:12])
    entry: dict[str, Any] = {
        "draft_id": entry_id,
        "draft_type": str(draft_type or DRAFT_TYPE_SIMULATOR),
        "draft_name": str(draft_name or team_name or "Saved Draft").strip() or "Saved Draft",
        "team_name": str(team_name or "").strip(),
        "created_at": now,
        "updated_at": now,
        "content_updated_at": now,
        "content_revision": 1,
        "fantasy_format": cfg.get("fantasy_format") or cfg.get("scoring_type") or "",
        "roster_slots": dict(cfg.get("slots") or {}),
        "slot_instances": list(cfg.get("slot_instances") or []),
        "projection_settings": {
            "projection_window": cfg.get("projection_window") or cfg.get("lookback_window"),
            "projection_style": cfg.get("projection_style"),
            "use_ml_blend": cfg.get("use_ml_blend"),
            "ml_blend_weight": cfg.get("ml_blend_weight"),
            "scoring_type": cfg.get("scoring_type"),
        },
        "players": copy.deepcopy(roster_rows or []),
        "picks": copy.deepcopy(pick_rows or []),
        "draft_board": copy.deepcopy(draft_board_rows or []),
    }
    if draft_fingerprint:
        entry["draft_fingerprint"] = draft_fingerprint
    if league_rosters is not None:
        entry["league_rosters"] = copy.deepcopy(league_rosters)
    if league_context_id:
        entry["league_context_id"] = str(league_context_id).strip()
    entry["snapshot"] = _build_archive_snapshot(entry, league_rosters=league_rosters)
    entries = _archive_list(session)
    replaced = False
    for i, existing in enumerate(entries):
        if str(existing.get("draft_id") or "") == entry_id:
            entry["created_at"] = existing.get("created_at") or now
            # Genuine content save — bump content clocks only here.
            prev_rev = 0
            try:
                prev_rev = int(existing.get("content_revision") or 0)
            except (TypeError, ValueError):
                prev_rev = 0
            entry["content_updated_at"] = now
            entry["content_revision"] = prev_rev + 1
            if not draft_fingerprint:
                entry["draft_fingerprint"] = str(existing.get("draft_fingerprint") or "").strip()
            entries[i] = entry
            replaced = True
            break
    if not replaced and draft_fingerprint and not fixed_draft_id:
        for i, existing in enumerate(entries):
            if str(existing.get("draft_fingerprint") or "").strip() != draft_fingerprint:
                continue
            existing_type = str(existing.get("draft_type") or "").strip()
            incoming_type = str(draft_type or "").strip()
            if existing_type == DRAFT_TYPE_LIVE and incoming_type in ("", DRAFT_TYPE_SIMULATOR):
                continue  # the historical Live Draft record is never replaced by a mock save
            if existing_type == DRAFT_TYPE_IMPORTED and incoming_type == DRAFT_TYPE_SIMULATOR:
                entry["draft_type"] = DRAFT_TYPE_IMPORTED
            entry["draft_id"] = str(existing.get("draft_id") or entry_id)
            entry_id = entry["draft_id"]
            entry["created_at"] = existing.get("created_at") or now
            linked = str(existing.get("league_context_id") or "").strip()
            if linked.startswith("__ephemeral_"):
                linked = ""
            if linked and not str(entry.get("league_context_id") or "").strip():
                entry["league_context_id"] = linked
            entries[i] = entry
            replaced = True
            break
    if not replaced:
        entries.append(entry)
    _set_archive_list(session, entries)
    try:
        from draft_library_manifest import publish_library_manifest_to_cloud

        publish_library_manifest_to_cloud(session)
    except ImportError:
        pass
    return entry


def save_live_draft_team_archive(
    session: dict[str, Any],
    room: dict[str, Any],
    *,
    team_name: str,
    draft_name: str = "",
    league_rosters: dict[str, dict[str, Any]] | None = None,
    draft_id: str | None = None,
    fixed_draft_id: bool = False,
) -> dict[str, Any]:
    cfg = dict(room.get("config") or {})
    roster = _roster_rows_from_live_room(room, team_name)
    picks = [
        dict(p)
        for p in (room.get("draft_board") or [])
        if isinstance(p, dict) and str(p.get("Fantasy Team") or p.get("Team") or "") == str(team_name)
    ]
    full_board = [dict(p) for p in (room.get("draft_board") or []) if isinstance(p, dict)]
    label = draft_name or f"{cfg.get('league_name', 'Live Draft')} — {team_name}"
    return save_draft_archive(
        session,
        draft_type=DRAFT_TYPE_LIVE,
        draft_name=label,
        team_name=team_name,
        config=cfg,
        roster_rows=roster,
        pick_rows=picks,
        draft_board_rows=full_board,
        league_rosters=league_rosters,
        draft_id=draft_id,
        fixed_draft_id=fixed_draft_id,
    )


def save_imported_draft_archive(
    session: dict[str, Any],
    board_df: pd.DataFrame,
    *,
    team_name: str,
    draft_name: str = "",
    config: dict[str, Any] | None = None,
    draft_id: str | None = None,
    league_rosters: dict[str, dict[str, Any]] | None = None,
    league_context_id: str | None = None,
) -> dict[str, Any]:
    """Persist a validated uploaded draft as a full imported league archive."""
    cfg = dict(config or session.get("draft_shared_settings") or {})
    my_team = str(team_name or "").strip()
    picks = _board_rows_for_team(board_df, my_team)
    players = [dict(p) for p in picks if str(p.get("Player") or p.get("fullName") or "").strip()]
    label = str(draft_name or "").strip() or f"Imported League — {my_team}"
    return save_draft_archive(
        session,
        draft_type=DRAFT_TYPE_IMPORTED,
        draft_name=label,
        team_name=my_team,
        config=cfg,
        roster_rows=players,
        pick_rows=picks,
        draft_board_rows=board_df.to_dict(orient="records") if board_df is not None else [],
        draft_id=draft_id,
        league_rosters=league_rosters,
        league_context_id=league_context_id,
    )


def save_simulator_team_archive(
    session: dict[str, Any],
    board_df: pd.DataFrame,
    *,
    team_name: str,
    draft_name: str = "",
    config: dict[str, Any] | None = None,
    draft_id: str | None = None,
    league_rosters: dict[str, dict[str, Any]] | None = None,
    fixed_draft_id: bool = False,
) -> dict[str, Any]:
    """``fixed_draft_id``: the caller decided which draft this is (its own id, or a new one); never re-point it at
    another entry because the picks match (Owner QA 2026-12-23: league identity, not matching picks)."""
    cfg = dict(config or session.get("draft_shared_settings") or {})
    picks = _board_rows_for_team(board_df, team_name)
    players = [dict(p) for p in picks if str(p.get("Player") or p.get("fullName") or "").strip()]
    label = draft_name or f"Simulator — {team_name}"
    return save_draft_archive(
        session,
        draft_type=DRAFT_TYPE_SIMULATOR,
        draft_name=label,
        team_name=team_name,
        config=cfg,
        roster_rows=players,
        pick_rows=picks,
        draft_board_rows=board_df.to_dict(orient="records") if board_df is not None else [],
        draft_id=draft_id,
        league_rosters=league_rosters,
        fixed_draft_id=fixed_draft_id,
    )


def archive_roster_dataframe(entry: dict[str, Any]) -> pd.DataFrame:
    """Normalize saved players for Standings / Lineup handoff."""
    rows = list(entry.get("players") or [])
    if not rows:
        return pd.DataFrame()
    df = pd.DataFrame(rows)
    rename = {"fullName": "Player", "Team": "MLB Team"}
    for old, new in rename.items():
        if old in df.columns and new not in df.columns:
            df = df.rename(columns={old: new})
    if "Player" not in df.columns:
        for col in ("name", "player"):
            if col in df.columns:
                df = df.rename(columns={col: "Player"})
                break
    team_name = str(entry.get("team_name") or "").strip()
    if team_name and "Team" not in df.columns:
        df["Team"] = team_name
    return df


def activate_draft_archive(session: dict[str, Any], draft_id: str) -> dict[str, Any] | None:
    """Mark one saved draft active without removing other archives."""
    entry = get_draft_archive(session, draft_id)
    if not entry:
        return None
    set_active_draft_archive(session, str(entry.get("draft_id") or ""))
    team = str(entry.get("team_name") or "").strip()
    if team:
        session["room_your_team"] = team
    fmt = str(entry.get("fantasy_format") or "").strip()
    if fmt:
        session["room_format"] = fmt
        session["standings_scoring_format"] = fmt
    return entry


def clear_active_draft_archive(session: dict[str, Any]) -> None:
    set_active_draft_archive(session, None)


def draft_type_display(entry: dict[str, Any] | None) -> str:
    if not entry:
        return ""
    draft_type = str(entry.get("draft_type") or DRAFT_TYPE_SIMULATOR)
    if draft_type == DRAFT_TYPE_LIVE:
        return "Live Draft"
    if draft_type == DRAFT_TYPE_IMPORTED:
        return "Imported League"
    return "Mock Draft"  # Draft Room Simulator saves


def resolve_draft_type_display(
    session: dict[str, Any] | None,
    entry: dict[str, Any] | None,
    *,
    context: dict[str, Any] | None = None,
) -> str:
    """Library badge/caption label — resolve from origin evidence, not stale archive alone."""
    if not entry:
        return ""
    if not isinstance(session, dict):
        return draft_type_display(entry)
    try:
        from fantasy_league_context import (
            get_league_context_for_archive,
            resolve_archive_draft_type_from_origin,
            repair_archive_draft_type_for_entry,
        )
    except ImportError:
        return draft_type_display(entry)
    ctx = context
    if not isinstance(ctx, dict):
        try:
            ctx = get_league_context_for_archive(session, entry)
        except Exception:
            ctx = None
    shared_doc = None
    league_id = ""
    if isinstance(ctx, dict):
        try:
            from fantasy_league_identity import resolve_canonical_league_id

            league_id = str(resolve_canonical_league_id(ctx) or "").strip()
        except ImportError:
            league_id = ""
    if not league_id:
        league_id = str(entry.get("canonical_league_id") or "").strip()
    if league_id:
        try:
            from fantasy_shared_league_store import load_shared_league

            shared_doc = load_shared_league(league_id)
        except ImportError:
            shared_doc = None
    expected = resolve_archive_draft_type_from_origin(
        context=ctx if isinstance(ctx, dict) else None,
        shared_doc=shared_doc if isinstance(shared_doc, dict) else None,
        archive_entry=entry,
        session=session,
    )
    if str(entry.get("draft_type") or "").strip() != expected:
        repaired = repair_archive_draft_type_for_entry(
            session,
            entry,
            context=ctx if isinstance(ctx, dict) else None,
        )
        if isinstance(repaired, dict):
            entry = repaired
    return draft_type_display({"draft_type": expected})


def format_archive_modified(entry: dict[str, Any] | None) -> str:
    """Library card 'Updated' — content mutations only, never hydration/active selection."""
    if not entry:
        return "—"
    raw = str(
        entry.get("content_updated_at")
        or entry.get("updated_at")
        or entry.get("created_at")
        or ""
    ).strip()
    if not raw:
        return "—"
    from activity_time import format_display_datetime

    return format_display_datetime(raw, fallback=raw[:16])  # stored UTC → the viewer's zone


def touch_archive_content_updated(session: dict[str, Any], draft_id: str) -> bool:
    """Bump content clocks for an explicit content mutation (rename, etc.)."""
    draft_id = str(draft_id or "").strip()
    if not draft_id:
        return False
    entries = _archive_list(session)
    now = _utc_now_iso()
    for i, existing in enumerate(entries):
        if str(existing.get("draft_id") or "") != draft_id:
            continue
        row = dict(existing)
        prev_rev = 0
        try:
            prev_rev = int(row.get("content_revision") or 0)
        except (TypeError, ValueError):
            prev_rev = 0
        row["content_updated_at"] = now
        row["content_revision"] = prev_rev + 1
        row["updated_at"] = now
        entries[i] = row
        _set_archive_list(session, entries)
        return True
    return False


def rename_draft_archive(session: dict[str, Any], draft_id: str, new_name: str) -> dict[str, Any] | None:
    draft_id = str(draft_id or "").strip()
    label = str(new_name or "").strip()
    if not draft_id or not label:
        return None
    entries = _archive_list(session)
    updated: dict[str, Any] | None = None
    for i, existing in enumerate(entries):
        if str(existing.get("draft_id") or "") != draft_id:
            continue
        row = dict(existing)
        row["draft_name"] = label
        now = _utc_now_iso()
        prev_rev = 0
        try:
            prev_rev = int(row.get("content_revision") or 0)
        except (TypeError, ValueError):
            prev_rev = 0
        row["content_updated_at"] = now
        row["content_revision"] = prev_rev + 1
        row["updated_at"] = now
        entries[i] = row
        updated = row
        break
    if updated is None:
        return None
    _set_archive_list(session, entries)
    try:
        from draft_library_manifest import publish_library_manifest_to_cloud

        publish_library_manifest_to_cloud(session)
    except ImportError:
        pass
    return copy.deepcopy(updated)


def duplicate_draft_archive(session: dict[str, Any], draft_id: str) -> dict[str, Any] | None:
    source = get_draft_archive(session, draft_id)
    if not source:
        return None
    now = _utc_now_iso()
    copy_entry = copy.deepcopy(source)
    copy_entry["draft_id"] = uuid.uuid4().hex[:12]
    base_name = str(source.get("draft_name") or "Saved Draft").strip()
    copy_entry["draft_name"] = f"{base_name} (copy)"
    copy_entry["created_at"] = now
    copy_entry["updated_at"] = now
    entries = _archive_list(session)
    entries.append(copy_entry)
    _set_archive_list(session, entries)
    return copy.deepcopy(copy_entry)


def delete_draft_archive(session: dict[str, Any], draft_id: str) -> bool:
    draft_id = str(draft_id or "").strip()
    if not draft_id:
        return False
    before = len(_archive_list(session))
    entries = [e for e in _archive_list(session) if str(e.get("draft_id") or "") != draft_id]
    if len(entries) == before:
        return False
    _set_archive_list(session, entries)
    if str(session.get(ACTIVE_DRAFT_ARCHIVE_KEY) or "") == draft_id:
        clear_active_draft_archive(session)
    tombstones = session.setdefault(DELETED_DRAFT_ARCHIVE_IDS_KEY, [])
    if isinstance(tombstones, list) and draft_id not in tombstones:
        tombstones.append(draft_id)
    try:
        from fantasy_league_context import delete_league_context_for_archive

        delete_league_context_for_archive(session, draft_id)
    except ImportError:
        pass
    return True


def active_archive_label(entry: dict[str, Any] | None) -> str:
    if not entry:
        return ""
    name = str(entry.get("draft_name") or "Saved Draft").strip()
    team = str(entry.get("team_name") or "").strip()
    draft_type = str(entry.get("draft_type") or "").replace("_", " ")
    parts = [p for p in (name, team, draft_type) if p]
    return " — ".join(parts[:2]) if parts else "Saved Draft"


def build_roster_stats_from_archive(
    entry: dict[str, Any],
    current_stats: pd.DataFrame,
    *,
    normalize_name_fn,
) -> pd.DataFrame:
    """Merge saved archive roster with current-season hitter stats."""
    if current_stats is None or getattr(current_stats, "empty", True):
        return pd.DataFrame()
    drafted = archive_roster_dataframe(entry)
    if drafted.empty or "Player" not in drafted.columns:
        return pd.DataFrame()
    work = drafted[drafted["Player"].astype(str).str.strip() != ""].copy()
    work["Player Key"] = work["Player"].apply(normalize_name_fn)
    stats = current_stats.copy()
    if "Player Key" not in stats.columns:
        name_col = "Player" if "Player" in stats.columns else stats.columns[0]
        stats["Player Key"] = stats[name_col].apply(normalize_name_fn)
    roster_stats = work.merge(stats, on="Player Key", how="left", suffixes=("", "_stats"))
    if "Player_stats" in roster_stats.columns:
        roster_stats["Player"] = roster_stats["Player"].fillna(roster_stats["Player_stats"])
    return roster_stats
