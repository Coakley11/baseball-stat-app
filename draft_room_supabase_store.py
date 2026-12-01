"""Supabase backend for shared live draft room documents (PR 4)."""

from __future__ import annotations

import copy
import os
from datetime import datetime, timezone
from typing import Any

from draft_room_json_sanitize import SharedRoomJsonSerializeError, prepare_supabase_json_body
from draft_room_supabase_errors import SharedRoomSupabaseError, shared_room_supabase_error_from_runtime
from draft_room_shared_state import preserve_shared_room_sidecars, sanitize_shared_room_document

_TABLE = "baseball_shared_draft_rooms"


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _host_user_id() -> str:
    try:
        from suite_user import get_account_user_id

        return str(get_account_user_id() or "")
    except ImportError:
        return ""


def _request(method: str, path: str, **kwargs: Any) -> Any:
    from suite_storage_supabase import _invalidate_read_cache_for_table, _request as supabase_request

    # Shared rooms are multi-writer — never serve GET from the session read cache.
    kwargs.setdefault("use_cache", False)
    try:
        result = supabase_request(method, path, **kwargs)
    except RuntimeError as exc:
        raise shared_room_supabase_error_from_runtime(exc) from exc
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


_CHAT_REV_FILTER = "shared_room_json->chat->>chat_revision"


def _chat_revision_or_none(value: Any) -> int | None:
    """The stored chat revision (None when the room has no chat yet)."""
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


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
                            "room_code,revision,status,updated_at,"
                            "room_status:shared_room_json->room->>status,"
                            "room_pick_index:shared_room_json->room->current_pick_index,"
                            "room_timer_deadline:shared_room_json->room->timer_deadline,"
                            "legacy_status:shared_room_json->live_room->>status,"
                            "legacy_pick_index:shared_room_json->live_room->current_pick_index,"
                            "legacy_timer_deadline:shared_room_json->live_room->timer_deadline,"
                            # Chat writes don't bump ``revision``; conditional saves compare this too.
                            "chat_revision:shared_room_json->chat->chat_revision"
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
            "chat_revision": _chat_revision_or_none(row.get("chat_revision")),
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
                rows = _request(
                    "GET",
                    _TABLE,
                    params={
                        "select": "room_code,host_user_id,shared_room_json,revision,status,created_at,updated_at",
                        "room_code": f"eq.{code}",
                        "limit": "1",
                    },
                    prefer="return=representation",
                )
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
        payload = sanitize_shared_room_document(preserve_shared_room_sidecars(document, existing))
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
        expected_chat_revision: int | None = None,
    ) -> tuple[bool, dict[str, Any] | None]:
        """Conditional write: the board ``revision`` must match, and so must the chat revision.

        Chat and presence writes don't bump ``revision``, so a revision check alone let two chat
        senders (or a pick commit holding a soft-cached room) overwrite each other's ``chat`` and
        silently drop messages (audit 2026-11-30). Now:

        * ``expected_chat_revision`` (chat writers): the stored chat must still be the one they
          edited, else a conflict comes back and the caller re-applies its change;
        * other writers: when the stored chat is newer than the outgoing room's, the stored chat is
          merged in first (``preserve_shared_room_sidecars``), and a chat write landing between the
          check and the PATCH makes this method merge and retry itself, so board callers see the
          same results as before;
        * a PATCH that matched no row is a conflict, never a success.
        """
        code = str(document.get("room_code") or "").strip().upper()
        if not code:
            return False, None
        for _attempt in range(3):
            head = self.load_head(code)
            if head is None:
                saved = self.save(document)
                return True, saved

            current_rev = int(head.get("revision") or 0)
            if expected_revision is not None and current_rev != int(expected_revision):
                return False, self.load(code)
            head_chat_rev = head.get("chat_revision")
            if expected_chat_revision is not None and int(head_chat_rev or 0) != int(expected_chat_revision):
                return False, self.load(code)

            out_chat = document.get("chat") if isinstance(document.get("chat"), dict) else None
            out_chat_rev = _chat_revision_or_none((out_chat or {}).get("chat_revision"))
            # The caller's document is reused (no second full GET) unless the stored chat moved on.
            chat_moved = expected_chat_revision is None and int(head_chat_rev or 0) > int(out_chat_rev or 0)
            looks_complete = isinstance(document, dict) and (
                isinstance(document.get("room"), dict)
                or isinstance(document.get("participants"), dict)
                or "chat" in document
                or "joined_participants" in document
            )
            if looks_complete and not chat_moved:
                current = document
            else:
                current = self.load(code)
                if not isinstance(current, dict):
                    return False, None

            payload = sanitize_shared_room_document(preserve_shared_room_sidecars(document, current))
            row = document_to_row(payload)
            try:
                patch_body = _supabase_write_body(row, patch=True)
            except SharedRoomJsonSerializeError as exc:
                raise ValueError(str(exc)) from exc
            params = {
                "room_code": f"eq.{code}",
                "revision": f"eq.{current_rev}",
                # Only the tiny key comes back, so the write can tell "matched" from "matched nothing".
                "select": "room_code",
            }
            params[_CHAT_REV_FILTER] = "is.null" if head_chat_rev is None else f"eq.{int(head_chat_rev)}"
            try:
                rows = _request(
                    "PATCH",
                    _TABLE,
                    params=params,
                    json_body=patch_body,
                    prefer="return=representation",
                )
            except (SharedRoomSupabaseError, RuntimeError):
                refreshed = self.load(code)
                return False, refreshed

            if isinstance(rows, list) and rows:
                return True, payload
            # Matched no row: someone wrote in between. A chat writer re-applies its change itself;
            # board writers retry here against the new head (a revision change still ends in a conflict).
            if expected_chat_revision is not None:
                return False, self.load(code)
        refreshed = self.load(code)
        return False, refreshed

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
