"""Previous Simulator working boards: kept when a Live Draft takes over the board, restorable.

The Draft Room Simulator has one working board. A Live Draft mirrors its picks onto that board
automatically (``draft_room_state.sync_live_draft_room_to_canonical_board``). Before that first
mirror replaces a *different* board, the displaced board is copied here, so an unfinished mock
draft is never lost. "Restore Previous Mock Draft" puts it back after confirmation, and the board
it replaces is kept here in turn.

Records live in session workflow keys that are saved with the account workspace (disk + cloud),
and every record is stamped with the account and workspace that created it: another account's
record is never listed, restored, or kept on the next write.

Nothing here touches the Live Draft itself, the Saved Draft Library, or league records.
"""

from __future__ import annotations

import copy

import uuid
from datetime import datetime, timezone
from typing import Any

import pandas as pd

PREVIOUS_BOARDS_KEY = "simulator_previous_boards"
LIVE_HANDOFF_KEY = "simulator_live_handoff"
RESTORE_GUARD_KEY = "simulator_board_restore_guard"
# The finished Live Draft the user explicitly moved the board away from (restored a previous board,
# reset or started a new board, deleted the Live Draft): it never re-takes the board on its own.
SUPERSEDED_LIVE_KEY = "simulator_superseded_live_draft"
HISTORY_SESSION_KEYS = (PREVIOUS_BOARDS_KEY, LIVE_HANDOFF_KEY, RESTORE_GUARD_KEY, SUPERSEDED_LIVE_KEY)
MAX_PREVIOUS_BOARDS = 3
MAX_PINNED_BOARDS = 3  # Simulator boards kept at conversion to a Live Draft (in addition to the 3 above)

_RECORD_COLUMNS = ("Round", "Pick", "Team", "Player", "Primary Position", "Position", "playerID")
_SETTINGS_KEYS = (
    "room_your_team",
    "simulator_your_team",
    "room_team_count",
    "room_rounds",
    "room_format",
    "room_team_names",
)
# Kept with the original Simulator board at conversion (Live picks later remove drafted players from the queue).
_CONVERSION_LIST_KEYS = ("draft_queue", "workflow_favorite_targets", "draft_assistant_focus_players",
                         "workflow_recently_viewed")


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _identity(session: dict[str, Any]) -> tuple[str, str]:
    user_id = str(session.get("_suite_auth_user_id") or session.get("_suite_account_user_id") or "").strip()
    workspace = str(session.get("_suite_active_workspace_id") or "").strip()
    return user_id, workspace


def _belongs(session: dict[str, Any], record: Any) -> bool:
    if not isinstance(record, dict):
        return False
    user_id, workspace = _identity(session)
    if str(record.get("user_id") or "") != user_id:
        return False
    rec_ws = str(record.get("workspace_id") or "")
    return not (rec_ws and workspace and rec_ws != workspace)


def _board_table(session: dict[str, Any]) -> pd.DataFrame:
    from draft_room_state import DRAFT_ROOM_TABLE_KEY, coerce_board_table

    return coerce_board_table(session.get(DRAFT_ROOM_TABLE_KEY))


def board_signature(table: Any) -> str:
    """Order-sensitive signature of who is at which pick."""
    try:
        from draft_room_state import coerce_board_table

        df = coerce_board_table(table)
    except Exception:
        df = table if isinstance(table, pd.DataFrame) else pd.DataFrame()
    if df.empty or "Player" not in df.columns:
        return "empty"
    picks = df["Pick"].tolist() if "Pick" in df.columns else list(range(1, len(df) + 1))
    cells = [f"{p}:{str(n or '').strip().lower()}" for p, n in zip(picks, df["Player"].tolist()) if str(n or "").strip()]
    return f"{len(df)}|" + ";".join(cells)


def _pick_count(df: pd.DataFrame) -> int:
    if df.empty or "Player" not in df.columns:
        return 0
    return int(df["Player"].astype(str).str.strip().ne("").sum())


