"""Cross-account shared league document — rosters, ownership, trade proposals."""

from __future__ import annotations

import copy
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Protocol, runtime_checkable

from fantasy_league_identity import compute_draft_fingerprint, resolve_canonical_league_id

WORKFLOW_KEY_TRADE_PROPOSALS = "trade_proposals"
WORKFLOW_KEY_LEAGUE_INVITES = "league_invites"
WORKFLOW_KEY_LEAGUE_ACTIVITY = "league_activity"

DATA_DIR = Path(__file__).resolve().parent / "data" / "shared_leagues"

import threading as _threading

_LOCAL_CAS_LOCK = _threading.RLock()


class SharedLeagueAlreadyExists(RuntimeError):
    """Creating a league whose id is already stored. Creation never writes over an existing league: its official
    rosters, trades, ownership, settings and commissioner stay as stored (owner requirement 2026-12-11)."""

    def __init__(self, league_id: str) -> None:
        super().__init__(f"Shared League {league_id} already exists")
        self.league_id = league_id


class SharedLeagueCreateUnverified(RuntimeError):
    """Could not read the store to confirm the league does not exist yet: nothing is written."""


class SharedLeagueConflict(RuntimeError):
    """Another write changed this Shared League first; nothing was saved (compare-and-swap)."""


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def shared_league_document_from_context(
    context: dict[str, Any],
    *,
    revision: int = 1,
    existing: dict[str, Any] | None = None,
    session: dict[str, Any] | None = None,
) -> dict[str, Any]:
    context = copy.deepcopy(context)
    league_id = resolve_canonical_league_id(context)
    fp = compute_draft_fingerprint(context)
    workflow = context.get("workflow") or {}
    proposals = workflow.get(WORKFLOW_KEY_TRADE_PROPOSALS) or []
    if not isinstance(proposals, list):
        proposals = []
    invites = workflow.get(WORKFLOW_KEY_LEAGUE_INVITES) or []
    if not isinstance(invites, list):
        invites = []
    activity = workflow.get(WORKFLOW_KEY_LEAGUE_ACTIVITY) or []
    if not isinstance(activity, list):
        activity = []
    ownership = context.get("team_ownership")
    if not isinstance(ownership, dict):
        meta = context.get("metadata") or {}
        ownership = meta.get("team_ownership") or {}
    meta = context.get("metadata") or {}
    try:
        from draft_archive_state import DRAFT_TYPE_IMPORTED, DRAFT_TYPE_LIVE
        from fantasy_league_context import resolve_archive_draft_type_with_reason

        draft_type, _, _ = resolve_archive_draft_type_with_reason(
            context=context,
            shared_doc=existing if isinstance(existing, dict) else None,
            session=session,
        )
        existing_type = None
        if isinstance(existing, dict):
            existing_type, _, _ = resolve_archive_draft_type_with_reason(
                shared_doc=existing,
                session=session,
            )
        if existing_type == DRAFT_TYPE_LIVE and draft_type == DRAFT_TYPE_IMPORTED:
            draft_type = existing_type
    except ImportError:
        draft_type = str(context.get("source") or meta.get("source_draft_type") or "").strip()
        DRAFT_TYPE_LIVE = "live_draft_room"
        DRAFT_TYPE_IMPORTED = "imported_draft"
    creation_origin = str(meta.get("creation_origin") or "").strip()
    existing_meta = dict((existing or {}).get("metadata") or {}) if isinstance(existing, dict) else {}
    preexisting_created_from = str(
        meta.get("created_from")
        or (existing or {}).get("created_from")
        or existing_meta.get("created_from")
        or ""
    ).strip()
    # Never let a poisoned import resolve wipe Live Draft provenance on push.
    if preexisting_created_from == "live_draft" or str(
        (existing or {}).get("source_room_code") or existing_meta.get("source_room_code") or meta.get("source_room_code") or ""
    ).strip():
        draft_type = DRAFT_TYPE_LIVE
    if draft_type == DRAFT_TYPE_LIVE:
        created_from = "live_draft"
        source = "live_draft_room"
        source_draft_type = "live_draft_room"
        try:
            from fantasy_league_context import CREATION_ORIGIN_LIVE_DRAFT_ROOM, CREATION_ORIGIN_VALIDATED_IMPORT

            if not creation_origin or creation_origin == CREATION_ORIGIN_VALIDATED_IMPORT:
                creation_origin = CREATION_ORIGIN_LIVE_DRAFT_ROOM
        except ImportError:
            if not creation_origin or creation_origin == "validated_import":
                creation_origin = "live_draft_room"
    elif draft_type == DRAFT_TYPE_IMPORTED:
        created_from = str(meta.get("created_from") or "imported_draft").strip() or "imported_draft"
        source = "imported_draft"
        source_draft_type = "imported_draft"
        if not creation_origin:
            try:
                from fantasy_league_context import CREATION_ORIGIN_VALIDATED_IMPORT

                creation_origin = CREATION_ORIGIN_VALIDATED_IMPORT
            except ImportError:
                creation_origin = "validated_import"
    else:
        source = str(context.get("source") or meta.get("source") or "").strip()
        created_from = str(meta.get("created_from") or "").strip()
        source_draft_type = str(meta.get("source_draft_type") or source or "").strip()
    room_code = str(
        meta.get("source_room_code")
        or existing_meta.get("source_room_code")
        or (existing or {}).get("source_room_code")
        or ""
    ).strip()
    draft_results = (
        meta.get("draft_results")
        or context.get("draft_results")
        or existing_meta.get("draft_results")
        or (existing or {}).get("draft_results")
    )
    metadata_out = {
        "created_from": created_from,
        "source_draft_type": source_draft_type,
        "source": source,
    }
    if creation_origin:
        metadata_out["creation_origin"] = creation_origin
    if room_code:
        metadata_out["source_room_code"] = room_code
    if isinstance(draft_results, list) and draft_results:
        metadata_out["draft_results"] = copy.deepcopy(draft_results)
    document = {
        "schema_version": 1,
        "league_id": league_id,
        "draft_fingerprint": fp,
        "draft_id": str((context.get("metadata") or {}).get("source_draft_id") or "").strip(),
        "league_name": str(context.get("league_name") or context.get("display_name") or "").strip(),
        "commissioner_user_id": str(meta.get("commissioner_user_id") or "").strip(),
        "revision": int(revision or 1),
        "updated_at": _utc_now_iso(),
        "created_from": created_from,
        "source_draft_type": source_draft_type,
        "source": source,
        "creation_origin": creation_origin,
        "metadata": metadata_out,
        "league_rosters": copy.deepcopy(context.get("league_rosters") or {}),
        "roster_settings": copy.deepcopy(context.get("roster_settings") or {}),
        "team_ownership": copy.deepcopy(ownership if isinstance(ownership, dict) else {}),
        "trade_proposals": copy.deepcopy(proposals),
        "league_invites": copy.deepcopy(invites),
        "league_activity": copy.deepcopy(activity),
    }
    try:
        from league_official_settings import shared_fields

        document.update(shared_fields(context))  # official league settings + history (commissioner's)
    except ImportError:
        pass
    if room_code:
        document["source_room_code"] = room_code
    if isinstance(draft_results, list) and draft_results:
        document["draft_results"] = copy.deepcopy(draft_results)
    return document


