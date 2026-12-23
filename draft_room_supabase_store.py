"""Supabase backend for shared live draft room documents (PR 4)."""

from __future__ import annotations

import copy
import json
import os
import threading
import time
from datetime import datetime, timezone
from typing import Any

from draft_room_json_sanitize import SharedRoomJsonSerializeError, prepare_supabase_json_body
from draft_room_supabase_errors import SharedRoomSupabaseError, shared_room_supabase_error_from_runtime
from draft_room_shared_state import (
    WRITE_ID_KEY,
    preserve_shared_room_sidecars,
    public_participant_fields,
    sanitize_shared_room_document,
    stamp_shared_room_write,
)

_TABLE = "baseball_shared_draft_rooms"


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _host_user_id() -> str:
    try:
        from suite_user import get_account_user_id

        return str(get_account_user_id() or "")
    except ImportError:
        return ""


# One page run of a waiting lobby read the same room about ten times, each over a new connection (3-4 of its 6 server
# seconds, QA 2026-12-10). Reads within WAITING_REUSE_SEC share one copy, for this whole server process, so a write by any
# manager on it is seen at once. Only a room waiting to start: never a running draft or one that is about to start. Every
# write still compares the stored revision.
WAITING_REUSE_SEC = 1.0
_waiting_lock = threading.Lock()
_waiting: dict[str, tuple[float, str]] = {}
_waiting_version = 0


# Many tabs of one draft poll the same room head every second. Reads within HEAD_REUSE_SEC share one copy for this whole
# server process (display and change detection only: every write, and every compare-and-swap read, still goes to the
# database, and every write on this server drops the copy at once).
HEAD_REUSE_SEC = 0.5
_heads: dict[str, tuple[float, dict[str, Any]]] = {}


def forget_waiting_rooms() -> None:
    global _waiting_version
    with _waiting_lock:
        _waiting_version += 1
        _waiting.clear()
        _heads.clear()
    try:
        from draft_room_shared_state import forget_process_room_documents

        forget_process_room_documents()
    except ImportError:
        pass


def _reusable(row: dict[str, Any]) -> bool:
    doc = row.get("shared_room_json")
    if not isinstance(doc, dict) or str(row.get("status") or "") != "not_started":
        return False
    room = doc.get("room") if isinstance(doc.get("room"), dict) else {}
    starting = any("countdown" in str(k) and v for k, v in [*doc.items(), *room.items()])
    return str(room.get("status") or "not_started") == "not_started" and not doc.get("termination") and not starting


def _running_or_done(row: dict[str, Any]) -> bool:
    """A room that has left the lobby. A Live Draft page run asks for the same room document from a dozen places (presence,
    ownership, chat host check, membership restore ...) a fraction of a second apart (QA 2026-12-23: ~40 s of a 147 s run);
    those reads share one copy for WAITING_REUSE_SEC. Every write on this server drops it at once, and every write is a
    compare-and-swap on the revision, so a copy up to a second old can at worst cost one retry; head probes and the expiry check
    are unaffected (load_head)."""
    doc = row.get("shared_room_json")
    return isinstance(doc, dict) and str(row.get("status") or "") not in ("", "not_started") and not doc.get("termination")


def _room_rows(code: str, params: dict[str, str]) -> Any:
    with _waiting_lock:
        version, hit = _waiting_version, _waiting.get(code)
    if hit is not None and time.monotonic() - hit[0] <= WAITING_REUSE_SEC:
        return [json.loads(hit[1])]
    rows = _request("GET", _TABLE, params=params, prefer="return=representation")
    if isinstance(rows, list) and rows and isinstance(rows[0], dict) and (_reusable(rows[0]) or _running_or_done(rows[0])):
        text = json.dumps(rows[0])
        with _waiting_lock:
            if version == _waiting_version:  # nothing was written while this read was under way
                _waiting[code] = (time.monotonic(), text)
    return rows


def _request(method: str, path: str, **kwargs: Any) -> Any:
    from suite_storage_supabase import _invalidate_read_cache_for_table, _request as supabase_request

    # Shared rooms are multi-writer — never serve GET from the session read cache.
    kwargs.setdefault("use_cache", False)
    writes = method.upper() != "GET"
    if writes:
        forget_waiting_rooms()
    try:
        result = supabase_request(method, path, **kwargs)
    except RuntimeError as exc:
        raise shared_room_supabase_error_from_runtime(exc) from exc
    finally:
        if writes:
            forget_waiting_rooms()
    if method.upper() != "GET":
        _invalidate_read_cache_for_table(_TABLE)
    return result