def _team_order(df: pd.DataFrame) -> list[str]:
    if df.empty or "Team" not in df.columns:
        return []
    out: list[str] = []
    for raw in df["Team"].tolist():
        name = str(raw or "").strip()
        if name and name.lower() not in ("nan", "none") and name not in out:
            out.append(name)
    return out


def _describe_origin(session: dict[str, Any]) -> str:
    try:
        from draft_room_state import get_canonical_draft_meta

        source = str(get_canonical_draft_meta(session).get("source") or "")
    except Exception:
        source = ""
    if source in ("live_draft_room", "completed_live_draft_import"):
        return "live_draft_board"
    if "import" in source:
        return "imported_board"
    if source == "forked_live_draft":
        return "hypothetical_from_live_draft"
    return "mock_draft"


def _owned_entries(session: dict[str, Any]) -> list[dict[str, Any]]:
    raw = session.get(PREVIOUS_BOARDS_KEY)
    if not isinstance(raw, list):
        return []
    return [dict(e) for e in raw if _belongs(session, e)]


def list_previous_boards(session: dict[str, Any]) -> list[dict[str, Any]]:
    """This account's kept boards, newest first."""
    return _owned_entries(session)


def snapshot_current_board(session: dict[str, Any], *, reason: str, label: str = "") -> dict[str, Any] | None:
    """A restorable copy of the current working board, or None when it has no picks."""
    df = _board_table(session)
    picks = _pick_count(df)
    if picks <= 0:
        return None
    cols = [c for c in _RECORD_COLUMNS if c in df.columns]
    records = df[cols].copy()
    records = records.where(pd.notna(records), "")
    user_id, workspace = _identity(session)
    teams = _team_order(df)
    try:
        rounds = int(session.get("room_rounds") or 0)
    except (TypeError, ValueError):
        rounds = 0
    if not rounds and "Round" in df.columns:
        rounds = int(pd.to_numeric(df["Round"], errors="coerce").max() or 0)
    origin = _describe_origin(session)
    return {
        "entry_id": uuid.uuid4().hex[:12],
        "user_id": user_id,
        "workspace_id": workspace,
        "saved_at": _utc_now_iso(),
        "reason": str(reason or ""),
        "origin": origin,
        "label": str(label or "").strip(),
        "pick_count": picks,
        "slot_count": int(len(df)),
        "teams": teams,
        "rounds": rounds,
        "settings": {k: session.get(k) for k in _SETTINGS_KEYS if session.get(k) not in (None, "")},
        "saved_mock_draft_id": str(session.get("saved_mock_board_draft_id") or "").strip(),
        # The board's own saved draft (its league identity), so a restored board keeps updating its own league.
        "library_draft_id": str(session.get("_simulator_session_library_draft_id") or "").strip(),
        "signature": board_signature(df),
        "records": records.to_dict(orient="records"),
    }


def _write_entries(session: dict[str, Any], entries: list[dict[str, Any]]) -> None:
    # Only this account's records survive a write. Pinned boards (a Simulator board as it was when it was
    # converted into a Live Draft) do not count against the limit, so keeping one never drops a kept board.
    owned = [e for e in entries if _belongs(session, e)]
    pinned = [e for e in owned if e.get("pinned")][:MAX_PINNED_BOARDS]
    ordinary = [e for e in owned if not e.get("pinned")][:MAX_PREVIOUS_BOARDS]
    keep = {id(e) for e in pinned + ordinary}
    session[PREVIOUS_BOARDS_KEY] = [e for e in owned if id(e) in keep]


def snapshot_conversion_source(session: dict[str, Any], *, conversion_key: str) -> dict[str, Any] | None:
    """The Simulator board as it is now, before a conversion builds anything (nothing is written)."""
    entry = snapshot_current_board(session, reason="converted_to_live_draft",
                                   label="Simulator board before conversion to Live Draft")
    if entry is not None:
        entry["pinned"] = True
        entry["conversion_key"] = str(conversion_key or "")
        entry["lists"] = {k: [str(x) for x in session.get(k) if str(x).strip()]
                          for k in _CONVERSION_LIST_KEYS if isinstance(session.get(k), list)}
    return entry


