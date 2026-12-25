"""Saved Draft Library visibility — hide shared real_league entries until membership."""

from __future__ import annotations

import copy
from typing import Any

LIBRARY_SANITIZE_VERSION = 2

_WORKFLOW_DISK_KEYS = (
    "draft_archive_teams",
    "active_draft_archive_id",
    "fantasy_league_context_state",
    "_deleted_draft_archive_ids",
)


def _resolve_session_user_id(session: dict[str, Any]) -> str:
    try:
        from fantasy_league_team_ownership import _resolve_user_id

        uid = str(_resolve_user_id() or "").strip()
        if uid:
            return uid
    except ImportError:
        pass
    cloud = str(session.get("_suite_cloud_user_id") or "").strip()
    if cloud:
        return cloud
    return str(session.get("_suite_auth_user_id") or "").strip()


def _auth_session_scope_active(session: dict[str, Any]) -> bool:
    try:
        from suite_auth import is_auth_enabled, is_authenticated

        if is_auth_enabled():
            return bool(is_authenticated(session))
    except ImportError:
        pass
    return bool(
        session.get("_suite_cloud_user_id")
        or session.get("_suite_auth_user_id")
        or session.get("_suite_auth_session")
    )


def _team_roster_count(entry: dict[str, Any], context: dict[str, Any] | None) -> int:
    rosters = entry.get("league_rosters") or {}
    if not isinstance(rosters, dict) or not rosters:
        if isinstance(context, dict):
            rosters = context.get("league_rosters") or {}
    if not isinstance(rosters, dict):
        return 0
    return len([name for name in rosters.keys() if str(name).strip()])


def _requires_membership_visibility(
    entry: dict[str, Any],
    context: dict[str, Any] | None,
) -> bool:
    """Uploaded/shared leagues require commissioner or claimed-team membership."""
    try:
        from draft_archive_state import DRAFT_TYPE_IMPORTED, DRAFT_TYPE_SIMULATOR
        from fantasy_league_context import CONTEXT_TYPE_REAL_LEAGUE, SOURCE_IMPORTED_DRAFT
    except ImportError:
        return False

    draft_type = str(entry.get("draft_type") or "").strip()
    if draft_type == DRAFT_TYPE_IMPORTED:
        return True
    if draft_type == DRAFT_TYPE_SIMULATOR:
        return False
    if isinstance(context, dict):
        if str(context.get("context_type") or "") == CONTEXT_TYPE_REAL_LEAGUE:
            return True
        if str(context.get("source") or "") == SOURCE_IMPORTED_DRAFT:
            return True
    # Legacy polluted blobs may omit draft_type/context but still carry multi-team rosters.
    if _team_roster_count(entry, context) >= 2 and draft_type != DRAFT_TYPE_SIMULATOR:
        return True
    return False


def _has_shared_league_membership(
    session: dict[str, Any],
    entry: dict[str, Any],
    *,
    context: dict[str, Any] | None,
    user_id: str,
) -> bool:
    if not user_id:
        return False
    if not isinstance(context, dict):
        return False
    try:
        from fantasy_league_invites import is_league_commissioner
        from fantasy_league_team_ownership import owned_team_for_user
    except ImportError:
        return False
    if is_league_commissioner(context, user_id):
        return True
    owned = str(owned_team_for_user(context, user_id) or "").strip()
    if owned:
        return True
    meta = dict(context.get("metadata") or {})
    # Live-draft preassigned owners / accepted invitees keep library visibility even
    # when local ownership rows lag behind the shared document.
    if meta.get("joined_via_invite") or meta.get("joined_via_live_draft") or meta.get("preassigned_live_draft_owner"):
        my_team = str(context.get("my_team_name") or "").strip()
        if my_team:
            return True
    try:
        from fantasy_league_identity import resolve_canonical_league_id
        from fantasy_shared_league_store import load_shared_league
        from fantasy_workspace_team_identity import owned_team_from_shared_doc

        league_id = str(resolve_canonical_league_id(context) or "").strip()
        if league_id:
            shared = load_shared_league(league_id)
            if isinstance(shared, dict) and owned_team_from_shared_doc(shared, session):
                return True
            # Accepted invites count as membership even before claim metadata lands locally.
            if not isinstance(shared, dict):
                return False
            try:
                from fantasy_league_invites import INVITE_STATUS_ACCEPTED
                from fantasy_shared_league_startup_sync import (
                    _legacy_record_matches_account_for_existing_copies,
                    _resolve_startup_identity,
                )

                # The prune below deletes whatever fails this check, so it keeps the pre-fix
                # matching until the owner's clean-up decision (see that function).
                uid, external, workspace = _resolve_startup_identity(session)
                for invite in list(shared.get("league_invites") or []):
                    if not isinstance(invite, dict):
                        continue
                    if str(invite.get("status") or "").strip() != INVITE_STATUS_ACCEPTED:
                        continue
                    if _legacy_record_matches_account_for_existing_copies(
                        invite,
                        user_id=uid or user_id,
                        external_id=external,
                        workspace_id=workspace,
                    ):
                        return True
            except ImportError:
                pass
    except ImportError:
        pass
    return False


