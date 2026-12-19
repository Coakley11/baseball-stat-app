"""Storage for the permanent League Discussion Room (assignment Part 9).

One row per message, keyed by the canonical shared league id, separate from Live Draft rooms and from
the league document (which is overwritten wholesale by some pushes, audit 2026-11-30). Reads are
incremental (``after_seq``) and private visibility is applied inside the store query, so a viewer's
request never returns someone else's private messages. This module trusts its caller for identity;
``league_discussion`` decides membership and who the viewer is before calling it.

Backends:
* ``SupabaseLeagueDiscussionStore`` — tables from supabase/qa_only/20261130_baseball_league_discussion_QA_ONLY.sql
  (service_role only, like the shared draft tables);
* ``LocalFileLeagueDiscussionStore`` — dev/tests: one JSON file per league under data/league_discussion/,
  writes under the same cross-process lock as the local shared rooms.
"""

from __future__ import annotations

import json
import os
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

MESSAGES_TABLE = "baseball_league_messages"
PRESENCE_TABLE = "baseball_league_presence"
MAX_BODY = 1000
FETCH_LIMIT = 200
DATA_DIR = Path(__file__).resolve().parent / "data" / "league_discussion"
_ID_RE = re.compile(r"[^A-Za-z0-9:_\-.@]")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _clean_id(value: Any) -> str:
    return _ID_RE.sub("", str(value or "").strip())[:200]


def new_message(*, league_id: str, sender_id: str, sender_name: str, sender_team: str, body: str,
                recipient_id: str = "", kind: str = "message", client_message_id: str = "",
                reply_to: str = "") -> dict[str, Any]:
    # Rule events carry a small JSON body; keep it as written (whitespace inside JSON is harmless).
    text = str(body or "").strip()[:MAX_BODY] if kind == "rule" else " ".join(str(body or "").split())[:MAX_BODY]
    return {
        "league_id": _clean_id(league_id),
        "message_id": uuid.uuid4().hex[:16],
        "client_message_id": _clean_id(client_message_id) or uuid.uuid4().hex,
        "sender_id": _clean_id(sender_id),
        "sender_name": str(sender_name or "")[:80],
        "sender_team": str(sender_team or "")[:80],
        "recipient_id": _clean_id(recipient_id) or None,
        "visibility": "private" if recipient_id else "public",
        "kind": kind if kind in ("message", "announcement", "rule") else "message",
        "body": text,
        "reply_to": _clean_id(reply_to) or None,
    }


def visible_to(message: dict[str, Any], viewer_ids: list[str]) -> bool:
    if message.get("deleted_at"):
        return False
    if str(message.get("visibility") or "public") != "private":
        return True
    ids = {i for i in viewer_ids if i}
    return str(message.get("sender_id") or "") in ids or str(message.get("recipient_id") or "") in ids


@runtime_checkable
class LeagueDiscussionStore(Protocol):
    def append(self, message: dict[str, Any]) -> dict[str, Any]: ...

    def fetch(self, league_id: str, viewer_ids: list[str], *, after_seq: int = 0,
              limit: int = FETCH_LIMIT) -> list[dict[str, Any]]: ...

    def delete(self, league_id: str, message_id: str, *, deleted_by: str) -> bool: ...

    def touch_presence(self, league_id: str, member_id: str, *, display_name: str, team: str) -> None: ...

    def presence(self, league_id: str) -> list[dict[str, Any]]: ...