def pin_conversion_source(session: dict[str, Any], entry: dict[str, Any] | None, *, draft_room_id: str = "") -> bool:
    """After a successful conversion: keep the original Simulator board, restorable, without dropping any other
    kept board. The same conversion confirmed again keeps one copy."""
    if not isinstance(entry, dict):
        return False
    entry = dict(entry, draft_room_id=str(draft_room_id or ""))
    key = entry.get("conversion_key")
    entries = [e for e in _owned_entries(session) if not (key and e.get("conversion_key") == key)]
    _write_entries(session, [entry] + entries)
    return True


def preserve_current_board(session: dict[str, Any], *, reason: str, label: str = "") -> dict[str, Any] | None:
    """Keep the current board (if it has picks and is not already the newest kept copy)."""
    entry = snapshot_current_board(session, reason=reason, label=label)
    if entry is None:
        return None
    entries = _owned_entries(session)
    # A pinned board with the same picks is a different record (it carries its conversion): keep it.
    entries = [e for e in entries if e.get("pinned") or e.get("signature") != entry["signature"]]
    _write_entries(session, [entry] + entries)
    return entry


# ── Live Draft handoff ───────────────────────────────────────────────────────


def _room_id(room: dict[str, Any] | None) -> str:
    if not isinstance(room, dict):
        return ""
    return str(room.get("draft_room_id") or room.get("room_id") or "").strip()


def _live_handoff(session: dict[str, Any]) -> dict[str, Any] | None:
    rec = session.get(LIVE_HANDOFF_KEY)
    return dict(rec) if _belongs(session, rec) else None


def _board_is_this_rooms_mirror(table: pd.DataFrame, room: dict[str, Any]) -> bool:
    """True when every filled board pick matches the room's pick at the same number."""
    try:
        from draft_room_state import _board_holds_another_draft

        return not _board_holds_another_draft(table, room)
    except Exception:
        return False


def before_live_board_mirror(session: dict[str, Any], room: dict[str, Any]) -> bool:
    """Called just before a Live Draft is mirrored onto the working board.

    Returns False when the mirror must be skipped: a completed Live Draft that was already handed
    off, after which the user moved the board on (restored a previous board, started or edited a
    mock). Otherwise keeps the board it is about to replace, when that board is a different draft.
    """
    room_id = _room_id(room)
    status = str(room.get("status") or "").strip().lower()
    handoff = _live_handoff(session)
    table = _board_table(session)
    current_sig = board_signature(table)
    handed_off = bool(handoff) and handoff.get("draft_room_id") == room_id and bool(room_id)

    if handed_off and status in ("complete", "completed"):
        if handoff.get("forked") or current_sig != handoff.get("board_signature"):
            # The user moved the board on after the handoff (restore, Undo, edits, a new mock):
            # that later board wins, and the finished Live Draft never re-takes it on a rerun.
            return False

    if not handed_off and _pick_count(table) > 0 and not _board_is_this_rooms_mirror(table, room):
        preserve_current_board(session, reason="replaced_by_live_draft")
    return True


def _original_picks(table: pd.DataFrame) -> dict[str, str]:
    out: dict[str, str] = {}
    if table.empty or "Pick" not in table.columns or "Player" not in table.columns:
        return out
    for pick, player in zip(table["Pick"].tolist(), table["Player"].tolist()):
        name = str(player or "").strip()
        if not name or name.lower() in ("nan", "none"):
            continue
        try:
            out[str(int(pick))] = name
        except (TypeError, ValueError):
            continue
    return out


def _live_room_pick_count(room: dict[str, Any]) -> int:
    return sum(
        1 for rec in room.get("draft_board") or []
        if isinstance(rec, dict) and str(rec.get("fullName") or rec.get("Player") or "").strip()
    )