@runtime_checkable
class SharedLeagueStore(Protocol):
    def exists(self, league_id: str) -> bool: ...

    def load(self, league_id: str) -> dict[str, Any] | None: ...

    def save(self, document: dict[str, Any]) -> dict[str, Any]: ...

    def save_if_revision(
        self,
        document: dict[str, Any],
        *,
        expected_revision: int | None,
    ) -> tuple[bool, dict[str, Any] | None]: ...

    def list_documents(self) -> list[dict[str, Any]]: ...

    def insert_if_absent(self, document: dict[str, Any]) -> tuple[bool, dict[str, Any] | None]: ...


class LocalFileSharedLeagueStore:
    """Dev/test backend — one JSON file per canonical league_id."""

    def __init__(self, root: Path | None = None) -> None:
        self.root = root or DATA_DIR

    def _path(self, league_id: str) -> Path:
        safe = str(league_id or "").strip().replace(":", "_").replace("/", "_")
        return self.root / f"{safe}.json"

    def exists(self, league_id: str, *, fresh: bool = False) -> bool:
        return self._path(league_id).is_file()

    def load_checked(self, league_id: str, *, fresh: bool = False) -> tuple[str, dict[str, Any] | None]:
        path = self._path(league_id)
        if not path.is_file():
            return "missing", None
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return "error", None
        return ("found", raw) if isinstance(raw, dict) else ("error", None)

    def load(self, league_id: str) -> dict[str, Any] | None:
        path = self._path(league_id)
        if not path.is_file():
            return None
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        return raw if isinstance(raw, dict) else None

    def save(self, document: dict[str, Any]) -> dict[str, Any]:
        league_id = str(document.get("league_id") or "").strip()
        if not league_id:
            raise ValueError("shared league document missing league_id")
        self.root.mkdir(parents=True, exist_ok=True)
        out = copy.deepcopy(document)
        out["updated_at"] = _utc_now_iso()
        self._path(league_id).write_text(json.dumps(out, indent=2), encoding="utf-8")
        return out

    def insert_if_absent(self, document: dict[str, Any]) -> tuple[bool, dict[str, Any] | None]:
        """Create only: (True, saved) when no league had this id, else (False, the stored league), nothing written."""
        league_id = str(document.get("league_id") or "").strip()
        with _LOCAL_CAS_LOCK:
            if self._path(league_id).is_file():
                return False, self.load(league_id)
            return True, self.save(document)

    def save_if_revision(
        self,
        document: dict[str, Any],
        *,
        expected_revision: int | None,
    ) -> tuple[bool, dict[str, Any] | None]:
        """Compare-and-swap: the check and the write happen under one lock (this process)."""
        league_id = str(document.get("league_id") or "").strip()
        with _LOCAL_CAS_LOCK:
            existing = self.load(league_id)
            if expected_revision is not None:
                current = int(existing.get("revision") or 0) if isinstance(existing, dict) else None
                if current is None or current != int(expected_revision):
                    return False, existing
            saved = self.save(document)
        return True, saved

    def list_documents(self) -> list[dict[str, Any]]:
        if not self.root.is_dir():
            return []
        docs: list[dict[str, Any]] = []
        for path in sorted(self.root.glob("*.json")):
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if isinstance(raw, dict):
                docs.append(raw)
        return docs


_SHARED_STORE: SharedLeagueStore | None = None


def _anonymous_guest() -> bool:
    """Shared leagues belong to signed-in accounts: a signed-out guest neither reads nor writes them."""
    try:
        from suite_auth import is_anonymous_guest

        return bool(is_anonymous_guest())
    except ImportError:
        return False