def document_to_row(document: dict[str, Any], *, created: bool = False) -> dict[str, Any]:
    doc = sanitize_shared_room_document(document)
    code = str(doc.get("room_code") or "").strip().upper()
    now = _utc_now_iso()
    row = {
        "room_code": code,
        "host_user_id": str(doc.get("host_user_id") or doc.get("host_participant_id") or _host_user_id()),
        "shared_room_json": doc,
        "revision": int(doc.get("revision") or 1),
        "status": str(doc.get("status") or "not_started"),
        "updated_at": str(doc.get("updated_at") or now),
    }
    if created:
        row["created_at"] = str(doc.get("created_at") or now)
    return prepare_supabase_json_body(row, path="$")


def _supabase_write_body(row: dict[str, Any], *, patch: bool) -> dict[str, Any]:
    if patch:
        body = {
            "host_user_id": row["host_user_id"],
            "shared_room_json": row["shared_room_json"],
            "revision": row["revision"],
            "status": row["status"],
            "updated_at": row["updated_at"],
        }
        return prepare_supabase_json_body(body, path="$.patch")
    return prepare_supabase_json_body(row, path="$.post")


def row_to_document(row: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(row, dict):
        return None
    raw = row.get("shared_room_json")
    if not isinstance(raw, dict):
        return None
    doc = copy.deepcopy(raw)
    doc["room_code"] = str(row.get("room_code") or doc.get("room_code") or "").upper()
    doc["revision"] = int(row.get("revision") or doc.get("revision") or 1)
    doc["status"] = str(row.get("status") or doc.get("status") or "")
    doc["updated_at"] = str(row.get("updated_at") or doc.get("updated_at") or "")
    if row.get("host_user_id"):
        doc["host_user_id"] = str(row.get("host_user_id"))
    doc.setdefault("schema_version", 1)
    public_participant_fields(doc)
    return doc


def _head_live_fields(row: dict[str, Any]) -> dict[str, Any]:
    """room_status / current_pick_index / timer_deadline from a head row, like
    ``extract_live_head_fields`` does for the local store: the ``room`` blob, else legacy ``live_room``."""
    prefix = "room_"
    if all(row.get(f"room_{k}") is None for k in ("status", "pick_index", "timer_deadline")):
        prefix = "legacy_"
    try:
        idx = int(row.get(f"{prefix}pick_index") or 0)
    except (TypeError, ValueError):
        idx = 0
    deadline = row.get(f"{prefix}timer_deadline")
    try:
        deadline_f = float(deadline) if deadline is not None else None
    except (TypeError, ValueError):
        deadline_f = None
    return {
        "room_status": str(row.get(f"{prefix}status") or ""),
        "current_pick_index": idx,
        "timer_deadline": deadline_f,
    }


class SupabaseSharedRoomStore:
    """Cross-device shared draft room persistence via PostgREST."""

    def exists(self, room_code: str) -> bool:
        code = str(room_code or "").strip().upper()
        if not code:
            return False
        try:
            rows = _request(
                "GET",
                _TABLE,
                params={
                    "select": "room_code",
                    "room_code": f"eq.{code}",
                    "limit": "1",
                },
                prefer="return=representation",
            )
        except RuntimeError:
            return False
        return isinstance(rows, list) and bool(rows)

    def load(self, room_code: str) -> dict[str, Any] | None:
        result = self.load_with_diagnostics(room_code)
        doc = result.get("document")
        return doc if isinstance(doc, dict) else None

    def load_fresh(self, room_code: str) -> dict[str, Any] | None:
        """load() that never uses the shared copy: for compare-and-swap conflict handling, where the current row must be exact."""
        code = str(room_code or "").strip().upper()
        with _waiting_lock:
            _waiting.pop(code, None)
        return self.load(code)

    def load_head_recent(self, room_code: str, max_age_sec: float = HEAD_REUSE_SEC) -> dict[str, Any] | None:
        """The head as load_head returns it, shared for up to max_age_sec by every session of this server.

        For polls and change detection only; a decision that must be exact (a write's revision compare, the expiry
        check) calls load_head."""
        code = str(room_code or "").strip().upper()
        if not code:
            return None
        with _waiting_lock:
            version, hit = _waiting_version, _heads.get(code)
        if hit is not None and time.monotonic() - hit[0] <= max_age_sec:
            return dict(hit[1])
        head = self.load_head(code)
        if isinstance(head, dict):
            with _waiting_lock:
                if version == _waiting_version:  # nothing was written while this read was under way
                    _heads[code] = (time.monotonic(), dict(head))
        return head

    def load_head(self, room_code: str) -> dict[str, Any] | None:
        """Lightweight revision probe — no shared_room_json download."""
        code = str(room_code or "").strip().upper()
        if not code:
            return None
        try:
            from suite_egress_trace import egress_source, note_egress_kind

            ctx = egress_source("shared_room_head")
        except ImportError:
            from contextlib import nullcontext

            ctx = nullcontext()
            note_egress_kind = None  # type: ignore[assignment]
        with ctx:
            if note_egress_kind:
                note_egress_kind("head")
            try:
                rows = _request(
                    "GET",
                    _TABLE,
                    params={
                        # Plus the live-room fields the poller compares, projected out of the
                        # JSON (same keys as the local store's head) so the probe stays small.
                        "select": (
                            "room_code,revision,status,updated_at,write_id:shared_room_json->>write_id,"
                            "room_status:shared_room_json->room->>status,"
                            "room_pick_index:shared_room_json->room->current_pick_index,"
                            "room_timer_deadline:shared_room_json->room->timer_deadline,"
                            "legacy_status:shared_room_json->live_room->>status,"
                            "legacy_pick_index:shared_room_json->live_room->current_pick_index,"
                            "legacy_timer_deadline:shared_room_json->live_room->timer_deadline,"
                            "chat_revision:shared_room_json->chat->chat_revision"  # the chat poll's cheap probe
                        ),
                        "room_code": f"eq.{code}",
                        "limit": "1",
                    },
                    prefer="return=representation",
                )
            except RuntimeError:
                return None
        if not isinstance(rows, list) or not rows or not isinstance(rows[0], dict):
            return None
        row = rows[0]
        return {
            **_head_live_fields(row),
            "room_code": str(row.get("room_code") or code).upper(),
            "revision": int(row.get("revision") or 1),
            "status": str(row.get("status") or ""),
            "updated_at": str(row.get("updated_at") or ""),
            "write_id": str(row.get("write_id") or ""),
            "chat_revision": int(row["chat_revision"]) if row.get("chat_revision") is not None else None,
        }

    def list_completed_room_heads(self, *, limit: int = 200) -> list[dict[str, Any]]:
        """Completed rooms, newest first: code, host, status, revision, update time, participant
        records and league name only (never the board, rosters or chat). The caller keeps only the
        rooms the signed-in account is seated in (shared_draft_recovery); nothing here is shown."""
        try:
            rows = _request(
                "GET",
                _TABLE,
                params={
                    "select": (
                        "room_code,host_user_id,status,revision,updated_at,"
                        "participants:shared_room_json->participants,"
                        "host_participant_id:shared_room_json->>host_participant_id,"
                        "league_name:shared_room_json->room->config->>league_name"
                    ),
                    "status": "in.(complete,completed)",
                    "order": "updated_at.desc",
                    "limit": str(max(1, int(limit))),
                },
                prefer="return=representation",
            )
        except RuntimeError:
            return []
        if not isinstance(rows, list):
            return []
        return [dict(row) for row in rows if isinstance(row, dict)]

    def load_chat_sidecar(self, room_code: str) -> dict[str, Any] | None:
        """Fetch chat + minimal membership — avoids downloading full shared_room_json."""
        code = str(room_code or "").strip().upper()
        if not code:
            return None
        try:
            from suite_egress_trace import egress_source, note_egress_kind

            ctx = egress_source("shared_room_chat")
        except ImportError:
            from contextlib import nullcontext

            ctx = nullcontext()
            note_egress_kind = None  # type: ignore[assignment]
        with ctx:
            if note_egress_kind:
                note_egress_kind("chat_sidecar")
            try:
                # PostgREST JSON path projection — chat + membership only, not the full room blob.
                rows = _request(
                    "GET",
                    _TABLE,
                    params={
                        "select": (
                            "room_code,revision,status,updated_at,host_user_id,"
                            "chat:shared_room_json->chat,"
                            "joined_participants:shared_room_json->joined_participants,"
                            "participants:shared_room_json->participants,"
                            "host_participant_id:shared_room_json->host_participant_id"
                        ),
                        "room_code": f"eq.{code}",
                        "limit": "1",
                    },
                    prefer="return=representation",
                )
            except RuntimeError:
                return None
        if not isinstance(rows, list) or not rows or not isinstance(rows[0], dict):
            return None
        row = rows[0]
        chat = row.get("chat")
        if not isinstance(chat, dict):
            chat = {}
        joined = row.get("joined_participants")
        if not isinstance(joined, dict):
            joined = {}
        participants = row.get("participants")
        if not isinstance(participants, dict):
            participants = {}
        return {
            "room_code": str(row.get("room_code") or code).upper(),
            "revision": int(row.get("revision") or 0),
            "status": str(row.get("status") or ""),
            "updated_at": str(row.get("updated_at") or ""),
            "host_user_id": str(row.get("host_user_id") or ""),
            "host_participant_id": str(
                row.get("host_participant_id") or ""
            ),
            "joined_participants": copy.deepcopy(joined),
            "participants": copy.deepcopy(participants),
            "chat": copy.deepcopy(chat),
            "_egress_kind": "chat_sidecar",
        }

    def load_with_diagnostics(self, room_code: str) -> dict[str, Any]:
        code = str(room_code or "").strip().upper()
        if not code:
            return {
                "found": False,
                "document": None,
                "reason": "invalid_code",
                "query_error": None,
                "backend": "supabase",
                "room_code_queried": "",
            }
        try:
            from suite_egress_trace import egress_source, note_egress_kind

            ctx = egress_source("shared_room_full")
        except ImportError:
            from contextlib import nullcontext

            ctx = nullcontext()
            note_egress_kind = None  # type: ignore[assignment]
        with ctx:
            if note_egress_kind:
                note_egress_kind("full_room")
            try:
                rows = _room_rows(code, {
                    "select": "room_code,host_user_id,shared_room_json,revision,status,created_at,updated_at",
                    "room_code": f"eq.{code}",
                    "limit": "1",
                })
            except RuntimeError as exc:
                return {
                    "found": False,
                    "document": None,
                    "reason": "query_error",
                    "query_error": str(exc),
                    "backend": "supabase",
                    "room_code_queried": code,
                }
        if not isinstance(rows, list) or not rows or not isinstance(rows[0], dict):
            return {
                "found": False,
                "document": None,
                "reason": "not_found",
                "query_error": None,
                "backend": "supabase",
                "room_code_queried": code,
            }
        doc = row_to_document(rows[0])
        if not isinstance(doc, dict):
            return {
                "found": False,
                "document": None,
                "reason": "invalid_row",
                "query_error": None,
                "backend": "supabase",
                "room_code_queried": code,
            }
        return {
            "found": True,
            "document": doc,
            "reason": None,
            "query_error": None,
            "backend": "supabase",
            "room_code_queried": code,
        }

    def save(self, document: dict[str, Any]) -> dict[str, Any]:
        code = str(document.get("room_code") or "").strip().upper()
        if not code:
            raise ValueError("shared room document missing room_code")
        existing = self.load(code) if self.exists(code) else None
        payload = stamp_shared_room_write(sanitize_shared_room_document(preserve_shared_room_sidecars(document, existing)))
        try:
            row = document_to_row(payload, created=existing is None)
        except SharedRoomJsonSerializeError as exc:
            raise ValueError(str(exc)) from exc
        if existing is not None:
            rows = _request(
                "PATCH",
                _TABLE,
                params={"room_code": f"eq.{code}"},
                json_body=_supabase_write_body(row, patch=True),
                prefer="return=representation",
            )
        else:
            rows = _request(
                "POST",
                _TABLE,
                json_body=_supabase_write_body(row, patch=False),
                prefer="return=representation",
            )
        if isinstance(rows, list) and rows and isinstance(rows[0], dict):
            saved = row_to_document(rows[0])
            if saved:
                return saved
        raise RuntimeError(f"Supabase save returned no row for shared room {code}")

    def save_if_revision(
        self,
        document: dict[str, Any],
        *,
        expected_revision: int | None,
        exact: bool = False,
    ) -> tuple[bool, dict[str, Any] | None]:
        """Compare-and-swap on the room row: ``(False, current document)`` when someone else's save came first.

        Chat and presence saves keep the board ``revision``, so the revision alone cannot tell two of them apart: the
        row must also still hold the ``write_id`` of the copy being replaced. When only such a side save came first,
        its chat, seats and timer lease are merged in and the write repeats; with ``exact`` (a chat change, which
        cannot be merged into other chat changes) it is a conflict and the caller applies its change again.

        The row id comes back with the write: a PATCH that matched no row also succeeds, with nothing in it
        (2026-12-10: such a write was reported as saved, and messages and seats were lost)."""
        code = str(document.get("room_code") or "").strip().upper()
        if not code:
            return False, None
        head = self.load_head(code)
        if head is None:
            return True, self.save(document)
        outgoing = document
        for _attempt in range(6):
            current_rev = int(head.get("revision") or 0)
            if expected_revision is not None and current_rev != int(expected_revision):
                return False, self.load_fresh(code)
            base_id = str(outgoing.get(WRITE_ID_KEY) or "")
            if str(head.get("write_id") or "") != base_id:
                # Our copy is older than the row (the full room is only downloaded in this case).
                current = self.load_fresh(code)
                if not isinstance(current, dict) or exact:
                    return False, current
                if int(current.get("revision") or 0) != current_rev:
                    return False, current
                outgoing = preserve_shared_room_sidecars(document, current)
                base_id = str(current.get(WRITE_ID_KEY) or "")
            payload = stamp_shared_room_write(sanitize_shared_room_document(outgoing))
            try:
                patch_body = _supabase_write_body(document_to_row(payload), patch=True)
            except SharedRoomJsonSerializeError as exc:
                raise ValueError(str(exc)) from exc
            try:
                rows = _request(
                    "PATCH",
                    _TABLE,
                    params={
                        "room_code": f"eq.{code}",
                        "revision": f"eq.{current_rev}",
                        f"shared_room_json->>{WRITE_ID_KEY}": f"eq.{base_id}" if base_id else "is.null",
                        "select": "room_code,revision",  # proof that a row was written, without the room body
                    },
                    json_body=patch_body,
                    prefer="return=representation",
                )
            except RuntimeError:
                return False, self.load_fresh(code)
            if isinstance(rows, list) and rows:
                return True, payload
            head = self.load_head(code)
            if head is None:
                return False, None
        return False, self.load_fresh(code)

    def load_by_draft_room_id(self, draft_room_id: str) -> dict[str, Any] | None:
        """Load shared room document when only internal draft_room_id is known."""
        rid = str(draft_room_id or "").strip().upper()
        if not rid:
            return None
        try:
            rows = _request(
                "GET",
                _TABLE,
                params={
                    "select": "room_code,host_user_id,shared_room_json,revision,status,created_at,updated_at",
                    "shared_room_json->>draft_room_id": f"eq.{rid}",
                    "limit": "1",
                },
                prefer="return=representation",
            )
        except RuntimeError:
            return None
        if not isinstance(rows, list) or not rows or not isinstance(rows[0], dict):
            return None
        return row_to_document(rows[0])


_SUPABASE_STORE: SupabaseSharedRoomStore | None = None


def get_supabase_shared_room_store() -> SupabaseSharedRoomStore:
    global _SUPABASE_STORE
    if _SUPABASE_STORE is None:
        _SUPABASE_STORE = SupabaseSharedRoomStore()
    return _SUPABASE_STORE


def supabase_shared_room_backend_available() -> bool:
    if os.environ.get("BASEBALL_SHARED_DRAFT_ROOM_BACKEND", "").strip().lower() == "local":
        return False
    try:
        from suite_storage_config import cloud_storage_enabled

        return bool(cloud_storage_enabled())
    except ImportError:
        return False