def _live_room_revision(room: dict[str, Any]) -> str:
    meta = room.get("meta") if isinstance(room.get("meta"), dict) else {}
    sync = meta.get("sync") if isinstance(meta.get("sync"), dict) else {}
    return str(sync.get("revision") or room.get("revision") or "").strip()


def _timestamp(value: Any) -> float | None:
    """Epoch seconds from an epoch number or an ISO-8601 string; None when absent or unreadable."""
    if value in (None, ""):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        text = str(value).strip().replace("Z", "+00:00")
        parsed = datetime.fromisoformat(text)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.timestamp()
    except (TypeError, ValueError):
        try:
            return float(value)
        except (TypeError, ValueError):
            return None


def live_room_last_activity(room: dict[str, Any]) -> float | None:
    """When a Live Draft last changed: its completion time, else its last synced event; None when unknown."""
    if not isinstance(room, dict):
        return None
    record = room.get("live_draft_completion_record")
    if isinstance(record, dict):
        done = _timestamp(record.get("completed_at"))
        if done is not None:
            return done
    meta = room.get("meta") if isinstance(room.get("meta"), dict) else {}
    sync = meta.get("sync") if isinstance(meta.get("sync"), dict) else {}
    stamps = [_timestamp(v) for v in (sync.get("updated_at"), meta.get("updated_at"), room.get("updated_at"))]
    stamps = [t for t in stamps if t is not None]
    return max(stamps) if stamps else None


def note_live_draft_superseded(session: dict[str, Any], *, reason: str) -> dict[str, Any]:
    """The user explicitly replaced the working board (restore, reset / new board, Live Draft deleted).

    Records when, so no finished Live Draft whose last activity is at or before that moment takes the
    board back on a rerun, refresh, sign-in or another device — including rooms this session never
    loaded (e.g. a Shared Draft the account joined as a guest, finished elsewhere). The Live Draft the
    board came from is also recorded by id. A Live Draft in progress, or one finished afterwards,
    still mirrors (and clears the record).
    """
    room_id, picks, revision = "", 0, ""
    for raw in (session.get("live_draft_room"), session.get("live_draft_state")):
        if isinstance(raw, dict) and _room_id(raw):
            room_id, picks, revision = _room_id(raw), _live_room_pick_count(raw), _live_room_revision(raw)
            break
    if not room_id:
        handoff = _live_handoff(session)
        if handoff and handoff.get("draft_room_id"):
            room_id = str(handoff["draft_room_id"])
            picks = len(handoff.get("original_picks") or {})
    user_id, workspace = _identity(session)
    record = {"user_id": user_id, "workspace_id": workspace, "draft_room_id": room_id, "pick_count": picks,
              "revision": revision, "reason": str(reason or ""),
              "at": datetime.now(timezone.utc).isoformat()}
    session[SUPERSEDED_LIVE_KEY] = record
    return record


def live_draft_superseded(session: dict[str, Any], room: dict[str, Any]) -> bool:
    """True when the user moved the board on after this finished Live Draft's last activity.

    Also true for the Live Draft the board came from while it is unchanged, and for a finished Live
    Draft whose activity time is unknown (it cannot be shown to be newer than the user's move).
    """
    rec = session.get(SUPERSEDED_LIVE_KEY)
    if not isinstance(rec, dict) or not isinstance(room, dict):
        return False
    if _room_id(room) and str(rec.get("draft_room_id") or "") == _room_id(room):
        same_picks = not rec.get("pick_count") or int(rec.get("pick_count") or 0) == _live_room_pick_count(room)
        rev, rec_rev = _live_room_revision(room), str(rec.get("revision") or "")
        if same_picks and not (rev and rec_rev and rev != rec_rev):
            return True
    moved_on = _timestamp(rec.get("at"))
    if moved_on is None:
        return False
    activity = live_room_last_activity(room)
    return activity is None or activity <= moved_on