def get_shared_league_store() -> SharedLeagueStore:
    global _SHARED_STORE
    if _SHARED_STORE is not None:
        return _SHARED_STORE
    try:
        from fantasy_shared_league_supabase_store import get_supabase_shared_league_store

        store = get_supabase_shared_league_store()
        _SHARED_STORE = store
        return store
    except Exception:
        _SHARED_STORE = LocalFileSharedLeagueStore()
        return _SHARED_STORE


def set_shared_league_store(store: SharedLeagueStore | None) -> None:
    global _SHARED_STORE
    _SHARED_STORE = store
    invalidate_shared_league_doc_cache()


_SHARED_DOC_SOFT_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_SHARED_DOC_CACHE_TTL_S = 12.0


def invalidate_shared_league_doc_cache(league_id: str = "") -> None:
    """Drop soft-cached shared docs (call after writes / auth switches), and the authorization
    caches derived from them (stored commissioner, copy decisions)."""
    lid = str(league_id or "").strip()
    try:
        from fantasy_shared_league_authz import clear_league_copy_decisions, clear_stored_commissioner_cache

        if lid:
            clear_stored_commissioner_cache(lid)
        else:
            clear_league_copy_decisions()
    except ImportError:
        pass
    if lid:
        _SHARED_DOC_SOFT_CACHE.pop(lid, None)
        return
    _SHARED_DOC_SOFT_CACHE.clear()


def load_shared_league(league_id: str, *, store: SharedLeagueStore | None = None) -> dict[str, Any] | None:
    import copy
    import time

    lid = str(league_id or "").strip()
    if not lid or _anonymous_guest():
        return None
    # Soft-cache only the default store path — explicit store overrides skip cache.
    if store is None:
        hit = _SHARED_DOC_SOFT_CACHE.get(lid)
        if hit is not None and (time.monotonic() - hit[0]) < _SHARED_DOC_CACHE_TTL_S:
            return copy.deepcopy(hit[1]) if _reader_may_see(hit[1]) else None
    backend = store or get_shared_league_store()
    doc = backend.load(lid)
    if isinstance(doc, dict) and store is None:
        _SHARED_DOC_SOFT_CACHE[lid] = (time.monotonic(), copy.deepcopy(doc))
    return doc if _reader_may_see(doc) else None


def _reader_may_see(document: dict[str, Any] | None) -> bool:
    """In a user request, a Shared League is returned only to a verified signed-in member or
    invitee (never with sign-in off). Scripts and tests are not user requests (security review
    2026-11-05, finding 6: one rule for every reader instead of a check at each call site)."""
    if not isinstance(document, dict):
        return True
    from fantasy_shared_league_authz import current_session, may_read_league

    live = current_session()
    return live is None or may_read_league(live, document)


def list_shared_league_documents(*, store: SharedLeagueStore | None = None) -> list[dict[str, Any]]:
    backend = store or get_shared_league_store()
    try:
        return list(backend.list_documents())
    except Exception:
        return []


def save_shared_league(
    document: dict[str, Any],
    *,
    store: SharedLeagueStore | None = None,
    expected_revision: int | None = None,
) -> dict[str, Any]:
    """Write a Shared League document. Raises SharedLeagueWriteRefused (a RuntimeError) when the
    signed-in account may not change this league (fantasy_shared_league_authz).

    ``expected_revision``: the revision the caller read. The write then succeeds only if the stored
    league is still at that revision (atomic compare-and-swap), its revision becomes the next one,
    and SharedLeagueConflict is raised (nothing saved) when another write came first."""
    from fantasy_shared_league_authz import authorize_league_write, current_session

    backend = store or get_shared_league_store()
    league_id = str((document or {}).get("league_id") or "").strip()
    session = current_session()
    existing = backend.load(league_id) if league_id else None
    if expected_revision is not None:
        document = copy.deepcopy(document)
        document["revision"] = int(expected_revision) + 1
        if not isinstance(existing, dict) or int(existing.get("revision") or 0) != int(expected_revision):
            invalidate_shared_league_doc_cache(league_id)
            raise SharedLeagueConflict("shared league changed before this write")
    if session is not None:
        document = authorize_league_write(session, document, existing, store=backend)
    if expected_revision is not None:
        ok, saved = backend.save_if_revision(document, expected_revision=int(expected_revision))
        invalidate_shared_league_doc_cache(league_id)
        if not ok:
            raise SharedLeagueConflict("shared league changed before this write")
        return saved if isinstance(saved, dict) else document
    saved = backend.save(document)
    invalidate_shared_league_doc_cache(league_id)
    return saved


def _proposal_sort_key(proposal: dict[str, Any]) -> str:
    return str(proposal.get("updated_at") or proposal.get("created_at") or "")


def _proposal_status_rank(status: str) -> int:
    terminal = {
        "accepted": 5,
        "declined": 5,
        "canceled": 5,
        "countered": 5,
        "expired": 5,
        "stale": 5,
        "pending": 1,
    }
    return terminal.get(str(status or "").strip(), 0)


def _merge_single_proposal(existing: dict[str, Any], incoming: dict[str, Any]) -> dict[str, Any]:
    existing_rank = _proposal_status_rank(str(existing.get("status") or ""))
    incoming_rank = _proposal_status_rank(str(incoming.get("status") or ""))
    if incoming_rank > existing_rank:
        primary, secondary = incoming, existing
    elif existing_rank > incoming_rank:
        primary, secondary = existing, incoming
    elif _proposal_sort_key(incoming) >= _proposal_sort_key(existing):
        primary, secondary = incoming, existing
    else:
        primary, secondary = existing, incoming
    merged = copy.deepcopy(primary)
    for key in (
        "expires_at",
        "accepted_at",
        "declined_at",
        "responded_at",
        "from_user_display",
        "verdict",
        "give_player_ids",
        "receive_player_ids",
    ):
        if not str(merged.get(key) or "").strip() and str(secondary.get(key) or "").strip():
            merged[key] = secondary[key]
    return merged