def is_saved_draft_visible_to_session(
    session: dict[str, Any],
    entry: dict[str, Any],
    *,
    context: dict[str, Any] | None = None,
) -> bool:
    """True when the signed-in account may see this library card."""
    if not isinstance(entry, dict):
        return False
    try:
        from fantasy_league_context import get_league_context_for_archive
    except ImportError:
        return True

    ctx = context if context is not None else get_league_context_for_archive(session, entry)
    if not _requires_membership_visibility(entry, ctx):
        return True
    if not _auth_session_scope_active(session):
        return True

    uid = _resolve_session_user_id(session)
    return _has_shared_league_membership(session, entry, context=ctx, user_id=uid)


def list_visible_draft_archives(session: dict[str, Any]) -> list[dict[str, Any]]:
    from draft_archive_state import list_draft_archives

    return [
        copy.deepcopy(entry)
        for entry in list_draft_archives(session)
        if is_saved_draft_visible_to_session(session, entry)
    ]


def archive_hidden_from_display(session: dict[str, Any], entry: dict[str, Any] | None) -> bool:
    """A Library entry whose Shared League this account may not see. Display only: retention,
    pruning and selection repair use is_saved_draft_visible_to_session and are not affected, so a
    hidden entry is never deleted, tombstoned or rewritten because it is hidden."""
    if not isinstance(entry, dict):
        return False
    try:
        from fantasy_league_context import get_league_context_for_archive
        from fantasy_shared_league_authz import league_copy_hidden
    except ImportError:
        return False
    return league_copy_hidden(session, get_league_context_for_archive(session, entry))


def list_library_cards_for_display(session: dict[str, Any]) -> list[dict[str, Any]]:
    """The Saved Draft Library cards to show: visible entries minus hidden Shared League copies, one card per Shared
    League (D6: an account holding two copies of the same league, e.g. its Live Draft copy and an accepted invite,
    sees one). Display only: every stored entry is kept."""
    shown = [entry for entry in list_visible_draft_archives(session) if not archive_hidden_from_display(session, entry)]
    return _one_card_per_shared_league(session, shown)


def library_cards_with_earlier_copies(session: dict[str, Any]) -> list[tuple[dict[str, Any], list[dict[str, Any]]]]:
    """Each card to show, with the other copies of the same Shared League that this account holds and may see (the
    D6 follow-up "Earlier copies" section). Same entries and rules as list_library_cards_for_display."""
    shown = [entry for entry in list_visible_draft_archives(session) if not archive_hidden_from_display(session, entry)]
    kept, earlier = _group_shared_league_copies(session, shown)
    return [(entry, earlier.get(idx, [])) for idx, entry in kept]