LIVE_LEAGUE_SETTING_KEYS = (
    "slots", "slot_instances", "fantasy_format", "scoring_type", "projection_window", "projection_style",
    "use_ml_blend", "ml_blend_weight", "league_name",
)


def live_league_settings(room: dict[str, Any] | None) -> dict[str, Any]:
    """The league-level settings of a Live Draft room (not its timer or auto-pick rule, which are Live-Draft-only)."""
    cfg = dict((room or {}).get("config") or {}) if isinstance(room, dict) else {}
    out = {k: copy.deepcopy(cfg[k]) for k in LIVE_LEAGUE_SETTING_KEYS if cfg.get(k) not in (None, "", {}, [])}
    try:
        rounds = int(cfg.get("picks_per_team") or cfg.get("rounds") or 0)
    except (TypeError, ValueError):
        rounds = 0
    if rounds > 0:
        out["rounds"] = rounds
    if cfg.get("projection_window") not in (None, ""):
        out["lookback_window"] = cfg.get("projection_window")
    return out


def converted_draft_settings(session: dict[str, Any]) -> dict[str, Any]:
    """Settings of the Live Draft this Simulator board came from, when the board is still that draft's board.

    Same account and workspace as the handoff, and the board's team order is the Live Draft's team order (renamed
    teams included: the mirror writes the Live Draft's names). Edited picks are still the same league. {} otherwise."""
    rec = session.get(LIVE_HANDOFF_KEY)
    if not _belongs(session, rec):
        return {}
    settings = rec.get("league_settings") if isinstance(rec, dict) else None
    if not isinstance(settings, dict) or not settings:
        return {}
    teams = list(rec.get("teams") or [])
    if not teams or _team_order(_board_table(session)) != teams:
        return {}
    return copy.deepcopy(settings)


def after_live_board_mirror(session: dict[str, Any], room: dict[str, Any]) -> None:
    user_id, workspace = _identity(session)
    table = _board_table(session)
    session[LIVE_HANDOFF_KEY] = {
        "user_id": user_id,
        "workspace_id": workspace,
        "draft_room_id": _room_id(room),
        "status": str(room.get("status") or ""),
        "board_signature": board_signature(table),
        # The actual Live Draft picks, so hypothetical changes can be told apart pick by pick.
        "original_picks": _original_picks(table),
        # Its teams: a board for other teams is a different draft, not a version of this one.
        "teams": _team_order(table),
        # The league settings chosen for this Live Draft (conversion panel or Live setup), so a mock draft saved from
        # this board keeps them (Owner QA 2026-12-23, B1: they used to stay in the Live Draft only).
        "league_settings": live_league_settings(room),
        "at": _utc_now_iso(),
    }
    session.pop(RESTORE_GUARD_KEY, None)
    # A Live Draft is the current board again: an earlier "moved away" record no longer applies.
    session.pop(SUPERSEDED_LIVE_KEY, None)


def note_mock_pick_beside_finished_live(session: dict[str, Any]) -> None:
    """A mock pick was made while a finished Live Draft that was never handed off is loaded.

    The user is drafting on the working board now, so that finished Live Draft must not take the
    board over on a later rerun (it stays in the Saved Draft Library, unchanged).
    """
    room = session.get("live_draft_room")
    if not isinstance(room, dict):
        return
    if str(room.get("status") or "").strip().lower() not in ("complete", "completed"):
        return
    room_id = _room_id(room)
    if not room_id:
        return
    handoff = _live_handoff(session)
    if handoff and handoff.get("draft_room_id") == room_id:
        return
    user_id, workspace = _identity(session)
    session[LIVE_HANDOFF_KEY] = {
        "user_id": user_id,
        "workspace_id": workspace,
        "draft_room_id": room_id,
        "status": str(room.get("status") or ""),
        "board_signature": "superseded_by_mock_pick",
        "superseded": True,
        "original_picks": {},
        "at": _utc_now_iso(),
    }


# ── Restore ──────────────────────────────────────────────────────────────────


