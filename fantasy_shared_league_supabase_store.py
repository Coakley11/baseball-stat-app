"""Supabase backend for cross-account shared league documents."""

from __future__ import annotations

import copy
from datetime import datetime, timezone
from typing import Any

from fantasy_shared_league_store import SharedLeagueStore

_TABLE = "baseball_shared_leagues"


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _request(method: str, path: str, **kwargs: Any) -> Any:
    from suite_storage_supabase import _invalidate_read_cache_for_table, _request as supabase_request

    try:
        result = supabase_request(method, path, **kwargs)
    except RuntimeError as exc:
        raise RuntimeError(str(exc)) from exc
    if method.upper() != "GET":
        _invalidate_read_cache_for_table(_TABLE)
        try:
            from fantasy_shared_league_authz import clear_checked_load_cache

            clear_checked_load_cache()
        except ImportError:
            pass
    return result


def document_to_row(document: dict[str, Any], *, created: bool = False) -> dict[str, Any]:
    doc = copy.deepcopy(document)
    league_id = str(doc.get("league_id") or "").strip()
    now = _utc_now_iso()
    row = {
        "league_id": league_id,
        "draft_fingerprint": str(doc.get("draft_fingerprint") or "").strip(),
        "shared_league_json": doc,
        "revision": int(doc.get("revision") or 1),
        "updated_at": now,  # O1: every write stamps its own time (the loaded copy's old time was written back)
    }
    if created:
        row["created_at"] = str(doc.get("created_at") or now)
    return row


