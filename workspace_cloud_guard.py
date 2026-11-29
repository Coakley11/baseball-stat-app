"""Refuse unhydrated or stale full-session writes that would erase saved work.

A cloud read that has not completed, and a session that has not observed the
current cloud revision, must not replace a verified account row. Unrelated page
saves may update their own fields, but they cannot shrink a verified simulator
board or drop other nonempty workspace data.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

CLOUD_REVISION_SEEN_KEY = "_suite_cloud_revision_seen"
CLOUD_CONFIRMED_EMPTY_KEY = "_suite_cloud_confirmed_empty"
# Which account record the seen revision belongs to (account id | owned workspace). A revision seen
# for one record is never used to write another: after a sign-in change or workspace switch in the
# same browser session, this session counts as not having seen the new record until it loads it.
CLOUD_REVISION_RECORD_KEY = "_suite_cloud_revision_record"
EXPLICIT_RESET_KEY = "_draft_room_explicit_reset_intent"
VERIFIED_BOARD_SNAPSHOT_KEY = "draft_room_verified_snapshot"

BOARD_STATE_KEY = "draft_room_state"
BOARD_TABLE_KEY = "draft_room_table"
PAGE_FILTER_KEY = "page_filter_state"
BOARD_PAGE = "Draft Room Simulator"

PROTECTED_WORKSPACE_KEYS: tuple[str, ...] = (
    "draft_archive_teams",
    "fantasy_league_context_state",
    "active_draft_archive_id",
    "draft_queue",
    "draft_state",
    "watchlist_focus",
    "watchlist_favorites",
    "last_draft_board_snapshot",
    "fantasy_research_mode_selection",
    "_deleted_draft_archive_ids",
    # Boards displaced by a Live Draft (Restore Previous Mock Draft): an unhydrated save must
    # not drop them.
    "simulator_previous_boards",
)

# Stamped on a full-session write the guard approved as an explicit board reset. The storage
# layer otherwise keeps a richer stored board over an empty incoming one (protection against
# accidental blanking); a new stamp tells it this empty board is the user's deliberate reset.
BOARD_RESET_MARKER_KEY = "_draft_board_explicit_reset"

BOARD_MUTATION_REASONS = frozenset(
    {
        "undo_last_pick",
        "manual_save",
        "manual_save_button_click",
        "draft_room_pick",
        "simulator_add_player",
        "simulator_paste",
        "draft_edit",
        # Deliberate whole-board changes: the cloud's larger board must not be copied back.
        "restore_previous_board",
        "fork_live_draft_as_mock",
    }
)

EXPLICIT_RESET_REASONS = frozenset(
    {
        "reset_simulator_board",
        "reset_canonical_board",
        "simulator_reset_only",
        "suite_reset",
        "reset_user_state",
        "user_reset",
    }
)

WORKFLOW_CLEAR_REASONS = frozenset(
    {
        "draft_archive_cleared",
        "draft_archive_deleted",
        "league_context_deleted",
        "suite_reset",
        "reset_user_state",
        "user_reset",
        "workflow_library_sanitized",
    }
)


@dataclass
class CloudWritePlan:
    allowed: bool
    state: dict[str, Any]
    reason: str = ""
    snapshot: dict[str, Any] | None = None
    expected_updated_at: str | None = None
    include_snapshot: bool = False
    # For a refused write: "stale" (another tab or device saved after this session's copy) or
    # "unhydrated" (this session never loaded the account's saved copy). reason keeps its code.
    detail: str = ""
    # The stored Live Draft had more picks of the same draft: it was kept instead of this older copy.
    kept_newer_live_draft: bool = False


def session_state_writable(session: Any) -> bool:
    """True for a dict or a Streamlit SessionStateProxy."""
    return session is not None and hasattr(session, "__setitem__") and hasattr(session, "get")


def cloud_record_identity(session: Any) -> str:
    """The account record this session writes: signed-in account id and owned workspace."""
    if not session_state_writable(session):
        return ""
    uid = str(session.get("_suite_auth_user_id") or session.get("_suite_cloud_user_id") or "").strip()
    workspace = str(session.get("_suite_owned_workspace_id") or session.get("_suite_active_workspace_id") or "").strip()
    return f"{uid}|{workspace}"


def _seen_for_this_record(session: Any) -> bool:
    recorded = session.get(CLOUD_REVISION_RECORD_KEY)
    # No record noted (older session state): keep the previous behaviour for that value.
    return recorded is None or str(recorded) == cloud_record_identity(session)


def seen_cloud_revision(session: Any) -> str:
    """The cloud revision this session last loaded or wrote for ITS CURRENT account record."""
    if not session_state_writable(session) or not _seen_for_this_record(session):
        return ""
    return str(session.get(CLOUD_REVISION_SEEN_KEY) or "")


def confirmed_empty_for_record(session: Any) -> bool:
    return bool(session_state_writable(session) and _seen_for_this_record(session) and session.get(CLOUD_CONFIRMED_EMPTY_KEY))


def note_cloud_revision_seen(
    session: Any,
    updated_at: str | None,
    *,
    confirmed_empty: bool = False,
) -> None:
    if not session_state_writable(session):
        return
    session[CLOUD_REVISION_RECORD_KEY] = cloud_record_identity(session)
    if confirmed_empty:
        session[CLOUD_CONFIRMED_EMPTY_KEY] = True
        session[CLOUD_REVISION_SEEN_KEY] = str(updated_at or "")
        return
    session.pop(CLOUD_CONFIRMED_EMPTY_KEY, None)
    session[CLOUD_REVISION_SEEN_KEY] = str(updated_at or "")


def authorize_explicit_reset(session: Any, *, reason: str) -> None:
    if not session_state_writable(session):
        return
    current = session.get(EXPLICIT_RESET_KEY)
    reasons = []
    if isinstance(current, dict) and isinstance(current.get("reasons"), list):
        reasons = [str(item) for item in current.get("reasons") if str(item)]
    label = str(reason or "")
    if label and label not in reasons:
        reasons.append(label)
    session[EXPLICIT_RESET_KEY] = {
        "reasons": reasons,
        "revision": seen_cloud_revision(session),
        "confirmed_empty": confirmed_empty_for_record(session),
    }


def explicit_reset_ready(session: Any, reason: str) -> bool:
    if _reason_base(reason) not in EXPLICIT_RESET_REASONS or not session_state_writable(session):
        return False
    intent = session.get(EXPLICIT_RESET_KEY)
    if not isinstance(intent, dict):
        return False
    reasons = intent.get("reasons")
    if not isinstance(reasons, list) or _reason_base(reason) not in {str(item) for item in reasons}:
        return False
    return str(intent.get("revision") or "") == seen_cloud_revision(session)


def consume_explicit_reset(session: Any, reason: str) -> bool:
    if not session_state_writable(session):
        return False
    intent = session.get(EXPLICIT_RESET_KEY)
    if not isinstance(intent, dict):
        return False
    reasons = intent.get("reasons")
    if not isinstance(reasons, list) or str(reason or "") not in {str(item) for item in reasons}:
        return False
    if str(intent.get("revision") or "") != seen_cloud_revision(session):
        return False
    session.pop(EXPLICIT_RESET_KEY, None)
    return True


def filled_pick_count(state: dict[str, Any] | None) -> int:
    if not isinstance(state, dict):
        return 0
    field = 0
    blob = state.get(BOARD_STATE_KEY)
    if isinstance(blob, dict):
        try:
            field = int(blob.get("pick_count") or 0)
        except (TypeError, ValueError):
            field = 0
    table = state.get(BOARD_TABLE_KEY)
    if isinstance(table, dict):
        try:
            field = max(field, int(table.get("pick_count") or 0))
        except (TypeError, ValueError):
            pass
    counted = 0
    try:
        from draft_room_state import draft_room_restore_stats

        counted = int(draft_room_restore_stats(copy.deepcopy(state)).get("pick_count") or 0)
    except Exception:
        counted = 0
    return max(field, counted)


def _reason_base(reason: str) -> str:
    raw = str(reason or "").strip()
    if raw.endswith("_retry"):
        return raw[:-6]
    return raw


def _nonempty(value: Any) -> bool:
    if value is None or value == "" or value == [] or value == {}:
        return False
    if isinstance(value, dict):
        return any(value.get(key) not in (None, "", [], {}) for key in value) or len(value) > 0
    if isinstance(value, list):
        return len(value) > 0
    return True


def _copy_board(source: dict[str, Any], dest: dict[str, Any]) -> None:
    for key in (BOARD_STATE_KEY, BOARD_TABLE_KEY):
        if key in source:
            dest[key] = copy.deepcopy(source.get(key))
    src_filters = source.get(PAGE_FILTER_KEY)
    if not isinstance(src_filters, dict) or BOARD_PAGE not in src_filters:
        return
    filters = dest.get(PAGE_FILTER_KEY)
    if not isinstance(filters, dict):
        filters = {}
        dest[PAGE_FILTER_KEY] = filters
    filters[BOARD_PAGE] = copy.deepcopy(src_filters.get(BOARD_PAGE))


QUEUE_LIST_KEYS = frozenset({"draft_queue"})


def intentional_queue_clear(outgoing: dict[str, Any], cloud: dict[str, Any]) -> bool:
    """True when the outgoing empty queue is the user's own clear and not older than the stored queue.

    The marker is draft_state.queue_cleared_at (draft_state.py). No marker means the empty queue may
    be a hydration / reconnect / stale-session artifact, so the stored players are kept (July
    protection). A stored queue changed after the clear (another device added a player) also wins.
    """
    try:
        from draft_state import QUEUE_CHANGED_AT, intentionally_cleared, parse_queue_stamp
    except ImportError:
        return False
    out_ds = outgoing.get("draft_state") if isinstance(outgoing.get("draft_state"), dict) else {}
    marker = intentionally_cleared(out_ds)
    if not marker or _nonempty(outgoing.get("draft_queue")):
        return False
    cloud_ds = cloud.get("draft_state") if isinstance(cloud.get("draft_state"), dict) else {}
    cloud_changed = parse_queue_stamp(cloud_ds.get(QUEUE_CHANGED_AT))
    cleared = parse_queue_stamp(marker)
    if cloud_changed is not None and cleared is not None and cloud_changed > cleared:
        return False
    return True


_LIVE_DRAFT_KEY = "live_draft_state"


def _live_board(blob: Any) -> list[Any]:
    board = blob.get("draft_board") if isinstance(blob, dict) else None
    return board if isinstance(board, list) else []


def _pick_identity(row: Any) -> tuple[str, str]:
    if not isinstance(row, dict):
        return ("", "")
    return (str(row.get("playerID") or row.get("player_id") or "").strip(),
            str(row.get("fullName") or row.get("Player") or "").strip().lower())


def stored_live_draft_is_newer(outgoing_blob: Any, stored_blob: Any) -> bool:
    """Same draft, and this copy's (non-empty) pick list is a strict prefix of the stored one.

    The Live Draft board only grows (there is no undo; a reset empties it, a new draft has another id), so a
    shorter prefix is an older snapshot of the same draft.
    """
    if not isinstance(outgoing_blob, dict) or not isinstance(stored_blob, dict):
        return False
    did = str(outgoing_blob.get("draft_room_id") or "").strip()
    if not did or did != str(stored_blob.get("draft_room_id") or "").strip():
        return False
    mine, theirs = _live_board(outgoing_blob), _live_board(stored_blob)
    if not mine or len(mine) >= len(theirs):
        return False
    return all(_pick_identity(a) == _pick_identity(b) for a, b in zip(mine, theirs))


def keep_newer_stored_live_draft(outgoing: dict[str, Any], cloud: dict[str, Any]) -> bool:
    """An older snapshot of the same Live Draft must never overwrite newer stored progress (QA 2026-11-29:
    the account received a 47-pick draft while the session was at 51). Keeps the stored draft in the write."""
    stored = cloud.get(_LIVE_DRAFT_KEY) if isinstance(cloud, dict) else None
    if not stored_live_draft_is_newer(outgoing.get(_LIVE_DRAFT_KEY), stored):
        return False
    outgoing[_LIVE_DRAFT_KEY] = copy.deepcopy(stored)
    try:
        from live_draft_state import LIVE_DRAFT_PAGE_BLOCK, LIVE_DRAFT_ROOM_KEY, copy_room_without_pool

        mirror = copy_room_without_pool(stored)
        if LIVE_DRAFT_ROOM_KEY in outgoing or LIVE_DRAFT_ROOM_KEY in cloud:
            outgoing[LIVE_DRAFT_ROOM_KEY] = mirror
        pf = outgoing.get("page_filter_state")
        if isinstance(pf, dict) and isinstance(pf.get(LIVE_DRAFT_PAGE_BLOCK), dict):
            pf[LIVE_DRAFT_PAGE_BLOCK][LIVE_DRAFT_ROOM_KEY] = copy.deepcopy(mirror)
    except Exception:
        pass
    return True


def _preserve_workspace(outgoing: dict[str, Any], cloud: dict[str, Any], reason: str) -> None:
    if _reason_base(reason) in WORKFLOW_CLEAR_REASONS:
        return
    queue_cleared = intentional_queue_clear(outgoing, cloud)
    for key in PROTECTED_WORKSPACE_KEYS:
        if queue_cleared and key in QUEUE_LIST_KEYS:
            continue  # the user emptied the queue on purpose: write the empty queue
        cloud_val = cloud.get(key)
        if not _nonempty(cloud_val):
            continue
        if _nonempty(outgoing.get(key)):
            continue
        outgoing[key] = copy.deepcopy(cloud_val)


def _snapshot_from_state(state: dict[str, Any], revision: str) -> dict[str, Any]:
    blob = state.get(BOARD_STATE_KEY)
    if not isinstance(blob, dict):
        blob = state.get(BOARD_TABLE_KEY) if isinstance(state.get(BOARD_TABLE_KEY), dict) else {}
    return {
        "schema": 1,
        "pick_count": filled_pick_count(state),
        "draft_room_state": copy.deepcopy(blob),
        "saved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source_revision": revision,
        "cleared": False,
    }


def _previous_verified(prior: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(prior, dict):
        return None
    if not prior.get("cleared") and int(prior.get("pick_count") or 0) > 0:
        blob = prior.get("draft_room_state")
        if isinstance(blob, dict) and blob:
            return {
                "pick_count": int(prior.get("pick_count") or 0),
                "draft_room_state": copy.deepcopy(blob),
                "saved_at": prior.get("saved_at") or "",
                "source_revision": prior.get("source_revision") or "",
            }
    previous = prior.get("previous_verified")
    return copy.deepcopy(previous) if isinstance(previous, dict) and previous else None


def _cleared_snapshot(reason: str, revision: str, prior: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "schema": 1,
        "pick_count": 0,
        "draft_room_state": {},
        "cleared": True,
        "cleared_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "reason": _reason_base(reason),
        "source_revision": revision,
        "previous_verified": _previous_verified(prior),
    }


def recover_board_from_verified_snapshot(snapshot: dict[str, Any] | None) -> dict[str, Any] | None:
    """Copy a verified board out of the snapshot. Does not write cloud or disk."""
    if not isinstance(snapshot, dict):
        return None
    source = snapshot.get("previous_verified") if snapshot.get("cleared") else snapshot
    if not isinstance(source, dict):
        return None
    blob = source.get("draft_room_state")
    if not isinstance(blob, dict) or not blob:
        return None
    recovered = {
        BOARD_STATE_KEY: copy.deepcopy(blob),
        BOARD_TABLE_KEY: copy.deepcopy(blob),
    }
    if filled_pick_count(recovered) <= 0:
        return None
    return recovered


def prepare_cloud_full_session_write(
    state: dict[str, Any] | None,
    *,
    session: dict[str, Any] | None,
    read_status: str,
    cloud_state: dict[str, Any] | None,
    cloud_updated_at: str | None,
    save_reason: str = "",
    prior_snapshot: dict[str, Any] | None = None,
    allow_empty: bool = False,
) -> CloudWritePlan:
    """Decide whether this full-session write may replace the authenticated cloud row."""
    from suite_cloud_state import (
        CLOUD_READ_DISABLED,
        CLOUD_READ_ERROR,
        CLOUD_READ_NOT_FOUND,
        CLOUD_READ_NOT_READY,
        CLOUD_READ_OK,
        cloud_write_blocked_by_newer_data,
    )

    outgoing = copy.deepcopy(state) if isinstance(state, dict) else {}
    if not outgoing and not allow_empty:
        return CloudWritePlan(False, outgoing, "empty_state")
    if read_status == CLOUD_READ_NOT_READY:
        return CloudWritePlan(False, outgoing, "auth_not_ready")
    if read_status == CLOUD_READ_ERROR:
        return CloudWritePlan(False, outgoing, "cloud_read_failed")
    if read_status == CLOUD_READ_DISABLED:
        return CloudWritePlan(False, outgoing, "cloud_storage_disabled")

    cloud = cloud_state if isinstance(cloud_state, dict) else {}
    reason = _reason_base(save_reason)
    revision = str(cloud_updated_at or "")
    writable = session_state_writable(session)
    seen = seen_cloud_revision(session) if writable else ""
    confirmed_empty = confirmed_empty_for_record(session) if writable else False
    previously_observed = bool(seen) or confirmed_empty

    explicit_reset = explicit_reset_ready(session, reason)
    cloud_picks = filled_pick_count(cloud)
    incoming_picks = filled_pick_count(outgoing)
    if (
        read_status == CLOUD_READ_OK
        and previously_observed
        and cloud_write_blocked_by_newer_data(seen or None, revision or None)
    ):
        return CloudWritePlan(
            False, outgoing, "stale_or_unhydrated_cloud_revision", expected_updated_at=revision or None, detail="stale"
        )
    if (
        read_status == CLOUD_READ_OK
        and not previously_observed
        and not explicit_reset
        and (reason not in BOARD_MUTATION_REASONS or incoming_picks < cloud_picks)
    ):
        return CloudWritePlan(
            False, outgoing, "stale_or_unhydrated_cloud_revision", expected_updated_at=revision or None, detail="unhydrated"
        )
    if explicit_reset:
        consume_explicit_reset(session, reason)
        outgoing[BOARD_RESET_MARKER_KEY] = {
            "reason": reason,
            "source_revision": revision,
            "at": datetime.now(timezone.utc).isoformat(timespec="microseconds"),
        }

    if read_status == CLOUD_READ_OK and cloud_picks > incoming_picks and not explicit_reset:
        if reason not in BOARD_MUTATION_REASONS or not previously_observed:
            _copy_board(cloud, outgoing)
    if read_status == CLOUD_READ_OK:
        _preserve_workspace(outgoing, cloud, reason)
    kept_newer_live_draft = bool(read_status == CLOUD_READ_OK and keep_newer_stored_live_draft(outgoing, cloud))

    if explicit_reset:
        retained = prior_snapshot
        if _previous_verified(retained) is None and cloud_picks > 0:
            retained = _snapshot_from_state(cloud, revision)
        snapshot = _cleared_snapshot(reason, revision, retained)
        include_snapshot = True
    elif filled_pick_count(outgoing) > 0:
        snapshot = _snapshot_from_state(outgoing, revision)
        include_snapshot = True
    elif isinstance(prior_snapshot, dict) and prior_snapshot:
        snapshot = copy.deepcopy(prior_snapshot)
        include_snapshot = True
    else:
        snapshot = None
        include_snapshot = False

    if read_status == CLOUD_READ_NOT_FOUND and not confirmed_empty and writable:
        note_cloud_revision_seen(session, revision or None, confirmed_empty=True)
    elif read_status == CLOUD_READ_OK and writable and not previously_observed:
        note_cloud_revision_seen(session, revision or None)
    return CloudWritePlan(
        True,
        outgoing,
        "",
        snapshot=snapshot,
        expected_updated_at=revision or None,
        include_snapshot=include_snapshot,
        kept_newer_live_draft=kept_newer_live_draft,
    )