def restore_blocked_reason(session: dict[str, Any]) -> str:
    try:
        from draft_room_state import is_live_draft_runtime_active

        if is_live_draft_runtime_active(session):
            return "live_draft_in_progress"
    except Exception:
        pass
    return ""


def _forget_board_derived_caches(session: dict[str, Any]) -> None:
    """Draft Assistant / AMI views built from the replaced board: rebuilt from the restored one this run.

    Their own fingerprints follow pick counts, team names and player names, which a restored board can
    share with the board it replaces (same teams, same number of picks)."""
    for module, name in (
        ("draft_actions", "_clear_ami_draft_cache"),
        ("fantasy_context_source", "invalidate_fantasy_workflow_descriptor_cache"),
        ("draft_assistant_board", "invalidate_draft_assistant_board_cache"),
    ):
        try:
            getattr(__import__(module), name)(session)
        except Exception:
            pass


def restore_conversion_source(session: dict[str, Any], conversion_key: str) -> dict[str, Any]:
    """An unfinished converted Live Draft was just ended or deleted: the Simulator goes back to the board it was
    converted from (picks, teams, rounds, its team, settings, queue and watchlist), as Restore would. That kept
    original then is the working board, so it leaves Previous Boards like any restored board."""
    key = str(conversion_key or "")
    entry = next((e for e in _owned_entries(session) if key and e.get("pinned") and e.get("conversion_key") == key),
                 None)
    if entry is None:
        return {"ok": False, "error": "not_found", "message": ""}
    return restore_previous_board(session, str(entry.get("entry_id") or ""), live_draft_ended=True)


def restore_previous_board(session: dict[str, Any], entry_id: str, *, live_draft_ended: bool = False) -> dict[str, Any]:
    """Make a kept board the working board again. The board it replaces is kept in turn.

    ``live_draft_ended``: the caller has just ended the Live Draft (restore_conversion_source)."""
    result: dict[str, Any] = {"ok": False, "message": "", "kept_current": False}
    blocked = "" if live_draft_ended else restore_blocked_reason(session)
    if blocked:
        result["error"] = blocked
        result["message"] = (
            "Restore is available once the Live Draft is finished: while it runs, its picks are the "
            "working board."
        )
        return result
    entries = _owned_entries(session)
    entry = next((e for e in entries if e.get("entry_id") == entry_id), None)
    if entry is None:
        result["error"] = "not_found"
        result["message"] = "That previous board is no longer available."
        return result

    from draft_room_state import (
        ACTIVE_DRAFT_MODE_MANUAL,
        apply_programmatic_board_update,
        mark_draft_room_board_authority,
        note_board_replaced,
        set_canonical_draft_meta,
    )

    note_live_draft_superseded(session, reason="restore_previous_board")
    kept = preserve_current_board(session, reason="replaced_by_restore")
    result["kept_current"] = kept is not None
    entries = [e for e in _owned_entries(session) if e.get("entry_id") != entry_id]

    table = pd.DataFrame(entry.get("records") or [])
    for col in ("Round", "Pick", "Team", "Player"):
        if col not in table.columns:
            table[col] = ""
    table["Player"] = table["Player"].fillna("").astype(str)
    settings = dict(entry.get("settings") or {})
    teams = [str(t).strip() for t in (entry.get("teams") or []) if str(t).strip()]
    if teams and not settings.get("room_team_names"):
        # Kept while League setup was off-page (its widget keys dropped): the board's own teams and rounds.
        settings["room_team_names"] = "\n".join(teams)
        settings["room_team_count"] = len(teams)
    if not settings.get("room_rounds") and entry.get("rounds"):
        settings["room_rounds"] = int(entry["rounds"])
    for key, value in settings.items():
        if key in _SETTINGS_KEYS:
            session[key] = value
    if settings.get("room_your_team") and not settings.get("simulator_your_team"):
        # Boards kept before the Simulator had its own team key: their room_your_team was the Simulator's.
        session["simulator_your_team"] = settings["room_your_team"]
    from simulator_team_selection import remember_simulator_setup

    remember_simulator_setup(session)  # the restored teams are now the recovery copy: older names must not return
    note_board_replaced(session)  # the Pick selector starts at the restored board's first open pick
    out = apply_programmatic_board_update(session, table, reason="restore_previous_board")
    _forget_board_derived_caches(session)
    picks = _pick_count(out)
    mark_draft_room_board_authority(session, pick_count=picks, reason="restore_previous_board")
    set_canonical_draft_meta(session, mode=ACTIVE_DRAFT_MODE_MANUAL, source="restored_previous_board", pick_count=picks)
    if entry.get("saved_mock_draft_id"):
        session["saved_mock_board_draft_id"] = entry["saved_mock_draft_id"]
    if entry.get("library_draft_id"):
        session["_simulator_session_library_draft_id"] = entry["library_draft_id"]
    else:
        session.pop("_simulator_session_library_draft_id", None)  # restored board without one: a new draft when saved
    if entry.get("pinned") and isinstance(entry.get("lists"), dict):  # the original Simulator's queue and watchlist
        for key, value in entry["lists"].items():
            if key in _CONVERSION_LIST_KEYS and isinstance(value, list):
                session[key] = list(value)
        result["restored_lists"] = sorted(entry["lists"])
    _write_entries(session, entries if kept is None else [kept] + [e for e in entries if e.get("entry_id") != kept["entry_id"]])
    user_id, workspace = _identity(session)
    session[RESTORE_GUARD_KEY] = {
        "user_id": user_id,
        "workspace_id": workspace,
        "entry_id": entry_id,
        "board_signature": board_signature(out),
        "at": _utc_now_iso(),
    }
    # The handoff stays recorded, so a completed Live Draft does not re-take the board.
    handoff = _live_handoff(session)
    if handoff:
        handoff["board_signature"] = "restored:" + handoff.get("board_signature", "")
        # A restored board is its own mock, not a variant of this Live Draft (unless it is exactly it).
        handoff["restored"] = True
        session[LIVE_HANDOFF_KEY] = handoff
    result.update({"ok": True, "pick_count": picks, "teams": entry.get("teams") or []})
    result["message"] = f"Restored the previous board ({picks} picks). It is now your Simulator working board."
    return result