def _merge_trade_proposals(*sources: list[Any]) -> list[dict[str, Any]]:
    merged: dict[str, dict[str, Any]] = {}
    for proposals in sources:
        if not isinstance(proposals, list):
            continue
        for raw in proposals:
            if not isinstance(raw, dict):
                continue
            pid = str(raw.get("trade_id") or raw.get("proposal_id") or "").strip()
            if not pid:
                continue
            existing = merged.get(pid)
            if existing is None:
                merged[pid] = copy.deepcopy(raw)
            else:
                merged[pid] = _merge_single_proposal(existing, raw)
    return sorted(merged.values(), key=_proposal_sort_key, reverse=True)


def _invite_sort_key(invite: dict[str, Any]) -> str:
    return str(invite.get("responded_at") or invite.get("accepted_at") or invite.get("created_at") or "")


def _invite_status_rank(status: str) -> int:
    return {
        "accepted": 5,
        "declined": 5,
        "revoked": 5,
        "expired": 5,
        "pending": 1,
    }.get(str(status or "").strip(), 0)


def _merge_single_invite(existing: dict[str, Any], incoming: dict[str, Any]) -> dict[str, Any]:
    existing_rank = _invite_status_rank(str(existing.get("status") or ""))
    incoming_rank = _invite_status_rank(str(incoming.get("status") or ""))
    if incoming_rank > existing_rank:
        primary, secondary = incoming, existing
    elif existing_rank > incoming_rank:
        primary, secondary = existing, incoming
    elif _invite_sort_key(incoming) >= _invite_sort_key(existing):
        primary, secondary = incoming, existing
    else:
        primary, secondary = existing, incoming
    merged = copy.deepcopy(primary)
    for key in ("claimed_team", "accepted_at", "responded_at", "invited_by_display"):
        if not str(merged.get(key) or "").strip() and str(secondary.get(key) or "").strip():
            merged[key] = secondary[key]
    return merged


def _merge_league_invites(*sources: list[Any]) -> list[dict[str, Any]]:
    merged: dict[str, dict[str, Any]] = {}
    for invites in sources:
        if not isinstance(invites, list):
            continue
        for raw in invites:
            if not isinstance(raw, dict):
                continue
            iid = str(raw.get("invite_id") or "").strip()
            if not iid:
                continue
            existing = merged.get(iid)
            if existing is None:
                merged[iid] = copy.deepcopy(raw)
            else:
                merged[iid] = _merge_single_invite(existing, raw)
    return sorted(merged.values(), key=_invite_sort_key, reverse=True)


def _activity_sort_key(entry: dict[str, Any]) -> str:
    return str(entry.get("recorded_at") or entry.get("created_at") or "")


def _activity_merge_key(entry: dict[str, Any]) -> str:
    proposal_id = str(entry.get("proposal_id") or "").strip()
    action = str(entry.get("action") or "").strip()
    recorded = str(entry.get("recorded_at") or "").strip()
    if proposal_id and action:
        return f"{proposal_id}::{action}::{recorded}"
    summary = str(entry.get("summary") or "").strip()
    team = str(entry.get("team_name") or "").strip()
    return f"{team}::{action}::{recorded}::{summary}"


def _merge_league_activity(*sources: list[Any]) -> list[dict[str, Any]]:
    merged: dict[str, dict[str, Any]] = {}
    for activities in sources:
        if not isinstance(activities, list):
            continue
        for raw in activities:
            if not isinstance(raw, dict):
                continue
            key = _activity_merge_key(raw)
            if not key.strip(":"):
                continue
            existing = merged.get(key)
            if existing is None or _activity_sort_key(raw) >= _activity_sort_key(existing):
                merged[key] = copy.deepcopy(raw)
    ordered = sorted(merged.values(), key=_activity_sort_key, reverse=True)
    return ordered[:100]


def _merge_team_ownership(
    *sources: dict[str, Any],
    prefer_firm_from: str = "last",
) -> dict[str, dict[str, Any]]:
    """Merge ownership maps team-by-team.

    prefer_firm_from:
      - ``last``: used when pulling shared → local (shared is last arg). Firm shared
        claims beat local firm claims for a different user_id even if local
        ``assigned_at`` is newer.
      - ``first``: used when pushing local → shared (shared existing is first). Firm
        shared claims are not overwritten by a different local firm user_id.
    Timestamp order still applies when neither side is a conflicting firm claim.
    """
    try:
        from fantasy_league_team_ownership import account_user_ids_match, ownership_is_firm_claim
    except ImportError:
        account_user_ids_match = lambda a, b: str(a or "").strip() == str(b or "").strip()  # type: ignore[assignment,misc]
        ownership_is_firm_claim = lambda record: bool(  # type: ignore[assignment,misc]
            isinstance(record, dict) and str(record.get("user_id") or "").strip()
        )

    merged: dict[str, dict[str, Any]] = {}
    for source in sources:
        if not isinstance(source, dict):
            continue
        for team, record in source.items():
            team_name = str(team or "").strip()
            if not team_name or not isinstance(record, dict):
                continue
            existing = merged.get(team_name)
            if existing is None:
                merged[team_name] = copy.deepcopy(record)
                continue

            existing_firm = ownership_is_firm_claim(existing)
            incoming_firm = ownership_is_firm_claim(record)
            existing_uid = str(existing.get("user_id") or "").strip()
            incoming_uid = str(record.get("user_id") or "").strip()
            conflict = (
                existing_firm
                and incoming_firm
                and existing_uid
                and incoming_uid
                and not account_user_ids_match(existing_uid, incoming_uid)
            )
            if conflict:
                if prefer_firm_from == "first":
                    # Keep the earlier (shared) firm claim.
                    continue
                # prefer_firm_from == "last": take incoming (shared on pull).
                merged[team_name] = copy.deepcopy(record)
                continue
            if incoming_firm and not existing_firm:
                merged[team_name] = copy.deepcopy(record)
                continue
            if existing_firm and not incoming_firm:
                continue

            existing_ts = str(existing.get("assigned_at") or "")
            incoming_ts = str(record.get("assigned_at") or "")
            if incoming_ts >= existing_ts:
                merged[team_name] = copy.deepcopy(record)
    return merged