def _explicit_shared_league_id(session: dict[str, Any], entry: dict[str, Any]) -> str:
    try:
        from fantasy_league_context import (
            CONTEXT_TYPE_LIVE_DRAFT_RESULT,
            CONTEXT_TYPE_REAL_LEAGUE,
            get_league_context_for_archive,
        )
    except ImportError:
        return ""
    ctx = get_league_context_for_archive(session, entry)
    if not isinstance(ctx, dict) or str(ctx.get("context_type") or "") not in (
        CONTEXT_TYPE_REAL_LEAGUE, CONTEXT_TYPE_LIVE_DRAFT_RESULT,
    ):
        return ""
    meta = ctx.get("metadata") if isinstance(ctx.get("metadata"), dict) else {}
    lid = str(meta.get("league_id") or ctx.get("league_id") or "").strip()
    return lid if lid.startswith("league") else ""


def _one_card_per_shared_league(session: dict[str, Any], entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [entry for _idx, entry in _group_shared_league_copies(session, entries)[0]]


def _group_shared_league_copies(
    session: dict[str, Any], entries: list[dict[str, Any]]
) -> tuple[list[tuple[int, dict[str, Any]]], dict[int, list[dict[str, Any]]]]:
    """(kept cards as (index, entry), {kept index: the league's other copies}). The copy in use is kept."""
    groups: dict[str, list[int]] = {}
    for idx, entry in enumerate(entries):
        lid = _explicit_shared_league_id(session, entry)
        if lid:
            groups.setdefault(lid, []).append(idx)
    every = [(idx, entry) for idx, entry in enumerate(entries)]
    if all(len(v) < 2 for v in groups.values()):
        return every, {}
    try:
        from draft_archive_state import ACTIVE_DRAFT_ARCHIVE_KEY
        from fantasy_league_context import get_league_context_for_archive
        from shared_draft_identity import league_library_id
    except ImportError:
        return every, {}
    active_id = str(session.get(ACTIVE_DRAFT_ARCHIVE_KEY) or "")
    active_ctx_id = str(((session.get("fantasy_league_context_state") or {}).get("active_league_context_id")) or "")

    def rank(idx: int, lid: str) -> tuple:
        entry = entries[idx]
        ctx = get_league_context_for_archive(session, entry) or {}
        meta = ctx.get("metadata") if isinstance(ctx.get("metadata"), dict) else {}
        is_active = str(entry.get("draft_id") or "") == active_id or str(ctx.get("league_context_id") or "") == active_ctx_id
        return (not is_active, -int(meta.get("shared_revision") or 0),
                str(entry.get("draft_id") or "") != league_library_id(lid), idx)

    drop: set[int] = set()
    earlier: dict[int, list[dict[str, Any]]] = {}
    for lid, idxs in groups.items():
        if len(idxs) > 1:
            keep = min(idxs, key=lambda i: rank(i, lid))
            others = [i for i in idxs if i != keep]
            drop.update(others)
            earlier[keep] = [entries[i] for i in others]
    return [(idx, entry) for idx, entry in every if idx not in drop], earlier


def count_visible_draft_archives_in_blob(
    session: dict[str, Any],
    blob: dict[str, Any] | None,
) -> int:
    """How many draft_archive_teams entries this account may keep (membership-aware)."""
    if not isinstance(blob, dict):
        return 0
    archives = blob.get("draft_archive_teams")
    if not isinstance(archives, list) or not archives:
        return 0
    try:
        from fantasy_league_context import get_league_context_for_archive
    except ImportError:
        return len(archives)
    visible = 0
    for entry in archives:
        if not isinstance(entry, dict):
            continue
        ctx = get_league_context_for_archive(session, entry)
        if is_saved_draft_visible_to_session(session, entry, context=ctx):
            visible += 1
    return visible


def _record_removed_draft_tombstones(session: dict[str, Any], removed_entries: list[dict[str, Any]]) -> None:
    from draft_archive_state import DELETED_DRAFT_ARCHIVE_IDS_KEY

    if not removed_entries:
        return
    deleted = {
        str(item).strip()
        for item in (session.get(DELETED_DRAFT_ARCHIVE_IDS_KEY) or [])
        if str(item).strip()
    }
    for entry in removed_entries:
        draft_id = str(entry.get("draft_id") or "").strip()
        if draft_id:
            deleted.add(draft_id)
    session[DELETED_DRAFT_ARCHIVE_IDS_KEY] = sorted(deleted)


def _record_removed_context_tombstones(session: dict[str, Any], removed_context_ids: list[str]) -> None:
    if not removed_context_ids:
        return
    try:
        from fantasy_league_context import ensure_fantasy_league_context_state
    except ImportError:
        return
    store = ensure_fantasy_league_context_state(session)
    deleted = {
        str(item).strip()
        for item in (store.get("deleted_context_ids") or [])
        if str(item).strip()
    }
    deleted.update(str(item).strip() for item in removed_context_ids if str(item).strip())
    store["deleted_context_ids"] = sorted(deleted)


def _copy_hidden(session: dict[str, Any], ctx: dict[str, Any] | None) -> bool:
    try:
        from fantasy_shared_league_authz import league_copy_hidden

        return league_copy_hidden(session, ctx)
    except ImportError:
        return False


def _repair_invitee_identities(session: dict[str, Any]) -> None:
    """Backfill membership metadata for owned teams before visibility prune."""
    try:
        from fantasy_league_context import CONTEXT_TYPE_REAL_LEAGUE, list_league_contexts
        from fantasy_league_team_ownership import owned_team_for_user
        from live_draft_shared_league import CREATED_FROM_LIVE_DRAFT
    except ImportError:
        return
    uid = _resolve_session_user_id(session)
    if not uid:
        return
    for ctx in list_league_contexts(session):
        if str(ctx.get("context_type") or "") != CONTEXT_TYPE_REAL_LEAGUE:
            continue
        if _copy_hidden(session, ctx):
            continue  # never rewritten (owner decision 2026-11-02)
        meta = dict(ctx.get("metadata") or {})
        if meta.get("joined_via_invite") or meta.get("joined_via_live_draft"):
            continue
        commissioner = str(meta.get("commissioner_user_id") or "").strip()
        owned = str(owned_team_for_user(ctx, uid) or "").strip()
        if not owned or uid == commissioner:
            continue
        if str(meta.get("created_from") or "") == CREATED_FROM_LIVE_DRAFT:
            meta["joined_via_live_draft"] = True
            meta["preassigned_live_draft_owner"] = True
        else:
            meta["joined_via_invite"] = True
        ctx["metadata"] = meta


def _repair_league_context_identities(session: dict[str, Any]) -> None:
    """Backfill commissioner/ownership ids before visibility prune (local vs cloud uuid drift)."""
    try:
        from fantasy_league_context import CONTEXT_TYPE_REAL_LEAGUE, list_league_contexts, upsert_league_context
        from fantasy_league_invites import repair_commissioner_identity
        from fantasy_league_team_ownership import account_user_ids_match, assign_team_owner_to_context, get_team_ownership
        from live_draft_shared_league import CREATED_FROM_LIVE_DRAFT
    except ImportError:
        return
    _repair_invitee_identities(session)
    uid = _resolve_session_user_id(session)
    for ctx in list_league_contexts(session):
        if str(ctx.get("context_type") or "") != CONTEXT_TYPE_REAL_LEAGUE:
            continue
        if _copy_hidden(session, ctx):
            continue  # never rewritten (owner decision 2026-11-02)
        ctx, _ = repair_commissioner_identity(ctx, session)
        meta = dict(ctx.get("metadata") or {})
        if str(meta.get("created_from") or "") == CREATED_FROM_LIVE_DRAFT and uid:
            if not str(meta.get("commissioner_user_id") or "").strip():
                meta["commissioner_user_id"] = uid
                ctx["metadata"] = meta
            my_team = str(ctx.get("my_team_name") or "").strip()
            if my_team:
                ownership = get_team_ownership(ctx)
                record = dict(ownership.get(my_team) or {})
                if not account_user_ids_match(str(record.get("user_id") or ""), uid):
                    ctx = assign_team_owner_to_context(ctx, my_team, user_id=uid)
            ctx = upsert_league_context(session, ctx)


def context_visible_to_session(session: dict[str, Any], ctx: dict[str, Any] | None) -> bool:
    """The context-level twin of is_saved_draft_visible_to_session, for readers that walk league
    contexts directly. Kept-but-hidden contexts (see prune_invisible_shared_league_state) and
    Shared League copies this account may not see are not shown."""
    if not isinstance(ctx, dict):
        return False
    if _copy_hidden(session, ctx):
        return False
    context_id = str(ctx.get("league_context_id") or "")
    stub = {"draft_id": str(ctx.get("source_draft_id") or (ctx.get("metadata") or {}).get("source_draft_id") or ""),
            "league_context_id": context_id}
    if not _requires_membership_visibility(stub, ctx) or not _auth_session_scope_active(session):
        return True
    return _has_shared_league_membership(session, stub, context=ctx, user_id=_resolve_session_user_id(session))


def prune_invisible_shared_league_state(session: dict[str, Any]) -> dict[str, int]:
    """Hide, never delete (owner decision 2026-11-02).

    Saved drafts and league contexts this account may not see are KEPT: nothing is removed or
    marked deleted here. The Library and the other displays filter them out
    (is_saved_draft_visible_to_session / league_copy_hidden), so account isolation is unchanged.
    The only change is to the active selection: when it points at an entry this account may not
    see, it is cleared (as the Library page already does), so fantasy pages stop using it.

    Previously anything failing visibility was deleted and tombstoned, including a signed-in
    account's own Live Draft saves that recorded no owner. Existing deletion markers are untouched.
    Returns {"archives_removed": 0, "contexts_removed": 0, "archives_hidden": n, "contexts_hidden": m}.
    """
    from draft_archive_state import ACTIVE_DRAFT_ARCHIVE_KEY, get_draft_archive, list_draft_archives

    out = {"archives_removed": 0, "contexts_removed": 0, "archives_hidden": 0, "contexts_hidden": 0}
    try:
        from fantasy_league_context import ensure_fantasy_league_context_state, get_league_context_for_archive
    except ImportError:
        return out

    _repair_league_context_identities(session)

    for entry in list_draft_archives(session):
        ctx = get_league_context_for_archive(session, entry)
        if not (_copy_hidden(session, ctx) or is_saved_draft_visible_to_session(session, entry, context=ctx)):
            out["archives_hidden"] += 1

    store = ensure_fantasy_league_context_state(session)
    contexts = store.get("contexts") or {}
    if isinstance(contexts, dict) and _auth_session_scope_active(session):
        uid = _resolve_session_user_id(session)
        for context_id, ctx in contexts.items():
            if not isinstance(ctx, dict):
                continue
            stub = {"draft_id": str(ctx.get("source_draft_id") or ""), "league_context_id": context_id}
            if _requires_membership_visibility(stub, ctx) and not (
                _copy_hidden(session, ctx) or _has_shared_league_membership(session, stub, context=ctx, user_id=uid)
            ):
                out["contexts_hidden"] += 1

    active_id = str(session.get(ACTIVE_DRAFT_ARCHIVE_KEY) or "").strip()
    active = get_draft_archive(session, active_id) if active_id else None
    if isinstance(active, dict):
        active_ctx = get_league_context_for_archive(session, active)
        # Hidden Shared League copies are gated where they are read (league_copy_hidden); clear the
        # selection only for an entry that fails the account's visibility rules.
        if not _copy_hidden(session, active_ctx) and not is_saved_draft_visible_to_session(session, active, context=active_ctx):
            session.pop(ACTIVE_DRAFT_ARCHIVE_KEY, None)
            linked = str(active.get("league_context_id") or (active_ctx or {}).get("league_context_id") or "").strip()
            if linked and str(store.get("active_league_context_id") or "").strip() == linked:
                store.pop("active_league_context_id", None)
    return out


def _workflow_patch_from_session(session: dict[str, Any]) -> dict[str, Any]:
    patch: dict[str, Any] = {}
    for key in _WORKFLOW_DISK_KEYS:
        if key in session:
            patch[key] = copy.deepcopy(session[key])
    if "active_draft_archive_id" not in patch:
        patch.pop("active_draft_archive_id", None)
    if "draft_archive_teams" not in patch:
        patch["draft_archive_teams"] = []
    return patch


def sanitize_workflow_blob_for_account(session: dict[str, Any], blob: dict[str, Any]) -> dict[str, Any]:
    """Return a disk/cloud workflow blob with foreign shared leagues removed for this account."""
    if not isinstance(blob, dict) or not blob:
        return {}
    scratch = dict(session)
    for key in _WORKFLOW_DISK_KEYS:
        if key in blob:
            scratch[key] = copy.deepcopy(blob[key])
    prune_invisible_shared_league_state(scratch)
    out = copy.deepcopy(blob)
    patch = _workflow_patch_from_session(scratch)
    for key in _WORKFLOW_DISK_KEYS:
        if key in patch:
            out[key] = copy.deepcopy(patch[key])
        elif key == "active_draft_archive_id":
            out.pop(key, None)
        elif key == "draft_archive_teams":
            out[key] = []
    return out


def force_persist_sanitized_workflow_disk(
    session: dict[str, Any],
    *,
    app_id: str = "baseball",
) -> bool:
    """No longer rewrites anything (hide, never delete; owner decision 2026-11-02).

    It used to overwrite the workspace disk file's draft library with this session's list after the
    prune. When the disk held only drafts this account may not see (for example its own Live Draft
    saves that recorded no owner) and the session held none, that replaced them with an empty list
    and allowed the next save to clear the cloud copy too. The prune removes nothing now, so there
    is nothing to rewrite: the disk file and the clear flag are left alone. Returns False.
    """
    return False


LIBRARY_SANITIZE_GATE_KEY = "_library_sanitize_gate"


def _visibility_fingerprint(session: dict[str, Any]) -> int | None:
    """A cheap summary of everything the visibility/identity pass reads, or None when it cannot be computed.

    Covers the account and sign-in scope, every Saved Draft entry and league context (ids, owner/commissioner/membership
    marks, team ownership), the active selections, and - for each real league - the current access decision and the stored
    league document's cache stamp. A removed member, a revoked invite or a changed league therefore changes it on the next
    refresh of the (12 s) decision/cache, exactly when the full pass would first have noticed."""
    try:
        from draft_archive_state import ACTIVE_DRAFT_ARCHIVE_KEY, list_draft_archives
        from fantasy_league_context import CONTEXT_TYPE_REAL_LEAGUE, ensure_fantasy_league_context_state
        from fantasy_league_identity import resolve_canonical_league_id
        from fantasy_league_team_ownership import get_team_ownership
        from fantasy_shared_league_authz import (
            checked_cache_stamp,
            league_copy_access,
            prefetch_checked_loads,
        )
    except ImportError:
        return None
    try:
        store = ensure_fantasy_league_context_state(session)
        contexts = store.get("contexts") or {}
        if not isinstance(contexts, dict):
            return None
        league_ids: dict[str, str] = {}
        for cid, ctx in contexts.items():
            if isinstance(ctx, dict) and str(ctx.get("context_type") or "") == CONTEXT_TYPE_REAL_LEAGUE:
                lid = str(resolve_canonical_league_id(ctx) or "").strip()
                if lid:
                    league_ids[str(cid)] = lid
        prefetch_checked_loads(league_ids.values())  # one request for every expired league
        parts: list[Any] = [
            _resolve_session_user_id(session),
            _auth_session_scope_active(session),
            str(session.get(ACTIVE_DRAFT_ARCHIVE_KEY) or ""),
            str(store.get("active_league_context_id") or ""),
            tuple(sorted(str(x) for x in (store.get("deleted_context_ids") or []))),
        ]
        for entry in list_draft_archives(session):
            if isinstance(entry, dict):
                parts.append(("a", str(entry.get("draft_id") or ""), str(entry.get("league_context_id") or ""),
                              str(entry.get("draft_type") or ""), len(entry.get("league_rosters") or {})))
        for cid in sorted(str(k) for k in contexts):
            ctx = contexts.get(cid)
            if not isinstance(ctx, dict):
                continue
            meta = ctx.get("metadata") if isinstance(ctx.get("metadata"), dict) else {}
            lid = league_ids.get(cid, "")
            ownership = tuple(sorted(
                (str(team), str((rec or {}).get("user_id") or ""))
                for team, rec in (get_team_ownership(ctx) or {}).items()
            )) if lid else ()
            parts.append((
                "c", cid, str(ctx.get("context_type") or ""), str(ctx.get("source") or ""),
                str(ctx.get("source_draft_id") or meta.get("source_draft_id") or ""),
                str(ctx.get("my_team_name") or ""), lid,
                str(meta.get("created_from") or ""), str(meta.get("commissioner_user_id") or ""),
                bool(meta.get("joined_via_invite")), bool(meta.get("joined_via_live_draft")),
                bool(meta.get("preassigned_live_draft_owner")), ownership,
                league_copy_access(session, ctx) if lid else "",
                checked_cache_stamp(lid) if lid else None,
            ))
        return hash(tuple(parts))
    except Exception:
        return None


def sanitize_workflow_library_for_account(
    session: dict[str, Any],
    *,
    st: Any | None = None,
    persist_cleanup: bool = False,
    app_id: str = "baseball",
) -> dict[str, Any]:
    """
    Drop foreign shared leagues from session and optionally rewrite cloud/disk rows.

    Tombstones removed draft ids so disk union-merge cannot reintroduce leaked leagues.
    """
    # The pass reads only the state summarized by _visibility_fingerprint. When that is unchanged since a pass that changed
    # nothing, the result would be identical, so the page run skips it (it ran on every run and took ~24% of a Live Draft run).
    gate_before = _visibility_fingerprint(session)
    last_gate = session.get(LIBRARY_SANITIZE_GATE_KEY)
    if gate_before is not None and last_gate == gate_before:
        return {"archives_removed": 0, "contexts_removed": 0, "archives_hidden": 0, "contexts_hidden": 0,
                "total_removed": 0, "disk_persisted": False, "persisted": False, "skipped": "unchanged"}

    before_archives = 0
    try:
        from draft_archive_state import list_draft_archives

        before_archives = len(list_draft_archives(session))
    except ImportError:
        pass

    removed = prune_invisible_shared_league_state(session)
    total = int(removed.get("archives_removed") or 0) + int(removed.get("contexts_removed") or 0)
    out = dict(removed)
    out["total_removed"] = total
    out["disk_persisted"] = False
    out["persisted"] = False

    try:
        from draft_archive_state import list_draft_archives

        after_archives = len(list_draft_archives(session))
    except ImportError:
        after_archives = 0

    needs_disk_rewrite = bool(
        persist_cleanup and _auth_session_scope_active(session) and total > 0
    )
    if needs_disk_rewrite:
        out["disk_persisted"] = force_persist_sanitized_workflow_disk(session, app_id=app_id)

    # Remember the state this pass left behind (after its repairs) only when it changed nothing it would have to redo.
    session[LIBRARY_SANITIZE_GATE_KEY] = _visibility_fingerprint(session) if total == 0 else None

    if total > 0 or out.get("disk_persisted"):
        session["_suite_workflow_library_sanitized"] = dict(out)
        session["_suite_workflow_library_sanitize_version"] = LIBRARY_SANITIZE_VERSION

    if persist_cleanup and st is not None and (total > 0 or out.get("disk_persisted")):
        try:
            from workflow_persist_guard import WORKFLOW_PERSIST_ALLOW_CLEAR_KEY, mark_workflow_persist_authoritative

            mark_workflow_persist_authoritative(session)
            session[WORKFLOW_PERSIST_ALLOW_CLEAR_KEY] = True
            from baseball_persistent_state import force_save_baseball_state

            out["persisted"] = bool(force_save_baseball_state(st, reason="workflow_library_sanitized"))
        except Exception:
            out["persisted"] = False
    return out