def describe_entry(entry: dict[str, Any]) -> str:
    teams = [str(t) for t in entry.get("teams") or []]
    team_text = ", ".join(teams[:6]) + (f" +{len(teams) - 6} more" if len(teams) > 6 else "")
    origin = {
        "mock_draft": "Mock draft",
        "imported_board": "Imported board",
        "live_draft_board": "Live Draft picks",
        "hypothetical_from_live_draft": "Hypothetical continuation",
    }.get(str(entry.get("origin") or ""), "Board")
    if entry.get("pinned"):  # not the Live Draft's board: the Simulator as it was before it was converted
        teams_n = len(teams)
        return (f"📌 Original Simulator board (before conversion to Live Draft) — {int(entry.get('pick_count') or 0)} of "
                f"{int(entry.get('slot_count') or 0)} picks · {teams_n} teams ({team_text}) · with its queue and watchlist")
    label = str(entry.get("label") or "").strip()
    head = f"{label} · {origin}" if label else origin
    return (
        f"{head} — {int(entry.get('pick_count') or 0)} of {int(entry.get('slot_count') or 0)} picks"
        f" · {len(teams)} teams ({team_text})"
    )


def forget_foreign_history(session: dict[str, Any]) -> None:
    """Account or workspace changed: drop records this account does not own."""
    raw = session.get(PREVIOUS_BOARDS_KEY)
    if isinstance(raw, list):
        session[PREVIOUS_BOARDS_KEY] = [e for e in raw if _belongs(session, e)]
    for key in (LIVE_HANDOFF_KEY, RESTORE_GUARD_KEY, SUPERSEDED_LIVE_KEY):
        if key in session and not _belongs(session, session.get(key)):
            session.pop(key, None)