def _roster_content_fingerprint(rosters: Any) -> str:
    if not isinstance(rosters, dict):
        return ""
    payload = {
        team: sorted(
            str(p.get("player_key") or p.get("player_name") or "").strip().lower()
            for p in (entry.get("players") or [])
            if isinstance(p, dict)
            for _ in [0]
            if str(p.get("player_key") or p.get("player_name") or "").strip()
        )
        for team, entry in sorted(rosters.items())
        if isinstance(entry, dict)
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":"))


def merge_shared_into_context(context: dict[str, Any], shared: dict[str, Any]) -> dict[str, Any]:
    """Apply shared league document onto a local league context."""
    out = copy.deepcopy(context)
    shared_revision = int(shared.get("revision") or 0)
    local_revision = int((out.get("metadata") or {}).get("shared_revision") or 0)
    shared_rosters = shared.get("league_rosters")
    local_rosters = out.get("league_rosters") or {}
    shared_fp = _roster_content_fingerprint(shared_rosters)
    local_fp = _roster_content_fingerprint(local_rosters)
    # Shared rosters are the league truth when shared is at least as new as local.
    # Never overwrite a newer local revision with an older soft-cached shared doc
    # just because fingerprints differ.
    if isinstance(shared_rosters, dict) and shared_rosters:
        if shared_revision > local_revision:
            out["league_rosters"] = copy.deepcopy(shared_rosters)
        elif shared_revision == local_revision and shared_fp and shared_fp != local_fp:
            out["league_rosters"] = copy.deepcopy(shared_rosters)
        elif local_revision <= 0 and shared_fp:
            out["league_rosters"] = copy.deepcopy(shared_rosters)
    shared_roster_settings = shared.get("roster_settings")
    local_roster_settings = out.get("roster_settings") or {}
    shared_format = (
        shared_roster_settings.get("lineup_format")
        if isinstance(shared_roster_settings, dict)
        else None
    )
    local_format = (
        local_roster_settings.get("lineup_format")
        if isinstance(local_roster_settings, dict)
        else None
    )
    if isinstance(shared_roster_settings, dict) and shared_roster_settings and shared_format and (
        not local_format or shared_revision >= local_revision
    ):
        merged_settings = dict(local_roster_settings if isinstance(local_roster_settings, dict) else {})
        merged_settings.update(copy.deepcopy(shared_roster_settings))
        out["roster_settings"] = merged_settings
    # D1 (manual acceptance 2026-12-24): the league's starting positions are commissioner-controlled league data. A
    # Live-Draft league keeps them as roster_slots without a Commissioner-Tools lineup format, so they are taken from
    # the shared record whenever it has them and is not older than this copy (a copy without positions always heals).
    shared_slots = dict((shared_roster_settings or {}).get("roster_slots") or {}) if isinstance(shared_roster_settings, dict) else {}
    current = out.get("roster_settings") if isinstance(out.get("roster_settings"), dict) else {}
    local_slots = dict(current.get("roster_slots") or {})
    if any(shared_slots.values()) and (not any(local_slots.values()) or shared_revision >= local_revision):
        merged_settings = dict(current)
        merged_settings["roster_slots"] = shared_slots
        merged_settings["slot_instances"] = copy.deepcopy(list(shared_roster_settings.get("slot_instances") or []))
        out["roster_settings"] = merged_settings
    # O4: the same league carries the same name for every member.
    shared_name = str(shared.get("league_name") or "").strip()
    if shared_name and shared_revision >= local_revision:
        out["league_name"] = shared_name
    try:
        from league_official_settings import apply_shared

        apply_shared(out, shared)  # the commissioner's official settings, by version
    except ImportError:
        pass
    try:
        from league_identity import ACCENT_KEY, PALETTE

        if str(shared.get(ACCENT_KEY) or "").strip().lower() in PALETTE:
            out[ACCENT_KEY] = str(shared[ACCENT_KEY]).strip().lower()  # the league's color, the same for every member
    except ImportError:
        pass
    ownership = _merge_team_ownership(
        get_team_ownership_from_context(out),
        shared.get("team_ownership") or {},
        prefer_firm_from="last",
    )
    out["team_ownership"] = ownership
    meta = dict(out.get("metadata") or {})
    meta["team_ownership"] = copy.deepcopy(ownership)
    meta["shared_revision"] = max(local_revision, shared_revision)
    if "commissioner_user_id" in shared:
        # The stored commissioner is authoritative; a local copy never keeps its own (finding 1).
        meta["commissioner_user_id"] = str(shared.get("commissioner_user_id") or "").strip()
    out["metadata"] = meta
    workflow = dict(out.get("workflow") or {})
    local_proposals = workflow.get(WORKFLOW_KEY_TRADE_PROPOSALS) or []
    merged_proposals = _merge_trade_proposals(
        local_proposals if isinstance(local_proposals, list) else [],
        shared.get("trade_proposals") or [],
    )
    workflow[WORKFLOW_KEY_TRADE_PROPOSALS] = merged_proposals
    local_invites = workflow.get(WORKFLOW_KEY_LEAGUE_INVITES) or []
    merged_invites = _merge_league_invites(
        local_invites if isinstance(local_invites, list) else [],
        shared.get("league_invites") or [],
    )
    workflow[WORKFLOW_KEY_LEAGUE_INVITES] = merged_invites
    local_activity = workflow.get(WORKFLOW_KEY_LEAGUE_ACTIVITY) or []
    merged_activity = _merge_league_activity(
        local_activity if isinstance(local_activity, list) else [],
        shared.get("league_activity") or [],
    )
    workflow[WORKFLOW_KEY_LEAGUE_ACTIVITY] = merged_activity
    if isinstance(shared.get("season_ledger"), dict):
        try:
            from fantasy_season_ledger import LEDGER_KEY, merge_season_ledgers

            merged_ledger = merge_season_ledgers(workflow.get(LEDGER_KEY), shared.get("season_ledger"))
            if merged_ledger:
                workflow[LEDGER_KEY] = merged_ledger
        except ImportError:
            pass
    out["workflow"] = workflow
    try:
        from fantasy_trade_roster_sync import reconcile_accepted_trades_in_context

        out, _changed, _traces = reconcile_accepted_trades_in_context(out)
    except ImportError:
        pass
    return out