class LocalFileLeagueDiscussionStore:
    def __init__(self, root: Path | None = None) -> None:
        self.root = root or DATA_DIR

    def _path(self, league_id: str) -> Path:
        safe = re.sub(r"[^A-Za-z0-9_-]", "_", _clean_id(league_id))[:120] or "unknown"
        return self.root / f"{safe}.json"

    def _read(self, league_id: str) -> dict[str, Any]:
        path = self._path(league_id)
        if not path.is_file():
            return {"messages": [], "presence": {}, "next_seq": 1}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {"messages": [], "presence": {}, "next_seq": 1}
        return data if isinstance(data, dict) else {"messages": [], "presence": {}, "next_seq": 1}

    def _write(self, league_id: str, data: dict[str, Any]) -> None:
        path = self._path(league_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(f".{os.getpid()}.tmp")
        tmp.write_text(json.dumps(data, indent=1, sort_keys=True), encoding="utf-8")
        os.replace(tmp, path)

    def _locked(self, league_id: str):
        from draft_room_shared_state import _room_write_lock

        return _room_write_lock(self._path(league_id))

    def append(self, message: dict[str, Any]) -> dict[str, Any]:
        league_id = message["league_id"]
        with self._locked(league_id):
            data = self._read(league_id)
            for existing in data["messages"]:  # a retried send is stored once
                if (existing.get("sender_id") == message["sender_id"]
                        and existing.get("client_message_id") == message["client_message_id"]):
                    return dict(existing)
            row = dict(message, seq=int(data.get("next_seq") or 1), created_at=_now_iso(), deleted_at=None)
            data["messages"].append(row)
            data["next_seq"] = row["seq"] + 1
            self._write(league_id, data)
            return dict(row)

    def fetch(self, league_id: str, viewer_ids: list[str], *, after_seq: int = 0,
              limit: int = FETCH_LIMIT) -> list[dict[str, Any]]:
        rows = [m for m in self._read(league_id)["messages"]
                if int(m.get("seq") or 0) > int(after_seq) and visible_to(m, viewer_ids)]
        return [dict(m) for m in rows[: max(1, int(limit))]]

    def delete(self, league_id: str, message_id: str, *, deleted_by: str) -> bool:
        with self._locked(league_id):
            data = self._read(league_id)
            for m in data["messages"]:
                if m.get("message_id") == message_id and not m.get("deleted_at"):
                    m["deleted_at"], m["deleted_by"] = _now_iso(), deleted_by
                    self._write(league_id, data)
                    return True
        return False

    def touch_presence(self, league_id: str, member_id: str, *, display_name: str, team: str) -> None:
        with self._locked(league_id):
            data = self._read(league_id)
            data.setdefault("presence", {})[member_id] = {"member_id": member_id, "display_name": display_name,
                                                         "team": team, "last_seen_at": _now_iso()}
            self._write(league_id, data)

    def presence(self, league_id: str) -> list[dict[str, Any]]:
        return [dict(v) for v in (self._read(league_id).get("presence") or {}).values()]


class SupabaseLeagueDiscussionStore:
    """PostgREST over the service-role key (as every shared-draft table). Visibility is in the query."""

    def _request(self, *args: Any, **kwargs: Any) -> Any:
        from suite_storage_supabase import _request

        return _request(*args, **kwargs)

    def append(self, message: dict[str, Any]) -> dict[str, Any]:
        rows = self._request(
            "POST", MESSAGES_TABLE, json_body=message,
            params={"on_conflict": "league_id,sender_id,client_message_id"},
            prefer="return=representation,resolution=ignore-duplicates",
        )
        if isinstance(rows, list) and rows:
            return dict(rows[0])
        # Duplicate (a retried send): hand back the stored row.
        found = self._request("GET", MESSAGES_TABLE, params={
            "league_id": f"eq.{message['league_id']}", "sender_id": f"eq.{message['sender_id']}",
            "client_message_id": f"eq.{message['client_message_id']}", "limit": "1"},
            prefer="return=representation", use_cache=False)
        if isinstance(found, list) and found:
            return dict(found[0])
        raise RuntimeError("League message was not stored.")

    def fetch(self, league_id: str, viewer_ids: list[str], *, after_seq: int = 0,
              limit: int = FETCH_LIMIT) -> list[dict[str, Any]]:
        ids = [i for i in (_clean_id(v) for v in viewer_ids) if i]
        visibility = ["visibility.eq.public"]
        for i in ids:  # quoted: account ids can hold ":" and "." (PostgREST reserved characters)
            visibility += [f'sender_id.eq."{i}"', f'recipient_id.eq."{i}"']
        rows = self._request("GET", MESSAGES_TABLE, params={
            "league_id": f"eq.{_clean_id(league_id)}",
            "seq": f"gt.{int(after_seq)}",
            "deleted_at": "is.null",
            "or": "(" + ",".join(visibility) + ")",
            "order": "seq.asc",
            "limit": str(max(1, min(int(limit), FETCH_LIMIT))),
        }, prefer="return=representation", use_cache=False)
        return [dict(r) for r in rows] if isinstance(rows, list) else []

    def delete(self, league_id: str, message_id: str, *, deleted_by: str) -> bool:
        rows = self._request("PATCH", MESSAGES_TABLE, params={
            "league_id": f"eq.{_clean_id(league_id)}", "message_id": f"eq.{_clean_id(message_id)}",
            "deleted_at": "is.null", "select": "seq"},
            json_body={"deleted_at": _now_iso(), "deleted_by": _clean_id(deleted_by)},
            prefer="return=representation")
        return isinstance(rows, list) and bool(rows)

    def touch_presence(self, league_id: str, member_id: str, *, display_name: str, team: str) -> None:
        self._request("POST", PRESENCE_TABLE, params={"on_conflict": "league_id,member_id"},
                      json_body={"league_id": _clean_id(league_id), "member_id": _clean_id(member_id),
                                 "display_name": display_name[:80], "team": team[:80], "last_seen_at": _now_iso()},
                      prefer="return=minimal,resolution=merge-duplicates")

    def presence(self, league_id: str) -> list[dict[str, Any]]:
        rows = self._request("GET", PRESENCE_TABLE, params={"league_id": f"eq.{_clean_id(league_id)}"},
                             prefer="return=representation", use_cache=False)
        return [dict(r) for r in rows] if isinstance(rows, list) else []


def get_league_discussion_store() -> LeagueDiscussionStore:
    """The league database whenever the app has cloud storage configured (the hosted app always does).

    The local file store is used only with no cloud storage at all (local development) or when
    ``BASEBALL_LEAGUE_DISCUSSION_STORE=local`` is set; ``store_mode`` lets the room say so on screen.
    A failing database is never replaced by local storage: its errors reach the caller."""
    if os.environ.get("BASEBALL_LEAGUE_DISCUSSION_STORE", "").strip().lower() == "local":
        return LocalFileLeagueDiscussionStore()
    try:
        from suite_storage_config import cloud_storage_enabled

        if cloud_storage_enabled():
            return SupabaseLeagueDiscussionStore()
    except ImportError:
        pass
    return LocalFileLeagueDiscussionStore()


def store_mode(store: Any) -> str:
    return "league database" if isinstance(store, SupabaseLeagueDiscussionStore) else "this device only"


def league_discussion_enabled() -> bool:
    """Whether the League Discussion Room is offered at all.

    Its messages live in a table that is installed only where the owner has approved the database change,
    so with cloud storage configured the room stays hidden until ``BASEBALL_LEAGUE_DISCUSSION_ENABLED`` is set
    (an environment variable or an app secret). Without cloud storage (local development) the room uses its
    local file store and is always available. Nothing of drafting, leagues or invitations depends on it."""
    if os.environ.get("BASEBALL_LEAGUE_DISCUSSION_STORE", "").strip().lower() == "local":
        return True
    try:
        from suite_storage_config import cloud_storage_enabled

        if not cloud_storage_enabled():
            return True
    except ImportError:
        return True
    raw = os.environ.get("BASEBALL_LEAGUE_DISCUSSION_ENABLED", "")
    if not raw:
        try:
            import streamlit as st  # noqa: WPS433

            raw = str(st.secrets.get("BASEBALL_LEAGUE_DISCUSSION_ENABLED", "") or "")
        except Exception:
            raw = ""
    return raw.strip().lower() in {"1", "true", "yes", "on"}