def row_to_document(row: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(row, dict):
        return None
    raw = row.get("shared_league_json")
    if not isinstance(raw, dict):
        return None
    doc = copy.deepcopy(raw)
    doc["league_id"] = str(row.get("league_id") or doc.get("league_id") or "").strip()
    doc["draft_fingerprint"] = str(row.get("draft_fingerprint") or doc.get("draft_fingerprint") or "").strip()
    doc["revision"] = int(row.get("revision") or doc.get("revision") or 1)
    doc["updated_at"] = str(row.get("updated_at") or doc.get("updated_at") or "")
    doc.setdefault("schema_version", 1)
    return doc


class SupabaseSharedLeagueStore:
    def exists(self, league_id: str, *, fresh: bool = False) -> bool:
        """``fresh``: skip the session read cache — only for "has it been created yet?" (creation, the room watch)."""
        lid = str(league_id or "").strip()
        if not lid:
            return False
        try:
            rows = _request(
                "GET",
                _TABLE,
                params={"select": "league_id", "league_id": f"eq.{lid}", "limit": "1"},
                prefer="return=representation",
                use_cache=not fresh,  # "does it exist yet?" must not be answered by a copy from before it did
            )
        except RuntimeError:
            return False
        return isinstance(rows, list) and bool(rows)

    def load(self, league_id: str) -> dict[str, Any] | None:
        lid = str(league_id or "").strip()
        if not lid:
            return None
        try:
            rows = _request(
                "GET",
                _TABLE,
                params={"select": "*", "league_id": f"eq.{lid}", "limit": "1"},
                prefer="return=representation",
            )
        except RuntimeError:
            return None
        if not isinstance(rows, list) or not rows:
            return None
        return row_to_document(rows[0])

    def load_checked(self, league_id: str, *, fresh: bool = False) -> tuple[str, dict[str, Any] | None]:
        """Like load(), but a failed request is "error", not "missing" (authorization needs it).
        ``fresh`` skips the session read cache: only the create-only path needs it. Every other caller (the
        library's visibility pass reads every league on each run) keeps the cache."""
        lid = str(league_id or "").strip()
        if not lid:
            return "missing", None
        try:
            from suite_storage_supabase import get_cloud_config

            if get_cloud_config() is None:
                return "missing", None  # no cloud store configured: there are no Shared Leagues
        except Exception:
            return "error", None
        try:
            rows = _request(
                "GET",
                _TABLE,
                params={"select": "*", "league_id": f"eq.{lid}", "limit": "1"},
                prefer="return=representation",
                use_cache=not fresh,
            )
        except Exception:
            return "error", None
        if not isinstance(rows, list):
            return "error", None
        if not rows:
            return "missing", None
        return "found", row_to_document(rows[0])

    def load_checked_many(self, league_ids: list[str]) -> dict[str, dict[str, Any] | None] | None:
        """One request for several leagues: {league id: document, or None when the league does not exist}. Returns
        None when the request failed (nothing is then known about any league)."""
        ids = [str(i or "").strip() for i in league_ids if str(i or "").strip()]
        if not ids:
            return {}
        try:
            from suite_storage_supabase import get_cloud_config

            if get_cloud_config() is None:
                return None
        except Exception:
            return None
        quoted = ",".join('"' + i.replace('"', "") + '"' for i in ids)
        try:
            rows = _request(
                "GET",
                _TABLE,
                params={"select": "*", "league_id": f"in.({quoted})", "limit": str(len(ids) + 5)},
                prefer="return=representation",
            )
        except Exception:
            return None
        if not isinstance(rows, list):
            return None
        out: dict[str, dict[str, Any] | None] = {i: None for i in ids}
        for row in rows:
            doc = row_to_document(row if isinstance(row, dict) else None)
            if isinstance(doc, dict) and doc.get("league_id") in out:
                out[str(doc["league_id"])] = doc
        return out

    def insert_if_absent(self, document: dict[str, Any]) -> tuple[bool, dict[str, Any] | None]:
        """Create only: a plain insert. league_id is the table's primary key, so when another request created the
        league first the database refuses this one (409) and nothing is written."""
        league_id = str(document.get("league_id") or "").strip()
        if not league_id:
            raise ValueError("shared league document missing league_id")
        try:
            _request("POST", _TABLE, json_body=document_to_row(document, created=True), prefer="return=representation")
        except RuntimeError as exc:
            if "(409)" in str(exc) or "23505" in str(exc):
                return False, self.load(league_id)
            raise
        saved = self.load(league_id)
        return True, saved if isinstance(saved, dict) else document

    def save(self, document: dict[str, Any]) -> dict[str, Any]:
        league_id = str(document.get("league_id") or "").strip()
        if not league_id:
            raise ValueError("shared league document missing league_id")
        existing = self.load(league_id)
        row = document_to_row(document, created=existing is None)
        if existing is None:
            rows = _request("POST", _TABLE, json_body=row, prefer="return=representation")
        else:
            patch = {
                "draft_fingerprint": row["draft_fingerprint"],
                "shared_league_json": row["shared_league_json"],
                "revision": row["revision"],
                "updated_at": row["updated_at"],
            }
            rows = _request(
                "PATCH",
                _TABLE,
                params={"league_id": f"eq.{league_id}"},
                json_body=patch,
                prefer="return=representation",
            )
        del rows
        saved = self.load(league_id)
        return saved if isinstance(saved, dict) else row["shared_league_json"]

    def save_if_revision(
        self,
        document: dict[str, Any],
        *,
        expected_revision: int | None,
    ) -> tuple[bool, dict[str, Any] | None]:
        """Atomic compare-and-swap: one PATCH that matches only while the stored revision is still
        ``expected_revision`` (security review 2026-11-05, findings 2 and 8). An empty result means
        another write got there first; nothing was changed and the current document is returned."""
        league_id = str(document.get("league_id") or "").strip()
        if not league_id:
            raise ValueError("shared league document missing league_id")
        if expected_revision is None:
            return True, self.save(document)
        row = document_to_row(document)
        rows = _request(
            "PATCH",
            _TABLE,
            params={"league_id": f"eq.{league_id}", "revision": f"eq.{int(expected_revision)}"},
            json_body={
                "draft_fingerprint": row["draft_fingerprint"],
                "shared_league_json": row["shared_league_json"],
                "revision": row["revision"],
                "updated_at": row["updated_at"],
            },
            prefer="return=representation",
        )
        if isinstance(rows, list) and rows and isinstance(rows[0], dict):
            return True, row_to_document(rows[0]) or row["shared_league_json"]
        return False, self.load(league_id)

    def list_documents(self) -> list[dict[str, Any]]:
        try:
            rows = _request(
                "GET",
                _TABLE,
                params={"select": "shared_league_json", "limit": "200"},
                prefer="return=representation",
            )
        except RuntimeError:
            return []
        docs: list[dict[str, Any]] = []
        if not isinstance(rows, list):
            return docs
        for row in rows:
            doc = row_to_document(row if isinstance(row, dict) else None)
            if isinstance(doc, dict):
                docs.append(doc)
        return docs


_SUPABASE_STORE: SupabaseSharedLeagueStore | None = None


def get_supabase_shared_league_store() -> SupabaseSharedLeagueStore:
    global _SUPABASE_STORE
    if _SUPABASE_STORE is None:
        _SUPABASE_STORE = SupabaseSharedLeagueStore()
    return _SUPABASE_STORE