def get_team_ownership_from_context(context: dict[str, Any]) -> dict[str, dict[str, Any]]:
    raw = context.get("team_ownership")
    if isinstance(raw, dict):
        return copy.deepcopy(raw)
    meta = context.get("metadata") or {}
    raw = meta.get("team_ownership")
    return copy.deepcopy(raw) if isinstance(raw, dict) else {}


def _claimed_teams_from_ownership(ownership: dict[str, Any] | None) -> set[str]:
    claimed: set[str] = set()
    if not isinstance(ownership, dict):
        return claimed
    try:
        from fantasy_league_team_ownership import ownership_is_firm_claim
    except ImportError:
        ownership_is_firm_claim = lambda record: bool(str((record or {}).get("user_id") or "").strip())  # type: ignore[assignment,misc]
    for team, record in ownership.items():
        team_name = str(team or "").strip()
        if not team_name or not isinstance(record, dict):
            continue
        if ownership_is_firm_claim(record):
            claimed.add(team_name)
    return claimed


def compare_local_and_shared_team_ownership(
    local: dict[str, Any] | None,
    shared: dict[str, Any] | None,
) -> dict[str, Any]:
    """Compare session league context ownership vs canonical shared document."""
    local_map = local if isinstance(local, dict) else {}
    shared_map = shared if isinstance(shared, dict) else {}
    local_claimed = _claimed_teams_from_ownership(local_map)
    shared_claimed = _claimed_teams_from_ownership(shared_map)
    teams_only_in_shared = sorted(shared_claimed - local_claimed)
    teams_only_in_local = sorted(local_claimed - shared_claimed)
    teams_with_different_owner: list[str] = []
    shared_has_newer_ownership = bool(teams_only_in_shared)
    for team in sorted(local_claimed & shared_claimed):
        local_uid = str((local_map.get(team) or {}).get("user_id") or "").strip()
        shared_uid = str((shared_map.get(team) or {}).get("user_id") or "").strip()
        if local_uid and shared_uid:
            try:
                from fantasy_league_team_ownership import account_user_ids_match

                if not account_user_ids_match(local_uid, shared_uid):
                    teams_with_different_owner.append(team)
            except ImportError:
                if local_uid != shared_uid:
                    teams_with_different_owner.append(team)
        local_ts = str((local_map.get(team) or {}).get("assigned_at") or "")
        shared_ts = str((shared_map.get(team) or {}).get("assigned_at") or "")
        if shared_ts > local_ts:
            shared_has_newer_ownership = True
    return {
        "local_claimed_count": len(local_claimed),
        "shared_claimed_count": len(shared_claimed),
        "teams_only_in_shared": teams_only_in_shared,
        "teams_only_in_local": teams_only_in_local,
        "teams_with_different_owner": teams_with_different_owner,
        "shared_has_newer_ownership": shared_has_newer_ownership,
        "local_stale_vs_shared": bool(
            teams_only_in_shared or teams_with_different_owner or shared_has_newer_ownership
        ),
    }


def build_team_ownership_sync_diagnostics(
    context: dict[str, Any] | None,
    *,
    shared_doc: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Local vs canonical shared ownership snapshot for diagnostics."""
    if not isinstance(context, dict):
        return {
            "league_id": "",
            "shared_doc_found": False,
            "local_team_ownership": {},
            "shared_team_ownership": {},
            "comparison": compare_local_and_shared_team_ownership({}, {}),
        }
    league_id = str(resolve_canonical_league_id(context) or "").strip()
    local_ownership = get_team_ownership_from_context(context)
    local_revision = int((context.get("metadata") or {}).get("shared_revision") or 0)
    shared = shared_doc if isinstance(shared_doc, dict) else None
    if shared is None and league_id:
        loaded = load_shared_league(league_id)
        shared = loaded if isinstance(loaded, dict) else None
    shared_ownership = (
        copy.deepcopy(shared.get("team_ownership") or {}) if isinstance(shared, dict) else {}
    )
    shared_revision = int(shared.get("revision") or 0) if isinstance(shared, dict) else 0
    comparison = compare_local_and_shared_team_ownership(local_ownership, shared_ownership)
    if shared_revision > local_revision and not comparison.get("local_stale_vs_shared"):
        comparison = dict(comparison)
        comparison["shared_has_newer_ownership"] = True
        comparison["local_stale_vs_shared"] = True
    return {
        "league_id": league_id or None,
        "league_context_id": str(context.get("league_context_id") or "").strip() or None,
        "shared_doc_found": isinstance(shared, dict),
        "local_shared_revision": local_revision,
        "shared_doc_revision": shared_revision,
        "shared_doc_updated_at": str(shared.get("updated_at") or "") if isinstance(shared, dict) else None,
        "local_team_ownership": local_ownership,
        "shared_team_ownership": shared_ownership,
        "comparison": comparison,
    }


def _may_read_shared(session: Any, shared: dict[str, Any] | None) -> bool:
    from fantasy_shared_league_authz import may_read_league

    try:
        return may_read_league(session, shared)
    except Exception:
        return False


def sync_context_with_shared_store(
    session: dict[str, Any],
    context: dict[str, Any],
    *,
    store: SharedLeagueStore | None = None,
    force: bool = False,
    allow_push: bool = False,
) -> dict[str, Any]:
    """Pull shared ownership/rosters into local context.

    Soft-caches per league+account so Lineup/Trade/Library paint does not
    repeatedly hit the cloud. Pass ``force=True`` after mutations. Cloud push
    is opt-in (``allow_push=True``) — page reads never write back.
    """
    import time

    if _anonymous_guest():
        return context

    from fantasy_league_context import upsert_league_context
    from fantasy_workspace_team_identity import (
        overlay_workspace_team_on_context,
        record_team_identity_trace,
        session_account_identity,
    )

    league_id = resolve_canonical_league_id(context)
    if not league_id:
        return context

    uid = ""
    try:
        uid, *_rest = session_account_identity(session)
        uid = str(uid or "").strip()
    except Exception:
        uid = ""
    soft_key = f"{league_id}|{uid}"
    soft = session.setdefault("_shared_ctx_sync_soft", {})
    if not isinstance(soft, dict):
        soft = {}
        session["_shared_ctx_sync_soft"] = soft
    now = time.monotonic()
    prev = soft.get(soft_key) if isinstance(soft.get(soft_key), dict) else None
    if (
        not force
        and prev
        and (now - float(prev.get("t") or 0)) < _SHARED_DOC_CACHE_TTL_S
        and isinstance(prev.get("shared"), dict)
    ):
        shared_cached = prev["shared"]
        if not _may_read_shared(session, shared_cached):
            return context
        # Still merge ownership/proposals from cached shared doc (no network).
        merged_fast = merge_shared_into_context(context, shared_cached)
        merged_fast = overlay_workspace_team_on_context(
            session,
            merged_fast,
            shared_doc=shared_cached,
            trace_phase="sync_context_with_shared_store_soft",
            record_trace=False,
        )
        if isinstance(merged_fast, dict):
            return upsert_league_context(session, merged_fast, mark_persist_authoritative=False)
        return context

    shared = load_shared_league(league_id, store=store)
    if not isinstance(shared, dict):
        return context
    if not _may_read_shared(session, shared):
        # Not this account's league: no fresh league data, and the stored copy is returned as is
        # (not merged, not rewritten, not deleted).
        return context
    pre_merge_team = str(context.get("my_team_name") or "").strip()
    merged = merge_shared_into_context(context, shared)
    pre_roster_fp = _roster_content_fingerprint(context.get("league_rosters"))
    post_roster_fp = _roster_content_fingerprint(merged.get("league_rosters"))
    roster_changed = pre_roster_fp != post_roster_fp
    merged = overlay_workspace_team_on_context(
        session,
        merged,
        shared_doc=shared,
        trace_phase="sync_context_with_shared_store",
        record_trace=True,
    )
    if not isinstance(merged, dict):
        merged = context
    if roster_changed:
        try:
            from fantasy_trade_roster_sync import invalidate_fantasy_roster_view_caches

            invalidate_fantasy_roster_view_caches(session, context=merged)
        except ImportError:
            pass
        except Exception:
            pass
    if roster_changed and allow_push:
        try:
            from fantasy_trade_roster_sync import finalize_trade_roster_persistence

            finalize_trade_roster_persistence(session, merged)
            merged = upsert_league_context(session, merged, mark_persist_authoritative=False)
            push_league_context_to_shared(session, merged)
        except ImportError:
            pass
        except Exception:
            pass
    soft[soft_key] = {"t": now, "shared": copy.deepcopy(shared)}
    record_team_identity_trace(
        session,
        phase="sync_context_with_shared_store",
        pre_merge_team=pre_merge_team or None,
        post_merge_team=str(merged.get("my_team_name") or "").strip() or None,
    )
    return upsert_league_context(session, merged, mark_persist_authoritative=False)


def push_season_ledger_to_shared(
    session: dict[str, Any],
    context: dict[str, Any],
    *,
    store: SharedLeagueStore | None = None,
) -> dict[str, Any] | None:
    """Publish only the season ledger (lineup snapshots, finalized periods) to a shared league.

    Rosters are left as stored: a lineup save must never push this manager's possibly
    older rosters over someone else's newer trade. No-op for leagues that are not shared.
    """
    from fantasy_season_ledger import LEDGER_KEY, merge_season_ledgers

    league_id = resolve_canonical_league_id(context)
    local = (context.get("workflow") or {}).get(LEDGER_KEY)
    if not league_id or not isinstance(local, dict):
        return None
    backend = store or get_shared_league_store()
    existing = backend.load(league_id)
    if not isinstance(existing, dict):
        return None
    document = copy.deepcopy(existing)
    document["season_ledger"] = merge_season_ledgers(local, existing.get("season_ledger"))
    document["revision"] = int(existing.get("revision") or 0) + 1
    from fantasy_shared_league_authz import SharedLeagueWriteRefused, authorize_league_write, current_session

    try:
        document = authorize_league_write(current_session(), document, existing, store=backend)
    except SharedLeagueWriteRefused:
        return None
    saved = backend.save(document)
    invalidate_shared_league_doc_cache(league_id)
    return saved


def push_league_context_to_shared(
    session: dict[str, Any],
    context: dict[str, Any],
    *,
    store: SharedLeagueStore | None = None,
    create_only: bool = False,
) -> dict[str, Any] | None:
    """Publish a league context. ``create_only`` (creating a league from a completed draft): never write over a stored
    league — raise SharedLeagueAlreadyExists instead, also when another request creates it first."""
    league_id = resolve_canonical_league_id(context)
    if not league_id or _anonymous_guest():
        return None
    backend = store or get_shared_league_store()
    if create_only:
        from fantasy_shared_league_authz import LOAD_ERROR, LOAD_FOUND, checked_load

        status, _stored = checked_load(league_id, store=backend, fresh=True)
        if status == LOAD_FOUND:
            raise SharedLeagueAlreadyExists(league_id)
        if status == LOAD_ERROR:
            raise SharedLeagueCreateUnverified(f"could not check whether {league_id} already exists")
        existing = None
    else:
        existing = backend.load(league_id)
    base_revision = int(existing.get("revision") or 0) if isinstance(existing, dict) else 0
    revision = max(base_revision + 1, int((context.get("metadata") or {}).get("shared_revision") or 0) + 1)
    document = shared_league_document_from_context(
        context,
        revision=revision,
        existing=existing if isinstance(existing, dict) else None,
        session=session,
    )
    document["league_rosters"] = copy.deepcopy(context.get("league_rosters") or {})
    document["roster_settings"] = copy.deepcopy(context.get("roster_settings") or {})
    try:
        # The league's own color travels with the league (Owner QA 1.8), so every member sees the same one. Only the
        # commissioner's push can change it (league-wide field: default deny for members, fantasy_shared_league_authz).
        from league_identity import ACCENT_KEY, PALETTE

        _accent = str(context.get(ACCENT_KEY) or "").strip().lower()
        if _accent in PALETTE:
            document[ACCENT_KEY] = _accent
        elif isinstance(existing, dict) and existing.get(ACCENT_KEY):
            document[ACCENT_KEY] = existing.get(ACCENT_KEY)
    except ImportError:
        pass
    try:
        from fantasy_season_ledger import LEDGER_KEY, merge_season_ledgers

        ledger = merge_season_ledgers(
            (context.get("workflow") or {}).get(LEDGER_KEY),
            existing.get("season_ledger") if isinstance(existing, dict) else None,
        )
        if ledger:
            document["season_ledger"] = ledger  # never drop the league's weekly history
    except ImportError:
        pass
    if isinstance(existing, dict):
        merged_proposals = _merge_trade_proposals(
            existing.get("trade_proposals") or [],
            document.get("trade_proposals") or [],
        )
        document["trade_proposals"] = merged_proposals
        document["team_ownership"] = _merge_team_ownership(
            existing.get("team_ownership") or {},
            document.get("team_ownership") or {},
            prefer_firm_from="first",
        )
        document["league_invites"] = _merge_league_invites(
            existing.get("league_invites") or [],
            document.get("league_invites") or [],
        )
        document["league_activity"] = _merge_league_activity(
            existing.get("league_activity") or [],
            document.get("league_activity") or [],
        )
        try:
            from league_official_settings import newer_of

            newer_of(existing, document)  # a stale copy never replaces newer official settings
        except ImportError:
            pass
    from fantasy_shared_league_authz import SharedLeagueWriteRefused, authorize_league_write, current_session

    try:
        # Decided against the stored league, not this caller's local copy.
        document = authorize_league_write(
            current_session(), document, existing if isinstance(existing, dict) else None, store=backend
        )
    except SharedLeagueWriteRefused:
        return None
    if create_only:
        insert = getattr(backend, "insert_if_absent", None)
        if not callable(insert):
            raise SharedLeagueCreateUnverified("this store cannot create a league without overwriting")
        created, _stored = insert(document)
        if not created:  # another request created it between the check and this write: nothing was written
            raise SharedLeagueAlreadyExists(league_id)
        saved = _stored
    else:
        saved = backend.save(document)
    invalidate_shared_league_doc_cache(league_id)
    # Drop the soft-cached copy of the league so the next render can't merge the pre-save version back in.
    # (Was dict-only, which st.session_state is not — cloud QA 2026-12-09: after an official settings save the
    # commissioner's copy showed the previous settings.)
    try:
        session.pop("_shared_ctx_sync_soft", None)
    except Exception:
        pass
    meta = dict(context.get("metadata") or {})
    meta["shared_revision"] = int((saved or document).get("revision") or document.get("revision") or 1)
    context["metadata"] = meta
    try:
        from fantasy_league_context import upsert_league_context

        upsert_league_context(session, context, mark_persist_authoritative=False)
    except ImportError:
        pass
    return saved
